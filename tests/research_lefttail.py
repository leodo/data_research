# -*- coding: utf-8 -*-
"""V3/P6 左尾不对称测试：零网络、合成+真实数据抽查、可复现。

运行：python -m tests.research_lefttail

覆盖（对齐 docs/research/V3_P6_lefttail.md §预登记）：
1. 尾部阈值定义断言：−5%/+5% 边界日归属统一（闭区间 ≤/≥）、两尾互斥、缺失日剔除；
2. Wilson 单测：stats.wilson_ci 独立手算已知答案 + 边界（k=0 下界截断、n=0 → None）；
3. 状态掩码与 specs/directional_oos_v1 定义一致性：真实数据上逐字复算
   （rvpct>=70 / <30、mom60>0、bottom>=60）+ 边界日翻转抽查；
4. 不对称比公式单测：edge_right=0 → n/a 不除零、正常比值、负值透传；
5. 基准率计算断言：base_state/base_full/edge_state/edge_full 手工核验（合成数据）；
6. 40 格族系完整性 + circular_shift 确定性（同 seed 同结果）+ p_shift 门槛。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.paths import DATA
from workbench.research.lefttail import (
    ALPHA,
    FAMILY_SIZE,
    HORIZON,
    LEFT_THR,
    MIN_SIGNAL_P,
    PREREG_EXPECT,
    RIGHT_THR,
    TAIL_Q,
    attach_asymmetry,
    forward_ret,
    hypothesis_reconciliation,
    lefttail_scan,
    tail_event_masks,
)
from workbench.research.lefttail_run import P6_FACTORS, P6_STATES, _base_rates_full
from workbench.research.states import compute_states
from workbench.research.stats import wilson_ci

MOOD = DATA / "mood_data.json"
MATRIX = DATA / "factor_matrix.csv"


def _load_real():
    m = json.loads(MOOD.read_text(encoding="utf-8"))
    hs = pd.Series({pd.Timestamp(d): float(v) for d, v in m["hs300_close"]}).sort_index()
    turn = pd.DataFrame(m["turning_panel"]["history"])
    df = pd.read_csv(MATRIX, parse_dates=["date"]).set_index("date").sort_index()
    close = df["hs300"].astype(float)
    close = close[close.notna() & (close > 0)]
    pct = {k: df[f"{k}__pct_exp"].astype(float) for k in P6_FACTORS}
    return hs, turn, close, pct


def main() -> int:
    s = Suite("research lefttail (P6)")

    # ---- 1/6 尾部阈值：边界归属统一（闭区间）----
    s.section("1/6 尾部阈值边界归属")
    fwd = pd.Series([-0.051, -0.05, -0.049, 0.049, 0.05, 0.051, np.nan],
                     index=pd.date_range("2024-01-01", periods=7))
    left, right = tail_event_masks(fwd)
    s.check("左尾含 −5% 边界日（闭区间 ≤）", bool(left.iloc[1]))
    s.check("左尾含 −5.1%（更负）", bool(left.iloc[0]))
    s.check("左尾不含 −4.9%", not bool(left.iloc[2]))
    s.check("右尾含 +5% 边界日（闭区间 ≥）", bool(right.iloc[4]))
    s.check("右尾含 +5.1%", bool(right.iloc[5]))
    s.check("右尾不含 +4.9%", not bool(right.iloc[3]))
    s.check("两尾互斥", not bool((left & right).any()))
    s.check("fwd 缺失日两尾均 False", not bool(left.iloc[6]) and not bool(right.iloc[6]))
    s.check("阈值常数=预登记（−5%/+5%）", LEFT_THR == -0.05 and RIGHT_THR == 0.05)

    # ---- 2/6 Wilson 已知答案（独立手算，不复用 stats 公式）----
    s.section("2/6 Wilson 单测已知答案")
    # k=50,n=100,z=1.96：center=(0.5+3.8416/200)/1.038416=0.5（精确），
    # half=1.96*sqrt(0.0025+3.8416/40000)/1.038416≈0.09617 → [0.40383,0.59617]
    lo, hi = wilson_ci(50, 100)
    s.check("wilson_ci(50,100)≈[0.4038,0.5962]",
            lo is not None and hi is not None
            and abs(lo - 0.40383) < 1e-3 and abs(hi - 0.59617) < 1e-3,
            f"[{lo},{hi}]")
    lo0, hi0 = wilson_ci(0, 10)
    s.check("k=0 下界截断为 0", lo0 == 0.0 and hi0 is not None and hi0 > 0, f"[{lo0},{hi0}]")
    s.check("n=0 → (None,None)", wilson_ci(0, 0) == (None, None))
    # lefttail 内部调同一 wilson_ci：rate=k/n 一致性抽查（合成格见 §5）。

    # ---- 3/6 状态掩码与 specs/directional_oos_v1 逐字一致（真实数据）----
    s.section("3/6 状态掩码 specs 一致性（真实数据+边界日抽查）")
    hs, turn, close, pct = _load_real()
    states = compute_states(hs, turn)
    st = {k: v.reindex(close.index).fillna(False).astype(bool) for k, v in states.items()}
    # 长历史独立复算（不经 states.py）：rv20/rvpct/mom60/bottom。
    rv20 = hs.pct_change().rolling(20).std()
    rvpct = rv20.expanding(min_periods=250).rank(pct=True) * 100.0
    mom60 = hs / hs.shift(60) - 1.0
    turn_idx = turn.set_index(pd.to_datetime(turn["date"]))
    bottom = turn_idx["bottom"].reindex(hs.index)
    hi_m = (rvpct >= 70).reindex(close.index).fillna(False)
    lo_m = (rvpct < 30).reindex(close.index).fillna(False)
    up_m = (mom60 > 0).reindex(close.index).fillna(False)
    bt_m = (bottom >= 60).reindex(close.index).fillna(False)
    s.check("高波动掩码==rvpct>=70 逐字", bool((st["高波动(RV20分位>=70)"] == hi_m).all()))
    s.check("低波动掩码==rvpct<30 逐字", bool((st["低波动(RV20分位<30)"] == lo_m).all()))
    s.check("上涨掩码==mom60>0 逐字", bool((st["上涨(60日动量>0)"] == up_m).all()))
    s.check("底部共振>=60 掩码==bottom>=60 逐字", bool((st["底部共振>=60"] == bt_m).all()))
    # 边界日翻转抽查：rvpct 跨 70、bottom 跨 60、mom60 跨 0 的首个翻转日。
    rvpct_c = rvpct.reindex(close.index)
    mom60_c = mom60.reindex(close.index)
    bottom_c = bottom.reindex(close.index)

    def _first_flip(mask: pd.Series) -> pd.Timestamp | None:
        arr = mask.to_numpy()
        for i in range(1, len(arr)):
            if arr[i] and not arr[i - 1]:
                return mask.index[i]
        return None

    d_hi = _first_flip(st["高波动(RV20分位>=70)"])
    ok_hi = d_hi is not None and rvpct_c.loc[d_hi] >= 70 and rvpct_c.shift(1).loc[d_hi] < 70
    s.check("高波动边界日翻转核验（rvpct 跨 70）", ok_hi, str(d_hi))
    d_bt = _first_flip(st["底部共振>=60"])
    ok_bt = d_bt is not None and bottom_c.loc[d_bt] >= 60 and bottom_c.shift(1).loc[d_bt] < 60
    s.check("底部共振边界日翻转核验（bottom 跨 60）", ok_bt, str(d_bt))
    d_up = _first_flip(st["上涨(60日动量>0)"])
    ok_up = d_up is not None and mom60_c.loc[d_up] > 0 and mom60_c.shift(1).loc[d_up] <= 0
    s.check("上涨边界日翻转核验（mom60 跨 0）", ok_up, str(d_up))
    s.check("日历对齐：矩阵日期⊆hs 长历史", bool(close.index.isin(hs.index).all()))
    s.check("预登记状态清单=4 个", len(P6_STATES) == 4 and set(P6_STATES) <= set(states))
    mat_cols = set(pd.read_csv(MATRIX, nrows=1).columns)
    s.check("预登记因子清单=5 个且矩阵列齐全", len(P6_FACTORS) == 5
           and all(f"{k}__pct_exp" in mat_cols for k in P6_FACTORS),
           str([k for k in P6_FACTORS if f"{k}__pct_exp" not in mat_cols]))

    # ---- 4/6 不对称比公式单测 ----
    s.section("4/6 不对称比公式")
    asym_rows = [
        {"state": "S", "key": "a", "tail": "left", "edge_state_pp": 20.0},
        {"state": "S", "key": "a", "tail": "right", "edge_state_pp": 10.0},
        {"state": "S", "key": "b", "tail": "left", "edge_state_pp": 5.0},
        {"state": "S", "key": "b", "tail": "right", "edge_state_pp": 0.0},
        {"state": "S", "key": "c", "tail": "left", "edge_state_pp": -8.0},
        {"state": "S", "key": "c", "tail": "right", "edge_state_pp": -4.0},
    ]
    amap = attach_asymmetry(asym_rows)
    s.check("asym=20/10=2.0", amap[("S", "a")] == 2.0, str(amap[("S", "a")]))
    s.check("edge_right=0 → n/a 不除零", amap[("S", "b")] is None, str(amap[("S", "b")]))
    s.check("负值透传 −8/−4=2.0", abs(amap[("S", "c")] - 2.0) < 1e-9, str(amap[("S", "c")]))
    s.check("asym 回写行字段", asym_rows[0].get("asym") == 2.0
           and asym_rows[2].get("asym") is None)

    # ---- 5/6 基准率与 edge 手工核验（合成数据）----
    s.section("5/6 base_state/base_full/edge 手工核验")
    rng = np.random.default_rng(7)
    n = 300
    idx = pd.date_range("2023-01-02", periods=n, freq="B")
    ret = rng.normal(0.0005, 0.012, n)
    close_s = pd.Series(3000.0 * np.cumprod(1 + ret), index=idx)
    fwd_s = forward_ret(close_s, HORIZON)
    left_s, right_s = tail_event_masks(fwd_s)
    pct_s = pd.Series(rng.random(n) * 100, index=idx)
    mask_s = pd.Series(idx < idx[n // 2], index=idx)
    states_s = {"前半": mask_s}
    rows_s = lefttail_scan({"f1": pct_s}, close_s, states_s,
                           direction_map={"f1": +1}, n_boot=MIN_SIGNAL_P + 5)
    # 手工核验左尾格：ok 子集、上/下尾阈值、rate/base/edge。
    r_left = next(r for r in rows_s if r["tail"] == "left")
    ok = mask_s & pct_s.notna() & fwd_s.notna()
    pct_v, fwd_v = pct_s[ok], fwd_s[ok]
    thr_lo = float(pct_v.quantile(TAIL_Q))
    sig_v = pct_v <= thr_lo  # direction=+1 → 崩盘侧信号 = 下尾
    left_v = fwd_v <= LEFT_THR
    n_signal_man = int(sig_v.sum())
    rate_man = float(left_v[sig_v].mean())
    base_state_man = float(left_v.mean())
    valid_all = fwd_s.notna()
    base_full_man = float(left_s[valid_all].mean())
    s.check("n_signal 手工一致", r_left["n_signal"] == n_signal_man,
           f"{r_left['n_signal']} vs {n_signal_man}")
    s.check("rate 手工一致", abs(r_left["rate"] - round(rate_man, 4)) < 1e-9,
           f"{r_left['rate']} vs {rate_man}")
    s.check("base_state 手工一致", abs(r_left["base_state"] - round(base_state_man, 4)) < 1e-9)
    s.check("edge_state=(rate−base_state)×100 手工一致",
           abs(r_left["edge_state_pp"] - round((rate_man - base_state_man) * 100, 2)) < 0.011)
    s.check("base_full=全样本基础率手工一致",
           abs(r_left["base_full"] - round(base_full_man, 4)) < 1e-9)
    s.check("edge_full=(rate−base_full)×100 手工一致",
           abs(r_left["edge_full_pp"] - round((rate_man - base_full_man) * 100, 2)) < 0.011)
    # _base_rates_full 与 scan 内 base_full 同源一致。
    br = _base_rates_full(close_s)
    s.check("_base_rates_full left 与 scan base_full 一致",
           abs(br["left"] - round(base_full_man, 4)) < 1e-9)

    # ---- 6/6 真实数据 40 格完整性 + 确定性 ----
    s.section("6/6 真实数据族系完整性与确定性")
    direction = {k: (-1 if k in ("dgz", "margin_participation", "qschsl") else 1)
                 for k in P6_FACTORS}
    nb = 400  # 测试用小 n_boot（≥300 保 p_floor 有意义）；生产跑批用 1200。
    r1 = lefttail_scan({k: pct[k] for k in P6_FACTORS}, close,
                        {k: st[k] for k in P6_STATES}, direction_map=direction,
                        n_boot=nb)
    r2 = lefttail_scan({k: pct[k] for k in P6_FACTORS}, close,
                        {k: st[k] for k in P6_STATES}, direction_map=direction,
                        n_boot=nb)
    s.check("格数=40（4 状态×5 因子×2 尾）", len(r1) == FAMILY_SIZE == 40, str(len(r1)))
    s.check("确定性：两次扫描 p_shift 完全一致",
           all(a["p_shift"] == b["p_shift"] for a, b in zip(r1, r2)))
    s.check("确定性：两次扫描 rate/edge 完全一致",
           all(a["rate"] == b["rate"] and a["edge_state_pp"] == b["edge_state_pp"]
               for a, b in zip(r1, r2)))
    need = {"state", "key", "tail", "n_signal", "rate", "base_state", "base_full",
            "edge_state_pp", "edge_full_pp", "p_shift", "q", "insufficient"}
    attach_asymmetry(r1)
    from workbench.research.lefttail import apply_lefttail_fdr
    fdr = apply_lefttail_fdr(r1)
    s.check("行字段完整", all(need <= set(r) for r in r1))
    s.check("q∈[0,1] 或 None", all(r["q"] is None or 0.0 <= r["q"] <= 1.0 for r in r1))
    s.check("族统计与行一致", fdr["n_tests"] + fdr["n_low_sample"] == len(r1),
           str(fdr))
    s.check("raw_sig 计数一致",
           fdr["raw_sig"] == sum(1 for r in r1 if r["p_shift"] is not None
                                 and r["p_shift"] < ALPHA))
    s.check("p_shift 门槛：n_signal<20 → None",
           all(r["p_shift"] is None for r in r1 if r["n_signal"] < MIN_SIGNAL_P))
    s.check("insufficient 标记：n_signal<30",
           all(r["insufficient"] == (r["n_signal"] < 30) for r in r1))
    # 预登记假设分组完整性：4 个点名因子都有预期方向，dgz 无。
    s.check("预登记假设方向覆盖 4 因子", set(PREREG_EXPECT) ==
           {"qschsl", "margin_participation", "rp", "erp_attrib"})
    recon = hypothesis_reconciliation(r1)
    s.check("对账覆盖全部 5 因子", set(recon) == set(P6_FACTORS))
    s.check("dgz 无预登记方向标描述性",
           recon["dgz"]["verdict"] == "无预登记方向（描述性）")

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
