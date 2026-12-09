# -*- coding: utf-8 -*-
"""R3-05：合成数据总校验——planted / null / placebo / 门禁 / 五态闭环。

运行：python -m tests.research_engine
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research.tests import odds as O
from workbench.research.tests import placebo as PL


def main() -> int:
    s = Suite("research engine (synthetic)")
    rng = np.random.default_rng(99)
    n = 1800
    x = rng.uniform(0, 100, n)
    y = 0.0008 * (x - 50) + rng.normal(0, 0.012, n)
    y0 = rng.normal(0, 0.012, n)
    price = rng.uniform(0, 100, n)
    dates = pd.bdate_range("2016-01-04", periods=n)

    s.section("1/3 null 假阳性校准（100 次）")
    rng2 = np.random.default_rng(123)
    fp, reps = 0, 100
    for i in range(reps):
        xx = rng2.uniform(0, 100, 1800)
        yy = rng2.normal(0, 0.01, 1800)
        rr = O.odds_test(xx, yy, key="null", sign=1, horizon=60, n_boot=150,
                         seed=i, min_effect_pp=1e9, min_blocks=10)
        if rr.p is not None and rr.p < 0.05:
            fp += 1
    rate = fp / reps
    s.check("null 假阳性在 2%–12%", 0.02 <= rate <= 0.12, f"{rate:.2%}（{fp}/{reps}）")
    s.check("null 假阳性未爆表", rate < 0.20, f"{rate:.2%}")

    s.section("2/3 placebo 校准")
    pr = PL.placebo_rate(x, y, n_rep=30, n_boot=150, seed=0,
                         min_blocks=10, min_effect_pp=1e9)
    s.check("placebo 样本 30", pr["n_rep"] == 30, str(pr["n_rep"]))
    s.check("planted 数据 placebo 通过率 ≤0.08", pr["rate"] <= 0.08, str(pr["rate"]))
    s.check("placebo_ok", PL.placebo_ok(pr["rate"]), str(pr["rate"]))
    pr0 = PL.placebo_rate(x, y0, n_rep=30, n_boot=150, seed=1,
                          min_blocks=10, min_effect_pp=1e9)
    s.check("null 数据 placebo 通过率 ≤0.08", pr0["rate"] <= 0.08, str(pr0["rate"]))

    s.section("3/3 门禁 + FDR + 五态闭环")
    fam = [
        O.odds_test(x, y, key="a", sign=1, horizon=60, n_boot=250, seed=11,
                    price=price, dates=dates, min_effect_pp=5.0),
        O.odds_test(x, y0, key="b", sign=1, horizon=60, n_boot=250, seed=12,
                    price=price, dates=dates, min_effect_pp=5.0),
        O.odds_test(x[:150], y[:150], key="c", sign=1, horizon=60, n_boot=100,
                    seed=13, min_effect_pp=5.0),
    ]
    meta = O.finalize(fam, wf_pass=True, placebo_ok=True)
    s.check("3 格 / 2 可测 / 1 门禁", meta["n_cells"] == 3 and meta["n_tested"] == 2
            and meta["n_gated"] == 1, str(meta))
    s.check("a -> verified", fam[0].status == "verified", fam[0].reason)
    s.check("b 非 verified", fam[1].status != "verified", fam[1].status)
    s.check("c -> insufficient", fam[2].status == "insufficient", fam[2].reason)
    s.check("c 无 q", fam[2].q is None)
    s.check("a 的 q < 0.05", fam[0].q is not None and fam[0].q < 0.05, str(fam[0].q))
    s.check("mde 字段存在", fam[0].power.mde_group_pp > 0)
    s.check("n_eff 字段存在", fam[0].power.n_eff > 0)

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
