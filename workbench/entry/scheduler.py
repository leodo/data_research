# -*- coding: utf-8 -*-
"""增量刷新调度：算下一次触发时刻，而不是每 20 秒轮询。

交易日 16:10 / 18:10 / 21:10；周六 10:10。机器休眠醒来后只会补一次
（调用方用 `done` 去重），不会因为错过 10 分钟窗口而整天不刷新。
"""
from __future__ import annotations

from datetime import datetime, timedelta

WEEKDAY_SLOTS = ((16, 10), (18, 10), (21, 10))
SATURDAY_SLOTS = ((10, 10),)


def next_fire(now: datetime | None = None) -> datetime:
    now = now or datetime.now()
    best = None
    for offset in range(0, 9):
        d = (now + timedelta(days=offset)).date()
        if d.weekday() < 5:
            slots = WEEKDAY_SLOTS
        elif d.weekday() == 5:
            slots = SATURDAY_SLOTS
        else:
            continue
        for h, m in slots:
            t = datetime(d.year, d.month, d.day, h, m)
            if t > now and (best is None or t < best):
                best = t
    return best or (now + timedelta(hours=1))


def slot_tag(t: datetime) -> str:
    return t.strftime("%Y-%m-%d-%H:%M")
