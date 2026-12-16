# -*- coding: utf-8 -*-
"""V3/P6 跑批：左尾不对称 40 格扫描 + 预登记假设对账 + 落盘。

运行：
    python -m workbench.research.lefttail_run            # 全量跑批 + 落盘
    python -m workbench.research.lefttail_run --dry-run  # 只打印不落盘

输入（零网络、只读本地 data/）：
* data/factor_matrix.csv：{key}__pct_exp 分位轨 + hs300 收盘（日历与 fwd20 标签源）；
* data/efficacy_audit.json：方向锚（h=60 IC 符号）与因子中文名；
* data/mood_data.json：hs300_close 长历史（状态 warmup）+ turning_panel（底部共振）。

端点与判据见 workbench/research/lefttail.py 模块文档与
docs/research/V3_P6_lefttail.md §预登记。状态与 directional_oos_v1/D2 同定义
（states.compute_states 机器复用）；机器复用 directional/stats 原语，不造第二套。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from workbench.paths import DATA
from workbench.research.conditional_run import _load_mood_states
from workbench.research.directional_run import (
    AUDIT,
    MATRIX,
    _load_directions,
    _load_matrix,
)
from workbench.research.lefttail import (
    ALPHA,
    FAMILY_SIZE,
    HORIZON,
    LEFT_THR,
    N_BOOT,
    PREREG_GROUPS,
    RIGHT_THR,
    TAIL_Q,
    apply_lefttail_fdr,
    attach_asymmetry,
    hypothesis_reconciliation,
    lefttail_scan,
)

OUT_DIR = Path(DATA) / "research" / "lefttail"

# 预登记全清单（RESEARCH_PLAN_V3 §P6，不挑选）。
P6_FACTORS: tuple[str, ...] = (
    "rp", "erp_attrib", "dgz", "margin_participation", "qschsl")
P6_STATES: tuple[str, ...] = (
    "高波动(RV20分位>=70)", "底部共振>=60", "低波动(RV20分位<30)", "上涨(60日动量>0)")


def run(*, dry_run: bool = False, n_boot: int = N_BOOT) -> dict:
    direction, names = _load_directions(AUDIT)
    pct_all, close = _load_matrix(MATRIX)
    missing = [k for k in P6_FACTORS if k not in pct_all]
    if missing:
        raise SystemExit(f"[lefttail] factor_matrix 缺因子：{missing}")
    pct = {k: pct_all[k] for k in P6_FACTORS}
    states_all = _load_mood_states(close.index)
    missing_s = [s for s in P6_STATES if s not in states_all]
    if missing_s:
        raise SystemExit(f"[lefttail] states 缺状态：{missing_s}")
    states = {s: states_all[s] for s in P6_STATES}
    rows = lefttail_scan(pct, close, states, direction_map=direction,
                         names=names, horizon=HORIZON, tail_q=TAIL_Q,
                         n_boot=n_boot)
    if len(rows) != FAMILY_SIZE:
        raise SystemExit(f"[lefttail] 格数 {len(rows)} != 预登记 {FAMILY_SIZE}")
    asym_map = attach_asymmetry(rows)
    fdr = apply_lefttail_fdr(rows)
    recon = hypothesis_reconciliation(rows)
    # N4 关系描述数字：左尾 vs 右尾 raw 显著计数与平均 |edge|。
    left_rows = [r for r in rows if r["tail"] == "left"]
    right_rows = [r for r in rows if r["tail"] == "right"]

    def _raw_sig(rs):
        return sum(1 for r in rs if r.get("p_shift") is not None
                   and r["p_shift"] < ALPHA)

    def _mean_abs_edge(rs):
        es = [abs(r["edge_state_pp"]) for r in rs
              if r.get("edge_state_pp") is not None]
        return round(sum(es) / len(es), 2) if es else None

    n4 = {
        "left_raw_sig": _raw_sig(left_rows), "right_raw_sig": _raw_sig(right_rows),
        "left_mean_abs_edge_pp": _mean_abs_edge(left_rows),
        "right_mean_abs_edge_pp": _mean_abs_edge(right_rows),
    }
    payload = {
        "_schema": 1,
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "horizon": HORIZON,
        "left_thr": LEFT_THR, "right_thr": RIGHT_THR,
        "tail_q": TAIL_Q, "n_boot": n_boot, "alpha": ALPHA,
        "states": list(P6_STATES), "factors": list(P6_FACTORS),
        "direction_anchors": {k: direction[k] for k in P6_FACTORS},
        "endpoint": (f"P(fwd20{'≤'}{LEFT_THR:.0%} | 状态, 崩盘侧尾档) 与 "
                     f"P(fwd20≥{RIGHT_THR:.0%} | 状态, 上涨侧尾档)；"
                     "edge_state=状态内增量（不对称比主口径），edge_full=全样本基础率对照"),
        "base_rates_full": _base_rates_full(close),
        "rows": rows,
        "asymmetry": {f"{s}|{k}": v for (s, k), v in asym_map.items()},
        "fdr": fdr,
        "hypothesis_reconciliation": recon,
        "prereg_groups": PREREG_GROUPS,
        "n4_relation": n4,
        "contamination_note": ("2019-2026 已被 D4/Tier2/严格切分看过（设计层污染）；"
                               "本阶段为全样本样本内扫描，无 holdout；显著格均为候选非确证。"),
        "experiment_log": {
            "families": [{
                "name": "左尾不对称（V3 P6）",
                "n": fdr["n_tests"],
                "p_method": f"circular shift（n_boot={n_boot}，statistic=mean，显式 seed）",
                "fdr": "族内 BH（40 格预登记族系）",
                "sig": fdr["fdr_sig"],
                "note": "40 格 BH 后低存活率是设计允许；报 raw 显著数与 q_min，不过度解读单格。",
            }],
        },
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "asym.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1, default=str),
            encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _base_rates_full(close: pd.Series) -> dict:
    """全样本双尾基础率（fwd20 有效日上）。"""
    fwd = close.shift(-HORIZON) / close - 1.0
    valid = fwd.notna()
    return {
        "left": round(float((fwd[valid] <= LEFT_THR).mean()), 4),
        "right": round(float((fwd[valid] >= RIGHT_THR).mean()), 4),
    }


def _fmt(v, spec=".3f", dash="—"):
    return dash if v is None else format(v, spec)


def _edge(v):
    return "—" if v is None else format(v, "+.1f")


def _write_markdown(p: dict) -> None:
    fdr = p["fdr"]
    lines = [
        f"# V3 P6 左尾不对称：P(fwd20≤−5%) vs P(fwd20≥+5%)（as_of {p['as_of']}）",
        "",
        f"> 端点：fwd20 = hs300 未来 {p['horizon']} 日收盘收益；左尾 = fwd20 ≤ {p['left_thr']:.0%}（闭）、"
        f"右尾 = fwd20 ≥ {p['right_thr']:.0%}（闭），边界归属统一。",
        f"> 状态 = {p['states']}（与 directional_oos_v1/D2 同定义）；"
        f"因子 = {p['factors']}（pct_exp 轨，方向锚 = efficacy_audit h=60 IC 符号）。",
        f"> 信号尾档 = D2 favorable_tail 按事件方向对齐（tail_q={p['tail_q']}）："
        "左尾格取崩盘侧尾档、右尾格取上涨侧尾档。",
        f"> edge_state = P(事件|状态,尾档) − P(事件|状态)（不对称比主口径）；"
        f"edge_full = 减全样本基础率（对照）。全样本基础率：左 {p['base_rates_full']['left']:.3f} / "
        f"右 {p['base_rates_full']['right']:.3f}。",
        f"> 样本 {p['start']} → {p['as_of']}；p_shift = circular_shift（n_boot={p['n_boot']}，显式 seed）；"
        f"q = {fdr['n_cells']} 格族 BH（q<{fdr['alpha']}）。",
        f"> 污染披露：{p['contamination_note']}",
        "",
        "## 多重检验校正（BH-FDR，40 格预登记族系）",
        "",
        f"> n={fdr['n_tests']}（样本不足不入族 {fdr['n_low_sample']}），"
        f"raw p<{fdr['alpha']} = **{fdr['raw_sig']}**，FDR 后 = **{fdr['fdr_sig']}**，"
        f"q_min = **{fdr['q_min']}**。40 格族系 BH 后低存活率是设计允许，不过度解读单格。",
        "",
        "## 40 格结果表",
        "",
        "| 状态 | 因子 | 尾 | rate | base_state | edge_state(pp) | edge_full(pp) | Wilson CI | n信号 | p_shift | q | asym(状态×因子) |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    order_state = {s: i for i, s in enumerate(p["states"])}
    order_key = {k: i for i, k in enumerate(p["factors"])}
    for r in sorted(p["rows"], key=lambda x: (order_state[x["state"]],
                                              order_key[x["key"]], x["tail"])):
        ci = "—" if r["ci_lo"] is None else f"[{r['ci_lo']:.3f},{r['ci_hi']:.3f}]"
        flag = " ⚠n<30" if r["insufficient"] else ""
        lines.append(
            f"| {r['state']} | {r['key']} | {r['tail']} | {_fmt(r['rate'])}{flag} | "
            f"{_fmt(r['base_state'])} | {_edge(r['edge_state_pp'])} | "
            f"{_edge(r['edge_full_pp'])} | {ci} | {r['n_signal']} | "
            f"{_fmt(r['p_shift'], '.4f')} | {_fmt(r['q'], '.4f')} | "
            f"{_fmt(r.get('asym'), '.2f')} |")
    lines += ["", "## 预登记假设对账（无论对错记录）", "",
              "> 预登记方向：情绪类（qschsl/margin_participation）左尾强于右尾（过热→崩盘，预期 asym>1）；"
              "估值类（rp/erp_attrib）反之（预期 asym<1）；dgz 无预登记方向，仅描述。",
              "> 对账口径：逐状态比较 edge_state_left vs edge_state_right；"
              "因子级 verdict = 多数状态（asym 有定义者）方向一致即成立。", "",
              "| 因子 | 预登记预期 | 左强状态数 | 右强状态数 | n/a | verdict |",
              "|---|---|---|---|---|---|"]
    for key, d in p["hypothesis_reconciliation"].items():
        exp = {"left": "左尾强（asym>1）", "right": "右尾强（asym<1）"}.get(
            d.get("expect"), "无")
        lines.append(f"| {key} | {exp} | {d['n_left_strong']} | {d['n_right_strong']} | "
                     f"{d['n_na']} | **{d['verdict']}** |")
    lines += ["", "### 逐状态明细（edge_state_pp / asym）", "",
              "| 因子 | " + " | ".join(p["states"]) + " |",
              "|---|" + "---|" * len(p["states"])]
    for key in p["factors"]:
        cells = []
        for s in p["states"]:
            e = next((x for x in p["hypothesis_reconciliation"][key]["per_state"]
                      if x["state"] == s), None)
            if e is None:
                cells.append("—")
            else:
                asym = "n/a" if e["asym"] is None else f"{e['asym']:.2f}"
                cells.append(f"{_edge(e['edge_left_pp'])} / {asym}")
        lines.append(f"| {key} | " + " | ".join(cells) + " |")
    lines += ["", "## 与 N4 topC/botC 结论的关系", "",
              f"> N4 审计：topC AUC 0.73 vs botC 0.28——顶部易识别、底部难；"
              f"对称 P(up) 检验可能系统性低估崩盘预测类信号。",
              f"> 本阶段数字：左尾 raw 显著 {_raw_sig_str(p['n4_relation']['left_raw_sig'])} 格、"
              f"右尾 raw 显著 {p['n4_relation']['right_raw_sig']} 格；"
              f"平均 |edge_state|：左 {p['n4_relation']['left_mean_abs_edge_pp']}pp vs "
              f"右 {p['n4_relation']['right_mean_abs_edge_pp']}pp。",
              ""]
    left_sig = [r for r in p["rows"] if r["tail"] == "left"
                and r.get("p_shift") is not None and r["p_shift"] < ALPHA]
    right_sig = [r for r in p["rows"] if r["tail"] == "right"
                 and r.get("p_shift") is not None and r["p_shift"] < ALPHA]
    if left_sig or right_sig:
        lines.append("**raw 显著格清单（p_shift<0.05，未过 BH 仅描述）：**")
        lines.append("")
        for r in sorted(left_sig + right_sig, key=lambda x: x["p_shift"]):
            asym = "n/a" if r.get("asym") is None else f"{r['asym']:.2f}"
            lines.append(f"- [{r['tail']}] {r['state']} × {r['key']}：rate="
                         f"{_fmt(r['rate'])}，edge_state={_edge(r['edge_state_pp'])}pp，"
                         f"p={r['p_shift']:.4f}，q={_fmt(r['q'], '.4f')}，asym={asym}")
        lines.append("")
    lines += ["## experiment_log 登记", "",
              f"- 族：{p['experiment_log']['families'][0]['name']}，"
              f"n={fdr['n_tests']}，sig={fdr['fdr_sig']}，raw_sig={fdr['raw_sig']}，"
              f"q_min={fdr['q_min']}",
              f"- {p['experiment_log']['families'][0]['note']}"]
    (OUT_DIR / "asym.md").write_text("\n".join(lines), encoding="utf-8")


def _raw_sig_str(n):
    return str(n)


def _write_csv(p: dict) -> None:
    import csv
    cols = ["state", "key", "name", "tail", "direction", "horizon", "n_valid",
            "n_signal", "k_event", "rate", "ci_lo", "ci_hi", "base_state",
            "base_full", "edge_state_pp", "edge_full_pp", "p_shift", "q",
            "sig_fdr", "asym", "insufficient"]
    with (OUT_DIR / "cells.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in p["rows"]:
            w.writerow({c: r.get(c) for c in cols})


def main() -> int:
    ap = argparse.ArgumentParser(description="V3 P6 左尾不对称扫描")
    ap.add_argument("--dry-run", action="store_true", help="只打印不落盘")
    ap.add_argument("--n-boot", type=int, default=N_BOOT)
    a = ap.parse_args()
    payload = run(dry_run=a.dry_run, n_boot=a.n_boot)
    fdr = payload["fdr"]
    print(f"[lefttail] cells={len(payload['rows'])}/{FAMILY_SIZE} "
          f"as_of={payload['as_of']} n_boot={a.n_boot} dry_run={a.dry_run}")
    print(f"[lefttail] BH-FDR 40 格族: n={fdr['n_tests']} raw_sig={fdr['raw_sig']} "
          f"fdr_sig={fdr['fdr_sig']} q_min={fdr['q_min']} low_sample={fdr['n_low_sample']}")
    print(f"[lefttail] base_rates_full: left={payload['base_rates_full']['left']} "
          f"right={payload['base_rates_full']['right']}")
    for r in sorted([x for x in payload["rows"]
                      if x.get("p_shift") is not None and x["p_shift"] < ALPHA],
                     key=lambda x: x["p_shift"]):
        asym = "n/a" if r.get("asym") is None else f"{r['asym']:.2f}"
        print(f"  RAW [{r['tail']}] {r['state']} × {r['key']}: rate={r['rate']} "
              f"edge_state={r['edge_state_pp']:+.1f}pp p={r['p_shift']:.4f} "
              f"q={r['q']} asym={asym}")
    for key, d in payload["hypothesis_reconciliation"].items():
        print(f"[lefttail] 假设对账 {key}: expect={d.get('expect')} "
              f"verdict={d['verdict']} (左强{d['n_left_strong']}/右强{d['n_right_strong']}/n-a{d['n_na']})")
    if not a.dry_run:
        print(f"[lefttail] written -> {OUT_DIR}/asym.{{json,md}} + cells.csv")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())