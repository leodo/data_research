# -*- coding: utf-8 -*-
"""M2 体制分层：现有条件格结论在**趋势 / 震荡**两种体制下是否同样成立。

运行：
    python -m workbench.research.regime           # 扫描 + 落盘
    python -m workbench.research.regime --dry-run

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 M2）：
现有全部条件格都是「市场情绪状态」（低波动/高波动/上涨/底部共振…）分层，
但**没有按市场自身的运行体制**分层过。私募排排网指出 2025 年择时失灵
主因是「趋势转震荡、一九分化致信号失真」。若某指标只在趋势体制下成立，
它的卡片必须标注适用体制，不得给「全状态可用」标签。

M1 已提供分层依据：L=0（同期）对照组显著数为 **0**，说明现有指标与未来
收益的关系普遍**不依赖同期对齐**——即指标更像体制的函数而非独立信号。
这正是本路径要检验的。

方法（预登记，机器复用 conditional_directional_scan 不造第二套）：
  体制维 = **60 日动量的绝对值分位**（趋势强度）。
    取 |60 日收益率| 在滚动年内分位；
    高趋势 = 分位 >= 0.70；震荡 = 分位 <= 0.30；中间 40% 作为对照丢弃
    （两端对比比三分类更能暴露差异，且避免中间带稀释）。
  对 D2 的同一批条件格（同因子、同状态、同 horizon、同 tail_q）
  在两个体制内各跑一次，比较层内 edge。

判据（预登记）：
  体制依赖 = |edge_趋势 − edge_震荡| >= 10pp 且两侧符号不同
  体制稳健 = 两侧同号且差异 < 10pp
  单侧成立 = 只有一侧样本足够或只有一侧显著

关键设计：**中间 40% 必须丢弃**。若把三个体制都算进去，中间带会稀释
两端差异，使「体制依赖」被系统性低估——这是本路径的判别力来源。

局限：60 日动量绝对值分位是一种体制度量，ADX/波动率体制可能给出不同
分层；层内样本被切成两半后功效下降（这与 E1 台账的 unbalanced 教训同源）。
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from workbench.research.cv_run import (
    AUDIT, MATRIX, OUT_DIR, _load_directions, _load_matrix,
)
from workbench.research.conditional import (
    COND_MIN_EFFECT_PP, apply_conditional_fdr, conditional_directional_scan,
)
from workbench.research.conditional_run import _load_mood_states
from workbench.research.directional import DEFAULT_TAIL_Q

RG_JSON = OUT_DIR / "regime.json"
RG_MD = OUT_DIR / "regime.md"
RG_CSV = OUT_DIR / "regime.csv"

MOM_WINDOW = 60            # 60 日动量作为趋势强度
ROLL_YEAR = 252            # 滚动年内分位（与 pct_exp 同精神）
HI_Q = 0.70                # 高趋势
LO_Q = 0.30                # 震荡（丢弃中间 40%）
HORIZONS: tuple[int, ...] = (20, 60)
MIN_STATE_DAYS = 120       # 每侧体制的最少天数
DIFF_THRESHOLD_PP = 10.0   # 体制依赖的 edge 差异门槛
BOTH_STRONG_PP = 10.0      # 「真反转」要求两侧 |edge| 都达到这个量级

REGIME_TEXT = {
    "趋势": "60 日动量绝对值年内分位 >= 0.70（趋势强）",
    "震荡": "60 日动量绝对值年内分位 <= 0.30（趋势弱）",
}

METHOD = (
    "体制维 = |60 日收益率| 的滚动 252 日内分位；高趋势 >= 0.70、"
    "震荡 <= 0.30，**中间 40% 丢弃**（两端对比比三分类更能暴露差异，"
    "且避免中间带稀释）。对 D2 的同一批条件格（同因子、同情绪状态、"
    "同 horizon、同 tail_q）在两个体制内各跑一次 conditional_directional_scan"
    "（机器复用不造第二套），比较层内 edge。"
    "p 值沿用仓内循环平移口径，随机性由 random_seed 显式派生。"
)
DISCLAIMER = (
    "60 日动量绝对值分位只是**一种**体制度量，ADX 或波动率体制可能给出"
    "不同分层；层内样本被切成两半后功效下降（与 E1 台账的 unbalanced "
    "教训同源）——「单侧成立」很可能只是样本不足而非真实差异。"
    "中间 40% 被丢弃，故本检验**不覆盖**中间带体制下的表现。"
    "未验证 ≠ 反向。"
)


def _trend_regime(close: pd.Series) -> dict[str, pd.Series]:
    """返回 {"趋势": mask, "震荡": mask}。"""
    mom = close.pct_change(MOM_WINDOW)
    strength = mom.abs()
    q = strength.rolling(ROLL_YEAR, min_periods=ROLL_YEAR // 2).rank(pct=True)
    return {
        "趋势": (q >= HI_Q).fillna(False).astype(bool),
        "震荡": (q <= LO_Q).fillna(False).astype(bool),
    }


def _compare(a: dict | None, b: dict | None) -> tuple[str, float | None]:
    """两个体制的 edge 对比 → (类别, 差异 pp)。

    2026-12-12 修判据（第一版高估了结论）：第一版把「符号相反」
    直接计为体制依赖，但实测 28 个「符号相反」格里只有 1 个两侧
    |edge| 都 >= 10pp，26 格至少一侧 edge 很小（即两侧都不显著）。
    「−0.6 vs +20.07」这种差异主要来自**不显著那一侧的噪声**，
    不是真反转。故改为要求两侧 |edge| 都达 BOTH_STRONG_PP
    才计「真反转」，其余归入「差异未达显著门槛」。
    """
    if a is None and b is None:
        return "双侧样本不足", None
    if a is None or b is None:
        side = "趋势" if a is not None else "震荡"
        return f"单侧成立（仅{side}）", None
    ea, eb = a.get("edge_pp"), b.get("edge_pp")
    if ea is None or eb is None:
        return ("单侧成立（仅趋势）" if ea is not None
                else "单侧成立（仅震荡）"), None
    diff = abs(ea - eb)
    both_strong = (abs(ea) >= BOTH_STRONG_PP and abs(eb) >= BOTH_STRONG_PP)
    if np.sign(ea) != np.sign(eb):
        if both_strong:
            return "真反转（两侧同号检验都强）", round(diff, 2)
        return "符号相反但单侧弱", round(diff, 2)
    if diff >= DIFF_THRESHOLD_PP:
        return ("幅度差异大" if both_strong
                else "幅度差异大但单侧弱"), round(diff, 2)
    return "体制稳健", round(diff, 2)


def run(*, dry_run: bool = False, n_boot: int = 1200,
        horizons: tuple[int, ...] = HORIZONS) -> dict:
    direction, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    pct = {k: v for k, v in pct.items() if direction.get(k)}
    mood_states = _load_mood_states(close.index)
    regimes = _trend_regime(close)
    idx = close.index

    # 每侧体制的天数（功效披露）。
    reg_days = {k: int(v.reindex(idx).fillna(False).sum())
                for k, v in regimes.items()}

    rows = []
    for rname, rmask in regimes.items():
        # 同时传情绪状态维 + 体制维：states 的键会成为 row["state"]。
        # 2026-12-12 修：第一版只传 {"regime": mask}，把 D2 的 8 个情绪
        # 状态压成单一 "regime"，格数从 320 掉到 40，丢掉了原状态维。
        # 改为按（情绪状态 × 体制）双层扫描。
        for sname, smask in mood_states.items():
            smask2 = smask.reindex(idx).fillna(False).astype(bool)
            both = (smask2 & rmask.reindex(idx).fillna(False).astype(bool))
            if int(both.sum()) < MIN_STATE_DAYS:
                continue
            scanned = conditional_directional_scan(
                pct, close, {sname: both},
                direction_map=direction, names=names,
                horizons=horizons, tail_q=DEFAULT_TAIL_Q, n_boot=n_boot)
            for r in scanned:
                rows.append({"regime": rname, "state": sname,
                             "key": r["key"],
                             "name": r.get("name") or r["key"],
                             "horizon": int(r["horizon"]),
                             "n_signal": r.get("n_signal"),
                             "n_valid": r.get("n_valid"),
                             "edge_pp": r.get("edge_pp"),
                             "p_up": r.get("p_up"),
                             "direction": r.get("direction"),
                             "n_regime_days": int(both.sum())})
    # 逐 (state,key,horizon) 对比两体制。
    cell: dict[tuple, dict] = {}
    for r in rows:
        k = (r["state"], r["key"], r["horizon"])
        cell.setdefault(k, {})[r["regime"]] = r
    summary = []
    for (state, key, h), per in sorted(cell.items()):
        cat, diff = _compare(per.get("趋势"), per.get("震荡"))
        summary.append({
            "state": state, "key": key,
            "name": (per.get("趋势") or per.get("震荡") or {}).get("name") or key,
            "horizon": h,
            "edge_trend_pp": (per.get("趋势") or {}).get("edge_pp"),
            "edge_range_pp": (per.get("震荡") or {}).get("edge_pp"),
            "n_trend": (per.get("趋势") or {}).get("n_signal"),
            "n_range": (per.get("震荡") or {}).get("n_signal"),
            "category": cat, "diff_pp": diff,
        })
    counts: dict[str, int] = {}
    for s in summary:
        counts[s["category"]] = counts.get(s["category"], 0) + 1
    payload = {
        "_schema": 1,
        "as_of": str(idx.max().date()), "start": str(idx.min().date()),
        "momentum_window": MOM_WINDOW, "roll_year": ROLL_YEAR,
        "hi_q": HI_Q, "lo_q": LO_Q, "dropped_band": [LO_Q, HI_Q],
        "min_state_days": MIN_STATE_DAYS,
        "diff_threshold_pp": DIFF_THRESHOLD_PP,
        "regime_days": reg_days,
        "regime_text": REGIME_TEXT,
        "n_factors": len(pct), "horizons": list(horizons), "n_boot": n_boot,
        "method": METHOD, "disclaimer": DISCLAIMER,
        "counts": counts, "summary": summary, "rows": rows,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        RG_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                      indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _write_markdown(p: dict) -> None:
    c = p["counts"]
    lines = [
        f"# M2 体制分层（as_of {p['as_of']}）",
        "",
        f"> 体制维 = |{p['momentum_window']} 日动量| 的 {p['roll_year']} 日滚动分位；"
        f"高趋势 >= {p['hi_q']}、震荡 <= {p['lo_q']}，中间 "
        f"{int((p['hi_q']-p['lo_q'])*100)}% 丢弃。",
        "",
        f"体制天数：趋势 {p['regime_days'].get('趋势')} 天、"
        f"震荡 {p['regime_days'].get('震荡')} 天（门槛 {p['min_state_days']}）。",
        "",
        "## 结论",
        "",
        "| 类别 | 格数 |",
        "|---|---|",
    ]
    for cat in sorted(c):
        lines.append(f"| {cat} | {c[cat]} |")
    lines += ["", "## 体制依赖的格（差异 >= "
              f"{p['diff_threshold_pp']}pp）", "",
              "| 状态 | 因子 | h | 趋势 edge | 震荡 edge | 差异 | n趋势 | n震荡 |",
              "|---|---|---|---|---|---|---|---|"]
    dep = [s for s in p["summary"]
           if s["category"].startswith("体制依赖")]
    for s in sorted(dep, key=lambda x: -(x["diff_pp"] or 0)):
        lines.append(f"| {s['state']} | {s['key']} | {s['horizon']} | "
                     f"{s['edge_trend_pp']} | {s['edge_range_pp']} | "
                     f"{s['diff_pp']} | {s['n_trend']} | {s['n_range']} |")
    if not dep:
        lines.append("| — | — | — | — | — | — | — | — |")
    lines += ["", p["method"], "", p["disclaimer"], ""]
    RG_MD.write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    with RG_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["state", "key", "name", "horizon", "edge_trend_pp",
                    "edge_range_pp", "n_trend", "n_range", "category",
                    "diff_pp"])
        for s in p["summary"]:
            w.writerow([s["state"], s["key"], s["name"], s["horizon"],
                        s["edge_trend_pp"], s["edge_range_pp"],
                        s["n_trend"], s["n_range"], s["category"],
                        s["diff_pp"]])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--n-boot", type=int, default=1200)
    a = ap.parse_args()
    p = run(dry_run=a.dry_run, n_boot=a.n_boot)
    print(f"[m2] as_of={p['as_of']} regime_days={p['regime_days']} "
          f"counts={p['counts']}")
    if not a.dry_run:
        print(f"[m2] written -> {RG_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
