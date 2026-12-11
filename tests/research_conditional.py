# -*- coding: utf-8 -*-
"""W9/D2 条件方向性测试：零网络、合成数据、可复现。

运行：python -m tests.research_conditional

覆盖：
1. compute_states 8 状态掩码：键集、互斥补、手算 mom60/bottom 对齐；
2. conditional_directional_scan：baseline=P(上涨|状态)、edge=状态内尾档增量、
   n_signal/n_valid/state 标签手工核验；
3. apply_conditional_fdr：known-answer q_cond、verdict 分级、None 不入族；
4. apply_joint_fdr：单因子+条件同族 q_joint、最严格口径存活数。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research.conditional import (
    apply_conditional_fdr,
    apply_joint_fdr,
    conditional_directional_scan,
)
from workbench.research.directional import forward_up
from workbench.research.states import STATE_NAMES, compute_states

NB = 200  # 测试用较小 bootstrap 数，保速度


def main() -> int:
    s = Suite("research conditional (synthetic)")
    rng = np.random.default_rng(5)

    # ---- 合成 hs（先涨后跌，制造动量翻转）+ turning_panel ----
    n = 400
    idx = pd.date_range("2019-01-01", periods=n)
    ret = np.concatenate([np.full(200, 0.004), np.full(100, -0.003),
                          np.full(100, 0.002)]) + rng.normal(0, 0.004, n)
    hs = pd.Series(100.0 * np.cumprod(1 + ret), index=idx)
    bottom = np.concatenate([np.full(150, 80.0), np.full(150, 20.0),
                             np.full(100, 70.0)])
    confirm = np.concatenate([np.full(120, 2), np.full(150, 0), np.full(130, 1)])
    turn = pd.DataFrame({"date": idx, "bottom": bottom, "confirm": confirm})

    s.section("1/4 compute_states 8 状态掩码")
    states = compute_states(hs, turn)
    s.check("键集=STATE_NAMES", set(states) == set(STATE_NAMES), str(set(states)))
    mom60 = hs / hs.shift(60) - 1
    valid_mom = mom60.notna()
    up_m, dn_m = states["上涨(60日动量>0)"], states["下跌(60日动量<=0)"]
    # 动量有效日：上涨/下跌互斥且必居其一（无效日两掩码均 False）。
    s.check("上涨/下跌在 mom60 有效日互补",
            bool(((up_m | dn_m) | ~valid_mom).all())
            and bool((up_m & dn_m).sum() == 0))
    # 手算对齐：上涨掩码 == (mom60>0)。
    s.check("上涨掩码==手算 mom60>0",
            bool((up_m.reindex(idx) == (mom60 > 0)).all()))
    # 底部共振补集 + 手算对齐。
    btm = turn.set_index("date")["bottom"].reindex(idx)
    s.check("底部共振>=60 手算对齐",
            bool((states["底部共振>=60"].reindex(idx) == (btm >= 60)).all()))
    s.check("底部共振<60 手算对齐",
            bool((states["底部共振<60"].reindex(idx) == (btm < 60)).all()))
    cfm = turn.set_index("date")["confirm"].reindex(idx)
    s.check("confirm>=1/=0 互补且手算对齐",
            bool((states["confirm>=1"].reindex(idx) == (cfm >= 1)).all())
            and bool((states["confirm=0"].reindex(idx) == (cfm == 0)).all()))
    # 高/低波动：rvpct 需 expanding(250) warmup，仅尾部有定义；验证子集关系。
    rv20 = hs.pct_change().rolling(20).std()
    rvpct = rv20.expanding(min_periods=250).rank(pct=True) * 100
    hv = rvpct.notna()
    s.check("高波动⊆ rvpct 有效日",
            bool((states["高波动(RV20分位>=70)"] & ~rvpct.notna()).sum() == 0))
    s.check("高/低波动互斥",
            bool((states["高波动(RV20分位>=70)"] & states["低波动(RV20分位<30)"]).sum() == 0))

    # ---- 合成条件扫描：手工核验 baseline/edge ----
    close = pd.Series(100.0 * np.cumprod(1 + rng.normal(0.001, 0.01, NB)), index=idx[:NB])
    pct = pd.Series(rng.random(NB) * 100, index=idx[:NB])
    states2 = {
        "前半": pd.Series(idx[:NB] < idx[NB // 2], index=idx[:NB]),
        "后半": pd.Series(idx[:NB] >= idx[NB // 2], index=idx[:NB]),
    }
    s.section("2/4 conditional_directional_scan 手工核验")
    rows = conditional_directional_scan(
        {"f1": pct}, close, states2, direction_map={"f1": +1},
        names={"f1": "F1"}, horizons=(20,), tail_q=0.2, n_boot=NB)
    s.check("行数=状态数×因子数×horizon数", len(rows) == 2, str(len(rows)))
    up = forward_up(close, 20)
    ok_all = True
    for r in rows:
        mask = states2[r["state"]].reindex(close.index).fillna(False)
        ok = mask & pct.notna() & up.notna()
        up_s, pct_s = up[ok], pct[ok]
        b_man = float(up_s.mean())
        thr = float(pct_s.quantile(0.8))
        tail = pct_s >= thr
        pu_man = float(up_s[tail].mean())
        if not (abs(r["baseline"] - b_man) < 1e-9
                and abs(r["p_up"] - pu_man) < 1e-9
                and abs(r["edge_pp"] - (pu_man - b_man) * 100) < 1e-6
                and r["n_signal"] == int(tail.sum())
                and r["n_valid"] == int(ok.sum())):
            ok_all = False
    s.check("baseline=P(up|状态) 且 edge=尾档增量（手工核验）", ok_all)
    s.check("state 标签传导", {r["state"] for r in rows} == {"前半", "后半"})

    # ---- 条件族 FDR：known-answer ----
    s.section("3/4 apply_conditional_fdr known-answer")
    # p=[.001,.01,.04,.045,.5] -> q=[.005,.025,.056,.056,.5]；sig=[T,T,F,F,F]
    fdr_rows = [
        {"state": "S", "key": "a", "horizon": 20, "direction": 1, "p_shift": 0.001,
         "edge_pp": 8.0},
        {"state": "S", "key": "b", "horizon": 20, "direction": 1, "p_shift": 0.01,
         "edge_pp": 6.0},
        {"state": "S", "key": "c", "horizon": 20, "direction": 1, "p_shift": 0.04,
         "edge_pp": 5.5},
        {"state": "S", "key": "d", "horizon": 20, "direction": 1, "p_shift": 0.045,
         "edge_pp": 5.2},
        {"state": "S", "key": "e", "horizon": 20, "direction": 1, "p_shift": 0.5,
         "edge_pp": 1.0},
        {"state": "S", "key": "f", "horizon": 20, "direction": 1, "p_shift": None,
         "edge_pp": 2.0},
    ]
    st = apply_conditional_fdr(fdr_rows, alpha=0.05)
    s.check("n_tests=5（None 不入族）", st["n_tests"] == 5, str(st["n_tests"]))
    s.check("raw_sig=4", st["raw_sig"] == 4, str(st["raw_sig"]))
    s.check("fdr_sig=2", st["fdr_sig"] == 2, str(st["fdr_sig"]))
    s.check("q_min=0.005", st["q_min"] == 0.005, str(st["q_min"]))
    qs = [r["q_cond"] for r in fdr_rows]
    s.check("q_cond=[.005,.025,>0.05,>0.05,.5,None]",
            qs[0] == 0.005 and qs[1] == 0.025 and qs[2] > 0.05
            and qs[3] > 0.05 and qs[4] == 0.5 and qs[5] is None, str(qs))
    s.check("verdict：存活且 edge>=5 → 条件显著",
            fdr_rows[0]["verdict"] == "条件显著" and fdr_rows[1]["verdict"] == "条件显著",
            str([r["verdict"] for r in fdr_rows]))
    s.check("verdict：None → 样本不足", fdr_rows[5]["verdict"] == "样本不足",
            fdr_rows[5]["verdict"])
    s.check("verdict：不显著", fdr_rows[4]["verdict"] == "不显著", fdr_rows[4]["verdict"])
    # 反向显著：sig 但 edge<0 → 显著但反向
    rev = [{"state": "S", "key": "x", "horizon": 20, "direction": 1, "p_shift": 0.001,
            "edge_pp": -7.0}]
    apply_conditional_fdr(rev, alpha=0.05)
    s.check("verdict：edge<0 显著 → 显著但反向", rev[0]["verdict"] == "显著但反向",
            rev[0]["verdict"])

    # ---- 联合 FDR ----
    s.section("4/4 apply_joint_fdr 单因子+条件同族")
    j_rows = [
        {"state": "S", "key": "a", "horizon": 20, "direction": 1, "p_shift": 0.001,
         "edge_pp": 8.0},
        {"state": "S", "key": "b", "horizon": 20, "direction": 1, "p_shift": 0.2,
         "edge_pp": 3.0},
    ]
    single_ps = [0.5, 0.4, 0.3]  # 单因子族（均不显著）
    sj = apply_joint_fdr(j_rows, single_ps, alpha=0.05)
    s.check("n_single=3 n_cond=2", sj["n_single"] == 3 and sj["n_cond"] == 2, str(sj))
    s.check("n_tests=5", sj["n_tests"] == 5, str(sj["n_tests"]))
    # 联合族里 a 的 p=0.001 仍最小；b 的 p=0.2 被 5 格族抬高。
    s.check("a 的 q_joint < b 的 q_joint", j_rows[0]["q_joint"] < j_rows[1]["q_joint"],
            str([r["q_joint"] for r in j_rows]))
    s.check("q_joint 写入且 sig 标志存在",
            all(r.get("q_joint") is not None for r in j_rows)
            and all("sig_fdr_joint" in r for r in j_rows))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
