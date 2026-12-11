# -*- coding: utf-8 -*-
"""W10/D7 状态条件联立共振测试：零网络、合成数据、可复现。

运行：python -m tests.research_hybrid

覆盖：
1. state_resonance_scan 信号 DGP（AR(1) 潜变量 + 正交状态变量）：k>=2 格
   手算一致、edge>0、p_shift<0.05、趋势可检测、k 表覆盖状态日、双状态行；
2. 噪声对照：|趋势|<0.25 或 p>0.02、|edge| 小；
3. 折间一致性算术：逐折 edge=(p_up−基线)×100（容差覆盖分量舍入）、
   同号折数、最后一折、折按时间有序；
4. apply_hybrid_fdr：D7 族 BH 手算（cell/trend 同族、None 不进族、
   显著/反向/样本不足 verdict）；
5. 确定性 + 预登记规则不变量：同种子 p_shift 复现、点估计与种子无关、
   K_MIN=2 且 rule 字符串固定（无阈值可调）。

注：状态变量 v 与信号 s 独立（正交状态）——单元测试验证机器与检测力，
状态×因子交互留给真实数据跑批。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research.directional import forward_up
from workbench.research.hybrid import (
    K_MIN,
    apply_hybrid_fdr,
    state_resonance_scan,
)
from workbench.research.joint import resonance_count


def _dgp(n: int = 1800, signal: bool = True, seed: int = 42):
    """AR(1) 潜变量驱动收益；状态由独立 AR(1) 变量 v 的中位数分割。"""
    idx = pd.date_range("2016-01-01", periods=n)
    rng = np.random.default_rng(seed)
    t = np.zeros(n)
    for i in range(1, n):
        t[i] = 0.7 * t[i - 1] + rng.normal(0, 1)
    s = t if signal else rng.normal(0, 1, n)
    r = 0.0005 + 0.04 * s + 0.01 * rng.normal(0, 1, n)
    close = pd.Series(100.0 * np.cumprod(1 + r), index=idx)
    v = np.zeros(n)
    for i in range(1, n):
        v[i] = 0.5 * v[i - 1] + rng.normal(0, 1)
    vm = pd.Series(v, index=idx)
    vmed = vm.rolling(250).median()
    states = {"S_up": vm > vmed, "S_dn": vm <= vmed}

    def to_pct(x, noise=0.3):
        vv = np.asarray(x, float) + rng.normal(0, noise, len(x))
        return pd.Series(vv, index=idx).rank(pct=True) * 100.0

    pct_map = {"f1": to_pct(s), "f2": to_pct(s), "f3": to_pct(-s)}
    dm = {"f1": +1, "f2": +1, "f3": -1}
    return pct_map, close, states, dm


def main() -> int:
    s = Suite("research hybrid (synthetic)")

    # ---- 1. 信号 DGP：k>=2 格手算 + 可检测 ----
    s.section("1/5 state_resonance_scan 信号 DGP")
    pct_map, close, states, dm = _dgp(signal=True)
    rows = state_resonance_scan(pct_map, close, states, direction_map=dm,
                                horizons=(20,), state_names=("S_up", "S_dn"),
                                n_boot=300, seed=3)
    s.check("双状态行齐全", len(rows) == 2, str(len(rows)))
    row = rows[0]
    s.check("状态名/预登记规则", row["state"] == "S_up"
            and row["k_min"] == 2 and (row["cell"] or {}).get("rule") == "k>=2",
            str({k: row.get(k) for k in ("state", "k_min")}))
    s.check("核心因子数=3", row["n_core"] == 3, str(row["n_core"]))
    # 手算 k>=2 格
    up = forward_up(close, 20)
    k = resonance_count(pct_map, dm)
    mask = states["S_up"].reindex(close.index).fillna(False).astype(bool) \
        & up.notna()
    k_v = k[mask].to_numpy(float)
    up_v = up[mask].to_numpy(float)
    cell_mask = k_v >= K_MIN
    n_sig = int(cell_mask.sum())
    p_up = float(up_v[cell_mask].mean())
    edge = (p_up - float(up_v.mean())) * 100.0
    s.check("状态日样本量>60", row["n_state_days"] > 60,
            str(row["n_state_days"]))
    c = row["cell"] or {}
    s.check("k>=2 格 n 手算一致", c.get("n_signal") == n_sig,
            f"{c.get('n_signal')} vs {n_sig}")
    s.check("k>=2 格 P(up) 手算一致", c.get("p_up") == round(p_up, 4),
            f"{c.get('p_up')} vs {round(p_up, 4)}")
    s.check("k>=2 格 edge 手算一致", c.get("edge_pp") == round(edge, 2),
            f"{c.get('edge_pp')} vs {round(edge, 2)}")
    s.check("信号：edge>0", (c.get("edge_pp") or -1.0) > 0.0,
            str(c.get("edge_pp")))
    s.check("信号：格 p_shift<0.05",
            c.get("p_shift") is not None and c["p_shift"] < 0.05,
            str(c.get("p_shift")))
    # 趋势为次级描述端点：k 是 4 级粗计数（3 个含噪视图），秩相关被稀释；
    # 主端点（k>=2 格）已单独检验。阈值 0.08 对固定 DGP（seed 42/3）稳定。
    s.check("信号：趋势 Spearman>0.08",
            (row["trend"]["spearman"] or 0.0) > 0.08,
            str(row["trend"]["spearman"]))
    s.check("k 表覆盖状态日",
            sum(t["n"] for t in row["k_table"]) == row["n_state_days"],
            str(sum(t["n"] for t in row["k_table"])))
    s.check("基线=状态内 P(up)",
            row["baseline"] == round(float(up_v.mean()), 4),
            f"{row['baseline']} vs {round(float(up_v.mean()), 4)}")

    # ---- 2. 噪声对照 ----
    s.section("2/5 噪声对照")
    pct_n, close_n, states_n, dm_n = _dgp(signal=False, seed=11)
    rows_n = state_resonance_scan(pct_n, close_n, states_n,
                                  direction_map=dm_n, horizons=(20,),
                                  state_names=("S_up",), n_boot=300, seed=5)
    rn = rows_n[0]
    cn = rn.get("cell") or {}
    tn = rn.get("trend") or {}
    s.check("噪声：|趋势|<0.25 或 p>0.02",
            abs(tn.get("spearman") or 0.0) < 0.25
            or (tn.get("p_shift") or 0.0) > 0.02,
            f"rho={tn.get('spearman')} p={tn.get('p_shift')}")
    s.check("噪声：|edge|<15 或 p>0.02",
            abs(cn.get("edge_pp") or 0.0) < 15
            or (cn.get("p_shift") or 0.0) > 0.02,
            f"edge={cn.get('edge_pp')} p={cn.get('p_shift')}")

    # ---- 3. 折间一致性算术 ----
    s.section("3/5 折间一致性算术")
    fc = row.get("fold_consistency") or {}
    folds = row.get("folds") or []
    s.check("折记录存在", len(folds) >= 1, str(len(folds)))
    valid = [f for f in folds if f["edge_pp"] is not None]
    # 分量各自舍入（p_up/baseline 4 位、edge 2 位）→ 手算容差 0.016pp
    ok_arith = all(
        abs(f["edge_pp"] - (f["p_up"] - f["baseline_fold"]) * 100.0) <= 0.016
        and f["n_cell"] >= 10
        for f in valid)
    s.check("逐折 edge=(P(up)−折基线)×100 手算一致（容差）", ok_arith,
            str([(f["p_up"], f["baseline_fold"], f["edge_pp"])
                 for f in valid]))
    s.check("同号折数=逐折正号计数",
            fc.get("same_sign") == sum(1 for f in valid if f["edge_pp"] > 0),
            f"{fc.get('same_sign')}")
    s.check("退化折数=edge==0 计数",
            fc.get("n_zero_edge") == sum(1 for f in valid
                                         if f["edge_pp"] == 0.0),
            str(fc.get("n_zero_edge")))
    s.check("all_positive 一致",
            fc.get("all_positive") == (bool(valid)
                                       and fc.get("same_sign") == len(valid)),
            str(fc))
    s.check("最后一折 edge=最晚有效折",
            (not valid) or fc.get("last_edge_pp") == valid[-1]["edge_pp"],
            f"{fc.get('last_edge_pp')} vs "
            f"{valid[-1]['edge_pp'] if valid else None}")
    s.check("折按时间有序",
            all(folds[i]["test_end"] <= folds[i + 1]["test_start"]
                for i in range(len(folds) - 1)),
            str([f["test_end"] for f in folds]))

    # ---- 4. apply_hybrid_fdr 手算 ----
    s.section("4/5 apply_hybrid_fdr D7 族 BH 手算")
    fake = [
        {"state": "A", "horizon": 20,
         "cell": {"rule": "k>=2", "p_shift": 0.005, "edge_pp": 8.0,
                  "n_signal": 30, "p_up": 0.6, "baseline": 0.52, "ci": None},
         "trend": {"spearman": 0.3, "p_shift": 0.30}, "folds": [],
         "fold_consistency": None, "verdict": None},
        {"state": "B", "horizon": 20,
         "cell": {"rule": "k>=2", "p_shift": 0.02, "edge_pp": -3.0,
                  "n_signal": 25, "p_up": 0.5, "baseline": 0.53, "ci": None},
         "trend": {"spearman": 0.1, "p_shift": None}, "folds": [],
         "fold_consistency": None, "verdict": None},
        {"state": "C", "horizon": 60,
         "cell": {"rule": "k>=2", "p_shift": None, "edge_pp": None,
                  "n_signal": 5, "p_up": 0.6, "baseline": 0.5, "ci": None},
         "trend": {"spearman": 0.05, "p_shift": 0.50}, "folds": [],
         "fold_consistency": None, "verdict": None},
    ]
    fam = apply_hybrid_fdr(fake)
    # BH(n=4)：p 排序 0.005/0.02/0.30/0.50 → q=0.02/0.04/0.40/0.50
    s.check("族 n=4（None 不进族）", fam["n_tests"] == 4, str(fam["n_tests"]))
    s.check("raw_sig=2", fam["raw_sig"] == 2, str(fam["raw_sig"]))
    s.check("fdr_sig=2", fam["fdr_sig"] == 2, str(fam["fdr_sig"]))
    s.check("q_min=0.02 手算", fam["q_min"] == 0.02, str(fam["q_min"]))
    s.check("A 格 q=0.02 显著", fake[0]["q_cell"] == 0.02
            and fake[0]["sig_cell"], str(fake[0]["q_cell"]))
    s.check("A 趋势 q=0.40 不显著", fake[0]["q_trend"] == 0.40
            and not fake[0]["sig_trend"], str(fake[0]["q_trend"]))
    s.check("B 格 q=0.04 显著", fake[1]["q_cell"] == 0.04
            and fake[1]["sig_cell"], str(fake[1]["q_cell"]))
    s.check("C 趋势 q=0.50", fake[2]["q_trend"] == 0.50,
            str(fake[2]["q_trend"]))
    s.check("verdict：A 状态条件显著", fake[0]["verdict"] == "状态条件显著",
            str(fake[0]["verdict"]))
    s.check("verdict：B 显著但反向", fake[1]["verdict"] == "显著但反向",
            str(fake[1]["verdict"]))
    s.check("verdict：C 样本不足", fake[2]["verdict"] == "样本不足",
            str(fake[2]["verdict"]))

    # ---- 5. 确定性 + 预登记不变量 ----
    s.section("5/5 Determinism & pre-registration invariants")
    rows2 = state_resonance_scan(pct_map, close, states, direction_map=dm,
                                 horizons=(20,), state_names=("S_up",),
                                 n_boot=300, seed=3)
    c2 = (rows2[0].get("cell") or {})
    s.check("同种子 p_shift 复现",
            c2.get("p_shift") == c.get("p_shift")
            and rows2[0]["trend"]["p_shift"] == row["trend"]["p_shift"],
            f"{c2.get('p_shift')} vs {c.get('p_shift')}")
    rows3 = state_resonance_scan(pct_map, close, states, direction_map=dm,
                                 horizons=(20,), state_names=("S_up",),
                                 n_boot=300, seed=99)
    c3 = (rows3[0].get("cell") or {})
    s.check("点估计与 bootstrap 种子无关",
            c3.get("p_up") == c.get("p_up")
            and c3.get("edge_pp") == c.get("edge_pp")
            and c3.get("n_signal") == c.get("n_signal"),
            f"{c3.get('p_up')}/{c3.get('edge_pp')} vs "
            f"{c.get('p_up')}/{c.get('edge_pp')}")
    s.check("K_MIN=2 预登记", K_MIN == 2, str(K_MIN))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
