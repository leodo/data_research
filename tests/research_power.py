# -*- coding: utf-8 -*-
"""R3-03/04：功效门禁 + 五态判定。

运行：python -m tests.research_power
"""
from __future__ import annotations

from tests._harness import Suite
from workbench.research import power as P
from workbench.research import verdict as V


def _ok_power() -> P.PowerResult:
    return P.PowerResult(n_eff=100.0, mde_ic=0.25, mde_group_pp=3.0,
                         passed=True, reason="")


def main() -> int:
    s = Suite("research power + verdict")

    s.section("1/3 功效门禁")
    g = P.gate(2900, 60, 10.7)
    s.check("60 日 n_eff≈48", abs(g.n_eff - 2900 / 60) < 1e-9, str(g.n_eff))
    s.check("60 日 MDE≈11.13pp", abs(g.mde_group_pp - 11.133164130499386) < 1e-9,
            str(g.mde_group_pp))
    s.check("MDE>2pp 被门禁挡", not g.passed and "MDE" in g.reason, g.reason)
    g20 = P.gate(2900, 20, 5.9, min_effect_pp=5.0)
    s.check("20 日 + min_effect 5pp 通过", g20.passed, g20.reason)
    g_small = P.gate(100, 60, 10.0)
    s.check("n_eff 不足被挡", not g_small.passed and "n_eff" in g_small.reason,
            g_small.reason)
    g_bad = P.gate(2900, 60, 0.0)
    s.check("sigma=0 被挡", not g_bad.passed and "sigma" in g_bad.reason, g_bad.reason)

    s.section("2/3 五态判定")
    ok = V.decide(sign=1, effect_pp=5.0, q=0.01, ci_pp=(2.0, 8.0),
                  power=_ok_power(), subperiod_signs=(1, 1, 1),
                  price_controlled_pp=3.0, wf_pass=True, placebo_ok=True)
    s.check("全证据 -> verified", ok.status == "verified", ok.reason)
    weak = V.decide(sign=1, effect_pp=5.0, q=0.01, ci_pp=(2.0, 8.0),
                    power=_ok_power(), subperiod_signs=(1, 1, 1),
                    price_controlled_pp=3.0, wf_pass=True, placebo_ok=None)
    s.check("缺 placebo -> weak", weak.status == "weak" and "placebo" in weak.reason,
            weak.reason)
    opp = V.decide(sign=1, effect_pp=-5.0, q=0.01, ci_pp=(-8.0, -2.0),
                   power=_ok_power(), subperiod_signs=(1, 1, 1),
                   price_controlled_pp=-3.0, wf_pass=True, placebo_ok=True)
    s.check("方向相反 -> null", opp.status == "null", opp.reason)
    ins = V.decide(sign=1, effect_pp=5.0, q=0.01, ci_pp=(2.0, 8.0),
                   power=P.PowerResult(10.0, 0.9, 20.0, False, "n_eff<30"),
                   subperiod_signs=(1, 1, 1), price_controlled_pp=3.0,
                   wf_pass=True, placebo_ok=True)
    s.check("门禁不过 -> insufficient", ins.status == "insufficient", ins.reason)
    na = V.decide(sign=0, effect_pp=0.0, q=None, ci_pp=None, power=_ok_power())
    s.check("sign=0 -> n/a", na.status == "n/a", na.reason)
    sub = V.decide(sign=1, effect_pp=5.0, q=0.10, ci_pp=(0.4, 9.0),
                   power=_ok_power(), subperiod_signs=(1, -1, -1),
                   price_controlled_pp=3.0, wf_pass=True, placebo_ok=True)
    s.check("子期 1/3 -> weak/null", sub.status in ("weak", "null"), sub.reason)

    s.section("3/3 catalog 映射")
    s.check("verified -> odds=sign", V.catalog_odds(ok, 1) == 1)
    s.check("weak -> odds=0", V.catalog_odds(weak, 1) == 0)
    s.check("verified sign=-1", V.catalog_odds(ok, -1) == -1)
    s.check("标签 verified", V.label(ok, -1) == "赔率偏差", V.label(ok, -1))
    s.check("标签 insufficient", V.label(ins, 1) == "样本不足", V.label(ins, 1))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
