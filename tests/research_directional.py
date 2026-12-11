# -*- coding: utf-8 -*-
"""W9/D1 方向性端点测试：零网络、合成数据、可复现。

运行：python -m tests.research_directional

覆盖：
1. forward_up 标签对齐（末 horizon 日为 NaN）；
2. favorable_mask 方向与尾档计数；
3. signal_up_rate 已知方向回收（全涨尾档 p_up=1、edge>0；全跌尾档 p_up=0）；
4. wilson_ci 边界经 signal_up_rate 正确传导；
5. 中性（随机）因子 edge≈0、平移 p 不显著；
6. directional_scan 跳过 direction=0 的因子；
7. decay_curve 按因子聚合、按 horizon 排序；
8. 循环平移 p 对真实 edge 敏感（合成强信号 p 小）；
9. apply_directional_fdr BH-FDR 多重校正（q 值/sig_fdr/族统计正确，None 不入族）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research.directional import (
    apply_directional_fdr,
    baseline_up_rate,
    decay_curve,
    directional_scan,
    favorable_mask,
    forward_up,
    signal_up_rate,
)
from workbench.research.stats import wilson_ci

NB = 300  # 测试用较小 bootstrap 数，保速度


def main() -> int:
    s = Suite("research directional (synthetic)")

    s.section("1/9 forward_up 标签对齐")
    close = pd.Series([100.0, 101, 102, 103, 104, 105],
                      index=pd.date_range("2020-01-01", periods=6))
    up1 = forward_up(close, 1)
    s.check("h=1 全涨", list(up1[:5]) == [1.0] * 5 and np.isnan(up1.iloc[5]),
            str(list(up1)))
    up2 = forward_up(close, 2)
    s.check("h=2 末两日 NaN", np.isnan(up2.iloc[4]) and np.isnan(up2.iloc[5])
            and list(up2[:4]) == [1.0] * 4, str(list(up2)))
    close_dn = pd.Series([100.0, 99, 98, 97, 96, 95],
                         index=pd.date_range("2020-01-01", periods=6))
    s.check("全跌标签为 0", list(forward_up(close_dn, 1)[:5]) == [0.0] * 5)

    s.section("2/9 favorable_mask 方向与计数")
    pct = pd.Series(np.arange(1.0, 101.0))
    m_hi = favorable_mask(pct, +1, 0.2)
    m_lo = favorable_mask(pct, -1, 0.2)
    s.check("direction>0 取上尾 ~20", int(m_hi.sum()) == 20
            and pct[m_hi].min() >= 80, str(int(m_hi.sum())))
    s.check("direction<0 取下尾 ~20", int(m_lo.sum()) == 20
            and pct[m_lo].max() <= 21, str(int(m_lo.sum())))
    s.check("direction=0 全 False", int(favorable_mask(pct, 0, 0.2).sum()) == 0)

    s.section("3/9 signal_up_rate 已知方向回收")
    n = 200
    idx = pd.date_range("2020-01-01", periods=n)
    pct = pd.Series(np.arange(1.0, n + 1.0), index=idx)   # 与 up/close 同索引
    # 上尾全涨、其余全跌：baseline=0.2，上尾 p_up=1.0 → edge>0 有意义。
    up_mixed = pd.Series(0.0, index=idx)
    up_mixed[favorable_mask(pct, +1, 0.2)] = 1.0
    up_all = pd.Series(1.0, index=idx)
    r_hi = signal_up_rate(pct, up_mixed, horizon=20, direction=+1, key="k",
                          n_boot=NB)
    s.check("全涨尾档 p_up=1", abs(r_hi.p_up - 1.0) < 1e-9, str(r_hi.p_up))
    s.check("edge>0 且 baseline=0.2",
            r_hi.edge_pp > 0 and abs(r_hi.baseline - 0.2) < 1e-9,
            f"{r_hi.edge_pp}/{r_hi.baseline}")
    r_lo = signal_up_rate(pct, up_mixed, horizon=20, direction=-1, key="k",
                          n_boot=NB)
    s.check("全跌尾档(逆向) p_up=0", abs(r_lo.p_up) < 1e-9, str(r_lo.p_up))
    s.check("尾档计数=n*0.2", r_hi.n_signal == 40 and r_lo.n_signal == 40,
            f"{r_hi.n_signal}/{r_lo.n_signal}")

    s.section("4/9 wilson_ci 边界传导")
    s.check("wilson k=0 下界 0", wilson_ci(0, 40)[0] == 0.0)
    s.check("wilson k=n 上界 1", wilson_ci(40, 40)[1] == 1.0)
    s.check("wilson n=0 -> (None,None)", wilson_ci(0, 0) == (None, None))
    r_edge = signal_up_rate(pct, up_all, horizon=20, direction=+1, key="k",
                            n_boot=NB)
    s.check("p_up=1 时 CI 上界 1", r_edge.ci_hi == 1.0, str(r_edge.ci_hi))

    s.section("5/9 中性因子 edge≈0 不显著")
    rng = np.random.default_rng(7)
    up_rand = pd.Series(rng.integers(0, 2, n).astype(float), index=idx)
    base = baseline_up_rate(up_rand)
    r_rand = signal_up_rate(pct, up_rand, horizon=20, direction=+1, key="rand",
                            n_boot=NB)
    s.check("随机因子 baseline≈0.5", abs(base - 0.5) < 0.1, str(base))
    s.check("随机因子 |edge|<8pp", abs(r_rand.edge_pp) < 8.0, str(r_rand.edge_pp))
    s.check("随机因子平移 p 不显著",
            r_rand.p_shift is None or r_rand.p_shift > 0.05,
            str(r_rand.p_shift))

    s.section("6/9 directional_scan 跳过 direction=0")
    f_a = pd.Series(np.arange(1.0, n + 1.0), index=idx)
    f_b = pd.Series(np.arange(1.0, n + 1.0), index=idx)
    close = pd.Series(100.0 * np.cumprod(1 + rng.normal(0.001, 0.01, n)), index=idx)
    rows = directional_scan({"a": f_a, "b": f_b}, close,
                            direction_map={"a": +1, "b": 0},
                            names={"a": "A", "b": "B"},
                            horizons=(5, 20), tail_q=0.2, n_boot=NB)
    keys = {r.key for r in rows}
    s.check("direction=0 被跳过", keys == {"a"}, str(keys))
    s.check("每因子×每horizon一行", len(rows) == 2, str(len(rows)))
    s.check("name 传导", all(r.name == "A" for r in rows))

    s.section("7/9 decay_curve 聚合与排序")
    curve = decay_curve(rows)
    s.check("按 key 聚合", set(curve) == {"a"}, str(set(curve)))
    hs = [c["h"] for c in curve["a"]["curve"]]
    s.check("按 horizon 排序", hs == sorted(hs) and hs == [5, 20], str(hs))

    s.section("8/9 循环平移 p 对真实 edge 敏感")
    # 构造强信号：pct 高尾档必然上涨（趋势 close 与 pct 同向）。
    up_strong = pd.Series(0.0, index=idx)
    mask_strong = favorable_mask(pct, +1, 0.2)
    up_strong[mask_strong] = 1.0
    up_strong[~mask_strong] = (rng.random(n - int(mask_strong.sum())) < 0.45).astype(float)
    r_strong = signal_up_rate(pct, up_strong, horizon=5, direction=+1,
                              key="strong", n_boot=NB)
    s.check("强信号 p_up 高", r_strong.p_up > 0.9, str(r_strong.p_up))
    s.check("强信号平移 p 小", r_strong.p_shift is not None and r_strong.p_shift < 0.05,
            str(r_strong.p_shift))
    s.check("强信号 edge>0", r_strong.edge_pp > 0, str(r_strong.edge_pp))

    s.section("9/9 apply_directional_fdr BH-FDR 校正")
    # 已知 p 集 -> 手算 BH q：p=[.001,.01,.04,.045,.5] n=5
    # q_raw=[.005,.025,.0667,.05625,.5] -> 尾部累积 min -> [.005,.025,.05625,.05625,.5]
    # sig(q<.05)=[T,T,F,F,F]：FDR 杀掉 2 个 raw 显著格（p=.04/.045）。避开 0.05 浮点边界。
    rows_fdr = [
        {"key": "a", "horizon": 1, "p_shift": 0.001, "edge_pp": 5.0},
        {"key": "b", "horizon": 1, "p_shift": 0.01, "edge_pp": 4.0},
        {"key": "c", "horizon": 1, "p_shift": 0.04, "edge_pp": 3.0},
        {"key": "d", "horizon": 1, "p_shift": 0.045, "edge_pp": 2.0},
        {"key": "e", "horizon": 1, "p_shift": 0.5, "edge_pp": 0.5},
        {"key": "f", "horizon": 1, "p_shift": None, "edge_pp": 1.0},
    ]
    stats = apply_directional_fdr(rows_fdr, alpha=0.05)
    s.check("n_tests 排除 None 格", stats["n_tests"] == 5, str(stats["n_tests"]))
    s.check("raw_sig=4 (p<0.05)", stats["raw_sig"] == 4, str(stats["raw_sig"]))
    s.check("fdr_sig=2：FDR 杀掉 2 个 raw 显著格", stats["fdr_sig"] == 2,
            str(stats["fdr_sig"]))
    s.check("q_min=0.005", stats["q_min"] == 0.005, str(stats["q_min"]))
    qs = [r["q"] for r in rows_fdr]
    s.check("q[0]=.005 q[1]=.025 q[4]=.5",
            qs[0] == 0.005 and qs[1] == 0.025 and qs[4] == 0.5, str(qs))
    s.check("c/d 的 q 被 BH 抬到 0.05 以上", qs[2] > 0.05 and qs[3] > 0.05, str(qs))
    s.check("f 的 q=None", qs[5] is None)
    s.check("sig_fdr 标志=[T,T,F,F,F,F]",
            [r["sig_fdr"] for r in rows_fdr]
            == [True, True, False, False, False, False],
            str([r["sig_fdr"] for r in rows_fdr]))
    s.check("BH q 单调（随 p 秩非降）", all(qs[i] <= qs[i + 1] for i in range(4)))
    # 全 null 期望校验：均匀 p 下 raw 显著率 ~alpha（大样本近似）。
    rng2 = np.random.default_rng(11)
    null_rows = [{"key": f"n{i}", "horizon": 1, "p_shift": float(rng2.random()),
                  "edge_pp": 0.0} for i in range(400)]
    null_stats = apply_directional_fdr(null_rows, alpha=0.05)
    s.check("全 null：raw_sig ≈ 5%", abs(null_stats["raw_sig"] / 400 - 0.05) < 0.03,
            str(null_stats["raw_sig"]))
    s.check("全 null：fdr_sig <= raw_sig", null_stats["fdr_sig"] <= null_stats["raw_sig"])

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
