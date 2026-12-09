# -*- coding: utf-8 -*-
"""R7-01：walk-forward 滚动样本外窗口。

运行：python -m tests.research_walkforward
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research.tests import odds as O
from workbench.research.tests import walkforward as WF


def main() -> int:
    s = Suite("research walkforward")
    rng = np.random.default_rng(2026)
    dates = pd.bdate_range("2015-01-05", "2026-12-31")
    n = len(dates)
    x = rng.uniform(0, 100, n)
    y = 0.0008 * (x - 50) + rng.normal(0, 0.012, n)
    y0 = rng.normal(0, 0.012, n)
    price = rng.uniform(0, 100, n)

    s.section("1/3 强效应 walk-forward")
    wf = WF.walkforward_odds(x, y, dates, sign=1, horizon=20, min_effect_pp=4.0)
    s.check("折数 >= 8", wf["n_folds"] >= 8, str(wf["n_folds"]))
    s.check("同号率 >= 2/3", wf["sign_rate"] is not None and wf["sign_rate"] >= 2 / 3,
            str(wf["sign_rate"]))
    s.check("最后一折通过", wf["last"] is not None and wf["last"]["pass"],
            str(wf["last"]))
    s.check("wf_pass=True", wf["wf_pass"] is True)
    s.check("折含 n/effect/n_eff",
            all({"origin", "n", "effect_pp", "n_eff", "pass"} <= set(f) for f in wf["folds"]))

    s.section("2/3 零效应与短样本")
    wf0 = WF.walkforward_odds(x, y0, dates, sign=1, horizon=20, min_effect_pp=4.0)
    s.check("零效应 wf_pass=False", wf0["wf_pass"] is False, str(wf0["wf_pass"]))
    short = WF.walkforward_odds(x[:300], y[:300], dates[:300], sign=1, horizon=20,
                                min_effect_pp=4.0)
    s.check("短样本 0 折", short["n_folds"] == 0 and short["wf_pass"] is False,
            str(short))

    s.section("3/3 finalize 读 per-result wf/placebo")
    r = O.odds_test(x, y, key="a", sign=1, horizon=20, n_boot=300, seed=1,
                    price=price, dates=dates, min_effect_pp=4.0)
    r.wf_pass = bool(wf["wf_pass"])
    r.placebo_ok = True
    meta = O.finalize([r])
    s.check("wf/placebo 为 True -> verified", r.status == "verified",
            f"{r.status}/{r.reason}")
    s.check("n_tested=1", meta["n_tested"] == 1, str(meta))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
