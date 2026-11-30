# -*- coding: utf-8 -*-
"""R1-05 DAG/日历契约：option_chain 依赖 mood、trade_dates 节流+原子+调用时日期。

运行：python -m tests.dag_contract
"""
from __future__ import annotations

import pandas as pd
import akshare as ak

from tests._harness import Suite, patched, temp_dir
from workbench import core
from workbench.entry import start_site


def main() -> int:
    s = Suite("dag contract")

    s.section("1/2 option_chain 依赖 mood/own_iv")
    steps = {x.key: x for x in start_site.STEPS}
    dep = tuple(getattr(steps["option_chain"], "depends", ()))
    s.check("option_chain 依赖 mood", "mood" in dep, str(dep))
    s.check("option_chain 依赖 own_iv", "own_iv" in dep, str(dep))
    s.check("依赖键都存在", all(k in steps for k in dep), str(dep))

    s.section("2/2 trade_dates 节流/原子/调用时日期")
    with temp_dir("wb_dag_") as tmp:
        cal = tmp / "_trade_calendar.csv"
        man = tmp / "_manifest.json"
        calls = {"throttle": 0, "stamp": 0}

        def fake_cal():
            return pd.DataFrame({"trade_date": pd.to_datetime(
                ["2024-01-02", "2024-01-03", "2024-01-04"])})

        with patched(core, _CAL_CACHE=cal, _MANIFEST=man, FORCE_REFRESH=False,
                     throttle=lambda: calls.__setitem__("throttle", calls["throttle"] + 1),
                     stamp_manifest=lambda *a, **k: calls.__setitem__("stamp", calls["stamp"] + 1),
                     today_tag=lambda: "20240103"):
            with patched(ak, calendar_trade_date_hist_sina=fake_cal):
                out = core.trade_dates("20240101")
        s.check("节流一次", calls["throttle"] == 1, str(calls))
        s.check("登记一次", calls["stamp"] == 1, str(calls))
        s.check("默认 end 用调用时日期", out == ["20240102", "20240103"], str(out))
        s.check("缓存原子落盘", cal.exists() and not list(tmp.glob("*.tmp.*")))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
