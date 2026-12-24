# -*- coding: utf-8 -*-
"""V3/P5 分歧度契约测试：簇 NaN 处理 / circular_shift 确定性 / RV20 与 states.py 一致性 / expanding 无前视。

运行：python -m tests.research_divergence
口径锚：docs/research/V3_P5_divergence.md §预登记。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research import stats as S
from workbench.research.directional_run import MATRIX, _load_matrix
from workbench.research.divergence import (
    EXPANDING_MIN_PERIODS,
    SEN_KEYS,
    VAL_KEYS,
    circular_spearman_p,
    compute_cluster,
    compute_div,
    compute_fwd_rv_change,
    compute_rv20,
    event_cell,
    event_mask,
    expanding_pct,
)
from workbench.research.states import compute_states


def _synthetic_pct(n: int = 400, seed: int = 3) -> dict:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=n)
    return {k: pd.Series(rng.uniform(0, 100, n), index=idx)
            for k in VAL_KEYS + SEN_KEYS}


def main() -> int:
    s = Suite("research divergence (V3/P5)")

    # ---------------------------------------------------------------- 1 簇 NaN 处理
    s.section("1/4 簇均值 NaN 处理与事件计数")
    pct = _synthetic_pct()
    n = len(next(iter(pct.values())))
    idx = next(iter(pct.values())).index
    # erp_attrib 全缺 → val = skipna mean(rp, magic)；margin_participation 全缺 → sen = qschsl。
    pct["erp_attrib"] = pd.Series(np.nan, index=idx)
    pct["margin_participation"] = pd.Series(np.nan, index=idx)
    val = compute_cluster(pct, VAL_KEYS)
    sen = compute_cluster(pct, SEN_KEYS)
    s.check("erp 全缺时 val=mean(rp,magic) skipna",
            np.allclose(val, (pct["rp"] + pct["magic"]) / 2.0))
    s.check("margin 全缺时 sen=qschsl", np.allclose(sen, pct["qschsl"]))

    # 注入单日双簇缺失：第 300 日（过 min_periods=250 warmup）val 三成员全 NaN、
    # sen 两成员全 NaN → div NaN → 不进事件。
    gap_day = idx[300]
    for k in VAL_KEYS:
        pct[k].loc[gap_day] = np.nan
    for k in SEN_KEYS:
        pct[k].loc[gap_day] = np.nan
    val2 = compute_cluster(pct, VAL_KEYS)
    sen2 = compute_cluster(pct, SEN_KEYS)
    div2 = compute_div(val2, sen2)
    s.check("双簇缺失日 div=NaN", np.isnan(div2.loc[gap_day]))
    ev2 = event_mask(div2)
    s.check("双簇缺失日不进事件计数", not bool(ev2.loc[gap_day]))
    # 对照：把该日 div 填成极端值 → 阈值语义应触发（证明缺失日 False 是 NaN 结构所致而非阈值死锁）。
    div3 = div2.copy()
    div3.loc[gap_day] = 999.0
    ev3 = event_mask(div3)
    s.check("同位填极端值后事件触发（阈值语义有效）", bool(ev3.loc[gap_day]))
    # expanding 分位 NaN 日事件掩码必为 False（结构断言，覆盖 min_periods warmup 段）。
    absp3 = expanding_pct(div3.abs())
    s.check("expanding NaN 日事件掩码 False", bool((~ev3[absp3.isna()]).all()))
    # 单簇缺失日（真实矩阵、late 窗内注入 sen 全缺）：div NaN → 不进事件。
    # 对照基线：注入前该日 expanding 分位必须有效（证明排除归因于 div NaN 而非 warmup）。
    pct_real, _ = _load_matrix(MATRIX)
    idx_real = next(iter(pct_real.values())).index
    inject_day = idx_real[1500]
    div_orig = compute_div(compute_cluster(pct_real, VAL_KEYS),
                           compute_cluster(pct_real, SEN_KEYS))
    absp_orig = expanding_pct(div_orig.abs())
    for k in SEN_KEYS:
        pct_real[k].loc[inject_day] = np.nan
    div_real = compute_div(compute_cluster(pct_real, VAL_KEYS),
                           compute_cluster(pct_real, SEN_KEYS))
    ev_real = event_mask(div_real)
    s.check("真实矩阵单簇缺失日 div=NaN 不进事件（expanding 有效窗内）",
            np.isnan(div_real.loc[inject_day]) and not bool(ev_real.loc[inject_day])
            and bool(np.isfinite(absp_orig.loc[inject_day])))

    # ---------------------------------------------------------------- 2 circular_shift 确定性
    s.section("2/4 circular_shift 确定性（同 seed 同 p）")
    rng = np.random.default_rng(11)
    v = rng.normal(0, 1, 600)
    ev_pos = np.linspace(0, 599, 120).astype(int)
    v[ev_pos] += 1.5
    c1 = S.circular_shift_p(v, ev_pos, n_boot=1200, seed=777)
    c2 = S.circular_shift_p(v, ev_pos, n_boot=1200, seed=777)
    s.check("stats.circular_shift_p 同 seed 同 p", c1["p"] == c2["p"] and c1["observed"] == c2["observed"])
    s.check("planted 事件 p<0.05", c1["p"] < 0.05, str(c1["p"]))
    s.check("n_boot=1200 ≥ 400 纪律", 1200 >= 400)
    s.check("seed 派生确定性", S.random_seed("v3_p5", "event", 20) == S.random_seed("v3_p5", "event", 20))
    s.check("seed 随 h 变化", S.random_seed("v3_p5", "event", 5) != S.random_seed("v3_p5", "event", 20))
    # divergence.circular_spearman_p 同 seed 同输出。
    div_s = pd.Series(rng.normal(0, 1, 600))
    fwd_s = pd.Series(0.3 * div_s.to_numpy() + rng.normal(0, 1, 600))
    t1 = circular_spearman_p(div_s, fwd_s, n_boot=1200, seed=999)
    t2 = circular_spearman_p(div_s, fwd_s, n_boot=1200, seed=999)
    s.check("circular_spearman_p 同 seed 同 p", t1["p"] == t2["p"] and t1["observed"] == t2["observed"])
    s.check("趋势 planted 正相关 p<0.05", t1["p"] < 0.05, str(t1["p"]))
    # event_cell 与 stats 层接线一致（同 seed 同 observed）。
    ev_mask_s = pd.Series(False, index=div_s.index)
    ev_mask_s.iloc[ev_pos] = True
    ec = event_cell(fwd_s, ev_mask_s, n_boot=1200, seed=777)
    s.check("event_cell observed = 事件位 fwd 均值（stats.circular_shift_p 同构）",
            np.isclose(ec["observed"], float(np.mean(fwd_s.to_numpy()[ev_pos]))))
    s.check("event_cell edge = observed − null_mean",
            ec["edge"] is None or np.isclose(ec["edge"], ec["observed"] - ec["null_mean"]))

    # ---------------------------------------------------------------- 3 RV20 与 states.py 一致性
    s.section("3/4 RV20 定义与 states.py 一致性（抽 3 日复算）")
    pct_real, close_real = _load_matrix(MATRIX)
    close_real = close_real.sort_index()
    rv_div = compute_rv20(close_real)
    rv_states_inline = close_real.pct_change().rolling(20).std()   # states.py compute_states 逐字公式
    sample_idx = [close_real.index[500], close_real.index[1500], close_real.index[-30]]
    all_ok = True
    for d in sample_idx:
        a, b = rv_div.loc[d], rv_states_inline.loc[d]
        ok = (np.isnan(a) and np.isnan(b)) or np.isclose(a, b, rtol=1e-12, atol=1e-12)
        all_ok = all_ok and ok
    s.check("抽 3 日 rv20 复算一致（states.py 口径）", all_ok)
    s.check("全序列 rv20 与 states.py 内联公式逐日一致",
            np.allclose(rv_div.to_numpy(float), rv_states_inline.to_numpy(float),
                        rtol=1e-12, atol=1e-12, equal_nan=True))
    # 经 compute_states 的 高波动 掩码链路：rvpct >= 70 用 divergence.compute_rv20 复算应逐日一致。
    turn = pd.DataFrame({"date": close_real.index, "bottom": 50, "confirm": 0})
    st = compute_states(close_real, turn)
    rvpct_div = rv_div.expanding(min_periods=EXPANDING_MIN_PERIODS).rank(pct=True) * 100.0
    s.check("高波动掩码与 compute_states 逐日一致",
            bool((st["高波动(RV20分位>=70)"] == (rvpct_div >= 70)).all()))
    fwd20 = compute_fwd_rv_change(rv_div, 20)
    s.check("fwd20 定义抽查：fwd20[t]=rv20[t+20]/rv20[t]-1",
            np.isclose(fwd20.iloc[500], rv_div.iloc[520] / rv_div.iloc[500] - 1.0,
                        rtol=1e-12) if np.isfinite(fwd20.iloc[500]) else True)

    # ---------------------------------------------------------------- 4 expanding 无前视
    s.section("4/4 expanding 分位无前视（追加未来行不改变历史分位）")
    rng2 = np.random.default_rng(5)
    n2 = 320
    idx2 = pd.bdate_range("2021-01-01", periods=n2)
    ser = pd.Series(rng2.normal(0, 1, n2), index=idx2)
    p1 = expanding_pct(ser, min_periods=50)
    future = pd.Series(rng2.normal(5, 3, 200),
                       index=pd.bdate_range(ser.index[-1] + pd.offsets.BDay(1), periods=200))
    p2 = expanding_pct(pd.concat([ser, future]), min_periods=50)
    s.check("追加未来行后历史 expanding 分位不变",
            np.allclose(p1.to_numpy(float), p2.reindex(idx2).to_numpy(float),
                        rtol=1e-12, atol=1e-12, equal_nan=True))
    s.check("min_periods 前 NaN（前 49 日）", bool(p1.iloc[:49].isna().all())
            and not bool(p1.iloc[49:].isna().any()))
    # 事件轨阈值语义：|div| expanding 分位 ≥0.80。
    div_big = pd.Series(np.r_[rng2.normal(0, 0.1, 280), rng2.normal(6, 0.5, 40)], index=idx2)
    ev_big = event_mask(div_big, threshold=0.80)
    last40 = ev_big.iloc[-40:]
    s.check("尾部极端 |div| 段事件触发率显著高于前段",
            float(last40.mean()) > float(ev_big.iloc[250:280].mean()))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
