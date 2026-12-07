# -*- coding: utf-8 -*-
"""每日复盘子系统（v0，零新采集）。

分层：contract（契约）→ catalog/sources（取数）→ analytics/forecasts（原语）
      → sections（插件章节）→ build（编排/归档/发布）。

设计文档见 docs/REVIEW_DESIGN.md。所有数据均来自已落盘产物，
不发网络请求、不写任何源缓存、不改 daily_reports 契约。
"""
from __future__ import annotations

from workbench.review.contract import (ARCHIVE_NAME, DISCLAIMER, PRODUCT_NAME,
                                      REQUIRED_KEYS, SCHEMA_VERSION)

__all__ = ["SCHEMA_VERSION", "REQUIRED_KEYS", "DISCLAIMER", "ARCHIVE_NAME", "PRODUCT_NAME"]
