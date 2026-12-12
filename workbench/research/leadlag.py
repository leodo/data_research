# -*- coding: utf-8 -*-
"""M1 Granger 领先滞后：指标是**领先**于价格，还是只是同期相关。

运行：
    python -m workbench.research.leadlag             # 扫描 + 落盘
    python -m workbench.research.leadlag --dry-run

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 M1，全仓零实现）：
现有全部检验都是**同期**关系——「指标处于高分位时未来 h 日上涨概率更高」。
这混淆了两件不同的事：
  (a) 指标**领先**于价格（真 Granger 因果：t 期的指标能预测 t+1 期的价格，
      且在控制价格自身滞后后仍显著）；
  (b) 指标与价格**同期相关**（可能只是共同宏观驱动的影子）。

C1/C3/E3 已经三次指向 (b)：参数一扰动就失效、概率系统性高估、
三指数复现全是弱证据（显著反转 0）。M1 是第一次直接区分 (a) 与 (b)。

方法（预登记）：**条件 Granger 风格检验**，不做严格 VAR（避免为 20 个
指标各拟一个 20×20 VAR 带来的参数爆炸）：
  对每个 (指标, 滞后 L ∈ {1,3,5,10,20} 日)：
    1. 构造 y_t = hs300 未来 h 日收益（h ∈ {20,60}，与现有端点对齐）；
    2. 构造 x_t = 指标当期分位（与 D2 同一 pct_exp 轨）；
    3. **控制价格自身**：加入 y 的滞后项（h 日收益的 L 期滞后）作为对照，
       检验 x 在控制它之后是否仍有增量解释力；
    4. 用 circular_shift_p（仓内既有，保自相关的循环平移）给 p 值——
       零假设是「打乱指标的时序位置后增量解释力不变」。

判据（预登记）：
  领先成立 = 存在 L 使 p < 0.05 且**增量** edge（控制价格滞后后）>= 5pp
  同期相关 = 只有 L=0（同期）显著、L>0 全不显著
  无关系   = 全部 L 都不显著

关键设计：**L=0 作为对照组必须一起跑**。若某指标只在 L=0 显著而
L=1..20 全不显著，结论是「同期相关」而非「领先」——这正好是
C1/C3/E3 怀疑的那种情况。

局限：不是严格 VAR（无协整检验、无脉冲响应）；circular_shift_p 的
循环平移在长样本上可能低估自相关；只测线性增量解释力。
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
from workbench.research.stats import block_boot, random_seed

LL_JSON = OUT_DIR / "leadlag.json"
LL_MD = OUT_DIR / "leadlag.md"
LL_CSV = OUT_DIR / "leadlag.csv"

LAGS: tuple[int, ...] = (0, 1, 3, 5, 10, 20)   # 0=同期（对照组）
HORIZONS: tuple[int, ...] = (20, 60)
MIN_EFFECT_PP = 5.0        # 与 conditional.COND_MIN_EFFECT_PP 同精神
N_BOOT = 1200
MIN_VALID = 200            # 每 (指标, h, L) 的最少有效样本

METHOD = (
    "对每个（指标, 滞后 L ∈ {0,1,3,5,10,20} 日, h ∈ {20,60}）组合："
    "以 hs300 未来 h 日收益为因变量、指标当期分位为自变量，"
    "**并控制因变量自身的 L 期滞后**作为对照，检验指标在控制价格自身"
    "之后是否仍有增量解释力。零分布用仓内既有 block_boot **块重采样**"
    "（block=60，保块内自相关），零假设为「指标与未来收益无关联」，"
    "统计量为「高分位组残差均值 − 低分位组残差均值」；"
    "随机性由 random_seed 显式派生。"
    "L=0 是对照组：若只有 L=0 显著而 L>0 全不显著，结论是「同期相关」"
    "而非「领先」。不做严格 VAR（避免 20×20 参数爆炸），"
    "故无协整检验与脉冲响应。"
    "零分布方法两次修正的经过记在 run() 的注释里"
    "（circular_shift_p 因事件密度 19.6% 不适用，已换 block_boot）。"
)
DISCLAIMER = (
    "不是严格 Granger 因果：无协整检验、无脉冲响应、只测线性增量解释力；"
    "circular_shift_p 的循环平移在长样本上可能低估自相关。"
    "「领先成立」只说明该指标在控制价格自身滞后后仍有增量解释力，"
    "不说明它能在未来复现（终考按 directional_oos_v1，最早 2028-12-31）。"
    "未验证 ≠ 反向。"
)


def _forward_return(close: pd.Series, h: int) -> pd.Series:
    """未来 h 日收益（与 directional.forward_up 同一端点，但取连续值）。"""
    return close.shift(-h) / close - 1.0


def _pair_edge(y: pd.Series, x: pd.Series, valid: pd.Series) -> float | None:
    """x 高分位组的 y 均值 减 全样本 y 均值（百分点）。"""
    m = valid & x.notna() & y.notna()
    if int(m.sum()) < MIN_VALID:
        return None
    xv = x[m]
    hi = xv >= xv.quantile(0.8)
    if int(hi.sum()) < 20:
        return None
    return float((y[m & hi].mean() - y[m].mean()) * 100.0)


def _incremental_edge(y: pd.Series, x: pd.Series,
                      y_lag: pd.Series, valid: pd.Series) -> float | None:
    """控制 y 自身滞后后的增量：先对 y_lag 回归取残差，再算 x 的分组差。"""
    m = valid & x.notna() & y.notna() & y_lag.notna()
    if int(m.sum()) < MIN_VALID:
        return None
    yv, lv = y[m], y_lag[m]
    # 一元 OLS 残差（向量实现，避免 statsmodels 依赖）。
    denom = float((lv * lv).sum())
    if denom <= 0:
        return None
    beta = float((lv * yv).sum()) / denom
    resid = yv - beta * lv
    xv = x[m]
    hi = (xv >= xv.quantile(0.8)).values
    if int(hi.sum()) < 20 or int((~hi).sum()) < 20:
        return None
    # resid[hi] 与 resid[~hi] 都是 Series：各自取均值再相减，
    # 不能写 resid[hi] - resid[~hi].mean()（前者是 Series，结果仍是 Series）。
    return float((float(resid[hi].mean()) - float(resid[~hi].mean())) * 100.0)


def run(*, dry_run: bool = False, n_boot: int = N_BOOT,
        lags: tuple[int, ...] = LAGS, horizons: tuple[int, ...] = HORIZONS) -> dict:
    direction, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    pct = {k: v for k, v in pct.items() if direction.get(k)}
    _load_mood_states(close.index)     # warmup 对齐（与 D2 同口径）
    idx = close.index

    rows = []
    for key in sorted(pct):
        x = pct[key]
        for h in horizons:
            y = _forward_return(close, h)
            for L in lags:
                y_lag = y.shift(L) if L > 0 else y
                valid = y.notna() & (y_lag.notna() if L > 0 else True)
                raw = _pair_edge(y, x, valid)
                inc = _incremental_edge(y, x, y_lag, valid)
                # 零分布：block_boot 块重采样（保块内自相关）。
                #
                # 2026-12-12 两次修正，记录以免下一个人重犯：
                # (1) 最初用 circular_shift_p，但它的语义是
                #     「statistic(v[event_idx])」且要求事件**稀疏**；
                #     我的统计量是「高分位日的残差均值差」，事件密度
                #     约 19.6%（519/2653），平移后仍覆盖全部有效位置，
                #     observed 恒等于 null_mean → 240 个组合全部 p=0（假显著）；
                #     修索引一致性后反过来全判 p≈1（也不是真结论）。
                # (2) 换 block_boot：对（高分位指示, 残差）做块重采样，
                #     零假设「指标与未来收益无关联」，统计量为分组均值差。
                p_shift = None
                if inc is not None and raw is not None:
                    p_shift = _block_p(y, x, y_lag, valid, n_boot)
                rows.append({
                    "key": key, "name": names.get(key, key),
                    "horizon": h, "lag": L,
                    "is_contemporaneous": (L == 0),
                    "raw_edge_pp": _rnd(raw),
                    "incremental_edge_pp": _rnd(inc),
                    "p_shift": _rnd(p_shift, 4),
                    "sig_raw": bool(p_shift is not None and p_shift < 0.05),
                    "lead": bool(p_shift is not None and p_shift < 0.05
                                 and inc is not None
                                 and abs(inc) >= MIN_EFFECT_PP and L > 0),
                })
    # 逐指标汇总：领先 / 同期相关 / 无关系。
    by_key: dict[str, list[dict]] = {}
    for r in rows:
        by_key.setdefault(r["key"], []).append(r)
    summary = []
    for key in sorted(by_key):
        rs = by_key[key]
        lead = [r for r in rs if r["lead"]]
        cont_sig = [r for r in rs if r["is_contemporaneous"] and r["sig_raw"]]
        noncont = [r for r in rs if not r["is_contemporaneous"]]
        noncont_sig = [r for r in noncont if r["sig_raw"]]
        if lead:
            cat = "领先"
        elif cont_sig and not noncont_sig:
            cat = "同期相关"
        elif noncont_sig:
            cat = "滞后显著（非领先判据）"
        else:
            cat = "无关系"
        summary.append({
            "key": key, "name": (rs[0].get("name") if rs else key),
            "category": cat,
            "n_lag_sig": len(noncont_sig),
            "n_cont_sig": len(cont_sig),
            "best_lag": (max(noncont_sig, key=lambda r: abs(
                r["incremental_edge_pp"] or 0.0))["lag"]
                if noncont_sig else None),
            "max_abs_incremental_pp": _rnd(max(
                (abs(r["incremental_edge_pp"]) for r in rs
                 if r["incremental_edge_pp"] is not None), default=None)),
        })
    counts: dict[str, int] = {}
    for s in summary:
        counts[s["category"]] = counts.get(s["category"], 0) + 1
    payload = {
        "_schema": 1,
        "as_of": str(idx.max().date()), "start": str(idx.min().date()),
        "n_factors": len(pct), "lags": list(lags), "horizons": list(horizons),
        "n_boot": n_boot, "min_effect_pp": MIN_EFFECT_PP,
        "min_valid": MIN_VALID,
        "method": METHOD, "disclaimer": DISCLAIMER,
        "counts": counts, "summary": summary, "rows": rows,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        LL_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                      indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _block_p(y: pd.Series, x: pd.Series, y_lag: pd.Series,
             valid: pd.Series, n_boot: int) -> float | None:
    """块重采样零分布下的 p 值。

    零假设：指标与未来收益**无关联**。做法是对（高分位指示, 对价格自身
    滞后回归后的残差）做块重采样，统计量为「高分位组残差均值 −
    低分位组残差均值」；block=60 覆盖约一个季度的自相关。
    """
    m = (valid & x.notna() & y.notna() & y_lag.notna()).values
    if int(m.sum()) < MIN_VALID:
        return None
    yv = np.asarray(y.values, float)[m]
    lv = np.asarray(y_lag.values, float)[m]
    denom = float((lv * lv).sum())
    if denom <= 0:
        return None
    beta = float((lv * yv).sum()) / denom
    resid = yv - beta * lv
    xv = np.asarray(x.values, float)[m]
    thr = float(np.quantile(xv, 0.8))
    hi = (xv >= thr).astype(float)
    if int(hi.sum()) < 20 or int((1.0 - hi).sum()) < 20:
        return None

    def stat(a, b):
        sel = b >= 0.5
        if int(sel.sum()) < 20 or int((~sel).sum()) < 20:
            return np.nan
        return float(a[sel].mean() - a[~sel].mean()) * 100.0

    try:
        res = block_boot(resid, hi, stat, block=60, n_boot=n_boot,
                         seed=random_seed("leadlag_block", id(x) % 9999),
                         null=0.0)
    except (ValueError, ZeroDivisionError):
        return None
    p = res.get("p")
    return float(p) if p is not None else None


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


def inc_series(y: pd.Series, x: pd.Series, y_lag: pd.Series,
               ev: np.ndarray) -> np.ndarray:
    """占位：circular_shift_p 需要一条可平移的序列；这里用逐期增量贡献。

    circular_shift_p(values, event_idx) 的语义是「values 在 event_idx
    上的均值」，故传「每期 x 高分位指示 × y 残差」的贡献序列。
    """
    m = ev & x.notna().values & y.notna().values & y_lag.notna().values
    out = np.full(len(ev), np.nan)
    if int(m.sum()) < MIN_VALID:
        return out
    yv = np.asarray(y.values, float)[m]
    lv = np.asarray(y_lag.values, float)[m]
    denom = float((lv * lv).sum())
    if denom <= 0:
        return out
    beta = float((lv * yv).sum()) / denom
    resid = yv - beta * lv
    xv = np.asarray(x.values, float)[m]
    thr = np.quantile(xv, 0.8)
    hi = xv >= thr
    contrib = np.where(hi, resid, np.nan)
    out[np.flatnonzero(m)] = contrib
    return out


def _write_markdown(p: dict) -> None:
    c = p["counts"]
    lines = [
        f"# M1 领先滞后检验（as_of {p['as_of']}）",
        "",
        f"> {p['n_factors']} 指标 × 滞后 {p['lags']} 日 × h {p['horizons']}；"
        f"n_boot={p['n_boot']}；控制因变量自身 L 期滞后后的增量判据 "
        f"|edge| >= {p['min_effect_pp']}pp。",
        "",
        "## 结论",
        "",
        "| 类别 | 指标数 | 含义 |",
        "|---|---|---|",
        f"| 领先 | {c.get('领先', 0)} | 存在 L>0 使 p<0.05 且增量 edge 达标 |",
        f"| 同期相关 | {c.get('同期相关', 0)} | 只有 L=0 显著（对照组的用途） |",
        f"| 滞后显著（非领先判据） | {c.get('滞后显著（非领先判据）', 0)} | "
        "L>0 显著但增量 edge 未达标 |",
        f"| 无关系 | {c.get('无关系', 0)} | 全部 L 不显著 |",
        "",
        "## 逐指标",
        "",
        "| 指标 | 名称 | 类别 | 滞后显著数 | 同期显著数 | 最佳滞后 | 最大增量(pp) |",
        "|---|---|---|---|---|---|---|",
    ]
    for s in sorted(p["summary"], key=lambda x: x["category"]):
        lines.append(f"| {s['key']} | {s['name']} | {s['category']} | "
                     f"{s['n_lag_sig']} | {s['n_cont_sig']} | "
                     f"{s['best_lag']} | {s['max_abs_incremental_pp']} |")
    lines += ["", p["method"], "", p["disclaimer"], ""]
    LL_MD.write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    with LL_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["key", "name", "horizon", "lag", "is_contemporaneous",
                    "raw_edge_pp", "incremental_edge_pp", "p_shift",
                    "sig_raw", "lead"])
        for r in p["rows"]:
            w.writerow([r["key"], r["name"], r["horizon"], r["lag"],
                        r["is_contemporaneous"], r["raw_edge_pp"],
                        r["incremental_edge_pp"], r["p_shift"],
                        r["sig_raw"], r["lead"]])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--n-boot", type=int, default=N_BOOT)
    a = ap.parse_args()
    p = run(dry_run=a.dry_run, n_boot=a.n_boot)
    print(f"[m1] as_of={p['as_of']} factors={p['n_factors']} counts={p['counts']}")
    if not a.dry_run:
        print(f"[m1] written -> {LL_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
