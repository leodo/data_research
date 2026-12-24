# -*- coding: utf-8 -*-
"""V3-P4 regime 正式化：rv20 波动带 × mom60 符号 2×2 网格条件尾部 edge。

动机（docs/research/RESEARCH_PLAN_V3.md §P4）：B2 发现 directional_oos_v1 三格同在
2018H2-2019 regime shift；检验 PRIMARY（低波动|margin_participation）稳定性是否
regime 条件依赖，避免 stop_rule「连续 2 年轨迹翻转即降级」在 regime 切换时误杀。

与 M2（workbench.research.regime，|mom60| 趋势/震荡两端分层）互补不重复：
本模块换轴 = rv20 分位两带 × mom60 符号；中间带丢弃口径沿用 M2。

口径（预登记 docs/research/V3_P4_regime_formal.md §预登记，与 specs/directional_oos_v1.json
逐字一致）：
* rv20 = hs.pct_change().rolling(20).std()；rvpct = rv20.expanding(min_periods=250)
  .rank(pct=True)*100（states.py 同式）；低波动 <30、高波动 >=70；中间带丢弃计数；
* mom60 = hs/hs.shift(60)-1；>0 涨 / <=0 跌；
* 扫描机器复用 conditional_directional_scan（D2 同套），tail_q=0.20、h∈{20,60}、
  n_boot=1200；up_full 全量 close 上算再按格掩码过滤；
* 族系 = 20 因子 × 2 horizon × 4 格 = 160 格 apply_conditional_fdr；
* 严格切分：<=2023-12-31 训练窗 raw p_shift<0.10 选格 → >=2024-01-02 holdout 同号；
* 体制依赖判据：逐（因子,horizon）四格 edge 极差 >=15pp 且符号翻转（max>0 且 min<0）。

纪律：纯计算模块不读文件（文件 IO 在 regime_formal_run.py）；随机性由
signal_up_rate 内部显式 seed 派生（与 D2/B2 同口径）；零网络。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from workbench.research.conditional import (
    apply_conditional_fdr, conditional_directional_scan,
)
from workbench.research.directional import forward_up, signal_up_rate

# ---- 网格常数（与 specs/directional_oos_v1.json cell_definitions 逐字一致）----
RV_WINDOW = 20                 # rv20 = rolling20 std
EXPANDING_MIN_PERIODS = 250    # expanding(min_periods=250) rank pct
LO_Q_PCT = 30.0                # 低波动：rvpct < 30（分数口径 <0.30）
HI_Q_PCT = 70.0                # 高波动：rvpct >= 70（分数口径 >=0.70）
MOM_WINDOW = 60                # mom60 = hs/hs.shift(60)-1
CELLS: tuple[str, ...] = (
    "低波动上涨", "低波动下跌", "高波动上涨", "高波动下跌",
)
DROPPED_MID = "中间带丢弃"      # 30 <= rvpct < 70（M2 口径：两端对比）
DROPPED_UNDEF = "未定义丢弃"    # rvpct 或 mom60 缺失（warmup）

# ---- 扫描常数（D2/B2 同参数）----
TAIL_Q = 0.20
HORIZONS: tuple[int, ...] = (20, 60)
N_BOOT = 1200

# ---- 严格切分（同 P2 口径）----
TRAIN_END = "2023-12-31"
HOLDOUT_START = "2024-01-02"
TRAIN_RAW_P = 0.10             # 训练窗选格：格内 raw p_shift < 0.10
HOLDOUT_SIG_P = 0.05           # holdout 侧显著口径（候选标签用）

# ---- 体制依赖判据（预登记）----
RANGE_PP = 15.0                # 四格 edge 极差门槛

# ---- margin 轨迹（B2 方法，同 trajectory.py 参数）----
TRAJ_START = "2016-01-01"
TRAJ_ROLL_MIN_N = 20
TRAJ_YEAR_MIN_N = 15
TRAJ_KEY = "margin_participation"
TRAJ_HORIZON = 60


def compute_regime_quantiles(hs: pd.Series) -> pd.DataFrame:
    """rv20 / rvpct / mom60 三列（states.py 逐字同式）。"""
    mom60 = hs / hs.shift(MOM_WINDOW) - 1.0
    rv20 = hs.pct_change().rolling(RV_WINDOW).std()
    rvpct = rv20.expanding(min_periods=EXPANDING_MIN_PERIODS).rank(pct=True) * 100.0
    return pd.DataFrame({"mom60": mom60, "rv20": rv20, "rvpct": rvpct})


def build_grid_masks(hs: pd.Series) -> dict[str, pd.Series]:
    """四格 + 两个丢弃桶的布尔掩码（indexed by hs.index，互斥完备分桶）。

    分桶规则（逐日恰居其一）：
    * 未定义丢弃：rvpct 或 mom60 缺失；
    * 中间带丢弃：rvpct/mom60 均定义且 30 <= rvpct < 70；
    * 四格：rvpct/mom60 均定义且落入低/高波动带 × 涨/跌。
    """
    q = compute_regime_quantiles(hs)
    rv_ok = q["rvpct"].notna()
    mom_ok = q["mom60"].notna()
    defined = rv_ok & mom_ok
    low = q["rvpct"] < LO_Q_PCT          # NaN 比较自动 False
    high = q["rvpct"] >= HI_Q_PCT
    up = q["mom60"] > 0
    down = q["mom60"] <= 0
    masks = {
        "低波动上涨": (low & up & defined).fillna(False).astype(bool),
        "低波动下跌": (low & down & defined).fillna(False).astype(bool),
        "高波动上涨": (high & up & defined).fillna(False).astype(bool),
        "高波动下跌": (high & down & defined).fillna(False).astype(bool),
        DROPPED_MID: (defined & ~low & ~high).fillna(False).astype(bool),
        DROPPED_UNDEF: (~defined).fillna(False).astype(bool),
    }
    return masks


def assign_grid_on_index(masks: dict[str, pd.Series],
                         close_index: pd.DatetimeIndex) -> dict:
    """把网格掩码 reindex 到扫描日历，返回逐格掩码 + 分桶计数 + 互斥完备断言结果。"""
    out = {k: v.reindex(close_index).fillna(False).astype(bool)
           for k, v in masks.items()}
    cell_days = {c: int(out[c].sum()) for c in CELLS}
    total = int(len(close_index))
    overlap = 0
    for i, a in enumerate(CELLS):
        for b in CELLS[i + 1:]:
            overlap += int((out[a] & out[b]).sum())
    accounted = sum(cell_days.values()) + int(out[DROPPED_MID].sum()) \
        + int(out[DROPPED_UNDEF].sum())
    return {
        "masks": out,
        "cell_days": cell_days,
        "dropped_mid_days": int(out[DROPPED_MID].sum()),
        "dropped_undef_days": int(out[DROPPED_UNDEF].sum()),
        "total_days": total,
        "overlap_days": overlap,
        "accounted_days": accounted,
        "mutually_exclusive": overlap == 0,
        "exhaustive": accounted == total,
    }


def run_grid_scan(pct: dict[str, pd.Series], close: pd.Series,
                  grid: dict, direction_map: dict[str, int],
                  names: dict[str, str],
                  horizons: tuple[int, ...] = HORIZONS,
                  tail_q: float = TAIL_Q, n_boot: int = N_BOOT) -> list[dict]:
    """四格各跑 conditional_directional_scan（D2 同机器）→ 合并行（含 state=格名）。"""
    rows: list[dict] = []
    for cell in CELLS:
        rows.extend(conditional_directional_scan(
            pct, close, {cell: grid["masks"][cell]},
            direction_map=direction_map, names=names,
            horizons=horizons, tail_q=tail_q, n_boot=n_boot))
    return rows


def run_holdout_split(pct: dict[str, pd.Series], close: pd.Series,
                      grid: dict, direction_map: dict[str, int],
                      names: dict[str, str],
                      horizons: tuple[int, ...] = HORIZONS,
                      tail_q: float = TAIL_Q, n_boot: int = N_BOOT) -> dict:
    """严格切分：<=TRAIN_END 训练窗 raw p<0.10 选格 → >=HOLDOUT_START 同号检验。"""
    idx = close.index
    train_end = pd.Timestamp(TRAIN_END)
    holdout_start = pd.Timestamp(HOLDOUT_START)
    train_masks = {c: grid["masks"][c] & (idx <= train_end) for c in CELLS}
    hold_masks = {c: grid["masks"][c] & (idx >= holdout_start) for c in CELLS}
    train_rows = run_grid_scan(pct, close, {"masks": train_masks},
                               direction_map, names, horizons, tail_q, n_boot)
    hold_rows = run_grid_scan(pct, close, {"masks": hold_masks},
                              direction_map, names, horizons, tail_q, n_boot)
    hold_by_cell = {(r["state"], r["key"], int(r["horizon"])): r for r in hold_rows}
    selected, same_sign_n = [], 0
    for r in train_rows:
        k = (r["state"], r["key"], int(r["horizon"]))
        p = r.get("p_shift")
        if p is None or float(p) >= TRAIN_RAW_P:
            continue
        h = hold_by_cell.get(k)
        h_edge = h.get("edge_pp") if h else None
        h_p = h.get("p_shift") if h else None
        h_n = h.get("n_signal") if h else None
        t_edge = r.get("edge_pp")
        same = bool(h_edge is not None and t_edge is not None
                     and h_edge != 0 and t_edge != 0
                     and np.sign(h_edge) == np.sign(t_edge))
        same_sign_n += int(same)
        selected.append({
            "cell": r["state"], "key": r["key"], "horizon": int(r["horizon"]),
            "direction": int(r["direction"]),
            "train_edge_pp": t_edge, "train_p_shift": round(float(p), 4),
            "train_n_signal": r.get("n_signal"),
            "holdout_edge_pp": h_edge, "holdout_p_shift": h_p,
            "holdout_n_signal": h_n,
            "holdout_sig_raw": bool(h_p is not None and float(h_p) < HOLDOUT_SIG_P),
            "same_sign": same,
        })
    return {
        "train_end": TRAIN_END, "holdout_start": HOLDOUT_START,
        "selection_rule": f"train raw p_shift < {TRAIN_RAW_P}（逐格）",
        "n_train_rows": len(train_rows),
        "n_selected": len(selected), "n_same_sign": same_sign_n,
        "n_holdout_sig_raw": sum(1 for s in selected if s["holdout_sig_raw"]),
        "rows": selected,
        "train_rows": train_rows, "holdout_rows": hold_rows,
    }


def regime_dependent_cells(rows: list[dict],
                           range_pp: float = RANGE_PP) -> list[dict]:
    """逐（因子, horizon）：四格 edge 极差 >= range_pp 且符号翻转 → 体制依赖。

    证据：四格 edge、极差、翻转对（正格集 vs 负格集）。edge 为 None 的格不计入
    极差与翻转判定（样本不足格不产生噪声翻转）。
    """
    by_fh: dict[tuple[str, int], dict[str, float]] = {}
    for r in rows:
        e = r.get("edge_pp")
        if e is None:
            continue
        by_fh.setdefault((r["key"], int(r["horizon"])), {})[r["state"]] = float(e)
    out = []
    for (key, h), per in sorted(by_fh.items()):
        if len(per) < 2:
            continue
        vals = list(per.values())
        rng = max(vals) - min(vals)
        flip = max(vals) > 0 and min(vals) < 0
        if rng >= range_pp and flip:
            pos = sorted(c for c, e in per.items() if e > 0)
            neg = sorted(c for c, e in per.items() if e < 0)
            out.append({
                "key": key, "horizon": h, "range_pp": round(rng, 2),
                "cells": {c: round(e, 2) for c, e in sorted(per.items())},
                "positive_cells": pos, "negative_cells": neg,
            })
    return out


def margin_trajectory(close: pd.Series, pct: pd.Series, mask: pd.Series,
                      direction: int, key: str, now: str | None = None,
                      horizon: int = TRAJ_HORIZON) -> dict:
    """B2 方法轨迹：滚动 3 年窗（步长 6 月）+ 日历年轨，低波动格内 margin edge。"""
    up = forward_up(close, horizon)
    ends = pd.Timestamp(now) if now else close.index.max()
    starts = pd.date_range(TRAJ_START, ends, freq="6MS")
    rolling = []
    for t0 in starts:
        t1 = t0 + pd.DateOffset(years=3)
        inwin = (close.index >= t0) & (close.index < t1)
        rolling.append(_window_edge(mask & inwin, pct, up, horizon, direction, key,
                                    TRAJ_ROLL_MIN_N, str(t0.date()), str(t1.date())))
    years = list(range(pd.Timestamp(TRAJ_START).year, ends.year + 1))
    yearly = []
    for y in years:
        inwin = (close.index >= f"{y}-01-01") & (close.index < f"{y + 1}-01-01")
        yearly.append(_window_edge(mask & inwin, pct, up, horizon, direction, key,
                                   TRAJ_YEAR_MIN_N, f"{y}-01-01", f"{y + 1}-01-01"))
    return {"rolling3y": rolling, "yearly": yearly}


def cell_yearly_trajectory(close: pd.Series, pct: pd.Series,
                           grid: dict, direction: int, key: str,
                           horizon: int = TRAJ_HORIZON) -> list[dict]:
    """四格各自的 margin 日历年轨迹（子格层面检验 2018H2-2019 突变可见性）。"""
    up = forward_up(close, horizon)
    ends = close.index.max()
    years = list(range(pd.Timestamp(TRAJ_START).year, ends.year + 1))
    out = []
    for cell in CELLS:
        for y in years:
            inwin = (close.index >= f"{y}-01-01") & (close.index < f"{y + 1}-01-01")
            out.append(_window_edge(grid["masks"][cell] & inwin, pct, up, horizon,
                                    direction, key, TRAJ_YEAR_MIN_N,
                                    f"{y}-01-01", f"{y + 1}-01-01", cell=cell))
    return out


def _window_edge(mask: pd.Series, pct: pd.Series, up: pd.Series, horizon: int,
                 direction: int, key: str, min_n: int,
                 w_start: str, w_end: str, cell: str = "") -> dict:
    ok = mask & pct.notna() & up.notna()
    n = int(ok.sum())
    if n < min_n:
        return {"window_start": w_start, "window_end": w_end, "cell": cell,
                "edge_pp": None, "n": n, "p_shift": None, "insufficient": True}
    r = signal_up_rate(pct[ok], up[ok], horizon=horizon, direction=direction,
                        key=key, name=key, tail_q=TAIL_Q, n_boot=N_BOOT)
    return {"window_start": w_start, "window_end": w_end, "cell": cell,
            "edge_pp": round(float(r.edge_pp), 2), "n": int(r.n_signal),
            "p_shift": (None if r.p_shift is None or r.p_shift != r.p_shift
                         else round(float(r.p_shift), 4)),
            "insufficient": False}


def precheck_grid(grid_assign: dict) -> list[str]:
    """互斥完备断言失败原因清单（空列表 = 通过）。"""
    errs = []
    if not grid_assign["mutually_exclusive"]:
        errs.append(f"四格重叠 {grid_assign['overlap_days']} 天")
    if not grid_assign["exhaustive"]:
        errs.append(f"分桶不完备：cells+丢弃={grid_assign['accounted_days']} "
                    f"!= total={grid_assign['total_days']}")
    return errs
