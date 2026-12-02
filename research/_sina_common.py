# -*- coding: utf-8 -*-
"""研究脚本共用的新浪行情读取（指数/期货分钟线、日线）。

只做「取 JSON」这一层，缓存策略留给调用方；每次请求都走 workbench.core.throttle。
"""
from __future__ import annotations

import json

import requests

from workbench.core import throttle

HDR = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"}
IDX_URL = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20t=/"
           "CN_MarketDataService.getKLineData")
FUT_URL = ("https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/"
           "InnerFuturesNewService.getFewMinLine")


def _jsonp(text: str):
    return json.loads(text[text.index("(") + 1: text.rindex(")")])


def index_kline(symbol: str, scale: str, datalen: int = 1023) -> list[dict]:
    """指数/ETF 分钟线或日线（scale=5/15/30/60/240）。"""
    throttle()
    r = requests.get(IDX_URL, params={"symbol": symbol, "scale": scale, "ma": "no",
                                      "datalen": str(datalen)}, headers=HDR, timeout=15)
    return _jsonp(r.text)


def fut_minline(symbol: str, typ: str = "5") -> list[dict]:
    """期货分钟线（typ=1/5/15/30/60），主力连续或具体合约。"""
    throttle()
    r = requests.get(FUT_URL, params={"symbol": symbol, "type": typ},
                     headers=HDR, timeout=15)
    return _jsonp(r.text)
