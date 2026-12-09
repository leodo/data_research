# -*- coding: utf-8 -*-
"""R3-01：赔率检验（尾部分组 / 控价 / 分半 / 阈值敏感性 / FDR）。

运行：python -m tests.research_odds
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research.tests import odds as O


def _dates(n: int):
    return pd.bdate_range("2016-01-04", periods=n)


def main() -> int:
    s = Suite("research odds")
    rng = np.random.default_rng(42)
    n = 2400
    x = rng.uniform(0, 100, n)
    y = 0.0008 * (x - 50) + rng.normal(0, 0.012, n)
    price = rng.uniform(0, 100, n)
    dates = _dates(n)

    s.section("1/4 强效应可检出")
    r = O.odds_test(x, y, key="planted", sign=1, horizon=60, n_boot=400, seed=1,
                    price=price, dates=dates, min_effect_pp=5.0)
    s.check("功效门禁通过", r.power.passed, r.power.reason)
    s.check("effect_pp > 4", r.effect_pp > 4.0, str(r.effect_pp))
    s.check("p < 0.05", r.p is not None and r.p < 0.05, str(r.p))
    s.check("循环平移 p_shift < 0.05", r.p_shift is not None and r.p_shift < 0.05,
            str(r.p_shift))
    s.check("观测值在平移零分布之外",
            r.shift_ci_pp[1] is not None and r.effect_pp > r.shift_ci_pp[1],
            f"{r.effect_pp} vs {r.shift_ci_pp}")
    s.check("CI 排除 0", r.ci_pp[0] is not None and r.ci_pp[0] > 0, str(r.ci_pp))
    s.check("高低分组各约 30%", abs(r.n_hi / r.n - 0.3) < 0.05 and abs(r.n_lo / r.n - 0.3) < 0.05,
            f"{r.n_hi}/{r.n_lo}/{r.n}")
    s.check("控价后仍为正", r.price_controlled_pp is not None and r.price_controlled_pp > 0,
            str(r.price_controlled_pp))
    s.check("分半 4 段", len(r.subperiod_rows) == 4, str(len(r.subperiod_rows)))
    s.check("阈值敏感性 3 档", len(r.threshold_sensitivity) == 3)
    s.check("单调性为正", r.monotonic is not None and r.monotonic > 0.8, str(r.monotonic))

    s.section("2/4 零效应与控价")
    y0 = rng.normal(0, 0.012, n)
    r0 = O.odds_test(x, y0, key="null", sign=1, horizon=60, n_boot=400, seed=2,
                     min_effect_pp=5.0)
    s.check("零效应 p 可解读", r0.p is not None and 0.02 <= r0.p <= 1.0, str(r0.p))
    s.check("零效应 p_shift 可解读",
            r0.p_shift is not None and 0.0 <= r0.p_shift <= 1.0, str(r0.p_shift))
    price2 = rng.uniform(0, 100, n)
    x2 = np.clip(price2 + rng.normal(0, 5, n), 0, 100)
    y2 = 0.001 * (price2 - 50) + rng.normal(0, 0.005, n)
    rc = O.odds_test(x2, y2, key="confounded", sign=1, horizon=60, n_boot=400,
                     seed=3, price=price2, min_effect_pp=5.0)
    s.check("原始效应为正", rc.effect_pp > 0, str(rc.effect_pp))
    s.check("控价后显著收缩",
            rc.price_controlled_pp is not None
            and abs(rc.price_controlled_pp) < abs(rc.effect_pp) * 0.6,
            f"raw={rc.effect_pp} ctrl={rc.price_controlled_pp}")

    s.section("3/4 门禁与 insufficient")
    r_small = O.odds_test(x[:200], y[:200], key="small", sign=1, horizon=60,
                          n_boot=200, seed=4, min_effect_pp=2.0)
    s.check("小样本判 insufficient", r_small.status == "insufficient" and r_small.p is None,
            r_small.reason)
    r_hi = O.odds_test(x, y, key="hi", sign=1, horizon=60, n_boot=200, seed=5,
                       min_effect_pp=1.0)
    s.check("MDE 超门槛判 insufficient", r_hi.status == "insufficient", r_hi.reason)
    x_un = np.concatenate([rng.uniform(80, 100, 1800), rng.uniform(0, 20, 200)])
    y_un = 0.0008 * (x_un - 50) + rng.normal(0, 0.012, len(x_un))
    r_un = O.odds_test(x_un, y_un, key="unbalanced", sign=1, horizon=60,
                       n_boot=200, seed=8, min_effect_pp=2.0)
    s.check("尾部分组不平衡判 insufficient",
            r_un.status == "insufficient" and "不平衡" in r_un.reason,
            f"{r_un.status}/{r_un.reason}")
    s.check("balance 字段 <0.5", r_un.balance < 0.5, str(r_un.balance))

    s.section("4/4 族内 FDR 与判定")
    fam = [
        O.odds_test(x, y, key="a", sign=1, horizon=60, n_boot=300, seed=6,
                    price=price, dates=dates, min_effect_pp=5.0),
        O.odds_test(x, y0, key="b", sign=1, horizon=60, n_boot=300, seed=7,
                    price=price, dates=dates, min_effect_pp=5.0),
    ]
    meta = O.finalize(fam, wf_pass=True, placebo_ok=True)
    s.check("族系 2 格", meta["n_tested"] == 2, str(meta))
    s.check("q 已赋值", all(r.q is not None for r in fam))
    s.check("强效应 verified", fam[0].status == "verified", fam[0].reason)
    s.check("零效应非 verified", fam[1].status != "verified", fam[1].status)
    s.check("q 单调", fam[0].q is not None and fam[1].q is not None
            and fam[0].q <= fam[1].q, f"{fam[0].q} vs {fam[1].q}")
    s.check("as_dict 可序列化", isinstance(fam[0].as_dict(), dict))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
