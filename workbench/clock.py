# -*- coding: utf-8 -*-
"""市场时钟：交易日 / 收盘（15:30）/ lag 的唯一语义。

背景：启动器、校验器、快照各写过一份 15:30 判断，收盘前跑 verify 会把
“今天还没收盘”误报成“尾部 1 日未覆盖”。本模块把这三件事收敛为：
- `is_trading_day`：官方交易日历内；
- `session`：pre / open / closed / off；
- `last_closed`：最近一个“已开盘且已收盘”的交易日（盘前/盘中取上一交易日）；
- `expected(lag)`：从 last_closed 回退 lag 个交易日，供 T+1/周频/月频探针。

只读日历缓存，不主动联网；`clock()` 首次调用经 `core.trade_dates` 取日历
（缓存 7 天有效），失败时向调用方抛出，由调用方决定降级。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

OPEN = (9, 30)
CLOSE = (15, 30)


def _parse(tag: str) -> date:
    return date(int(tag[:4]), int(tag[4:6]), int(tag[6:8]))


def _tag(d: date | str) -> str:
    return d.strftime("%Y%m%d") if isinstance(d, date) else str(d)


@dataclass(frozen=True)
class Clock:
    calendar: tuple[str, ...]
    open: tuple[int, int] = OPEN
    close: tuple[int, int] = CLOSE
    _days: frozenset = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        cal = tuple(sorted({_tag(x) for x in self.calendar if str(x).strip()}))
        if not cal:
            raise ValueError("交易日历为空")
        object.__setattr__(self, "calendar", cal)
        object.__setattr__(self, "_days", frozenset(cal))

    # ---------------- 基础 ----------------
    def is_trading_day(self, d: date | str) -> bool:
        return _tag(d) in self._days

    def session(self, now: datetime | None = None) -> str:
        """pre（开盘前）/ open（盘中）/ closed（已收盘）/ off（非交易日）。"""
        now = now or datetime.now()
        if not self.is_trading_day(now.date()):
            return "off"
        hm = (now.hour, now.minute)
        if hm < self.open:
            return "pre"
        if hm < self.close:
            return "open"
        return "closed"

    def last_closed(self, now: datetime | None = None) -> date:
        """最近一个已收盘交易日；盘前/盘中取上一交易日。"""
        now = now or datetime.now()
        today = now.strftime("%Y%m%d")
        days = [d for d in self.calendar if d <= today]
        if not days:
            raise ValueError(f"交易日历没有 <= {today} 的日期")
        if days[-1] == today and self.session(now) != "closed":
            days = days[:-1]
            if not days:
                raise ValueError(f"{today} 之前没有可用的已收盘交易日")
        return _parse(days[-1])

    def expected(self, lag: int = 0, now: datetime | None = None) -> date:
        """last_closed 回退 lag 个交易日（lag=0 即 last_closed）。"""
        last = self.last_closed(now).strftime("%Y%m%d")
        try:
            i = self.calendar.index(last)
        except ValueError:  # pragma: no cover - last_closed 必来自 calendar
            raise ValueError(f"交易日历缺少 {last}") from None
        i = max(0, i - max(0, int(lag)))
        return _parse(self.calendar[i])

    def calendar_end(self) -> date:
        return _parse(self.calendar[-1])


_CACHE: Clock | None = None


def clock() -> Clock:
    """进程内缓存的 Clock；日历取 core.trade_dates（7 天缓存）。"""
    global _CACHE
    if _CACHE is None:
        from workbench.core import today_tag, trade_dates

        _CACHE = Clock(tuple(trade_dates("19900101", today_tag())))
    return _CACHE


def reset_clock() -> None:
    """测试/长驻进程跨日后重建。"""
    global _CACHE
    _CACHE = None
