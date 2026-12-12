# -*- coding: utf-8 -*-
"""C1 参数稳健性扫描：现有条件格结论是否只是参数撞出来的。

运行：
    python -m workbench.research.robustness            # 全量扫描 + 落盘
    python -m workbench.research.robustness --dry-run  # 只打印不落盘

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 C1）：
现有结论的 ``tail_q=0.20``、``horizon=(20,60)`` 都是人为设定值。若显著性只在
某组参数成立，那是噪声而非规律。本模块把参数当自变量扫一遍，给每个
「状态 × 因子 × horizon」格算一个稳健性评分。

判据（预登记，跑之前写死，不因为结果不理想而调）：
    robust >= 0.75           → 稳健，可进 P1 扩容
    0.40 <= robust < 0.75    → 参数敏感，标记「仅特定参数下成立」
    robust < 0.40            → 判为噪声，从「存活」降级为「未定」

robust 定义：该格在其 horizon 下的多个 tail_q 取值中，
``sig_fdr_cond`` 为真的占比。**固定 horizon 扫 tail_q**——因为
conditional 族的 FDR 是按 horizon 分族校正的，跨 horizon 混算会让
分母失去意义；horizon 维度单独报告。

输入与 D2 完全同源（零网络、只读 data/）：factor_matrix.csv /
efficacy_audit.json / mood_data.json。不改任何数值，只重跑既有检验。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from workbench.paths import DATA
from workbench.research.conditional import (
    apply_conditional_fdr,
    conditional_directional_scan,
)
from workbench.research.conditional_run import (
    DEFAULT_COND_HORIZONS,
    _load_mood_states,
)
from workbench.research.directional_run import (
    AUDIT,
    MATRIX,
    OUT_DIR,
    _load_directions,
    _load_matrix,
)

ROB_JSON = OUT_DIR / "robustness.json"
ROB_MD = OUT_DIR / "robustness.md"
ROB_CSV = OUT_DIR / "robustness.csv"

# 参数网格（预登记）：tail_q 6 档 × horizon 5 档。
TAIL_GRID: tuple[float, ...] = (0.05, 0.10, 0.15, 0.20, 0.25, 0.30)
HORIZON_GRID: tuple[int, ...] = (10, 20, 40, 60, 120)
BASE_TAIL_Q = 0.20          # 现行口径
BASE_HORIZONS = DEFAULT_COND_HORIZONS   # (20, 60)
N_BOOT = 400                # 稳健性扫描只需近似（正式检验用 1200）

ROBUST = 0.75
SENSITIVE = 0.40

METHOD = (
    "对 D2 条件扫描的参数做网格：tail_q ∈ {5,10,15,20,25,30}% × "
    "horizon ∈ {10,20,40,60,120} 日，逐组重跑 conditional_directional_scan "
    "（同一方向锚、同一状态定义、同一端点），每组内做条件族 BH-FDR。"
    "robust = 该格在其 horizon 下 sig_fdr_cond 为真的 tail_q 占比。"
    "n_boot=400（近似零分布；正式检验用 1200），故稳健性评分本身带近似误差，"
    "只用于分级，不用于翻 catalog。"
)
DISCLAIMER = (
    "稳健性≠有效性：robust 高只说明结论不依赖参数选择，不说明它能在未来复现"
    "（那要 directional_oos_v1 的正式复考，最早 2028-12-31）。"
    "n_boot=400 的评分有近似误差，边界格（robust 恰在 0.40/0.75 附近）"
    "不要抠单点。未验证 ≠ 反向。"
)


def _verdict(rob: float) -> str:
    if rob >= ROBUST:
        return "稳健"
    if rob >= SENSITIVE:
        return "参数敏感"
    return "噪声"


def run(*, dry_run: bool = False, n_boot: int = N_BOOT,
        tail_grid: tuple[float, ...] = TAIL_GRID,
        horizon_grid: tuple[int, ...] = HORIZON_GRID) -> dict:
    direction, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    pct = {k: v for k, v in pct.items() if direction.get(k)}
    states = _load_mood_states(close.index)

    # 逐 (horizon, tail_q) 跑一次；同一 horizon 内做族内 FDR。
    per: dict[int, list[dict]] = {h: [] for h in horizon_grid}
    for h in horizon_grid:
        for tq in tail_grid:
            rows = conditional_directional_scan(
                pct, close, states, direction_map=direction, names=names,
                horizons=(h,), tail_q=tq, n_boot=n_boot)
            fdr = apply_conditional_fdr(rows)
            for r in rows:
                r["tail_q"] = tq
                r["horizon_grid"] = h
                r["fdr_n_tests"] = fdr.get("n_tests")
                r["fdr_q_min"] = fdr.get("q_min")
            per[h].extend(rows)

    # 按 (state, key, horizon) 聚合稳健性。
    idx: dict[tuple[str, str, int], list[dict]] = {}
    for h, rows in per.items():
        for r in rows:
            idx.setdefault((r["state"], r["key"], h), []).append(r)

    cells = []
    for (state, key, h), rs in sorted(idx.items()):
        rs = sorted(rs, key=lambda r: r["tail_q"])
        evaluable = [r for r in rs if r.get("p_shift") is not None]
        n_sig = sum(1 for r in rs if r.get("sig_fdr_cond"))
        rob = (n_sig / len(rs)) if rs else 0.0
        cells.append({
            "state": state, "key": key,
            "name": (rs[0].get("name") if rs else key),
            "horizon": h,
            "direction": rs[0].get("sign") if rs else None,
            "n_tail_q": len(rs),
            "n_evaluable": len(evaluable),
            "n_sig": n_sig,
            "robust": round(rob, 3),
            "verdict": _verdict(rob),
            "is_baseline_params": (h in BASE_HORIZONS
                                   and any(r["tail_q"] == BASE_TAIL_Q for r in rs)),
            "by_tail_q": [
                {"tail_q": r["tail_q"],
                 "edge_pp": r.get("edge_pp"),
                 "p_shift": r.get("p_shift"),
                 "q_cond": r.get("q_cond"),
                 "n_signal": r.get("n_signal"),
                 "sig_fdr_cond": bool(r.get("sig_fdr_cond"))}
                for r in rs],
        })

    # 现行口径下的存活格（对照基线）。
    base_rows = [r for r in per.get(20, []) + per.get(60, [])
                 if r.get("tail_q") == BASE_TAIL_Q]
    base_sig = [r for r in base_rows if r.get("sig_fdr_cond")]
    base_keys = {(r["state"], r["key"], r.get("horizon")) for r in base_sig}
    for c in cells:
        c["sig_at_baseline"] = (c["state"], c["key"], c["horizon"]) in base_keys

    demoted = [c for c in cells
               if c["sig_at_baseline"] and c["verdict"] == "噪声"]
    payload = {
        "_schema": 1,
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "n_factors": len(pct),
        "states": list(states),
        "tail_grid": list(tail_grid),
        "horizon_grid": list(horizon_grid),
        "base_tail_q": BASE_TAIL_Q,
        "base_horizons": list(BASE_HORIZONS),
        "n_boot": n_boot,
        "thresholds": {"robust": ROBUST, "sensitive": SENSITIVE},
        "method": METHOD,
        "disclaimer": DISCLAIMER,
        "n_cells": len(cells),
        "n_baseline_sig": len(base_sig),
        "n_demoted": len(demoted),
        "verdict_counts": {v: sum(1 for c in cells if c["verdict"] == v)
                           for v in ("稳健", "参数敏感", "噪声")},
        "cells": cells,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        ROB_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                       indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _write_markdown(p: dict) -> None:
    vc = p["verdict_counts"]
    lines = [
        f"# C1 参数稳健性扫描（as_of {p['as_of']}）",
        "",
        f"> 网格 tail_q {p['tail_grid']} × horizon {p['horizon_grid']}，"
        f"{p['n_factors']} 因子 × {len(p['states'])} 状态，n_boot={p['n_boot']}。",
        f"> 判据（预登记）：robust≥{p['thresholds']['robust']} 稳健 / "
        f"≥{p['thresholds']['sensitive']} 参数敏感 / 其余噪声。",
        "",
        "## 结论",
        "",
        f"- 格总数 **{p['n_cells']}**；现行口径（tail_q=20%、h∈{p['base_horizons']}）"
        f"存活格 **{p['n_baseline_sig']}** 个。",
        f"- 分级：稳健 **{vc['稳健']}** / 参数敏感 **{vc['参数敏感']}** / "
        f"噪声 **{vc['噪声']}**。",
        f"- 现行存活但稳健性判为噪声（**应降级为未定**）："
        f"**{p['n_demoted']}** 个。",
        "",
        p["method"],
        "",
        "## 现行存活格的稳健性",
        "",
        "| 状态 | 因子 | h | robust | 分级 | 各 tail_q 下 q_cond |",
        "|---|---|---|---|---|---|",
    ]
    for c in sorted((c for c in p["cells"] if c["sig_at_baseline"]),
                    key=lambda x: x["robust"]):
        qs = " / ".join(
            f"{int(b['tail_q']*100)}%:{'✓' if b['sig_fdr_cond'] else '✗'}"
            for b in c["by_tail_q"])
        lines.append(f"| {c['state']} | {c['name']} | {c['horizon']} | "
                     f"{c['robust']} | {c['verdict']} | {qs} |")
    lines += [
        "",
        "## 全部格按稳健性升序（前 30）",
        "",
        "| 状态 | 因子 | h | robust | 分级 | 现行存活 |",
        "|---|---|---|---|---|---|",
    ]
    for c in sorted(p["cells"], key=lambda x: x["robust"])[:30]:
        lines.append(f"| {c['state']} | {c['name']} | {c['horizon']} | "
                     f"{c['robust']} | {c['verdict']} | "
                     f"{'是' if c['sig_at_baseline'] else '否'} |")
    lines += ["", p["disclaimer"], ""]
    ROB_MD.write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    with ROB_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["state", "key", "name", "horizon", "direction",
                    "n_tail_q", "n_evaluable", "n_sig", "robust", "verdict",
                    "sig_at_baseline"])
        for c in sorted(p["cells"], key=lambda x: (x["robust"], x["state"])):
            w.writerow([c["state"], c["key"], c["name"], c["horizon"],
                        c["direction"], c["n_tail_q"], c["n_evaluable"],
                        c["n_sig"], c["robust"], c["verdict"],
                        c["sig_at_baseline"]])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--n-boot", type=int, default=N_BOOT)
    a = ap.parse_args()
    p = run(dry_run=a.dry_run, n_boot=a.n_boot)
    print(f"[c1] as_of={p['as_of']} cells={p['n_cells']} "
          f"baseline_sig={p['n_baseline_sig']} demoted={p['n_demoted']} "
          f"verdicts={p['verdict_counts']}")
    if not a.dry_run:
        print(f"[c1] written -> {ROB_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
