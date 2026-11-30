# -*- coding: utf-8 -*-
"""W1a 数据真相专项：日期、出处、审计、最小指标数、缓存合并。

运行：python -m tests.truth_check
"""
from __future__ import annotations

from tests._harness import Suite, patched


def main() -> int:
    s = Suite("truth check")
    s.section("1/1 F01 数据末日")
    from workbench.pipeline import build_mood as bm

    panels = {"rp": {"history": [{"date": "2026-11-27", "value": 1.0}]}}
    s.check("面板末日", bm.last_data_date(panels, {}, {}, None, []) == "2026-11-27")
    s.check("共振板更晚取更晚",
            bm.last_data_date(panels, {}, {}, {"data_date": "2026-11-28"}, []) == "2026-11-28")
    s.check("沪深300参与取最大",
            bm.last_data_date(panels, {}, {}, None, [["2026-11-26", 1.0]]) == "2026-11-27")
    s.check("空输入回退时钟",
            _fallback_date(bm) == "2026-11-27")
    return s.finish()


def _fallback_date(bm) -> str:
    from workbench import clock as clock_mod
    from workbench.clock import Clock

    fake = Clock(("20261126", "20261127"))
    with patched(clock_mod, clock=lambda: fake):
        return bm.last_data_date({}, {}, {}, None, [])


if __name__ == "__main__":
    raise SystemExit(main())
