# -*- coding: utf-8 -*-
"""研究脚本共用的通达信扩展行情（MAC-EX）小工具。

只做连接/枚举/取 K 线三件事，缓存与业务口径留给调用方；每个请求都走 core.throttle。
依赖项目内 vendored 的 `research/_vendor_eltdx`（eltdx>=3.3.7）。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent / "_vendor_eltdx"))

from eltdx.ex import MacExClient  # noqa: E402
from eltdx.mac import Period  # noqa: E402

from workbench.core import throttle  # noqa: E402


def connect() -> MacExClient:
    """并发探活后返回一个可用的 MAC-EX 客户端（调用方负责 with/close）。"""
    return MacExClient.from_best_host(timeout=10.0, ping_timeout=4.0)


def instruments(c: MacExClient, market: int, page: int = 600) -> list:
    """枚举某市场当前上市标的（分页）。"""
    out, start = [], 0
    while True:
        throttle()
        rows = c.instruments(market, start=start, count=page)
        if not rows:
            return out
        out.extend(rows)
        start += len(rows)


def bars(c: MacExClient, market: int, code: str, period: Period, count: int = 800):
    """取一页 K 线（TDX 单次最多 800 根；翻页由调用方用 start 控制）。"""
    throttle()
    return c.goods_kline(market, code, period=period, count=count)
