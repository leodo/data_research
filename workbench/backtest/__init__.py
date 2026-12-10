# -*- coding: utf-8 -*-
"""回测底座消费者入口（W3 Phase 2）。

回测/研究脚本用 :func:`workbench.backtest.base.assert_fresh` 在入口校验新鲜度，
用 :func:`workbench.backtest.base.load_adj` 显式加载后复权收盘价；看板不消费本包。

设计依据：docs/design/BACKTEST_BASE_OPS.md §6（消费者契约）。
"""
from __future__ import annotations

from workbench.backtest.base import (
    ADJ,
    ASSETS,
    DELISTED,
    MAX_LAG,
    SECTOR_CONS,
    SECTOR_HIST,
    BaseAssetError,
    BaseAssetsStatusError,
    StaleBaseError,
    assert_fresh,
    load_adj,
    read_status,
    status_path,
)

__all__ = [
    "ADJ",
    "ASSETS",
    "DELISTED",
    "MAX_LAG",
    "SECTOR_CONS",
    "SECTOR_HIST",
    "BaseAssetError",
    "BaseAssetsStatusError",
    "StaleBaseError",
    "assert_fresh",
    "load_adj",
    "read_status",
    "status_path",
]
