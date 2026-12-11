# -*- coding: utf-8 -*-
"""W9/D1：方向性预测端点——P(上涨) / 命中率 vs 基准概率。

设计见 docs/design/RESEARCH_DIRECTIONAL_V2.md §4 D1。把研究端点从「单指标 IC
（幅度排序）」补上「方向分类」口径：指标在你的 horizon 上到底有没有边际。

端点定义
--------
* 标签：指数未来 h 个交易日是否上涨（up = 前瞻收益 > 0）；
* 基准概率 baseline：全样本期上涨频率，即「什么都不做」的命中率；
* 信号档位：按年内分位（pct_exp 主轨）排序，按声明方向取有利侧尾档
  （direction>0 → 上尾 (1-q) 分位以上；direction<0 → 下尾 q 分位以下）；
* P(up | 信号) = 有利尾档内上涨天数 / 尾档天数，附 Wilson 区间；
* edge = P(up | 信号) − baseline（百分点）；
* 严格显著性：循环平移零分布（保留收益自相关与事件间隔，只打破事件↔收益
  对齐），见 ``stats.circular_shift_p``；Wilson 区间假设独立，短 horizon 自相关
  下偏乐观，循环平移 p 才是抗自相关口径；
* 衰减曲线：edge 随 horizon ∈ [1,3,5,10,20,60] 的变化——「短 horizon 必然衰减」
  是显式产物，不是借口。

纪律
----
* 纯计算，不读文件、不碰全局；随机性由显式 ``seed`` 控制；
* 复用 ``stats.wilson_ci / n_eff / mde_group / circular_shift_p``，不造第二套口径；
* 方向锚由调用方传入（仓库惯例：审计 h=60 IC 符号），本模块不推断方向。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from workbench.research.stats import (
    bh_fdr,
    circular_shift_p,
    mde_group,
    n_eff,
    random_seed,
    wilson_ci,
)

# 用户目标 horizon（指数涨跌判断）；20/60 与常驻审计对齐，1/3/5/10 为新增短端。
DEFAULT_HORIZONS: tuple[int, ...] = (1, 3, 5, 10, 20, 60)
# 尾档比例：20% 尾档（五分之一），与赔率轨分档一致。
DEFAULT_TAIL_Q: float = 0.20


@dataclass(frozen=True)
class DirectionalRow:
    """一个（因子 × horizon）格子的方向性结果。"""

    key: str
    name: str
    direction: int          # +1 高位看多 / -1 高位看空（逆向）
    horizon: int
    n_valid: int            # 该 horizon 下标签有效的天数
    n_signal: int           # 有利尾档天数
    k_up: int               # 尾档内上涨天数
    p_up: float             # P(上涨 | 信号)
    ci_lo: float | None
    ci_hi: float | None
    baseline: float         # 全样本 P(上涨)
    edge_pp: float          # (p_up - baseline) * 100
    n_eff: float            # 尾档独立窗口数（诊断）
    mde_pp: float           # 80% 功效可检测 edge（诊断近似，百分点）
    p_shift: float          # 循环平移 p（抗自相关；None=样本不足）
    p_floor: float | None   # 平移检验分辨率下限


def forward_up(close: pd.Series, horizon: int) -> pd.Series:
    """未来 horizon 日是否上涨：1=涨 / 0=跌 / NaN=标签缺失（末 horizon 日）。"""
    h = max(1, int(horizon))
    fwd = close.shift(-h) / close - 1.0
    up = pd.Series(np.nan, index=close.index, dtype=float)
    valid = fwd.notna() & np.isfinite(fwd)
    up[valid] = (fwd[valid] > 0).astype(float)
    return up


def baseline_up_rate(up: pd.Series) -> float:
    """全样本上涨频率（有效标签上的均值）。"""
    v = up.dropna()
    return float(v.mean()) if len(v) else float("nan")


def favorable_mask(pct: pd.Series, direction: int,
                   tail_q: float = DEFAULT_TAIL_Q) -> pd.Series:
    """有利尾档掩码：direction>0 取上尾，direction<0 取下尾。"""
    if direction == 0:
        return pd.Series(False, index=pct.index)
    v = pct.dropna()
    if not len(v):
        return pd.Series(False, index=pct.index)
    if direction > 0:
        thr = float(v.quantile(1.0 - tail_q))
        return (pct >= thr) & pct.notna()
    thr = float(v.quantile(tail_q))
    return (pct <= thr) & pct.notna()


def signal_up_rate(pct: pd.Series, up: pd.Series, *, horizon: int,
                   direction: int, key: str = "", name: str = "",
                   tail_q: float = DEFAULT_TAIL_Q, n_boot: int = 1200,
                   seed: int | None = None) -> DirectionalRow:
    """单个（因子 × horizon）格子的 P(上涨) / edge / 抗自相关 p。"""
    ok = pct.notna() & up.notna()
    pct_v, up_v = pct[ok], up[ok]
    n_valid = int(len(up_v))
    mask = favorable_mask(pct_v, direction, tail_q)
    n_signal = int(mask.sum())
    if n_signal == 0 or n_valid == 0:
        return DirectionalRow(key, name, direction, horizon, n_valid, 0, 0,
                              float("nan"), None, None, baseline_up_rate(up),
                              float("nan"), 0.0, float("inf"), None, None)
    k_up = int(up_v[mask].sum())
    p_up = k_up / n_signal
    baseline = float(up_v.mean())
    ci_lo, ci_hi = wilson_ci(k_up, n_signal)
    ne = n_eff(n_signal, horizon)
    # 二项结果 sigma≈0.5；mde_group 为诊断近似（stats.py 明示非精确功效保证）。
    mde_pp = float(mde_group(0.5, ne, frac=1.0)) * 100.0
    edge_pp = (p_up - baseline) * 100.0
    # 抗自相关的严格显著性：循环平移零分布。
    p_shift, p_floor = float("nan"), None
    if n_signal >= 20 and n_valid >= 60:
        s = random_seed(key, horizon, "shift") if seed is None else int(seed)
        res = circular_shift_p(up_v.to_numpy(float),
                               np.flatnonzero(mask.to_numpy()),
                               n_boot=n_boot, seed=s, statistic=np.mean)
        if res.get("p") is not None:
            p_shift = float(res["p"])
            p_floor = res.get("p_floor")
    return DirectionalRow(key, name, direction, horizon, n_valid, n_signal,
                          k_up, p_up, ci_lo, ci_hi, baseline, edge_pp,
                          float(ne), mde_pp, p_shift, p_floor)


def directional_scan(factor_pct: dict[str, pd.Series], close: pd.Series,
                     *, direction_map: dict[str, int],
                     names: dict[str, str] | None = None,
                     horizons: tuple[int, ...] = DEFAULT_HORIZONS,
                     tail_q: float = DEFAULT_TAIL_Q, n_boot: int = 1200,
                     ) -> list[DirectionalRow]:
    """对全部（因子 × horizon）跑方向性扫描。direction_map 缺某因子则跳过。"""
    names = names or {}
    rows: list[DirectionalRow] = []
    for key, pct in factor_pct.items():
        direction = int(direction_map.get(key, 0))
        if direction == 0:
            continue
        for h in horizons:
            up = forward_up(close, h)
            rows.append(signal_up_rate(pct, up, horizon=h, direction=direction,
                                       key=key, name=names.get(key, key),
                                       tail_q=tail_q, n_boot=n_boot))
    return rows


def decay_curve(rows: list[DirectionalRow]) -> dict[str, dict]:
    """按因子聚合，输出随 horizon 的 edge/p_up 衰减曲线。"""
    by_key: dict[str, list[DirectionalRow]] = {}
    for r in rows:
        by_key.setdefault(r.key, []).append(r)
    out: dict[str, dict] = {}
    for key, rs in by_key.items():
        rs = sorted(rs, key=lambda r: r.horizon)
        out[key] = {
            "name": rs[0].name,
            "direction": rs[0].direction,
            "curve": [
                {"h": r.horizon, "p_up": round(r.p_up, 4),
                 "edge_pp": round(r.edge_pp, 2),
                 "ci": [None if r.ci_lo is None else round(r.ci_lo, 4),
                        None if r.ci_hi is None else round(r.ci_hi, 4)],
                 "baseline": round(r.baseline, 4),
                 "n_signal": r.n_signal, "n_eff": round(r.n_eff, 1),
                 "p_shift": (None if r.p_shift is None or r.p_shift != r.p_shift
                             else round(r.p_shift, 4))}
                for r in rs
            ],
        }
    return out


def row_to_dict(r: DirectionalRow) -> dict:
    return {
        "key": r.key, "name": r.name, "direction": r.direction,
        "horizon": r.horizon, "n_valid": r.n_valid, "n_signal": r.n_signal,
        "k_up": r.k_up, "p_up": round(r.p_up, 4),
        "ci_lo": None if r.ci_lo is None else round(r.ci_lo, 4),
        "ci_hi": None if r.ci_hi is None else round(r.ci_hi, 4),
        "baseline": round(r.baseline, 4), "edge_pp": round(r.edge_pp, 2),
        "n_eff": round(r.n_eff, 1), "mde_pp": round(r.mde_pp, 2),
        "p_shift": (None if r.p_shift is None or r.p_shift != r.p_shift
                    else round(r.p_shift, 4)),
        "p_floor": r.p_floor,
    }


def apply_directional_fdr(rows: list[dict], alpha: float = 0.05) -> dict:
    """方向性单因子族的多重检验校正（BH-FDR）。

    族 = 扫描中全部 p_shift 非 None 的（因子 × horizon）格子，与常驻审计单因子族
    同一 BH 口径（factor_utils.bh_fdr）。对每个行 dict 写入 ``q`` 与 ``sig_fdr``；
    p_shift 为 None 的格子 q=None、sig_fdr=False（不进族、不校正）。

    事后校正层：不改动任何 p_shift/edge/p_up 值，只追加 q 与族统计。
    返回 {"n_tests","alpha","raw_sig","fdr_sig","q_min",...} 供跑批汇总与入档。

    纪律：120 格（20 因子 × 6 horizon）里 raw p<0.05 的个数若 ≈ 120×alpha，
    即与全 null 期望无异——单因子方向性信号在多重校正下存活才算数。
    """
    for r in rows:
        r["q"] = None
        r["sig_fdr"] = False
    idx = [i for i, r in enumerate(rows) if r.get("p_shift") is not None]
    ps = [float(rows[i]["p_shift"]) for i in idx]
    qs = bh_fdr(ps) if ps else np.array([])
    for i, q in zip(idx, qs):
        rows[i]["q"] = round(float(q), 4)
        rows[i]["sig_fdr"] = bool(q < alpha)
    return {
        "method": "BH-FDR",
        "family": "directional_single_factor",
        "family_desc": "all factors x all horizons, cells with non-None p_shift",
        "n_tests": len(ps),
        "alpha": alpha,
        "raw_sig": int(sum(1 for p in ps if p < alpha)),
        "fdr_sig": int(sum(1 for q in qs if q < alpha)),
        "q_min": (round(float(min(qs)), 4) if len(qs) else None),
    }
