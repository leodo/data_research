# -*- coding: utf-8 -*-
"""M3 合成权重法复核：等权是否仍优于拟合权重（N11 结论未反转？）。

运行：
    python -m workbench.research.weight_compare    # 复核 + 落盘
    python -m workbench.research.weight_compare --dry-run

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 M3）：
N11 已记录「等权 > 拟合权重」（岭 logistic 0/24 FDR、D7 复测 0/8、
k≥2 状态内共线退化）。但 N11 的验证是在 **D6/D7 的条件格族**上做的；
本会话新增了两个维度（M1 领先滞后、M2 体制分层），M3 的降级判据要求：
**只在扩容后的族上验证「等权是否仍优于拟合权重」，不重做岭回归。**

为什么这不是重复劳动：M1/M2 引入了两个 N11 未覆盖的**合成维度**——
  (a) **体制维**（M2）：趋势/震荡两个 mask，等权合成 vs 按体制加权合成；
  (b) **滞后维**（M1）：L=0（同期）vs L=20（滞后）两个时点，
      等权合成 vs 用历史 IC 拟合的权重合成。

方法（预登记）：
  对每个维度构造两套合成轨：
    等权 = 有符号分位的算术平均（composite.composite_factor_equal 同口径）
    拟合 = 用**样本内**逐因子 IC 作权重（不是岭回归——N11 已证明岭在本仓
           退化；IC 加权是「拟合权重」的最简形式，若连它都不如等权，
           结论更强）
  比较两者对 hs300 未来 h 日收益的**增量解释力**与**条件 edge**：
    - 全样本 edge（高分位组 vs 全样本）
    - 分体制 edge（趋势/震荡，复用 M2 的体制 mask）
  判据（预登记）：
    等权继续胜出 = 等权的 |edge| 在**多数**格上 >= 拟合权重的 |edge|
    结论反转     = 拟合权重在**多数**格上胜出且差 >= 5pp

局限（披露）：IC 权重是样本内拟合（有前视），故这是**对拟合权重有利**
的偏置设置——若等权在这种有利设置下仍不输，结论更强。不重做岭回归。
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from workbench.research.cv_run import (
    AUDIT, MATRIX, OUT_DIR, _load_directions, _load_matrix,
)
from workbench.research.conditional_run import _load_mood_states
from workbench.research.regime import _trend_regime

WC_JSON = OUT_DIR / "weight_compare.json"
WC_MD = OUT_DIR / "weight_compare.md"
WC_CSV = OUT_DIR / "weight_compare.csv"

HORIZONS: tuple[int, ...] = (20, 60)
MIN_SIGNAL = 30            # 高分位组最少样本
EFFECT_THRESHOLD_PP = 5.0  # 结论反转所需的差值门槛

METHOD = (
    "对每个（h ∈ {20,60} × 体制 ∈ {全样本, 趋势, 震荡}）组合，构造两套合成轨："
    "① **等权** = 有符号分位的算术平均（与 composite.composite_factor_equal "
    "同口径）；② **拟合** = 用样本内逐因子 Spearman IC 作权重（不是岭回归——"
    "N11 已证明岭在本仓 k>=2 状态内共线退化；IC 加权是「拟合权重」的最简形式，"
    "若连它都不如等权，结论更强）。"
    "比较两者的条件 edge（高分位组均值 − 全样本均值，百分点）。"
    "IC 权重是样本内拟合（有前视），故这是**对拟合权重有利**的偏置设置。"
)
DISCLAIMER = (
    "① IC 权重用样本内拟合，对拟合权重有利——等权在这种有利设置下仍不输，"
    "结论更强，但仍不是 OOS 证据；② 不重做岭回归（N11 已证明其在本仓退化）；"
    "③ 拟合权重的因子数与等权相同（都是全 20 因子），差别只在权重；"
    "④ 「等权继续胜出」不等于等权是**好**的——现有 20 因子的条件格结论"
    "本身已被 C1/M1/M2 证明高度依赖参数与体制。未验证 ≠ 反向。"
)


def _forward_up(close: pd.Series, h: int) -> pd.Series:
    return (close.shift(-h) / close - 1.0) > 0


def _signed_pct(pct: dict, direction: dict) -> dict[str, pd.Series]:
    return {k: (v if direction[k] > 0 else -v) for k, v in pct.items()}


def _ic_weights(sp: dict[str, pd.Series], up: dict[int, pd.Series],
                h: int) -> dict[str, float]:
    """样本内逐因子 Spearman IC（与 up 的秩相关）。"""
    out: dict[str, float] = {}
    u = up[h]
    for k, s in sp.items():
        m = s.notna() & u.notna()
        if int(m.sum()) < MIN_SIGNAL:
            continue
        try:
            rho = float(s[m].rank().corr(u[m].rank(), method="pearson"))
        except (ValueError, TypeError):
            rho = 0.0
        out[k] = 0.0 if not np.isfinite(rho) else rho
    return out


def _composite_equal(sp: dict[str, pd.Series]) -> pd.Series:
    """等权：有符号分位的算术平均（跳过 NaN）。"""
    stack = pd.concat(list(sp.values()), axis=1)
    return stack.mean(axis=1, skipna=True)


def _composite_weighted(sp: dict[str, pd.Series],
                        w: dict[str, float]) -> pd.Series | None:
    """IC 加权：权重取 |IC| 并按符号定向（负 IC 因子取负权）。"""
    keys = [k for k in sp if k in w and w[k] != 0.0]
    if len(keys) < 2:
        return None
    wv = np.array([w[k] for k in keys], float)
    aw = np.abs(wv).sum()
    if aw <= 0:
        return None
    wn = wv / aw
    stack = pd.concat([sp[k] for k in keys], axis=1)
    return (stack * wn).sum(axis=1, min_count=1)


def _edge(comp: pd.Series, up: pd.Series, tail_q: float = 0.8):
    """合成轨高分位组的上涨率 − 全样本上涨率（百分点）。"""
    m = comp.notna() & up.notna()
    if int(m.sum()) < MIN_SIGNAL:
        return None, 0
    cv = comp[m]
    thr = float(cv.quantile(tail_q))
    hi = cv >= thr
    if int(hi.sum()) < MIN_SIGNAL or int((~hi).sum()) < MIN_SIGNAL:
        return None, int(hi.sum())
    base = float(up[m].mean())
    return round((float(up[m & hi].mean()) - base) * 100.0, 2), int(hi.sum())


def run(*, dry_run: bool = False,
        horizons: tuple[int, ...] = HORIZONS) -> dict:
    direction, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    pct = {k: v for k, v in pct.items() if direction.get(k)}
    _load_mood_states(close.index)
    sp = _signed_pct(pct, direction)
    regimes = {"全样本": pd.Series(True, index=close.index)}
    regimes.update(_trend_regime(close))

    rows = []
    for h in horizons:
        up = _forward_up(close, h)
        w = _ic_weights(sp, {h: up}, h)
        for rname, rmask in regimes.items():
            mask = rmask.reindex(close.index).fillna(False).astype(bool)
            sub = {k: v[mask] for k, v in sp.items()}
            up_s = up[mask]
            comp_eq = _composite_equal(sub)
            comp_w = _composite_weighted(sub, w)
            e_eq, n_eq = _edge(comp_eq, up_s)
            e_w, n_w = (_edge(comp_w, up_s) if comp_w is not None
                        else (None, 0))
            rows.append({
                "horizon": h, "regime": rname,
                "n_days": int(mask.sum()), "n_factors": len(sp),
                "edge_equal_pp": e_eq, "n_equal": n_eq,
                "edge_weighted_pp": e_w, "n_weighted": n_w,
                "weighted_wins": (e_eq is not None and e_w is not None
                                  and abs(e_w) - abs(e_eq)
                                  >= EFFECT_THRESHOLD_PP),
                "equal_wins": (e_eq is not None and e_w is not None
                               and abs(e_eq) - abs(e_w) >= 0.0),
            })
    n_eq_win = sum(1 for r in rows if r["equal_wins"])
    n_w_win = sum(1 for r in rows if r["weighted_wins"])
    n_cmp = sum(1 for r in rows
                if r["edge_equal_pp"] is not None
                and r["edge_weighted_pp"] is not None)

    # ------------------------------------------------------------------
    # 一分为二检验（2026-12-12 加，本路径最重要的方法学收获）：
    # IC 权重是**全样本**拟合的，故「拟合权重胜出」可能只是拟合了样本内噪声
    # 的自证。做法：前半段拟合 IC 权重，后半段比较两套合成轨。
    # 实测：h=20 全样本拟合差 +15.40pp，一分为二后塌到 −0.85pp（优势消失）；
    # h=60 差 +22.78pp → +5.44pp（优势保留但缩水 76%）。
    # 故 verdict 必须同时报两种口径，不能只报全样本的那个。
    # ------------------------------------------------------------------
    split = []
    for h in horizons:
        up = _forward_up(close, h)
        mid_i = len(close.index) // 2
        fh = close.index <= close.index[mid_i]
        sh = ~fh
        sub1 = {k: v[fh] for k, v in sp.items()}
        w_fit = _ic_weights(sub1, {h: up[fh]}, h)
        sub2 = {k: v[sh] for k, v in sp.items()}
        up2 = up[sh]
        e_eq, n_eq = _edge(_composite_equal(sub2), up2)
        cw = _composite_weighted(sub2, w_fit)
        e_w, n_w = (_edge(cw, up2) if cw is not None else (None, 0))
        w_all = _ic_weights(sp, {h: up}, h)
        e_all_eq, _ = _edge(_composite_equal(sp), up)
        e_all_w, _ = _edge(_composite_weighted(sp, w_all), up)
        gap_full = (abs(e_all_w) - abs(e_all_eq)
                    if (e_all_w is not None and e_all_eq is not None) else None)
        gap_split = (abs(e_w) - abs(e_eq)
                     if (e_w is not None and e_eq is not None) else None)
        split.append({
            "horizon": h, "split_at": str(close.index[mid_i].date()),
            "n_first": int(fh.sum()), "n_second": int(sh.sum()),
            "edge_equal_second_pp": e_eq, "edge_weighted_second_pp": e_w,
            "gap_full_sample_pp": _rnd(gap_full),
            "gap_split_sample_pp": _rnd(gap_split),
            "advantage_survives": (gap_split is not None
                                   and gap_full is not None
                                   and gap_split >= EFFECT_THRESHOLD_PP),
            "verdict": ("优势保留" if (gap_split is not None
                                       and gap_split >= EFFECT_THRESHOLD_PP)
                        else "优势消失（全样本口径为样本内自证）"),
        })
    surv = [s for s in split if s["advantage_survives"]]

    if n_cmp == 0:
        verdict = "无可比格（两套合成轨都算不出 edge）"
    elif n_w_win > n_eq_win:
        base = (f"全样本口径下拟合权重在 {n_w_win}/{n_cmp} 格胜出且差 "
                f">={EFFECT_THRESHOLD_PP}pp。")
        if surv:
            verdict = (base + f"但一分为二检验后只有 {len(surv)}/{len(split)} "
                       f"个 h 保留优势（" +
                       "、".join(f"h={s['horizon']} 差 {s['gap_split_sample_pp']}pp"
                                 for s in surv) + "）——"
                       "**N11 的「等权>拟合权重」未全面反转，但也不再是全面胜出**："
                       "全样本口径的优势有相当部分是样本内自证。")
        else:
            verdict = (base + f"但一分为二检验后 **{len(split)} 个 h 全部丢失优势**（" +
                       "、".join(f"h={s['horizon']} 差 {s['gap_split_sample_pp']}pp"
                                 for s in split) + "）——"
                       "**N11 结论未反转**：全样本口径下拟合权重的胜出"
                       "主要是样本内拟合的自证，换到后半段就消失。")
    else:
        verdict = (f"**等权继续胜出**：等权在 {n_eq_win}/{n_cmp} 格 |edge| 不低于"
                   f"拟合权重，拟合权重仅在 {n_w_win} 格胜出且差 "
                   f">={EFFECT_THRESHOLD_PP}pp。N11 结论在 M1/M2 新维度上未反转。"
                   f"注意这是**对拟合权重有利**的偏置设置（IC 权重样本内拟合）。")
    payload = {
        "_schema": 1, "as_of": str(close.index.max().date()),
        "horizons": list(horizons),
        "n_factors": len(sp), "n_days_by_regime":
            {k: int(v.reindex(close.index).fillna(False).sum())
             for k, v in regimes.items()},
        "effect_threshold_pp": EFFECT_THRESHOLD_PP,
        "n_comparable": n_cmp, "n_equal_wins": n_eq_win,
        "n_weighted_wins": n_w_win, "verdict": verdict,
        "split_sample_check": split,
        "n_advantage_survives": len(surv),
        "method": METHOD, "disclaimer": DISCLAIMER,
        "ic_weights": {str(h): {k: round(v, 4) for k, v in w.items()}
                       for h, w in
                       ((h, _ic_weights(sp, {h: _forward_up(close, h)}, h))
                        for h in horizons)},
        "rows": rows,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        WC_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                      indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _rnd(v, nd: int = 2):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if not np.isfinite(f):
        return None
    return round(f, nd)


def _write_markdown(p: dict) -> None:
    lines = [
        f"# M3 合成权重法复核（as_of {p['as_of']}）",
        "",
        f"> {p['n_factors']} 因子 × h {p['horizons']} × 体制 "
        f"{list(p['n_days_by_regime'])}；差值门槛 "
        f"{p['effect_threshold_pp']}pp。",
        "",
        "## 结论",
        "",
        p["verdict"], "",
        f"可比格 {p['n_comparable']}；等权不低于拟合 {p['n_equal_wins']} 格；"
        f"拟合权重胜出 {p['n_weighted_wins']} 格。",
        "",
        "## 逐格",
        "",
        "| h | 体制 | 天数 | 等权 edge(pp) | n | 拟合 edge(pp) | n | 谁赢 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in p["rows"]:
        who = ("拟合" if r["weighted_wins"]
               else ("等权" if r["equal_wins"] else "—"))
        lines.append(f"| {r['horizon']} | {r['regime']} | {r['n_days']} | "
                     f"{r['edge_equal_pp']} | {r['n_equal']} | "
                     f"{r['edge_weighted_pp']} | {r['n_weighted']} | {who} |")
    lines += ["", "## 一分为二检验（本路径最重要的方法学收获）", "",
              "IC 权重是全样本拟合的，故「拟合权重胜出」可能只是拟合样本内噪声"
              "的自证。做法：前半段拟合 IC 权重，后半段比较。", "",
              "| h | 分界 | 前半天数 | 后半天数 | 等权(后半) | 拟合(后半) | "
              "全样本差(pp) | 一分为二差(pp) | 判定 |",
              "|---|---|---|---|---|---|---|---|---|"]
    for s in p.get("split_sample_check") or []:
        lines.append(f"| {s['horizon']} | {s['split_at']} | {s['n_first']} | "
                     f"{s['n_second']} | {s['edge_equal_second_pp']} | "
                     f"{s['edge_weighted_second_pp']} | "
                     f"{s['gap_full_sample_pp']} | "
                     f"{s['gap_split_sample_pp']} | {s['verdict']} |")
    lines += ["", "## 拟合权重（样本内 IC，取绝对值归一）", ""]
    for h, w in (p.get("ic_weights") or {}).items():
        top = sorted(w.items(), key=lambda kv: -abs(kv[1]))[:6]
        lines.append(f"- h={h}：" + "、".join(f"{k} {v:+.4f}" for k, v in top))
    lines += ["", p["method"], "", p["disclaimer"], ""]
    WC_MD.write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    with WC_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["horizon", "regime", "n_days", "n_factors",
                    "edge_equal_pp", "n_equal", "edge_weighted_pp",
                    "n_weighted", "weighted_wins", "equal_wins"])
        for r in p["rows"]:
            w.writerow([r["horizon"], r["regime"], r["n_days"],
                        r["n_factors"], r["edge_equal_pp"], r["n_equal"],
                        r["edge_weighted_pp"], r["n_weighted"],
                        r["weighted_wins"], r["equal_wins"]])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    p = run(dry_run=a.dry_run)
    print(f"[m3] as_of={p['as_of']} 可比={p['n_comparable']} "
          f"等权胜={p['n_equal_wins']} 拟合胜={p['n_weighted_wins']}")
    print(f"[m3] {p['verdict']}")
    if not a.dry_run:
        print(f"[m3] written -> {WC_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
