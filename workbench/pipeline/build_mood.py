# -*- coding: utf-8 -*-
"""情绪面板编排入口：数据源/面板计算已拆到 mood_core，保留 main 作为 DAG 入口。"""
from __future__ import annotations

import time

import pandas as pd

from workbench.pipeline.mood_core import *  # noqa: F401,F403
from workbench.core import today
from workbench.pipeline.mood_core import (METRIC_BUILDERS, build_composite,
    build_erp_attrib, build_macro_panels, build_signal_panels, calc_compare_panel,
    calc_crowding_panel, ensure_min_panels, hs300_close_series, last_data_date,
    load_sources, log, trade_dates, write_output)

def main():
    t0 = time.time()
    log("=" * 60)
    log("情绪指标面板构建（公开数据自算版）")
    log("=" * 60)

    src = load_sources()
    # 归因卡片与 rp 警示都读 mood_erp_attrib.csv，必须在指标面板之前落盘；
    # 复用上面已加载的 PE / 国债序列，不额外发请求。
    build_erp_attrib(src)
    panels = {}
    for key, fn in METRIC_BUILDERS:
        p = fn(src)
        if p:
            panels[key] = p
    try:
        ensure_min_panels(panels)
    except RuntimeError as e:
        log(f"[跳过] {e}；保留上一版 mood_data.json，不发布残缺面板")
        raise SystemExit(2)

    compare_panel = calc_compare_panel()
    macro_panels = build_macro_panels()
    crowding_panel = calc_crowding_panel()

    # 共振板依赖 load_sources() 刚落盘的各源缓存，且会生成 mood_tech.csv 供技术位置卡片读取，
    # 因此必须先于 build_signal_panels()。build_turning.py 亦可独立运行重算。
    try:
        from workbench.pipeline import build_turning
        turning_panel = build_turning.build()
    except Exception as e:
        log(f"    [turning] 共振信号板构建失败: {e}")
        turning_panel = None
    signal_panels = build_signal_panels()

    hs_close = hs300_close_series()
    data_date = last_data_date(panels, macro_panels, signal_panels,
                               turning_panel, hs_close)
    try:
        # 日历需覆盖本周剩余交易日，才能判断最后一周是否完结；缓存含未来排期。
        cal_end = (today() + pd.Timedelta(days=14)).strftime("%Y%m%d")
        calendar = trade_dates("19900101", cal_end)
    except Exception as e:  # noqa: BLE001
        log(f"    [calendar] 交易日历不可用（{type(e).__name__}），partial 退回观测日判断: {e}")
        calendar = []
    composite, comp_hist, comp_meta = build_composite(
        panels, as_of=data_date, calendar=calendar)
    write_output(panels, compare_panel, macro_panels, crowding_panel,
                 signal_panels, turning_panel, composite, comp_hist, comp_meta, t0,
                 data_date=data_date, hs_close=hs_close)


if __name__ == "__main__":
    main()
