# -*- coding: utf-8 -*-
"""Placebo：把 y 随机平移后重跑同一检验，校准流程的假阳性率。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §6.6。注意：

* 平移保留 y 的自相关与分布，只打破 x↔y 的对齐；
* 它校准的是**流程**，不是单个指标；placebo 通过率明显高于 α 时，
  本次实验的所有 verified 都要降级为 weak；
* 为了避免功效门禁把 placebo 格子全部挡掉，调用方可显式放宽 min_effect/min_blocks，
  但这只用于流程校准，不能用于给指标判定。
"""
from __future__ import annotations

import numpy as np

from workbench.research import stats
from workbench.research.tests.odds import odds_test


def placebo_rate(x, y, *, sign: int = 1, horizon: int = 60, n_rep: int = 50,
                 n_boot: int = 200, seed: int = 0, alpha: float = 0.05,
                 min_blocks: int = 10, min_effect_pp: float = 1e9) -> dict:
    """随机平移 y，返回 p<alpha 的比例与 p 值列表。"""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    n = len(y)
    if n < 200:
        return {"n_rep": 0, "rate": None, "p_values": [], "mean_p": None}
    rng = np.random.default_rng(int(seed))
    ps, shifts = [], []
    for r in range(n_rep):
        shift = int(rng.integers(1, n))
        shifts.append(shift)
        ys = np.roll(y, shift)
        res = odds_test(x, ys, key="placebo", sign=sign, horizon=horizon,
                        n_boot=n_boot, seed=stats.random_seed("placebo", seed, r),
                        min_blocks=min_blocks, min_effect_pp=min_effect_pp)
        if res.p is not None:
            ps.append(float(res.p))
    rate = float(np.mean([p < alpha for p in ps])) if ps else None
    return {"n_rep": len(ps), "rate": round(rate, 3) if rate is not None else None,
            "p_values": [round(p, 4) for p in ps],
            "mean_p": round(float(np.mean(ps)), 4) if ps else None}


def placebo_ok(rate: float | None, alpha: float = 0.05, margin: float = 0.03) -> bool:
    """通过率不超过 α+margin 才算流程校准通过；无样本返回 False。"""
    return rate is not None and rate <= alpha + margin
