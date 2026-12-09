# -*- coding: utf-8 -*-
"""R3-02：事件研究（首次进入 / 去重 / 命中率 / 循环平移 / FDR）。

运行：python -m tests.research_event
"""
from __future__ import annotations

import numpy as np

from tests._harness import Suite
from workbench.research.tests import event as E


def main() -> int:
    s = Suite("research event")
    rng = np.random.default_rng(7)
    n = 2400
    pct = rng.uniform(0, 100, n)
    values = rng.normal(0, 0.01, n)
    low_i, high_i = E.first_entries(pct, lo=10, hi=90)
    hi_ev = E.dedup(high_i, gap=20)
    s.check("首次进入有事件", len(high_i) > 50 and len(low_i) > 50,
            f"{len(low_i)}/{len(high_i)}")
    s.check("去重后变少", len(hi_ev) < len(high_i), f"{len(hi_ev)}/{len(high_i)}")
    s.check("去重间隔 >=20", all(b - a >= 20 for a, b in zip(hi_ev, hi_ev[1:])))

    values_ev = values.copy()
    values_ev[hi_ev] += 0.03

    s.section("1/3 强事件可检出")
    r = E.event_study(pct, values_ev, key="planted", tail="high", horizon=60,
                      hi=90, lo=10, gap=20, n_boot=500, seed=1)
    s.check("事件数足够", r.n_events >= 8 and r.status != "insufficient",
            f"{r.n_events}/{r.status}/{r.reason}")
    s.check("超额为正", r.excess_pp is not None and r.excess_pp > 2.0, str(r.excess_pp))
    s.check("p < 0.05", r.p is not None and r.p < 0.05, str(r.p))
    s.check("Wilson 有界", r.wilson[0] is not None and 0 <= r.wilson[0] <= r.wilson[1] <= 100,
            str(r.wilson))

    s.section("2/3 零事件与 insufficient")
    r0 = E.event_study(pct, values, key="null", tail="high", horizon=60,
                       hi=90, lo=10, gap=20, n_boot=500, seed=2)
    s.check("零事件 p 可解读", r0.p is not None and 0 <= r0.p <= 1, str(r0.p))
    r_small = E.event_study(pct[:150], values[:150], key="small", tail="high",
                            horizon=60, hi=90, lo=10, gap=20, n_boot=200, seed=3)
    s.check("短样本 insufficient", r_small.status == "insufficient", r_small.reason)

    s.section("3/3 族内 FDR")
    fam = [r, r0]
    meta = E.finalize(fam)
    s.check("族系 2 格", meta["n_cells"] == 2 and meta["n_tested"] == 2, str(meta))
    s.check("q 已赋值", all(x.q is not None for x in fam))
    s.check("强事件 q<0.05", fam[0].q < 0.05, str(fam[0].q))
    s.check("as_dict 可序列化", isinstance(fam[0].as_dict(), dict))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
