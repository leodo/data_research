# -*- coding: utf-8 -*-
"""V3/P5 分歧度元信号纯计算层：估值簇 − 情绪簇 → 未来 RV20 变化率。

口径全部预登记在 docs/research/V3_P5_divergence.md §预登记，本模块只做纯计算：

* val = mean(pct_exp of rp, erp_attrib, magic)（skipna；成员全缺 = NaN）；
* sen = mean(pct_exp of qschsl, margin_participation)；
* div = val − sen（正 = 估值高情绪低 = 定价分裂）；
* 事件轨：|div| 的 expanding(min_periods=250) 分位 ≥ 0.80（与 states.py rvpct 口径对齐）；
* 目标：rv20 = close.pct_change().rolling(20).std()（与 states.py 逐字一致），
  fwd_h = rv20.shift(-h)/rv20 − 1，h ∈ {5, 20}；
* 趋势轨：div 原始值 → fwd_h Spearman（单一检验不挑阈值）；
* null：circular_shift（保自相关结构），seed 由 stats.random_seed 派生，n_boot ≥ 400。

纪律：纯函数不读文件不碰全局；随机性全部显式 seed；NaN 比较自动 False（事件掩码）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from workbench.research import stats as S

# 预登记簇成员（factor_matrix registry canonical key，不扫描）。
VAL_KEYS: tuple[str, ...] = ("rp", "erp_attrib", "magic")
SEN_KEYS: tuple[str, ...] = ("qschsl", "margin_participation")

# 预登记常数。
EVENT_PCT_THRESHOLD: float = 0.80
EXPANDING_MIN_PERIODS: int = 250          # 与 states.py rvpct expanding(250) 对齐
RV_WINDOW: int = 20                       # 与 states.py rv20 rolling(20) 对齐
HORIZONS: tuple[int, ...] = (5, 20)       # 预登记族系 h 轴
N_BOOT: int = 1200                        # circular_shift 重采样次数（≥400）
BH_ALPHA: float = 0.05
INSUFFICIENT_N: int = 30                  # 计划总原则：n<30 显式标 insufficient


def compute_cluster(pct: dict[str, pd.Series], keys: tuple[str, ...]) -> pd.Series:
    """簇 = 成员 pct_exp 的 skipna 均值；成员全缺的日期 = NaN。

    任一成员缺失不毁簇值（skipna）；三成员全缺才 NaN → div NaN → 不进事件计数。
    """
    cols = [pct[k] for k in keys if k in pct]
    if not cols:
        raise KeyError(f"簇成员全部不在 pct 字典中: {keys}")
    return pd.concat(cols, axis=1).mean(axis=1, skipna=True)


def compute_div(val: pd.Series, sen: pd.Series) -> pd.Series:
    """div = 估值簇均值 − 情绪簇均值；任一簇 NaN → div NaN。"""
    return val - sen


def expanding_pct(s: pd.Series, min_periods: int = EXPANDING_MIN_PERIODS) -> pd.Series:
    """expanding 分位（无前视：第 t 日只用 ≤t 的历史），与 states.py rvpct 同构。"""
    return s.expanding(min_periods=min_periods).rank(pct=True)


def compute_rv20(close: pd.Series) -> pd.Series:
    """RV20 = 日收益 rolling20 std——与 states.py compute_states 逐字一致。"""
    return close.pct_change().rolling(RV_WINDOW).std()


def compute_fwd_rv_change(rv20: pd.Series, h: int) -> pd.Series:
    """未来 h 日 RV20 变化率 = rv20[t+h]/rv20[t] − 1。"""
    return rv20.shift(-h) / rv20 - 1.0


def event_mask(div: pd.Series, threshold: float = EVENT_PCT_THRESHOLD,
               min_periods: int = EXPANDING_MIN_PERIODS) -> pd.Series:
    """事件日 = |div| 的 expanding 分位 ≥ threshold。

    div NaN（任一簇缺失）→ |div| NaN → expanding 分位 NaN → 比较自动 False：
    结构性保证「任一簇缺失日不进事件计数」。
    """
    return expanding_pct(div.abs(), min_periods) >= threshold


def circular_spearman_p(div: pd.Series, fwd: pd.Series, *,
                        n_boot: int = N_BOOT, seed: int = 0) -> dict:
    """趋势轨 null：循环平移 div 打破 div↔fwd 对齐，保各自自相关结构。

    观测统计量 = Spearman(div, fwd)（联合有限日）；零分布 = 同一样本上
    Spearman(roll(div, s), fwd)，s ~ U{1..n-1}，双侧 p。n_boot ≥ 400 纪律由调用方保证。
    """
    d = np.asarray(div, float)
    y = np.asarray(fwd, float)
    ok = np.isfinite(d) & np.isfinite(y)
    n = int(ok.sum())
    out = {"n": n, "observed": None, "null_mean": None, "null_ci": [None, None],
           "p": 1.0, "p_floor": 1.0 / (n_boot + 1)}
    if n < 30:
        return out
    d_ok, y_ok = d[ok], y[ok]
    obs = S.spearman(d_ok, y_ok)
    if not np.isfinite(obs):
        return out
    rng = np.random.default_rng(int(seed))
    null = np.empty(n_boot, float)
    for b in range(n_boot):
        s = int(rng.integers(1, n))
        try:
            null[b] = S.spearman(np.roll(d_ok, s), y_ok)
        except (ValueError, ZeroDivisionError, FloatingPointError):
            null[b] = np.nan
    null = null[np.isfinite(null)]
    if len(null) < 100:
        out["observed"] = float(obs)
        return out
    lo, hi = np.percentile(null, [2.5, 97.5])
    p = 2.0 * min(float((null >= obs).mean()), float((null <= obs).mean()))
    out.update({"observed": float(obs), "null_mean": float(null.mean()),
                "null_ci": [float(lo), float(hi)],
                "p": min(1.0, max(0.0, p))})
    return out


def event_cell(fwd: pd.Series, ev_mask: pd.Series, *,
               n_boot: int = N_BOOT, seed: int = 0) -> dict:
    """事件轨单格：事件日 fwd 均值 vs circular_shift 零分布（复用 stats.circular_shift_p）。

    统计量 = np.mean；edge = observed − null_mean。事件数 <5 时 stats 层返回 p=1.0。
    """
    f = fwd.to_numpy(float)
    finite = np.isfinite(f)
    fwd_v = f[finite]
    # 事件索引必须落在 finite 子集内部（与 circular_shift_p 的 values 对齐）。
    ev = np.flatnonzero(ev_mask.to_numpy(bool)[finite])
    res = S.circular_shift_p(fwd_v, ev,
                             n_boot=n_boot, seed=seed, statistic=np.mean)
    res["edge"] = (None if res.get("observed") is None or res.get("null_mean") is None
                   else float(res["observed"] - res["null_mean"]))
    res["insufficient"] = int(res.get("n") or 0) < INSUFFICIENT_N
    return res


def sign_decomposition(div: pd.Series, fwd: pd.Series, ev_mask: pd.Series, *,
                       seed_base: str = "v3_p5", n_boot: int = N_BOOT) -> dict:
    """对照轨：事件日按 div 符号分解（正=估值高情绪低；负=反向），分别报 circular_shift。

    子组 seed = random_seed(seed_base, "sign", 符号标签)；不进主族 BH。
    """
    out = {}
    for label, sign in (("pos", 1), ("neg", -1)):
        sub = ev_mask & (np.sign(div) == sign)
        res = event_cell(fwd, sub, n_boot=n_boot,
                         seed=S.random_seed(seed_base, "sign", label))
        res["n_events"] = int(sub.sum())
        res["mean_fwd"] = (float(fwd[sub & np.isfinite(fwd)].mean())
                           if int((sub & np.isfinite(fwd)).sum()) else None)
        out[label] = res
    return out
