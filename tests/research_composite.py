# -*- coding: utf-8 -*-
"""W9/D3 合成评分测试：零网络、合成数据、可复现。

运行：python -m tests.research_composite

覆盖：
1. signed_favor：方向调整有符号分位正确（多=高分位正、空=低分位正）；
2. cluster_scores：簇内成员有符号分位均值（手算核验）；
3. composite_vote / composite_factor_equal：投票与等权合成手算核验；
4. composite_pup：P(上涨|共振尾档) 手算核验（baseline=P(up)、edge=尾档增量、
   n_signal=尾档数）；
5. 真信号合成 edge>0 vs 纯噪声合成 edge≈0（组合有效性可检测）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research.composite import (
    cluster_scores,
    composite_factor_equal,
    composite_pup,
    composite_vote,
    signed_favor,
)
from workbench.research.directional import forward_up


def main() -> int:
    s = Suite("research composite (synthetic)")
    rng = np.random.default_rng(17)

    # ---- 1. signed_favor ----
    s.section("1/5 signed_favor 方向调整")
    idx = pd.date_range("2020-01-01", periods=5)
    pct = pd.Series([10.0, 50.0, 90.0, 30.0, 70.0], index=idx)
    sf_up = signed_favor(pct, +1)   # 多：(pct-50)/50
    sf_dn = signed_favor(pct, -1)   # 空：(50-pct)/50
    exp_up = np.array([(v - 50) / 50 for v in pct])
    exp_dn = np.array([(50 - v) / 50 for v in pct])
    s.check("多头有符号分位手算", np.allclose(sf_up.to_numpy(), exp_up))
    s.check("空头有符号分位手算", np.allclose(sf_dn.to_numpy(), exp_dn))
    s.check("高分位+多头>0、+空头<0", sf_up.iloc[2] > 0 and sf_dn.iloc[2] < 0)
    s.check("低分位+空头>0", sf_dn.iloc[0] > 0)

    # ---- 合成数据：真信号 + 噪声 ----
    n = 300
    idx = pd.date_range("2019-01-01", periods=n)
    ret = np.zeros(n)
    for t in range(1, n):
        ret[t] = 0.85 * ret[t - 1] + rng.normal(0.0005, 0.01)
    close = pd.Series(100.0 * np.cumprod(1 + ret), index=idx)
    up10 = forward_up(close, 10)
    # 真因子：与未来 10 日收益相关（强动量）。
    real1 = (close / close.shift(10) - 1.0) * 100
    real2 = real1 + rng.normal(0, 2, n)
    # 转分位（模拟 pct_exp）。
    def to_pct(x):
        return pd.Series(x, index=idx).rank(pct=True) * 100
    real1p, real2p = to_pct(real1), to_pct(real2)
    noise1p = pd.Series(rng.random(n) * 100, index=idx)
    noise2p = pd.Series(rng.random(n) * 100, index=idx)
    factor_pct = {"real1": real1p, "real2": real2p,
                  "noise1": noise1p, "noise2": noise2p}
    directions = {"real1": +1, "real2": +1, "noise1": +1, "noise2": +1}
    name2key = {"R1": "real1", "R2": "real2", "N1": "noise1", "N2": "noise2"}
    clusters = [{"members": ["R1", "R2"]}, {"members": ["N1", "N2"]}]

    # ---- 2. cluster_scores ----
    s.section("2/5 cluster_scores 簇内均值")
    cs = cluster_scores(factor_pct, directions, clusters, name2key)
    s.check("簇键=C0/C1", set(cs) == {"C0", "C1"}, str(set(cs)))
    # 手算 C0 = mean(signed_favor(real1,+1), signed_favor(real2,+1))。
    c0_manual = (signed_favor(real1p, 1) + signed_favor(real2p, 1)) / 2
    diff = (cs["C0"] - c0_manual).abs()
    s.check("C0 手算核验（成员有符号分位均值）",
            bool((diff.dropna() < 1e-9).all()), str(diff.max()))

    # ---- 3. vote / factor_equal ----
    s.section("3/5 vote / factor_equal 手算")
    vote = composite_vote(factor_pct, directions)
    v_manual = sum(directions[k] * np.sign(factor_pct[k] - 50.0)
                   for k in directions) / 4
    s.check("vote 手算核验", bool((vote.dropna() - v_manual.dropna()).abs().max() < 1e-9))
    fe = composite_factor_equal(factor_pct, directions)
    fe_manual = sum(signed_favor(factor_pct[k], directions[k])
                    for k in directions) / 4
    s.check("factor_equal 手算核验",
            bool((fe.dropna() - fe_manual.dropna()).abs().max() < 1e-9))

    # ---- 4. composite_pup 手算 ----
    s.section("4/5 composite_pup 手算核验")
    comp = (cs["C0"] + cs["C1"]) / 2  # cluster_equal 等价
    row = composite_pup(comp, up10, horizon=10, key="test_comp", tail_q=0.2,
                        n_boot=50)
    d = row.__dict__ if not isinstance(row, dict) else row
    # 手算：comp 转分位 → 顶尾 20% → P(up) vs baseline。
    comp_pct = comp.rank(pct=True) * 100
    ok = comp_pct.notna() & up10.notna()
    cp, uv = comp_pct[ok], up10[ok]
    thr = float(cp.quantile(0.8))
    tail = cp >= thr
    p_up_man = float(uv[tail].mean())
    base_man = float(uv.mean())
    s.check("baseline=P(上涨) 手算", abs(row.baseline - base_man) < 1e-9,
            f"{row.baseline} vs {base_man}")
    s.check("p_up 手算", abs(row.p_up - p_up_man) < 1e-9,
            f"{row.p_up} vs {p_up_man}")
    s.check("edge_pp 手算", abs(row.edge_pp - (p_up_man - base_man) * 100) < 1e-6,
            f"{row.edge_pp}")
    s.check("n_signal=尾档数", row.n_signal == int(tail.sum()),
            f"{row.n_signal} vs {int(tail.sum())}")

    # ---- 5. 真信号 vs 噪声（噪声多种子平均，稳健）----
    s.section("5/5 真信号合成 edge>0 vs 噪声≈0（多种子平均）")
    real_comp = (signed_favor(real1p, 1) + signed_favor(real2p, 1)) / 2
    rr = composite_pup(real_comp, up10, horizon=10, key="real", tail_q=0.2,
                       n_boot=50)
    s.check("真信号合成 edge>0", rr.edge_pp > 0, str(rr.edge_pp))
    s.check("真信号合成 p_up>0.5", rr.p_up > 0.5, str(rr.p_up))
    # 噪声合成：8 个种子的平均 edge 应 ≈0（单种子方差大，平均后收敛）。
    noise_edges = []
    for sd in range(8):
        r2 = np.random.default_rng(100 + sd)
        n1 = pd.Series(r2.random(n) * 100, index=idx)
        n2 = pd.Series(r2.random(n) * 100, index=idx)
        nc = (signed_favor(n1, 1) + signed_favor(n2, 1)) / 2
        rn = composite_pup(nc, up10, horizon=10, key="noise", tail_q=0.2,
                           n_boot=30)
        noise_edges.append(rn.edge_pp)
    mean_noise = float(np.mean(noise_edges))
    s.check("噪声合成平均 edge≈0（|mean|<5pp）", abs(mean_noise) < 5,
            f"mean={mean_noise:.2f} edges={[round(e,1) for e in noise_edges]}")
    s.check("真信号 edge > 噪声平均 edge", rr.edge_pp > mean_noise,
            f"{rr.edge_pp:.2f} vs {mean_noise:.2f}")

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
