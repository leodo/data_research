# -*- coding: utf-8 -*-
"""市场时钟表驱动测试：盘前/盘中/收盘/周末/假日/lag。

运行：python -m tests.clock_check
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

from tests._harness import Suite, patched
from workbench.clock import CLOSE, Clock


def weekdays(start: date, end: date) -> tuple[str, ...]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
        d += timedelta(days=1)
    return tuple(out)


def main() -> int:
    s = Suite("clock check")
    cal = weekdays(date(2026, 11, 16), date(2026, 12, 4))
    c = Clock(cal)

    s.section("1/4 盘前/盘中/收盘")
    s.check("周一 14:15 未收盘", c.session(datetime(2026, 11, 30, 14, 15)) == "open")
    s.check("周一 14:15 取上周五",
            c.last_closed(datetime(2026, 11, 30, 14, 15)) == date(2026, 11, 27))
    s.check("周一 16:00 已收盘",
            c.session(datetime(2026, 11, 30, 16, 0)) == "closed")
    s.check("周一 16:00 取当日",
            c.last_closed(datetime(2026, 11, 30, 16, 0)) == date(2026, 11, 30))
    s.check("15:30 整算收盘", c.session(datetime(2026, 11, 30, *CLOSE)) == "closed")
    s.check("09:29 算盘前", c.session(datetime(2026, 11, 30, 9, 29)) == "pre")

    s.section("2/4 lag 回退")
    s.check("盘后 lag1 = 上周五",
            c.expected(1, datetime(2026, 11, 30, 16, 0)) == date(2026, 11, 27))
    s.check("盘中 lag0 = 上周五",
            c.expected(0, datetime(2026, 11, 30, 10, 0)) == date(2026, 11, 27))
    s.check("lag5 = 11-23",
            c.expected(5, datetime(2026, 11, 30, 16, 0)) == date(2026, 11, 23))
    s.check("lag 超界钳到首日",
            c.expected(999, datetime(2026, 11, 30, 16, 0)) == date(2026, 11, 16))
    long_cal = weekdays(date(2026, 6, 1), date(2026, 12, 4))
    s.check("lag45 在 140 日窗口内有真实回退",
            Clock(long_cal).expected(45, datetime(2026, 11, 30, 16, 0))
            > date(2026, 6, 1))

    s.section("3/4 周末/假日")
    s.check("周六 off", c.session(datetime(2026, 11, 28, 10, 0)) == "off")
    s.check("周六取周五",
            c.last_closed(datetime(2026, 11, 28, 10, 0)) == date(2026, 11, 27))
    s.check("周日取周五",
            c.last_closed(datetime(2026, 11, 29, 10, 0)) == date(2026, 11, 27))
    # 国庆：10-01~10-07 不在日历
    holiday_cal = weekdays(date(2026, 9, 21), date(2026, 9, 30)) + \
        weekdays(date(2026, 10, 8), date(2026, 10, 16))
    hc = Clock(holiday_cal)
    s.check("假日 off", hc.session(datetime(2026, 10, 1, 10, 0)) == "off")
    s.check("假日后首日取 09-30",
            hc.last_closed(datetime(2026, 10, 8, 10, 0)) == date(2026, 9, 30))
    s.check("假日中取 09-30",
            hc.last_closed(datetime(2026, 10, 3, 10, 0)) == date(2026, 9, 30))

    s.section("4/4 边界与 verify 集成")
    s.check("空日历报错", _raises(lambda: Clock(())))
    s.check("早于日历报错",
            _raises(lambda: c.last_closed(datetime(2026, 1, 1, 10, 0))))
    s.check("日历去重排序", Clock(("20261130", "20261127", "20261130")).calendar ==
            ("20261127", "20261130"))
    s.check("calendar_end", c.calendar_end() == date(2026, 12, 4))

    import pandas as pd

    from workbench import verify as V

    idx = pd.bdate_range("2026-11-16", "2026-11-27")
    series = pd.Series(1.0, index=idx, name="t")
    entry = {"key": "t", "freq": "D", "start": "2026-11-16"}
    _, r_pre, _ = V.check_l2(entry, series, list(cal), True,
                             now=datetime(2026, 11, 30, 14, 15))
    s.check("verify 盘前不报尾部", not any("尾部" in x for x in r_pre), str(r_pre))
    _, r_post, _ = V.check_l2(entry, series, list(cal), True,
                              now=datetime(2026, 11, 30, 16, 0))
    s.check("verify 盘后报尾部", any("尾部 1 日" in x for x in r_post), str(r_post))

    s.section("5/5 跨日重置（长驻进程）")
    # clock() 每次 reset 后应经 core.today_tag() 动态取上界，不用 import 期快照。
    import workbench.clock as clock_mod
    from workbench import core as core_mod

    seen: list[tuple] = []

    def _fake_trade_dates(start, end=None):
        seen.append((start, end))
        return [d for d in cal if d >= start and (end is None or d <= end)]

    _old_cache = clock_mod._CACHE
    try:
        with patched(core_mod, today_tag=lambda: "20261130",
                     trade_dates=_fake_trade_dates):
            clock_mod.reset_clock()
            clock_mod.clock()
            s.check("首次取日历用旧日期", seen == [("19900101", "20261130")], str(seen))
            with patched(core_mod, today_tag=lambda: "20261201"):
                clock_mod.reset_clock()
                again = clock_mod.clock()
                s.check("reset 后用新日期取日历",
                        len(seen) == 2 and seen[-1] == ("19900101", "20261201"), str(seen))
                s.check("reset 后日历按新上界截断且可用",
                        again.calendar == tuple(d for d in cal if d <= "20261201"))
    finally:
        clock_mod._CACHE = _old_cache
    return s.finish()


def _raises(fn) -> bool:
    try:
        fn()
        return False
    except Exception:
        return True


if __name__ == "__main__":
    raise SystemExit(main())
