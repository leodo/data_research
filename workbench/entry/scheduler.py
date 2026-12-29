# -*- coding: utf-8 -*-
"""增量刷新调度：算下一次触发时刻，而不是每 20 秒轮询。

收盘后 16:10 起每小时检查一次，直到 23:10，另加次日 00:10 一档
（深交所官方 xlsx 常在 23:10 后至午夜发布，如 12-25/12-28 两次均如此，
无 00:10 档则当日净买卖柱状图要等次日 16:10 才补齐）；交易日与非交易日 alike；
周六额外保留 10:10 的周频档。每次只跑探针判定落后的步骤，产物已到
应到日期的步骤会跳过，不重复抓。

机器休眠错过时点后，醒来只会补触发一次（调用方用 `done` 去重），
不会因为错过某个整点而把当天剩余窗口全部补跑。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta

# 00:10 / 16:10 / 17:10 / … / 23:10：覆盖收盘后到深夜的数据披露窗口。
# 沿用 :10 而不是整点，是为了避开整点系统任务，也与既有日志/文档口径一致。
HOURLY_SLOTS = ((0, 10),) + tuple((h, 10) for h in range(16, 24))
SATURDAY_EXTRA_SLOTS = ((10, 10),)


def slots_of(day: date) -> tuple[tuple[int, int], ...]:
    """某天要检查的时点；周六在每小时档之外多加一个 10:10 周频档。"""
    slots = HOURLY_SLOTS
    if day.weekday() == 5:
        slots = SATURDAY_EXTRA_SLOTS + slots
    return slots


def next_fire(now: datetime | None = None) -> datetime:
    now = now or datetime.now()
    best = None
    # 多扫一天，确保当天最后一个窗口过后能找到次日 16:10。
    for offset in range(0, 9):
        d = (now + timedelta(days=offset)).date()
        for h, m in slots_of(d):
            t = datetime(d.year, d.month, d.day, h, m)
            if t > now and (best is None or t < best):
                best = t
    return best or (now + timedelta(hours=1))


def slot_tag(t: datetime) -> str:
    return t.strftime("%Y-%m-%d-%H:%M")


def is_hourly_slot(t: datetime) -> bool:
    """是否属于 00:10 / 16–23 点的每小时重试窗口（供日志/诊断使用）。"""
    return (t.hour, t.minute) in HOURLY_SLOTS
