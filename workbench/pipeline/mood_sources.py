# -*- coding: utf-8 -*-
"""mood 纯源 fetcher：只抓取、不算面板（从 mood_core 抽出，2026-12-30）。

口径纪律与原 mood_core 内定义一致：节流 0.35s、只取当日及以前、sjoin 归一。
mood_core 仍重导出这四个函数，REGISTRY 的 refetch 路径
（workbench.pipeline.mood_core.fetch_*）与 load_sources 调用点不变。
"""
from __future__ import annotations

import akshare as ak
import pandas as pd

from workbench.core import sjoin, throttle, today


# 3) 新基金发行：按成立日期聚合募集份额，近90日滚动日均
def fetch_fund_issue():
    throttle(0.35)
    d = ak.fund_new_found_em()
    d["成立日期"] = pd.to_datetime(d["成立日期"], errors="coerce")
    d["募集份额"] = pd.to_numeric(d["募集份额"], errors="coerce")
    g = d.dropna(subset=["成立日期", "募集份额"]).groupby("成立日期")["募集份额"].sum()
    g = g[g > 0].sort_index()
    g = g[g.index <= today()]
    return sjoin(g, "fund_issue")


# 基金指数（代理 pgjj_zsy / zzpgnh）
def fetch_fund_index():
    throttle(0.35)
    d = ak.index_zh_daily_sina(symbol="sh000011")  # 上证基金指数
    d["date"] = pd.to_datetime(d["date"])
    return sjoin(d.set_index("date")["close"], "fund_index")


# 神奇指标分子：沪深300全收益（用沪深300价格指数代理）
def fetch_hs300():
    throttle(0.35)
    d = ak.index_zh_daily_sina(symbol="sh000300")
    d["date"] = pd.to_datetime(d["date"])
    return sjoin(d.set_index("date")["close"], "hs300")


# 神奇指标分母：中债综合财富指数
def fetch_bond_idx():
    throttle(0.35)
    d = ak.bond_composite_index_cbond(indicator="财富", period="总值")
    d["date"] = pd.to_datetime(d["date"])
    return sjoin(d.set_index("date")["value"], "bond_idx")
