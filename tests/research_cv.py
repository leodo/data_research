# -*- coding: utf-8 -*-
"""W9/D4 验证方法测试：零网络、合成数据、可复现。

运行：python -m tests.research_cv

覆盖：
1. purged_splits：训练标签窗与测试窗不重叠 + embargo 间隙（逐折核验）；
2. edge_stats：与手算 / favorable_mask 尾档逻辑一致；
3. walkforward_validate：纯噪声的 in-sample 胜者 OOS 衰减到 ~0（泄漏/选择偏差可检测）；
   动量真信号的 OOS edge > 0；
4. brier_score / reliability_table：完美预测=0、常数 0.5=0.25、分箱边界；
5. deflate_hit_rate：弱 edge（t<3）向 0.5 收缩。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research.cv import (
    brier_score,
    deflate_hit_rate,
    edge_stats,
    purged_splits,
    reliability_table,
    walkforward_validate,
)
from workbench.research.directional import forward_up


def _mk_close(n, rng, momentum=0.0):
    ret = np.zeros(n)
    for t in range(1, n):
        ret[t] = momentum * ret[t - 1] + rng.normal(0.0005, 0.01)
    return pd.Series(100.0 * np.cumprod(1 + ret),
                     index=pd.date_range("2015-01-01", periods=n))


def main() -> int:
    s = Suite("research cv (synthetic)")
    rng = np.random.default_rng(11)

    # ---- 1. purged_splits：不重叠 + embargo ----
    s.section("1/5 purged_splits purging/embargo")
    n, h, emb, ts, step = 800, 20, 5, 200, 200
    splits = purged_splits(n, h, embargo=emb, min_train=100, test_size=ts,
                           step=step, oos_frac=0.4)
    s.check("产生折", len(splits) >= 1, str(len(splits)))
    ok_purge = True
    for tr, te in splits:
        # 训练标签窗 [p, p+h] 须止于测试窗前，且留 embargo。
        last_train_label_end = int(tr.max()) + h
        if not (last_train_label_end + emb <= int(te.min())):
            ok_purge = False
        if not (tr.max() < te.min()):
            ok_purge = False
    s.check("逐折：训练标签窗+embargo ≤ 测试窗起点（无重叠）", ok_purge)
    # 对照：无 purging 的朴素划分会把 [ts-h, ts) 的训练样本留下。
    naive_leak = any(int(tr.max()) + h > int(te.min()) - emb - 1
                     for tr, te in splits)
    s.check("purged 后无边界泄漏", not naive_leak)

    # ---- 2. edge_stats 手算 ----
    s.section("2/5 edge_stats 手算核验")
    p = np.array([10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0])
    u = np.array([0, 0, 0, 0, 1, 1, 1, 1, 1, 1], float)  # 高 pct → 涨
    # direction>0 上尾 20%：thr=q(0.8)=82 → mask={90,100} → p_up=1.0
    pu, base, edge, ns, nv = edge_stats(p, u, +1, tail_q=0.2)
    s.check("多头 edge 手算", ns == 2 and nv == 10 and abs(pu - 1.0) < 1e-9
            and abs(base - 0.6) < 1e-9 and abs(edge - 40.0) < 1e-9,
            f"ns={ns} base={base} edge={edge}")
    # direction<0 下尾 20%：thr=q(0.2)=28 → mask={10,20} → p_up=0
    pu2, base2, edge2, ns2, _ = edge_stats(p, u, -1, tail_q=0.2)
    s.check("空头 edge 手算", ns2 == 2 and abs(pu2 - 0.0) < 1e-9
            and abs(edge2 - (-60.0)) < 1e-9, f"ns={ns2} edge={edge2}")

    # ---- 3. walkforward_validate：噪声衰减 + 真信号存活 ----
    s.section("3/5 walkforward_validate 泄漏可检测")
    n2 = 600
    close = _mk_close(n2, rng, momentum=0.0)
    up10 = forward_up(close, 10).to_numpy()
    # 纯噪声因子池：20 个随机 pct。
    noise = {f"n{i}": pd.Series(rng.random(n2) * 100, index=close.index)
             for i in range(20)}
    dmap = {k: +1 for k in noise}
    states = {"全": pd.Series(True, index=close.index)}
    res_noise = walkforward_validate(
        noise, close, states, dmap, (10,), tail_q=0.2, embargo=5,
        min_train=150, test_size=150, step=150, oos_frac=0.4,
        cand_edge_pp=2.0, min_cand_signal=15, min_oos_signal=8)
    s.check("噪声：产生候选（in-sample 胜者）", res_noise["n_candidates"] >= 1,
            str(res_noise["n_candidates"]))
    s.check("噪声：OOS 平均 edge ≈ 0（|mean|<3pp，胜者衰减）",
            res_noise["mean_oos_edge_pp"] is not None
            and abs(res_noise["mean_oos_edge_pp"]) < 3.0,
            str(res_noise["mean_oos_edge_pp"]))
    s.check("噪声：OOS 命中率 ≈ 0.5（[0.3,0.7]）",
            res_noise["oos_hit_rate"] is not None
            and 0.3 <= res_noise["oos_hit_rate"] <= 0.7,
            str(res_noise["oos_hit_rate"]))
    s.check("噪声：train>oos 衰减（decay>0）",
            res_noise["decay_pp"] is not None and res_noise["decay_pp"] > 0,
            str(res_noise["decay_pp"]))

    # 动量真信号：强自相关序列 + 过去收益因子。
    close2 = _mk_close(n2, rng, momentum=0.7)
    mom = close2 / close2.shift(10) - 1.0
    real = {"mom": mom}
    res_real = walkforward_validate(
        real, close2, states, {"mom": +1}, (10,), tail_q=0.2, embargo=5,
        min_train=150, test_size=150, step=150, oos_frac=0.4,
        cand_edge_pp=2.0, min_cand_signal=15, min_oos_signal=8)
    s.check("真信号：OOS 平均 edge > 0 且命中率 > 0.5",
            res_real["mean_oos_edge_pp"] is not None
            and res_real["mean_oos_edge_pp"] > 0
            and res_real["oos_hit_rate"] is not None
            and res_real["oos_hit_rate"] > 0.5,
            f"edge={res_real['mean_oos_edge_pp']} hit={res_real['oos_hit_rate']}")

    # ---- 4. 校准 ----
    s.section("4/4 brier / reliability 边界")
    y = np.array([0, 1, 0, 1, 1, 0], float)
    s.check("完美预测 brier=0", abs(brier_score(y, y)) < 1e-12)
    s.check("常数 0.5 预测 brier=0.25",
            abs(brier_score(np.full(6, 0.5), y) - 0.25) < 1e-12)
    # 反预测（全反）brier=1。
    s.check("全反预测 brier=1", abs(brier_score(1 - y, y) - 1.0) < 1e-12)
    rt = reliability_table(np.array([0.1, 0.2, 0.9, 0.8]),
                           np.array([0, 0, 1, 1]), n_bins=5)
    s.check("reliability 分箱行数=n_bins", len(rt) == 5, str(len(rt)))
    s.check("reliability 边界 [0,1] 单调",
            all(rt[i][0] <= rt[i + 1][0] for i in range(len(rt) - 1)))
    s.check("reliability 空箱 n=0", any(r[2] == 0 for r in rt))

    # ---- 5. deflation ----
    s.section("5/5 deflate_hit_rate 弱信号收缩")
    # 弱 edge（n_eff 小 → t<3）应向 0.5 收缩。
    d_weak = deflate_hit_rate(0.55, n_tests=100, n_samples=100, horizon=10)
    s.check("弱信号 (0.55, n_eff=10) 向 0.5 收缩", 0.5 <= d_weak < 0.55,
            str(d_weak))
    # 强信号（n_eff 大 → t>=3）保持。
    d_strong = deflate_hit_rate(0.60, n_tests=100, n_samples=10000, horizon=10)
    s.check("强信号 (0.60, n_eff=1000) 保持", abs(d_strong - 0.60) < 1e-9,
            str(d_strong))
    s.check("deflate(0.5)=0.5", abs(deflate_hit_rate(0.5, 10, 100, 10) - 0.5) < 1e-9)

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
