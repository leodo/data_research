# -*- coding: utf-8 -*-
"""W9/D2 跑批：真实数据上的「状态 × 指标 → P(上涨) / 增量 edge / 联合 FDR」。

运行：
    python -m workbench.research.conditional_run            # 全量扫描 + 落盘
    python -m workbench.research.conditional_run --dry-run  # 只打印不落盘

输入（零网络、只读本地 data/）：
* data/factor_matrix.csv：date 索引 + {key}__pct_exp 年内分位轨 + 末列 hs300 收盘价；
* data/efficacy_audit.json：方向锚（h=60 IC 符号）与因子中文名；
* data/mood_data.json：hs300_close 长历史（状态 warmup）+ turning_panel（bottom/confirm）；
* data/research/directional/scan.json：D1 单因子 p_shift（联合 FDR 用，缺失则跳过联合）。

端点与纪律见 workbench/research/{states,conditional}.py 与
docs/design/RESEARCH_DIRECTIONAL_V2.md §4 D2。状态与 audit_efficacy.STATES 逐字对齐；
条件格 baseline=P(上涨|状态)，edge=状态内有利尾档增量；h=20 主检验 / h=60 稳健性。
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import pandas as pd

from workbench.paths import DATA
from workbench.research.conditional import (
    apply_conditional_fdr,
    apply_joint_fdr,
    conditional_directional_scan,
)
from workbench.research.directional_run import (
    AUDIT,
    MATRIX,
    OUT_DIR,
    _load_directions,
    _load_matrix,
)
from workbench.research.states import STATE_NAMES, compute_states

MOOD = Path(DATA) / "mood_data.json"
SCAN_JSON = OUT_DIR / "scan.json"
DEFAULT_COND_HORIZONS: tuple[int, ...] = (20, 60)


def _load_mood_states(close_index: pd.DatetimeIndex):
    """从 mood_data.json 取长历史 hs300 与 turning_panel，算 8 状态掩码。"""
    m = json.loads(MOOD.read_text(encoding="utf-8"))
    hs = pd.Series({pd.Timestamp(d): float(v) for d, v in m["hs300_close"]}).sort_index()
    turn = pd.DataFrame(m["turning_panel"]["history"])
    return compute_states(hs, turn)


def _load_single_ps() -> list[float]:
    """读 D1 扫描的单因子 p_shift（联合 FDR 族的前半）；缺失返回空表。"""
    if not SCAN_JSON.exists():
        return []
    scan = json.loads(SCAN_JSON.read_text(encoding="utf-8"))
    return [r["p_shift"] for r in scan.get("rows", [])
            if r.get("p_shift") is not None]


def run(*, dry_run: bool = False, n_boot: int = 1200,
        horizons: tuple[int, ...] = DEFAULT_COND_HORIZONS,
        tail_q: float = 0.20) -> dict:
    direction, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    pct = {k: v for k, v in pct.items() if direction.get(k)}
    states = _load_mood_states(close.index)
    rows = conditional_directional_scan(
        pct, close, states, direction_map=direction, names=names,
        horizons=horizons, tail_q=tail_q, n_boot=n_boot)
    fdr_cond = apply_conditional_fdr(rows)
    single_ps = _load_single_ps()
    fdr_joint = apply_joint_fdr(rows, single_ps) if single_ps else None
    payload = {
        "_schema": 1,
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "horizons": list(horizons),
        "tail_q": tail_q,
        "n_boot": n_boot,
        "n_factors": len(pct),
        "states": list(STATE_NAMES),
        "endpoint": "P(hs300 up over next h days | state, favorable pct_exp tail) "
                    "vs P(up | state) baseline",
        "direction_source": "efficacy_audit.json h=60 IC sign",
        "rows": rows,
        "fdr_conditional": fdr_cond,
        "fdr_joint": fdr_joint,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "conditional.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1, default=str),
            encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _write_markdown(payload: dict) -> None:
    fc = payload.get("fdr_conditional") or {}
    fj = payload.get("fdr_joint") or {}
    lines = [
        f"# 条件方向性扫描：状态 × 指标 → P(上涨) / 增量 edge（as_of {payload['as_of']}）",
        "",
        f"> 端点：P(hs300 未来 h 日上涨 | 状态, 有利 {int(payload['tail_q']*100)}% 尾档) vs "
        f"**P(上涨|状态)** 基准；edge=状态内尾档增量（百分点）。",
        f"> 样本 {payload['start']} → {payload['as_of']}，{payload['n_factors']} 因子，"
        f"状态 {len(payload['states'])} 个，horizons {payload['horizons']}（20 主检验 / 60 稳健性）。",
        "> 状态定义与 audit_efficacy.STATES 逐字对齐；p_shift=状态内循环平移抗自相关 p。",
        "",
        "## 多重检验校正",
        "",
        f"- **条件族 BH-FDR**：n={fc.get('n_tests')}，raw p<{fc.get('alpha')} = "
        f"{fc.get('raw_sig')}，FDR 后 = {fc.get('fdr_sig')}，q_min={fc.get('q_min')}，"
        f"样本不足 {fc.get('n_low_sample')}。",
    ]
    if fj:
        lines.append(f"- **联合 BH-FDR**（单因子 {fj.get('n_single')} + 条件 {fj.get('n_cond')} "
                     f"= {fj.get('n_tests')} 格）：条件格 FDR 后 = {fj.get('fdr_sig_cond')}，"
                     f"q_min={fj.get('q_min')}。")
    sig = [r for r in payload["rows"] if r.get("sig_fdr_cond")]
    lines.append("")
    if sig:
        lines.append(f"### 条件族 FDR 存活格（{len(sig)}）")
        lines.append("")
        lines.append("| 状态 | 因子 | h | 方向 | P(up\\|状态) | 基准P(up\\|状态) | edge(pp) | "
                     "p_shift | q_cond | q_joint | verdict |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
        for r in sorted(sig, key=lambda x: x.get("q_cond") or 1.0):
            d = "多" if r["direction"] > 0 else "空"
            lines.append(
                f"| {r['state']} | {r['key']} | {r['horizon']} | {d} | {r['p_up']:.3f} | "
                f"{r['baseline']:.3f} | {r['edge_pp']:+.1f} | {r['p_shift']:.4f} | "
                f"{r['q_cond']:.4f} | {r.get('q_joint')} | {r['verdict']} |")
    else:
        lines.append(f"**结论：条件族 BH-FDR 后 {fc.get('fdr_sig')}/{fc.get('n_tests')} 格存活"
                     f"（q_min={fc.get('q_min')}）——单因子条件化后仍经不起多重检验。**")
    lines.append("")
    # 每状态摘要
    lines.append("## 各状态摘要（raw p<0.05 且 edge>0 的因子）")
    lines.append("")
    by_state: dict[str, list] = defaultdict(list)
    for r in payload["rows"]:
        by_state[r["state"]].append(r)
    for sname in payload["states"]:
        rs = by_state.get(sname, [])
        raw_sig = [r for r in rs if r.get("p_shift") is not None
                   and r["p_shift"] < 0.05 and r["edge_pp"] > 0]
        names = ", ".join(f"{r['key']}@h{r['horizon']}" for r in
                          sorted(raw_sig, key=lambda x: x["p_shift"])[:6])
        lines.append(f"- **{sname}**：n格={len(rs)}，raw显著(edge>0)={len(raw_sig)}"
                     + (f"：{names}" if names else ""))
        lines.append("")
    (OUT_DIR / "conditional.md").write_text("\n".join(lines), encoding="utf-8")


def _write_csv(payload: dict) -> None:
    import csv
    cols = ["state", "key", "name", "direction", "horizon", "p_up", "ci_lo", "ci_hi",
            "baseline", "edge_pp", "n_signal", "n_valid", "n_state_days", "n_eff",
            "mde_pp", "p_shift", "q_cond", "sig_fdr_cond", "q_joint", "sig_fdr_joint",
            "verdict"]
    with (OUT_DIR / "conditional.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in payload["rows"]:
            w.writerow({c: r.get(c) for c in cols})


def main() -> int:
    ap = argparse.ArgumentParser(description="W9/D2 条件方向性扫描")
    ap.add_argument("--dry-run", action="store_true", help="只打印不落盘")
    ap.add_argument("--n-boot", type=int, default=1200)
    ap.add_argument("--horizons", type=int, nargs="*", default=list(DEFAULT_COND_HORIZONS))
    ap.add_argument("--tail-q", type=float, default=0.20)
    a = ap.parse_args()
    payload = run(dry_run=a.dry_run, n_boot=a.n_boot,
                  horizons=tuple(a.horizons), tail_q=a.tail_q)
    fc = payload["fdr_conditional"]
    print(f"[conditional] factors={payload['n_factors']} states={len(payload['states'])} "
          f"horizons={payload['horizons']} as_of={payload['as_of']} dry_run={a.dry_run}")
    print(f"[conditional] 条件族 BH-FDR: n={fc['n_tests']} raw_sig={fc['raw_sig']} "
          f"fdr_sig={fc['fdr_sig']} q_min={fc['q_min']} low_sample={fc['n_low_sample']}")
    if payload.get("fdr_joint"):
        fj = payload["fdr_joint"]
        print(f"[conditional] 联合 BH-FDR: n={fj['n_tests']} "
              f"cond_sig={fj['fdr_sig_cond']} q_min={fj['q_min']}")
    sig = [r for r in payload["rows"] if r.get("sig_fdr_cond")]
    for r in sorted(sig, key=lambda x: x.get("q_cond") or 1.0)[:15]:
        d = "多" if r["direction"] > 0 else "空"
        print(f"  SIG [{r['state']}] {r['key']} h={r['horizon']} dir={d} "
              f"edge={r['edge_pp']:+.1f}pp p_shift={r['p_shift']:.4f} "
              f"q_cond={r['q_cond']:.4f} q_joint={r.get('q_joint')} {r['verdict']}")
    if not a.dry_run:
        print(f"[conditional] written -> {OUT_DIR}/conditional.{{json,md,csv}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
