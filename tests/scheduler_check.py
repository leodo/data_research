# -*- coding: utf-8 -*-
"""调度 next_fire：16–23 点每小时、周六 10:10、跨日与已过点。"""
from __future__ import annotations

from datetime import datetime
from unittest import mock

from tests._harness import Suite
from workbench.entry.scheduler import (
    HOURLY_SLOTS, is_hourly_slot, next_fire, slot_tag, slots_of,
)


def main() -> int:
    s = Suite("scheduler check")
    s.check("小时档共 8 个（16–23 点）", len(HOURLY_SLOTS) == 8 and
            HOURLY_SLOTS[0] == (16, 10) and HOURLY_SLOTS[-1] == (23, 10))
    s.check("周一 15:00 → 16:10",
            next_fire(datetime(2026, 11, 30, 15, 0)) == datetime(2026, 11, 30, 16, 10))
    s.check("周一 16:10 → 17:10（每小时）",
            next_fire(datetime(2026, 11, 30, 16, 10)) == datetime(2026, 11, 30, 17, 10))
    s.check("周一 18:10 → 19:10",
            next_fire(datetime(2026, 11, 30, 18, 10)) == datetime(2026, 11, 30, 19, 10))
    s.check("周一 22:10 → 23:10",
            next_fire(datetime(2026, 11, 30, 22, 10)) == datetime(2026, 11, 30, 23, 10))
    s.check("周一 23:10 → 次日 16:10",
            next_fire(datetime(2026, 11, 30, 23, 10)) == datetime(2026, 12, 1, 16, 10))
    s.check("周六 09:00 → 10:10",
            next_fire(datetime(2026, 11, 28, 9, 0)) == datetime(2026, 11, 28, 10, 10))
    s.check("周六 10:10 → 16:10",
            next_fire(datetime(2026, 11, 28, 10, 10)) == datetime(2026, 11, 28, 16, 10))
    s.check("周日 12:00 → 当日 16:10（非交易日也检查）",
            next_fire(datetime(2026, 11, 29, 12, 0)) == datetime(2026, 11, 29, 16, 10))
    s.check("slot_tag", slot_tag(datetime(2026, 11, 30, 16, 10)) == "2026-11-30-16:10")
    s.check("工作日只有小时档", slots_of(datetime(2026, 11, 30).date()) == HOURLY_SLOTS)
    s.check("周六多一个 10:10", slots_of(datetime(2026, 11, 28).date()) == ((10, 10),) + HOURLY_SLOTS)
    s.check("is_hourly_slot", is_hourly_slot(datetime(2026, 11, 30, 23, 10)) and
            not is_hourly_slot(datetime(2026, 11, 28, 10, 10)))
    # 定时档走 start_site 的包装函数，必须把 terse 透传到 plan 层
    from workbench.entry import start_site as ss
    with mock.patch("workbench.entry.plan.print_plan") as m:
        ss.print_plan([], "2026-12-02", [], terse=True)
        s.check("print_plan 透传 terse", m.call_args.kwargs.get("terse") is True)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
