# -*- coding: utf-8 -*-
"""可验证性地图：全量序列在 20 日赔率检验下的 n_eff / MDE / 尾部平衡。

回答的问题不是"哪个指标有效"，而是"以当前历史长度，哪些指标根本不可测"。
零网络、只读；输出 data/verifiability.json / .js / .md。

用法：python -m workbench.research.verifiability [--as-of 2026-12-09]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import power as P
from workbench.research import registry as R, stats, universe
from workbench.research.panel import Panel
from workbench.research.tests.odds import tail_stats
from workbench.review.catalog import odds_scope


def build_map(as_of=None, benchmark: str = "hs300", horizon: int = 20,
              min_effect_pp: float = 4.0, min_blocks: int = 30) -> dict:
    as_of = pd.Timestamp(as_of) if as_of is not None else pd.Timestamp.today().normalize()
    panel = Panel.load(R.keys(), as_of=as_of)
    if panel.missing:
        raise SystemExit(f"缺少序列：{list(panel.missing)}")
    hs = universe.load_benchmark(benchmark, as_of=as_of)
    if hs.empty:
        raise SystemExit(f"缺少基准：{benchmark}")
    pct = panel.pct_exp()
    fwd = (hs.shift(-horizon) / hs - 1.0)
    gap_map = {"D": 1.0, "W": 5.0, "M": 21.0}
    rows = []
    for spec in R.SPECS:
        if spec.key not in pct.columns:
            rows.append({"key": spec.key, "name": spec.name, "group": spec.group,
                         "scope": odds_scope(spec.key), "n": 0, "balance": 0.0,
                         "n_eff": 0.0, "mde_pp": None, "status": "no_data"})
            continue
        # 用原生观测日期，而不是 ffill 出来的重复日；否则月频会伪造 2800 个样本。
        s = pct[spec.key].dropna()
        y = fwd.reindex(s.index, method="ffill").to_numpy(float)
        x = s.to_numpy(float)
        ok = np.isfinite(x) & np.isfinite(y)
        x, y = x[ok], y[ok]
        n = len(x)
        if n < 100:
            rows.append({"key": spec.key, "name": spec.name, "group": spec.group,
                         "scope": odds_scope(spec.key), "n": n, "balance": 0.0,
                         "n_eff": 0.0, "mde_pp": None, "status": "no_data"})
            continue
        t = tail_stats(x, y)
        sigma_pp = float(np.std(y, ddof=1) * 100.0)
        gate = P.gate(n, horizon, sigma_pp, min_blocks=min_blocks,
                      min_effect_pp=min_effect_pp,
                      native_gap=gap_map.get(spec.freq, 1.0))
        if t["balance"] < 0.5:
            status = "unbalanced"
        elif not gate.passed:
            status = "low_power"
        else:
            status = "testable"
        rows.append({
            "key": spec.key, "name": spec.name, "group": spec.group,
            "scope": odds_scope(spec.key), "n": n,
            "n_hi": t["n_hi"], "n_lo": t["n_lo"], "balance": t["balance"],
            "sigma_pp": round(sigma_pp, 2), "n_eff": round(gate.n_eff, 1),
            "mde_ic": round(gate.mde_ic, 3),
            "mde_pp": round(gate.mde_group_pp, 2) if np.isfinite(gate.mde_group_pp) else None,
            "status": status, "power_reason": gate.reason,
        })
    counts = {k: sum(1 for r in rows if r["status"] == k)
              for k in ("testable", "unbalanced", "low_power", "no_data")}
    return {
        "schema_version": 1,
        "meta": {"as_of": as_of.date().isoformat(), "benchmark": benchmark,
                 "horizon": horizon, "min_effect_pp": min_effect_pp,
                 "min_blocks": min_blocks, "n_series": len(rows), "counts": counts,
                 "note": "只算可验证性，不算 p 值；testable = 平衡通过且 MDE<=min_effect。"},
        "rows": rows,
    }


def write(payload: dict) -> dict:
    njson, njs = core.write_json_js("verifiability", payload, "VERIFIABILITY")
    m = payload["meta"]
    lines = [f"# 可验证性地图（{m['as_of']}）", "",
             f"- 序列 {m['n_series']} 条；horizon={m['horizon']} 日；"
             f"min_effect={m['min_effect_pp']}pp；min_blocks={m['min_blocks']}",
             f"- 分布：{m['counts']}", "",
             "| 序列 | 分组 | scope | n | balance | n_eff | MDE(pp) | 状态 |",
             "|---|---|---|---:|---:|---:|---:|---|"]
    order = {"testable": 0, "unbalanced": 1, "low_power": 2, "no_data": 3}
    for r in sorted(payload["rows"], key=lambda x: (order.get(x["status"], 9), x["key"])):
        lines.append(f"| {r['key']} | {r['group']} | {r['scope']} | {r['n']} | "
                     f"{r['balance']:.2f} | {r['n_eff']:.1f} | "
                     f"{r['mde_pp'] if r['mde_pp'] is not None else '—'} | {r['status']} |")
    lines += ["", "*testable = 尾部平衡通过且 MDE<=min_effect；unbalanced/low_power 不是“没信号”，是不可测。*"]
    core.atomic_write_text(Path(DATA) / "verifiability.md", "\n".join(lines) + "\n")
    return {"json_bytes": njson, "js_bytes": njs}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="研究引擎可验证性地图")
    ap.add_argument("--as-of", default="")
    ap.add_argument("--benchmark", default="hs300")
    ap.add_argument("--horizon", type=int, default=20)
    ap.add_argument("--min-effect", type=float, default=4.0)
    args = ap.parse_args(argv)
    payload = build_map(as_of=args.as_of or None, benchmark=args.benchmark,
                        horizon=args.horizon, min_effect_pp=args.min_effect)
    size = write(payload)
    m = payload["meta"]
    print(f"=== 可验证性地图 {m['as_of']} · {m['benchmark']} · {m['horizon']}d ===")
    print(f"序列 {m['n_series']}；分布 {m['counts']}")
    for r in sorted(payload["rows"], key=lambda x: (x["status"] != "testable", x["key"])):
        print(f"{r['status']:12s} {r['key']:18s} n={r['n']:5d} "
              f"balance={r['balance']:.2f} n_eff={r['n_eff']:.1f} MDE={r['mde_pp']}")
    print(f"输出 data/verifiability.json ({size['json_bytes']}B) / .js / .md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
