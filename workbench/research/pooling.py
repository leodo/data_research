# -*- coding: utf-8 -*-
"""组级合并：DerSimonian-Laird 随机效应，给"同组指标平均赔率"一个区间。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §15 层次合并的 v1 简化版。边界：

* 输入是每个格子的 effect 与 CI；CI 宽度反推 SE（(hi-lo)/3.92）；
* 按 registry 的 group + horizon 分组，effect 先乘 sign 归一为"有利为正"；
* 只合并有 CI 的 tested 格子；gated 格子不参与；
* 这是**组级描述**，不是把多个指标合成一个交易信号；不写 catalog.odds。
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from pathlib import Path
from statistics import NormalDist

from workbench import core
from workbench.paths import DATA
from workbench.research import registry as R


@dataclass(frozen=True)
class PoolResult:
    k: int
    pooled_pp: float
    se_pp: float
    ci_pp: tuple[float, float]
    tau2: float
    i2: float
    q: float
    p: float
    keys: tuple[str, ...]

    def as_dict(self) -> dict:
        return {"k": self.k, "pooled_pp": self.pooled_pp, "se_pp": self.se_pp,
                "ci_pp": list(self.ci_pp), "tau2": self.tau2, "i2": self.i2,
                "q": self.q, "p": self.p, "keys": list(self.keys)}


def pool_effects(effects, ses, keys=()) -> PoolResult | None:
    """随机效应合并；k<2 或 SE 非法返回 None。"""
    if not keys:
        keys = tuple(range(len(effects)))
    pairs = [(float(e), float(se), k) for e, se, k in zip(effects, ses, keys)
             if se is not None and float(se) > 0 and math.isfinite(float(e))]
    if len(pairs) < 2:
        return None
    e = [p[0] for p in pairs]
    se = [p[1] for p in pairs]
    w = [1.0 / (s * s) for s in se]
    sw = sum(w)
    fixed = sum(wi * ei for wi, ei in zip(w, e)) / sw
    q = sum(wi * (ei - fixed) ** 2 for wi, ei in zip(w, e))
    df = len(e) - 1
    c = sw - sum(wi * wi for wi in w) / sw
    tau2 = max(0.0, (q - df) / c) if c > 0 else 0.0
    wr = [1.0 / (s * s + tau2) for s in se]
    swr = sum(wr)
    pooled = sum(wi * ei for wi, ei in zip(wr, e)) / swr
    se_pool = math.sqrt(1.0 / swr)
    ci = (pooled - 1.96 * se_pool, pooled + 1.96 * se_pool)
    z = abs(pooled) / se_pool if se_pool > 0 else 0.0
    p = 2.0 * (1.0 - NormalDist().cdf(z))
    i2 = max(0.0, (q - df) / q) if q > 0 else 0.0
    return PoolResult(k=len(e), pooled_pp=round(pooled, 2),
                      se_pp=round(se_pool, 2),
                      ci_pp=(round(ci[0], 2), round(ci[1], 2)),
                      tau2=round(tau2, 3), i2=round(i2, 3), q=round(q, 3),
                      p=round(p, 4), keys=tuple(p[2] for p in pairs))


def pool_audit(path=DATA / "odds_audit.json") -> dict:
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    groups: dict[tuple[str, int], list] = {}
    for r in obj.get("results") or []:
        if r.get("ci_pp") and r["ci_pp"][0] is not None and r["p"] is not None:
            hi, lo = float(r["ci_pp"][1]), float(r["ci_pp"][0])
            se = (hi - lo) / 3.92
            if se <= 0:
                continue
            spec = R.BY_KEY.get(r["key"])
            group = spec.group if spec else "?"
            signed = float(r["effect_pp"]) * int(r["sign"])
            groups.setdefault((group, int(r["h"])), []).append((signed, se, r["key"]))
    rows = []
    for (group, h), vals in sorted(groups.items()):
        res = pool_effects([v[0] for v in vals], [v[1] for v in vals],
                           [v[2] for v in vals])
        if res:
            rows.append({"group": group, "h": h, **res.as_dict()})
    return {"schema_version": 1,
            "meta": {"source": str(Path(path).name),
                     "n_cells": len(obj.get("results") or []),
                     "n_groups": len(rows),
                     "note": "DL 随机效应；effect 已按 sign 归一为有利为正；组级描述，不是交易信号。"},
            "rows": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="组级赔率合并（DL 随机效应）")
    ap.add_argument("--audit", default=str(Path(DATA) / "odds_audit.json"))
    args = ap.parse_args(argv)
    payload = pool_audit(args.audit)
    core.write_json_js("pooling", payload, "POOLING")
    lines = [f"# 组级赔率合并（{payload['meta']['source']}）", "",
             f"- 组数 {payload['meta']['n_groups']}；DL 随机效应；effect 按 sign 归一为有利为正",
             "", "| 分组 | h | k | pooled pp | 95%CI | I² | p |", "|---|---:|---:|---:|---|---:|---:|"]
    for r in payload["rows"]:
        lines.append(f"| {r['group']} | {r['h']} | {r['k']} | {r['pooled_pp']:+.2f} | "
                     f"[{r['ci_pp'][0]:+.2f},{r['ci_pp'][1]:+.2f}] | {r['i2']:.2f} | {r['p']:.3f} |")
    core.atomic_write_text(Path(DATA) / "pooling.md", "\n".join(lines) + "\n")
    print(f"组级合并 {len(payload['rows'])} 组 -> data/pooling.json/.js/.md")
    for r in payload["rows"]:
        print(f"{r['group']:8s} h={r['h']:3d} k={r['k']:2d} "
              f"pooled={r['pooled_pp']:+.2f}pp CI=[{r['ci_pp'][0]:+.2f},{r['ci_pp'][1]:+.2f}] "
              f"I2={r['i2']:.2f} p={r['p']:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
