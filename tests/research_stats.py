# -*- coding: utf-8 -*-
"""R2 统计原语 known-answer：BH / Spearman / 功效 / Wilson / 块 bootstrap / 循环平移。

运行：python -m tests.research_stats
"""
from __future__ import annotations

import numpy as np

from tests._harness import Suite
from workbench import factor_utils
from workbench.research import stats as S


def _diff(x, y):
    a, b = y[x >= 0.5], y[x < 0.5]
    if len(a) < 2 or len(b) < 2:
        return np.nan
    return float(a.mean() - b.mean())


def main() -> int:
    s = Suite("research stats")

    s.section("1/4 复用与 BH / Spearman")
    s.check("bh_fdr 复用 factor_utils", S.bh_fdr is factor_utils.bh_fdr)
    s.check("spearman 复用 factor_utils", S.spearman is factor_utils.spearman)
    s.check("block_boot_p 复用 factor_utils", S.block_boot_p is factor_utils.block_boot_p)
    q = S.bh_fdr([0.01, 0.04, 0.03, 0.002])
    s.check("BH known-answer", np.allclose(q, [0.02, 0.04, 0.04, 0.008]),
            str(q))
    s.check("Spearman 完全正相关",
            abs(S.spearman([1, 2, 3, 4], [10, 20, 30, 40], min_n=4) - 1.0) < 1e-12)
    s.check("Spearman 完全负相关",
            abs(S.spearman([1, 2, 3, 4], [40, 30, 20, 10], min_n=4) + 1.0) < 1e-12)
    s.check("Spearman 常数列为 nan",
            np.isnan(S.spearman([1, 1, 1, 1], [1, 2, 3, 4], min_n=4)))

    s.section("2/4 功效与区间")
    s.check("n_eff 日频 2900/60", abs(S.n_eff(2900, 60) - 2900 / 60) < 1e-9)
    s.check("n_eff 月频 1000/60/gap21", abs(S.n_eff(1000, 60, 21) - 1000 / (60 / 21)) < 1e-9)
    s.check("mde_ic(48) ≈ 0.395", abs(S.mde_ic(48) - 0.39493674055663464) < 1e-9,
            str(S.mde_ic(48)))
    s.check("mde_ic 小样本封顶 1", S.mde_ic(3) == 1.0)
    s.check("mde_group ≈ 11.17pp", abs(S.mde_group(10.7, 48) - 11.171754069885521) < 1e-9,
            str(S.mde_group(10.7, 48)))
    lo, hi = S.wilson_ci(5, 10)
    s.check("Wilson 5/10", abs(lo - 0.23658959361548731) < 1e-9
            and abs(hi - 0.7634104063845126) < 1e-9, f"{lo},{hi}")
    s.check("Wilson n=0", S.wilson_ci(0, 0) == (None, None))

    s.section("3/4 块 bootstrap")
    rng = np.random.default_rng(7)
    x = np.tile([0.0, 1.0], 200)
    y = 0.5 * x + rng.normal(0, 1, len(x))
    r = S.block_boot(x, y, _diff, block=60, n_boot=800, seed=11)
    s.check("强效应 CI 排除 0", r["lo"] is not None and r["lo"] > 0, str(r["lo"]))
    s.check("强效应 p 小", r["p"] < 0.05, str(r["p"]))
    s.check("块数 = 6", r["n_blocks"] == 6, str(r["n_blocks"]))
    y0 = rng.normal(0, 1, len(x))
    r0 = S.block_boot(x, y0, _diff, block=60, n_boot=800, seed=12)
    s.check("零效应 p 可解读", 0.0 <= r0["p"] <= 1.0, str(r0["p"]))
    s.check("p 分辨率下限", r0["p_floor"] == 1 / 801, str(r0["p_floor"]))

    s.section("4/4 循环平移与可复现")
    v = rng.normal(0, 1, 600)
    ev = np.linspace(0, 599, 100).astype(int)   # 100 个事件，避免稀疏尖峰让零分布过宽
    v[ev] += 1.0
    c = S.circular_shift_p(v, ev, n_boot=800, seed=21)
    s.check("planted 事件 p 小", c["p"] < 0.05, str(c["p"]))
    s.check("null_ci 有界", c["null_ci"][0] is not None and c["null_ci"][1] is not None)
    s.check("seed 确定性", S.random_seed("e", "k", "ic", "fwd", 60)
            == S.random_seed("e", "k", "ic", "fwd", 60))
    s.check("seed 随周期变化", S.random_seed("e", "k", "ic", "fwd", 60)
            != S.random_seed("e", "k", "ic", "fwd", 20))
    s.check("分辨率检查 60/4000", S.resolution_ok(60, 0.05, 4000))
    s.check("分辨率检查 60/100", not S.resolution_ok(60, 0.05, 100))
    s.check("min_boot(60) = 1300", S.min_boot(60) == 1300, str(S.min_boot(60)))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
