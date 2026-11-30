# -*- coding: utf-8 -*-
"""调度 next_fire：交易日/周六/周日/已过点。"""
from __future__ import annotations

from datetime import datetime

from tests._harness import Suite
from workbench.entry.scheduler import next_fire, slot_tag


def main() -> int:
    s = Suite("scheduler check")
    s.check("周一 15:00 → 16:10",
            next_fire(datetime(2026, 11, 30, 15, 0)) == datetime(2026, 11, 30, 16, 10))
    s.check("周一 16:10 → 18:10",
            next_fire(datetime(2026, 11, 30, 16, 10)) == datetime(2026, 11, 30, 18, 10))
    s.check("周六 09:00 → 10:10",
            next_fire(datetime(2026, 11, 28, 9, 0)) == datetime(2026, 11, 28, 10, 10))
    s.check("周日 → 周一 16:10",
            next_fire(datetime(2026, 11, 29, 12, 0)) == datetime(2026, 11, 30, 16, 10))
    s.check("slot_tag", slot_tag(datetime(2026, 11, 30, 16, 10)) == "2026-11-30-16:10")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
