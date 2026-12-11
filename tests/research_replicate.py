# -*- coding: utf-8 -*-
"""W11/D8 跨指数复现测试：零网络、合成数据、可复现。

运行：python -m tests.research_replicate

覆盖：
1. survivor_cells：q_cond<0.05 程序化提取（None/≥alpha 不进族）手算；
2. replication_scan ≡ conditional_directional_scan（目标=参考日历时
   逐字段一致——证明复用机器、无第二套口径）；
3. NaN 尾部处理：目标日历提前结束时尾窗被 up.notna() 剔除，
   n_signal 与 favorable_mask 手算一致；
4. apply_replication_fdr：复现族 BH 手算（同号/反号/样本不足 verdict、
   逐目标计数）；
5. 确定性：同输入两次扫描 p_shift 复现。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research.conditional import conditional_directional_scan
from workbench.research.directional import (
    DEFAULT_TAIL_Q,
    favorable_mask,
    forward_up,
)
from workbench.research.replicate import (
    apply_replication_fdr,
    replication_scan,
    survivor_cells,
)


def _dgp(n: int = 800):
    idx = pd.date_range("2018-01-01", periods=n)
    rng = np.random.default_rng(5)
    t = np.zeros(n)
    for i in range(1, n):
        t[i] = 0.7 * t[i - 1] + rng.normal(0, 1)
    r = 0.0005 + 0.03 * t + 0.01 * rng.normal(0, 1, n)
    close = pd.Series(100.0 * np.cumprod(1 + r), index=idx)
    f1 = pd.Series(t + rng.normal(0, 0.4, n), index=idx).rank(pct=True) * 100
    f2 = pd.Series(rng.normal(0, 1, n), index=idx).rank(pct=True) * 100
    states = {"S_up": close > close.rolling(60).mean(),
              "S_dn": close < close.rolling(60).mean()}
    return {"f1": f1, "f2": f2}, close, states, idx


def main() -> int:
    s = Suite("research replicate (synthetic)")

    # ---- 1. survivor_cells 手算 ----
    s.section("1/5 survivor_cells 程序化提取")
    fake_cond = [
        {"state": "A", "key": "f1", "name": "因子1", "horizon": 20,
         "direction": 1, "edge_pp": 24.8, "p_up": 0.78, "q_cond": 0.0,
         "verdict": "条件显著"},
        {"state": "B", "key": "f2", "name": "因子2", "horizon": 60,
         "direction": -1, "edge_pp": 27.7, "p_up": 0.81, "q_cond": 0.045,
         "verdict": "条件显著"},
        {"state": "C", "key": "f1", "name": "因子1", "horizon": 20,
         "direction": 1, "edge_pp": 5.0, "p_up": 0.55, "q_cond": 0.30,
         "verdict": "不显著"},
        {"state": "D", "key": "f2", "name": "因子2", "horizon": 60,
         "direction": -1, "edge_pp": 3.0, "p_up": 0.52, "q_cond": None,
         "verdict": "样本不足"},
    ]
    cells = survivor_cells(fake_cond)
    s.check("q<0.05 两格进族", len(cells) == 2, str(len(cells)))
    c0, c1 = cells
    s.check("格字段手算一致",
            c0["state"] == "A" and c0["key"] == "f1" and c0["horizon"] == 20
            and c0["direction"] == 1 and c0["ref_edge_pp"] == 24.8
            and c0["ref_p_up"] == 0.78 and c0["ref_q"] == 0.0
            and c0["ref_verdict"] == "条件显著", str(c0))
    s.check("第二格（q=0.045）进族",
            c1["state"] == "B" and c1["key"] == "f2"
            and c1["horizon"] == 60 and c1["direction"] == -1, str(c1))

    # ---- 2. 机器复用恒等：replication_scan ≡ conditional_scan ----
    s.section("2/5 replication_scan 与 conditional_scan 恒等")
    pct_map, close, states, idx = _dgp()
    cell = [{"state": "S_up", "key": "f1", "name": "因子1", "horizon": 20,
             "direction": 1, "ref_edge_pp": 10.0, "ref_p_up": 0.6,
             "ref_q": 0.0, "ref_verdict": "条件显著"}]
    rep = replication_scan(pct_map, states, close, idx, cell,
                           names={"f1": "因子1"}, n_boot=200)
    s.check("行数=格数", len(rep) == 1, str(len(rep)))
    scanned = conditional_directional_scan(
        pct_map, close, states, direction_map={"f1": 1},
        names={"f1": "因子1"}, horizons=(20,), n_boot=200)
    ref_row = next(r for r in scanned
                   if r["state"] == "S_up" and r["key"] == "f1"
                   and int(r["horizon"]) == 20)
    r0 = rep[0]
    same = (r0["p_up"] == ref_row["p_up"]
            and r0["edge_pp"] == ref_row["edge_pp"]
            and r0["n_signal"] == ref_row["n_signal"]
            and r0["baseline"] == ref_row["baseline"]
            and r0["p_shift"] == ref_row["p_shift"]
            and r0["direction"] == 1 and r0["horizon"] == 20)
    s.check("逐字段与 conditional_scan 一致（复用机器）", same,
            f"rep={r0['p_up']}/{r0['edge_pp']}/{r0['n_signal']}/"
            f"{r0['p_shift']} vs "
            f"ref={ref_row['p_up']}/{ref_row['edge_pp']}/"
            f"{ref_row['n_signal']}/{ref_row['p_shift']}")
    s.check("参考字段透传",
            r0["ref_edge_pp"] == 10.0 and r0["ref_p_up"] == 0.6
            and r0["ref_q"] == 0.0, str(r0))

    # ---- 3. NaN 尾部剔除 ----
    s.section("3/5 目标日历提前结束 → NaN 尾部剔除")
    trunc = close.iloc[:-100]
    rep_t = replication_scan(pct_map, states, trunc, idx, cell,
                             names={"f1": "因子1"}, n_boot=200)
    rt = rep_t[0]
    s.check("行数保持", len(rep_t) == 1, str(len(rep_t)))
    s.check("n_signal 不增", rt["n_signal"] <= r0["n_signal"],
            f"{rt['n_signal']} vs {r0['n_signal']}")
    up_t = forward_up(trunc.reindex(idx), 20)
    mask = states["S_up"].reindex(idx).fillna(False).astype(bool)
    ok = mask & pct_map["f1"].notna() & up_t.notna()
    fav = favorable_mask(pct_map["f1"][ok], 1, DEFAULT_TAIL_Q)
    n_manual = int(fav.sum())
    s.check("n_signal 与 favorable_mask 手算一致", rt["n_signal"] == n_manual,
            f"{rt['n_signal']} vs {n_manual}")

    # ---- 4. apply_replication_fdr 手算 ----
    s.section("4/5 apply_replication_fdr 复现族 BH 手算")
    fake = [
        {"target": "T", "state": "A", "key": "f1", "horizon": 20,
         "edge_pp": 5.0, "ref_edge_pp": 10.0, "p_shift": 0.01,
         "p_up": 0.6, "n_signal": 30},
        {"target": "T", "state": "B", "key": "f2", "horizon": 60,
         "edge_pp": 3.0, "ref_edge_pp": 8.0, "p_shift": 0.03,
         "p_up": 0.55, "n_signal": 25},
        {"target": "T", "state": "C", "key": "f1", "horizon": 20,
         "edge_pp": -3.0, "ref_edge_pp": 10.0, "p_shift": 0.04,
         "p_up": 0.45, "n_signal": 30},
        {"target": "T", "state": "D", "key": "f2", "horizon": 60,
         "edge_pp": 1.0, "ref_edge_pp": 5.0, "p_shift": 0.50,
         "p_up": 0.51, "n_signal": 40},
        {"target": "U", "state": "E", "key": "f1", "horizon": 20,
         "edge_pp": None, "ref_edge_pp": 10.0, "p_shift": None,
         "p_up": None, "n_signal": 5},
    ]
    fam = apply_replication_fdr(fake)
    # BH(n=4)：p 排序 0.01/0.03/0.04/0.50 →
    # q=[0.04, 0.0533, 0.0533, 0.50]（0.04*4/3=0.0533 单调回填）
    s.check("族 n=4（None 不进族）", fam["n_tests"] == 4,
            str(fam["n_tests"]))
    s.check("raw_sig=3", fam["raw_sig"] == 3, str(fam["raw_sig"]))
    s.check("fdr_sig=1（仅 q=0.04）", fam["fdr_sig"] == 1,
            str(fam["fdr_sig"]))
    s.check("q_min=0.04", fam["q_min"] == 0.04, str(fam["q_min"]))
    s.check("行1 复现（同号+q<0.05）",
            fake[0]["verdict"] == "复现" and fake[0]["q"] == 0.04,
            f"{fake[0]['verdict']} q={fake[0]['q']}")
    s.check("行2 同号raw显著（q=0.0533≥0.05）",
            fake[1]["verdict"] == "同号raw显著"
            and fake[1]["q"] == 0.0533,
            f"{fake[1]['verdict']} q={fake[1]['q']}")
    s.check("行3 显著反转（p<0.05 反号）",
            fake[2]["verdict"] == "显著反转", str(fake[2]["verdict"]))
    s.check("行4 不显著", fake[3]["verdict"] == "不显著",
            str(fake[3]["verdict"]))
    s.check("行5 样本不足", fake[4]["verdict"] == "样本不足",
            str(fake[4]["verdict"]))
    pt = fam["per_target"]
    s.check("逐目标计数手算",
            pt["T"] == {"n": 4, "replicated": 1, "same_sign_raw": 1,
                        "reversed_sig": 1, "not_sig": 1, "low_sample": 0}
            and pt["U"]["n"] == 1 and pt["U"]["low_sample"] == 1,
            str(pt))

    # ---- 5. 确定性 ----
    s.section("5/5 确定性")
    rep2 = replication_scan(pct_map, states, close, idx, cell,
                            names={"f1": "因子1"}, n_boot=200)
    s.check("同输入 p_shift 复现",
            rep2[0]["p_shift"] == r0["p_shift"]
            and rep2[0]["p_up"] == r0["p_up"],
            f"{rep2[0]['p_shift']} vs {r0['p_shift']}")

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
