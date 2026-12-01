# -*- coding: utf-8 -*-
"""数据校验器：L1 结构 / L2 日历连续性 / L3 出处抽样，只读（L3 经官方 fetcher 重抓除外）。

设计见 docs/VERIFY_REPAIR_DESIGN.md。修复（隔离+重采）在 workbench.repair。
运行：
  python -m workbench.verify                 # L1+L2，零网络（日历走缓存）
  python -m workbench.verify --sample        # 追加 L3 出处抽样（默认 10 日，联网节流）
  python -m workbench.verify --keys hs300,turnover_rate
退出码：0 = 无 FAIL；1 = 有 FAIL。报告 data/_verify_report.json。
"""
from __future__ import annotations

import argparse
import importlib
import inspect
import json
import random
from datetime import datetime

import numpy as np
import pandas as pd

from workbench.clock import Clock
from workbench import stockcache
from workbench.core import (DATA, atomic_write_text, audit_daily_continuity, log,
                            stamp_verified, throttle, today_tag, trade_dates)

REPORT = DATA / "_verify_report.json"
MANIFEST = DATA / "_manifest.json"
# R2-03 硬门禁：manifest 数据键 ⊆ REGISTRY ∪ 以下显式豁免。
# _trade_calendar 是交易日历缓存（非 REGISTRY 数据序列），已由 dag_contract 单独断言。
MANIFEST_EXEMPT = {
    "futures_rank_src", "option_cffex_zip", "option_czce_first_seen",
    "option_live", "own_iv", "_trade_calendar",
}

# refetch = (模块, 函数, 类型)：L3 必须走与采集完全相同的函数。
# full = 一次返回全历史（比对全部重叠日）；daily = 逐日接口（只抓样本日，P3 接入）。
REGISTRY = [
    # ---- 日频源缓存 ----
    dict(key="hs300", file="mood_hs300.csv", value="hs300", freq="D", start="2002-01-04",
         step="mood", refetch=("workbench.pipeline.build_mood", "fetch_hs300", "full"),
         range=(0, 1e5), source="sina index_zh_daily_sina sh000300"),
    dict(key="bond10", file="mood_bond10.csv", value="bond10", freq="D", start="2010-01-04",
         step="mood", refetch=("workbench.pipeline.build_mood", "fetch_bond10", "full"),
         range=(0, 20), source="em bond_zh_us_yield_em"),
    dict(key="bond_idx", file="mood_bond_idx.csv", value="bond_idx", freq="D", start="2002-01-03",
         step="mood", refetch=("workbench.pipeline.build_mood", "fetch_bond_idx", "full"),
         sparse=True, sparse_max=3, source="cbond bond_composite_index_cbond（源本身稀疏）"),
    dict(key="fund_index", file="mood_fund_index.csv", value="fund_index", freq="D", start="2000-05-09",
         step="mood", refetch=("workbench.pipeline.build_mood", "fetch_fund_index", "full"),
         range=(0, 1e5), source="sina index_zh_daily_sina sh000011"),
    dict(key="all_pe_lg", file="mood_all_pe_lg.csv", value="all_pe_lg", freq="M", start="1997-12-31",
         step="mood", refetch=("workbench.pipeline.build_mood", "fetch_all_pe", "full"),
         range=(0, 200), source="legulegu stock_market_pe_lg"),
    dict(key="fund_issue", file="mood_fund_issue.csv", value="fund_issue", freq="E", start=None,
         step="mood", refetch=("workbench.pipeline.build_mood", "fetch_fund_issue", "full"),
         source="em fund_new_found_em（源回溯有限）"),
    dict(key="pcr", file="mood_pcr.csv", value="pcr", freq="D", start="2021-01-04",
         step="mood", refetch=("workbench.pipeline.build_mood", "pcr_day", "daily"),
         l3=("workbench.pipeline.build_mood", "l3_fetch_day"),
         range=(0, 10), source="sse option_daily_stats_sse"),
    dict(key="margin", file="mood_margin.csv", value="margin_bal", freq="D", start="2012-09-27",
         step="margin", refetch=("workbench.pipeline.build_margin", "fetch", "full"),
         lag=1, range=(0, 1e6), source="em stock_margin_account_info"),
    dict(key="below_net", file="mood_below_net.csv", value="below_net_ratio", freq="D",
         start="2005-01-05", step="below_net",
         refetch=("workbench.pipeline.build_below_net", "fetch", "full"), lag=1, range=(0, 100),
         source="legulegu stock_a_below_net_asset_statistics"),
    dict(key="breadth", file="mood_breadth.csv", value="pct_above_ma200", freq="D",
         start="2015-10-30", step="breadth", refetch=None, range=(0, 100),
         source="逐股 breadth_prices 派生（MA200 预热后起点）"),
    dict(key="crowding", file="mood_crowding.csv", value="top5_ratio", freq="D",
         start="2015-01-05", step="crowding", refetch=None, range=(0, 100),
         source="逐股 crowding_amounts 派生"),
    dict(key="breadth_advance", file="mood_breadth_advance.csv", value="breadth_score", freq="D",
         start="2015-01-06", step="arms", refetch=None, source="build_arms 派生"),
    dict(key="breadth_extra", file="mood_breadth_extra.csv", value="nh_nl", freq="D",
         start="2015-04-07", step="breadth_extra", refetch=None, source="逐股派生"),
    dict(key="arms", file="mood_arms.csv", value="trin", freq="D", start="2015-01-06",
         step="arms", refetch=None, source="逐股派生"),
    dict(key="cb_history", file="cb_cache/history.csv", value="price", freq="D",
         start="2017-01-03", step="cb", panel=True,
         source="em RPTA_WEB_KZZ_LS 逐券（含退市券）"),
    dict(key="etf_ratio", file="mood_etf_ratio.csv", value="ratio", freq="D", start="2018-01-02",
         step="etf_ratio", refetch=("workbench.pipeline.build_etf_ratio", "l3_fetch_day", "daily"),
         l3=("workbench.pipeline.build_etf_ratio", "l3_fetch_day"),
         lag=1, range=(0, 20), source="sse 份额×东财净值/新浪点位"),
    dict(key="turnover_rate", file="mood_turnover_rate.csv", value="turnover_rate", freq="D",
         start="2015-01-05", step="turnover",
         refetch=("workbench.pipeline.rebuild_turnover", "fetch_sz_raw", "daily"),
         l3=("workbench.pipeline.rebuild_turnover", "l3_fetch_day"),
         range=(0, 20), source="szse/sse 官方分段"),
    dict(key="qvix", file="mood_qvix.csv", value="qvix_300etf", freq="D", start="2015-02-09",
         step="confirm", refetch=("workbench.pipeline.build_confirm", "fetch_qvix_full", "full"),
         max_gap=5, dead_source=True, tail_exempt="2026-11-18", range=(0, 200),
         source="optbbs（当前不可达，历史仅本地缓存）"),
    dict(key="fg_qvix_300etf", file="fear_greed_qvix_300etf.csv", value="qvix", freq="D",
         start="2019-12-23", step="fg", refetch=None, max_gap=5, dead_source=True,
         tail_exempt="2026-11-18", range=(0, 200), source="optbbs（当前不可达）"),
    dict(key="fg_qvix_500etf", file="fear_greed_qvix_500etf.csv", value="qvix", freq="D",
         start=None, step="fg", refetch=None, max_gap=5, dead_source=True,
         tail_exempt="2026-11-18", range=(0, 200), source="optbbs（当前不可达）"),
    dict(key="fg_qvix_market", file="fear_greed_qvix_market.csv", value="qvix", freq="D",
         start=None, step="fg", refetch=None, max_gap=5, dead_source=True,
         tail_exempt="2026-11-18", range=(0, 200), source="optbbs（当前不可达）"),
    # ---- 日频派生序列（修复=重跑归属步骤，不单独重采）----
    dict(key="turning", file="mood_turning.csv", value="bottom_score", freq="D",
         start="2016-01-11", step="mood", refetch=None, source="build_turning 派生"),
    dict(key="tech", file="mood_tech.csv", value="hs300", freq="D", start="2002-01-31",
         step="mood", refetch=None, source="build_turning 派生"),
    dict(key="confirm", file="mood_confirm.csv", value="hs300", freq="D", start="2015-01-06",
         step="confirm", refetch=None, source="build_confirm 派生"),
    dict(key="confirm_limits", file="mood_confirm_limits.csv", value="n_limit_up", freq="D",
         start="2015-01-06", step="confirm", refetch=None, source="build_confirm 派生"),
    # ---- 非日频（L1+覆盖，不做日历门禁）----
    dict(key="a_pb", file="mood_a_pb.csv", value="pb_median", freq="M", start="2005-01-31",
         step="pb", refetch=None, range=(0, 100), source="legulegu stock_a_all_pb"),
    dict(key="m1m2", file="mood_m1m2.csv", value="gap", freq="M", start="2008-01-01",
         step="money_supply", refetch=None, source="em macro_china_money_supply_em"),
    dict(key="fund_position", file="mood_fund_position.csv", value="position", freq="W",
         start="2017-12-04", step="fund_position", refetch=None, range=(0, 100),
         source="legulegu fund_stock_position_lg"),
    dict(key="repurchase", file="mood_repurchase.csv", value="plan_amt", freq="E",
         start="2015-01-01", step="repurchase", refetch=None, source="em stock_repurchase_em"),
    dict(key="holder_change", file="mood_holder_change.csv", value="net_amt", freq="E",
         start="2015-12-01", step="holder_change", refetch=None,
         source="em datacenter 增减持"),
    # ---- 期权专栏（eod 派生日链 + 各所日档源缓存的日期覆盖索引；step=option_chain）----
    # 索引 CSV 由 build_option_chain 从逐日 JSON 缓存汇总（date,n_rows/n_records），
    # 使 CSV 型校验器对期权缓存获得 L1 结构 + L2 日历覆盖；修复=重跑 option_chain 步。
    # refetch 指向写该源缓存的原始采集函数（daily 型，带 force=True 真活源重抓）；
    # 逐值 L3 已由治理侧 _l3_daily 通用分派接入（索引计数 vs 原始日档记录数）。
    dict(key="option_eod", file="option_chain/index_eod.csv", value="n_rows", freq="D",
         start="2017-04-19", step="option_chain", refetch=None, range=(0, 1e6),
         source="四所官方日档+交易所官方IV 解析/远期rebase 派生日链（郑商所存档起点）"),
    dict(key="option_src_czce", file="option_chain/index_src_czce.csv", value="n_records",
         freq="D", start="2017-04-19", step="option_chain",
         refetch=("workbench.option_core", "_czce_daily", "daily"), range=(0, 1e6),
         day_cache="option_chain/cache/czce/{ymd}.json",
         source="czce OptionDataDaily.txt 官方日档"),
    dict(key="option_src_shfe", file="option_chain/index_src_shfe.csv", value="n_records",
         freq="D", start="2023-01-03", step="option_chain",
         refetch=("workbench.option_core", "_shfe_daily", "daily"), range=(0, 1e6),
         day_cache="option_chain/cache/shfe/{ymd}.json",
         source="shfe dailydata/kx 官方日档（存档起点）"),
    dict(key="option_src_gfex", file="option_chain/index_src_gfex.csv", value="n_records",
         freq="D", start="2022-12-26", step="option_chain",
         refetch=("workbench.option_core", "_gfex_daily", "daily"), range=(0, 1e6),
         day_cache="option_chain/cache/gfex/{ymd}.json",
         source="gfex loadList 官方日档（存档起点）"),
    dict(key="option_src_sse", file="option_chain/index_src_sse.csv", value="n_records",
         freq="D", start=None, step="option_chain",
         refetch=("workbench.option_core", "sse_raw", "daily"), range=(0, 1e6),
         day_cache="option_chain/cache/sse/{ymd}.json",
         retain_window=120, source="sse option_risk_indicator_sse（仅最近窗口层，历史不回填）"),
    dict(key="option_src_dce", file="option_chain/index_src_dce.csv", value="n_records",
         freq="E", start=None, step="option_chain",
         refetch=("workbench.option_core", "dce_rows", "daily"), range=(0, 1e6),
         source="sina 快照持仓状态缓存（事件驱动差分，无历史源，不做日历门禁）"),
    # ---- 自建IV 派生日序列（step=own_iv；源缓存为 SSE 日档/CFFEX 月度 zip，修复=重跑 own_iv 步）----
    # 各序列起点=观测起点（CFFEX IO 2019-12、SSE 50 2015-02 等）；refetch=None：
    # 派生序列无单函数重抓口径，L3 由底层期权源索引承担，此处只做 L1/L2+出处。
    dict(key="own_iv_hs300", file="own_iv/hs300.csv", value="iv", freq="D",
         start="2019-12-23", step="own_iv", refetch=None, range=(0, 200),
         source="自建IV：CFFEX IO 官方日线 BS 反推，SSE 510300 官方IV 后备"),
    dict(key="own_iv_zz1000", file="own_iv/zz1000.csv", value="iv", freq="D",
         start="2022-07-22", step="own_iv", refetch=None, range=(0, 200),
         source="自建IV：CFFEX MO 官方日线 BS 反推"),
    dict(key="own_iv_zz500", file="own_iv/zz500.csv", value="iv", freq="D",
         start="2022-09-19", step="own_iv", refetch=None, range=(0, 200),
         source="自建IV：SSE 510500 官方隐含波动率"),
    dict(key="own_iv_kcb", file="own_iv/kcb.csv", value="iv", freq="D",
         start="2023-06-05", step="own_iv", refetch=None, range=(0, 200),
         source="自建IV：SSE 588000/588080 官方IV 均值"),
    dict(key="own_iv_50", file="own_iv/50.csv", value="iv", freq="D",
         start="2015-02-09", step="own_iv", refetch=None, range=(0, 200),
         source="自建IV：SSE 510050 官方IV，CFFEX HO 后备"),
    dict(key="own_iv_allmarket", file="own_iv/allmarket.csv", value="iv", freq="D",
         start="2022-09-19", step="own_iv", refetch=None, range=(0, 200),
         source="自建IV：SSE 50/300/500 三官方IV 均值（全市场代理）"),
    # ---- 期指持仓（CFFEX 前20会员；源缓存按日 + 派生净持仓宽表）----
    # index 只登记新增日期的完整持仓行数；L3 走 day_rank_rows(force=True) 重抓 4 个品种。
    dict(key="futures_rank_cov", file="futures_holdings/index.csv", value="n_rank_rows",
         freq="D", start=None, step="futures",
         refetch=("workbench.pipeline.build_futures", "day_rank_rows", "daily"),
         l3=("workbench.pipeline.build_futures", "l3_fetch_day"),
         range=(0, 1e6), source="cffex.com.cn 成交持仓排名前20会员（逐日逐品种）"),
    dict(key="futures_net", file="futures_net.csv", value="TOTAL", freq="D", start=None,
         step="futures", refetch=None, range=(-1e7, 1e7),
         source="CFFEX 前20会员持买单/卖单派生：多单-空单（四品种合计）"),
    dict(key="futures_net_citic", file="futures_net.csv", value="CITIC", freq="D", start=None,
         step="futures", refetch=None, range=(-1e7, 1e7),
         source="CFFEX 前20会员派生：中信期货(代客)净持仓"),
    dict(key="futures_net_gtja", file="futures_net.csv", value="GTJA", freq="D", start=None,
         step="futures", refetch=None, range=(-1e7, 1e7),
         source="CFFEX 前20会员派生：国泰君安(代客)净持仓"),
    dict(key="futures_net_if", file="futures_net.csv", value="IF", freq="D", start=None,
         step="futures", refetch=None, range=(-1e7, 1e7),
         source="CFFEX 前20会员派生：IF 净持仓"),
    dict(key="futures_net_ih", file="futures_net.csv", value="IH", freq="D", start=None,
         step="futures", refetch=None, range=(-1e7, 1e7),
         source="CFFEX 前20会员派生：IH 净持仓"),
    dict(key="futures_net_ic", file="futures_net.csv", value="IC", freq="D", start=None,
         step="futures", refetch=None, range=(-1e7, 1e7),
         source="CFFEX 前20会员派生：IC 净持仓"),
    dict(key="futures_net_im", file="futures_net.csv", value="IM", freq="D", start=None,
         step="futures", refetch=None, range=(-1e7, 1e7),
         source="CFFEX 前20会员派生：IM 净持仓"),
    dict(key="futures_history", file="futures_history/index.csv", value="n_members",
         freq="D", start=None, step="futures", refetch=None, range=(0, 1000),
         source="CFFEX 前20会员派生：逐日回看快照覆盖索引"),
]

BY_KEY = {e["key"]: e for e in REGISTRY}


def load_entry(entry):
    """读产物为主列序列；返回 (series, frame)。文件缺失抛 FileNotFoundError。

    panel=True：逐券明细（cb_history）按“日期覆盖”校验，不假定一行一日。
    """
    df = pd.read_csv(DATA / entry["file"])
    if entry.get("panel"):
        if "date" not in df.columns:
            raise ValueError("panel 缺 date 列")
        dates = pd.to_datetime(df["date"], errors="coerce").dropna().drop_duplicates()
        s = pd.Series(1.0, index=dates.sort_values(), name=entry["key"])
        return s, df
    dcol = "date" if "date" in df.columns else df.columns[0]
    df[dcol] = pd.to_datetime(df[dcol], errors="coerce")
    vcol = entry.get("value")
    if vcol not in df.columns:
        num = df.select_dtypes("number").columns
        vcol = num[0] if len(num) else None
    if vcol is None:
        raise ValueError("无数值列")
    s = df.set_index(dcol)[vcol]
    s.name = entry["key"]
    return s, df


def check_l1(entry, s):
    reasons, verdict = [], "PASS"

    def fail(msg):
        nonlocal verdict
        reasons.append(msg)
        verdict = "FAIL"

    if s.index.isna().any():
        fail(f"日期无法解析 {int(s.index.isna().sum())} 行")
    s = s[~s.index.isna()]
    if s.index.duplicated().any():
        fail(f"重复日期 {int(s.index.duplicated().sum())} 行")
    if not s.index.is_monotonic_increasing:
        fail("日期乱序")
    v = pd.to_numeric(s, errors="coerce")
    if v.notna().sum() == 0:
        fail("主列全空")
    elif v.notna().mean() < 0.5:
        reasons.append(f"主列非空率 {v.notna().mean():.0%}（预热段？）")
        verdict = "WARN" if verdict == "PASS" else verdict
    rng = entry.get("range")
    if rng:
        bad = v[(v < rng[0]) | (v > rng[1])]
        if len(bad):
            fail(f"值域越界 {len(bad)} 行（允许 {rng}），如 {bad.index[0].date()}={bad.iloc[0]:.4g}")
    vv = v.dropna()
    if len(vv):
        lo, hi = vv.index.min(), vv.index.max()
        inner = v[(v.index >= lo) & (v.index <= hi)]
        n_inner_nan = int(inner.isna().sum())
        if n_inner_nan:
            reasons.append(f"主列内部空值 {n_inner_nan} 行（非预热段）")
            verdict = "WARN" if verdict == "PASS" else verdict
    if len(s) < 20:
        reasons.append(f"样本过短 {len(s)} 行")
        verdict = "WARN" if verdict == "PASS" else verdict
    return verdict, reasons, s.sort_index()


def check_l2(entry, s, cal, no_network, now=None):
    """日频对照官方日历。豁免：sparse 源内短缺口、死源尾部。T+1 用 lag 裁尾。

    now 仅用于测试注入（盘前/盘中/收盘）；生产调用不传，取系统时间。
    """
    if entry["freq"] != "D":
        return "PASS", [], None
    if cal is None:
        return "WARN", ["无交易日历缓存且 --no-network，L2 跳过"], None
    lag = int(entry.get("lag", 0))
    try:
        end = Clock(tuple(cal)).expected(lag, now=now).strftime("%Y%m%d")
    except Exception:
        # 日历异常时退回旧口径，保证校验器不因时钟问题整体失败
        end = cal[-(lag + 1)] if lag and len(cal) > lag else cal[-1]
    cal_w = [d for d in cal if d <= end]
    # 审计日期覆盖（而非值 NaN）：派生序列预热段值空但日期齐全，属正常；
    # 值级空值由 L1 内部空值检查负责。重复日期去重防 reindex 崩溃（L1 已判 FAIL）。
    presence = pd.Series(1.0, index=s.index[~s.index.duplicated()], name=entry["key"])
    _, rep = audit_daily_continuity(
        presence, cal_w, max_gap=int(entry.get("max_gap", 7)), label=entry["key"],
        expected_start=entry.get("start"), raise_on_hard=False)
    reasons, verdict = [], "PASS"
    gaps = list(rep["hard_gaps"])
    # audit 窗口止于序列末日，尾部截断它看不见；这里单独补尾部覆盖检查。
    if len(s):
        tail = [d for d in cal_w if d > s.index.max().strftime("%Y%m%d")]
        if tail:
            gaps.append({"start": str(pd.Timestamp(tail[0]).date()),
                         "end": str(pd.Timestamp(tail[-1]).date()),
                         "n": len(tail), "tail": True})
    for g in gaps:
        if entry.get("tail_exempt") and g["start"] >= entry["tail_exempt"]:
            reasons.append(f"死源尾部豁免 {g['start']}~{g['end']}({g['n']}日)")
            verdict = "WARN" if verdict == "PASS" else verdict
        elif g.get("tail") and g["n"] <= int(entry.get("max_gap", 7)):
            reasons.append(f"尾部 {g['n']} 日未覆盖（待发布或短缺口）")
            verdict = "WARN" if verdict == "PASS" else verdict
        elif entry.get("sparse") and g["n"] <= int(entry.get("sparse_max", 3)):
            reasons.append(f"稀疏源缺口 {g['start']}~{g['end']}({g['n']}日)")
            verdict = "WARN" if verdict == "PASS" else verdict
        else:
            reasons.append(f"硬缺口 {g['start']}~{g['end']}({g['n']}日)")
            verdict = "FAIL"
    if rep["interpolated"]:
        reasons.append(f"短缺口 {len(rep['interpolated'])} 日（采集端应已插值登记）")
        verdict = "WARN" if verdict == "PASS" else verdict
    rw = entry.get("retain_window")
    if rw and len(s) > int(rw) + int(entry.get("max_gap", 7)):
        reasons.append(f"窗口层 {len(s)} 日超保留期 {rw}（滚动清理可能失效）")
        verdict = "WARN" if verdict == "PASS" else verdict
    return verdict, reasons, rep


def _sample_dates(idx, n):
    idx = list(idx)
    if len(idx) <= n:
        return idx
    picks = {idx[0], idx[-1], idx[len(idx) // 4], idx[len(idx) // 2], idx[3 * len(idx) // 4]}
    rng = random.Random(42)
    while len(picks) < n:
        picks.add(rng.choice(idx))
    return sorted(picks)


def _l3_daily(entry, s, n):
    """daily 型：只重抓分层样本日，走与采集相同的函数与公式。

    REGISTRY 带 `l3=(模块, 函数)` 的序列走统一 `fetch_day(ds)` 接口；
    新增序列只需登记该字段，不必再改校验器。期权源索引仍需按交易所分派。
    """
    dates = _sample_dates(s.dropna().index, n)
    key = entry["key"]
    got = {}
    cache_first = False
    l3 = entry.get("l3")
    bad_fetch = 0
    if l3:
        fn = getattr(importlib.import_module(l3[0]), l3[1])
        for d in dates:
            try:
                v = fn(d.strftime("%Y%m%d"))
                if v is not None and np.isfinite(v):
                    got[d] = float(v)
            except Exception:
                bad_fetch += 1
                continue
        if bad_fetch:
            log(f"  [L3] {key} 样本日重抓失败 {bad_fetch}/{len(dates)}")
    elif key.startswith("option_src_"):
        ex = key.rsplit("_", 1)[-1]
        if ex == "dce":
            return "WARN", ["dce 为 sina 当前快照差分，无历史源，L3 跳过"], None
        oc = importlib.import_module(entry["refetch"][0])
        # 索引 n_records 计的是逐日源缓存原始记录数，refetch 登记为写该缓存的
        # 原始日档函数（*_rows 是过滤后解析层，计数口径不同，不得用于此比对）。
        fn = getattr(oc, entry["refetch"][1])
        force = "force" in inspect.signature(fn).parameters
        cache_first = not force
        for d in dates:
            try:
                rows = fn(d.strftime("%Y-%m-%d"), **({"force": True} if force else {}))
                got[d] = float(len(rows))
            except Exception:
                continue
    else:
        return "WARN", [f"daily 型 L3 未接入 {key}"], None
    pairs = [(d, float(s.loc[d]), got[d]) for d in dates if d in got and np.isfinite(got[d])]
    if not pairs:
        return "WARN", ["L3 样本日重抓全失败，跳过"], None
    tol = float(entry.get("tol", 1e-6))
    bad = [(d, a, b) for d, a, b in pairs if abs(a - b) > tol * max(1.0, abs(b))]
    detail = {"compared": len(pairs), "mismatch": len(bad)}
    if bad:
        detail["bad_days"] = [str(d.date()) for d, _, _ in bad]
        ex = [f"{d.date()}:{a:.6g}≠{b:.6g}" for d, a, b in bad[:10]]
        return "FAIL", [f"L3 样本日与官方源不符 {len(bad)}/{len(pairs)}：{'; '.join(ex)}"], detail
    if cache_first:
        return "WARN", [f"L3 样本 {len(pairs)} 日与源缓存相符"
                        "（缓存优先：命中日为索引-源缓存一致性复核，非活源重抓）"], detail
    return "PASS", [f"L3 样本 {len(pairs)} 日逐值相符"], detail


def check_l3(entry, s, n, no_network):
    spec = entry.get("refetch")
    if not spec or no_network:
        return "PASS", [], None
    if entry.get("dead_source"):
        try:
            fg = importlib.import_module("workbench.pipeline.build_fear_greed")
            if not fg.qvix_source_ok():
                return "WARN", ["死源不可达，L3 跳过（历史无法对活源复核）"], None
        except Exception as ex:  # noqa: BLE001
            return "WARN", [f"死源探测失败 {type(ex).__name__}: {str(ex)[:80]}"], None
    mod_name, fn_name, kind = spec
    if kind == "daily":
        try:
            return _l3_daily(entry, s, n)
        except Exception as ex:  # noqa: BLE001
            return "WARN", [f"L3 逐日校验异常 {type(ex).__name__}: {str(ex)[:100]}"], None
    try:
        fn = getattr(importlib.import_module(mod_name), fn_name)
        throttle()
        fresh = fn()
    except Exception as ex:  # noqa: BLE001
        return "WARN", [f"L3 重抓异常 {type(ex).__name__}: {str(ex)[:100]}"], None
    if fresh is None or len(fresh) == 0:
        return "WARN", ["L3 重抓返回空，跳过"], None
    if isinstance(fresh, pd.DataFrame):
        if "date" in fresh.columns:
            fresh = fresh.set_index("date")
        if entry["value"] not in fresh.columns:
            return "WARN", [f"L3 重抓缺少主列 {entry['value']}"], None
        fresh = fresh[entry["value"]]
    fresh = fresh.copy()
    fresh.index = pd.to_datetime(fresh.index)
    overlap = s.index.intersection(fresh.index)
    if len(overlap) < max(20, len(s) // 2):
        return "WARN", [f"L3 重叠日过少 {len(overlap)}/{len(s)}"], None
    a = pd.to_numeric(s.loc[overlap], errors="coerce")
    b = pd.to_numeric(fresh.loc[overlap], errors="coerce")
    tol = float(entry.get("tol", 1e-6))
    bad = (a - b).abs() > tol * b.abs().clip(lower=1.0)
    bad = bad & a.notna() & b.notna()
    detail = {"compared": int(len(overlap)), "mismatch": int(bad.sum())}
    if bad.any():
        ex = [f"{d.date()}:{a.loc[d]:.6g}≠{b.loc[d]:.6g}" for d in a.index[bad][:10]]
        return "FAIL", [f"L3 与官方源不符 {int(bad.sum())}/{len(overlap)} 日：{'; '.join(ex)}"], detail
    return "PASS", [f"L3 全重叠 {len(overlap)} 日逐值相符"], detail


def check_stock(code, dirname="stock_daily", no_network=False):
    """单只逐股缓存复检：L1 close/amount + 可选 L3 新浪逐值。"""
    import akshare as ak
    try:
        if dirname == "stock_daily":
            df = stockcache.read(code)
        else:
            df = pd.read_csv(DATA / dirname / f"{code}.csv")
            if "date" not in df.columns:
                raise ValueError("缺 date 列")
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
    except Exception as ex:  # noqa: BLE001
        return "FAIL", [f"读取失败 {type(ex).__name__}: {str(ex)[:60]}"]
    reasons, verdict = [], "PASS"
    fresh = None
    if not no_network:
        try:
            throttle()
            fresh = ak.stock_zh_a_hist_sina(symbol=code)
            fresh["date"] = pd.to_datetime(fresh["date"], errors="coerce")
        except Exception as ex:  # noqa: BLE001
            reasons.append(f"L3 重抓失败 {type(ex).__name__}")
            verdict = "WARN"
    expected = {"breadth_prices": ("close",), "crowding_amounts": ("amount",),
                "stock_daily": ("close", "amount")}.get(dirname, ("close", "amount"))
    for col in expected:
        hi = 1e5 if col == "close" else 1e13
        if col not in df.columns:
            verdict = "FAIL"
            reasons.append(f"缺列 {col}")
            continue
        s = df.dropna(subset=["date"]).set_index("date")[col]
        v1, r1, s = check_l1(dict(key=code, range=(0, hi)), s)
        if v1 == "FAIL":
            verdict = "FAIL"
            reasons += list(r1)
            continue
        if fresh is not None and col in fresh.columns:
            fs = fresh.dropna(subset=["date"]).set_index("date")[col]
            ov = s.index.intersection(fs.index)
            a = pd.to_numeric(s.loc[ov], errors="coerce")
            b = pd.to_numeric(fs.loc[ov], errors="coerce")
            mis = ((a - b).abs() > 1e-6 * b.abs().clip(lower=1.0)) & a.notna() & b.notna()
            if mis.any():
                verdict = "FAIL"
                reasons.append(f"{col} L3 不符 {int(mis.sum())}/{len(ov)} 日")
    return verdict, reasons


def check_per_stock(n=20, no_network=False):
    """逐股缓存抽样校验：L1 结构 + L3 对新浪全历史逐值比对。

    逐股停牌缺口属正常，不做 L2。坏文件清单供 repair 隔离后续抓。
    """
    import akshare as ak
    # 统一缓存：一次抽样同时校验 close/amount；repair 可按目录 stock_daily 隔离。
    if stockcache.source() == "stock_daily":
        codes = stockcache.codes()
        picks = random.Random(42).sample(codes, min(n, len(codes))) if codes else []
        bad = []
        for code in picks:
            try:
                df = stockcache.read(code)
                df["date"] = pd.to_datetime(df["date"], errors="coerce")
                reasons = []
                fresh = None
                if not no_network:
                    throttle()
                    fresh = ak.stock_zh_a_hist_sina(symbol=code)
                    fresh["date"] = pd.to_datetime(fresh["date"], errors="coerce")
                for col, hi in (("close", 1e5), ("amount", 1e13)):
                    s = df.dropna(subset=["date"]).set_index("date")[col]
                    v1, r1, s = check_l1(dict(key=code, range=(0, hi)), s)
                    if v1 == "FAIL":
                        reasons += list(r1)
                        continue
                    if fresh is not None and col in fresh.columns:
                        fs = fresh.dropna(subset=["date"]).set_index("date")[col]
                        ov = s.index.intersection(fs.index)
                        a = pd.to_numeric(s.loc[ov], errors="coerce")
                        b = pd.to_numeric(fs.loc[ov], errors="coerce")
                        mis = ((a - b).abs() > 1e-6 * b.abs().clip(lower=1.0)) & a.notna() & b.notna()
                        if mis.any():
                            reasons.append(f"{col} L3 不符 {int(mis.sum())}/{len(ov)} 日")
                if reasons:
                    bad.append({"code": code, "reasons": reasons[:6]})
            except Exception as ex:  # noqa: BLE001
                bad.append({"code": code, "reasons": [f"{type(ex).__name__}: {str(ex)[:60]}"]})
        log(f"  [逐股] stock_daily: 抽样 {len(picks)}，坏 {len(bad)}")
        return {"stock_daily": {"sampled": len(picks), "bad": bad}}

    out = {}
    for dirname, col, hi in (("breadth_prices", "close", 1e5),
                             ("crowding_amounts", "amount", 1e13)):
        files = sorted((DATA / dirname).glob("*.csv"))
        if not files:
            out[dirname] = {"sampled": 0, "bad": []}
            continue
        picks = random.Random(42).sample(files, min(n, len(files)))
        bad = []
        for fp in picks:
            code = fp.stem
            try:
                d = pd.read_csv(fp)
                d["date"] = pd.to_datetime(d["date"], errors="coerce")
                s = d.set_index("date")[col]
                v1, r1, s = check_l1(dict(key=code, range=(0, hi)), s)
                reasons = list(r1)
                if v1 == "FAIL":
                    bad.append({"code": code, "reasons": reasons})
                    continue
                if not no_network:
                    throttle()
                    f = ak.stock_zh_a_hist_sina(symbol=code)
                    f["date"] = pd.to_datetime(f["date"])
                    fs = f.set_index("date")[col]
                    ov = s.index.intersection(fs.index)
                    a = pd.to_numeric(s.loc[ov], errors="coerce")
                    b = pd.to_numeric(fs.loc[ov], errors="coerce")
                    mis = ((a - b).abs() > 1e-6 * b.abs().clip(lower=1.0)) & a.notna() & b.notna()
                    if mis.any():
                        reasons.append(f"L3 不符 {int(mis.sum())}/{len(ov)} 日")
                        bad.append({"code": code, "reasons": reasons})
            except Exception as ex:
                bad.append({"code": code, "reasons": [f"{type(ex).__name__}: {str(ex)[:60]}"]})
        out[dirname] = {"sampled": len(picks), "bad": bad}
        log(f"  [逐股] {dirname}: 抽样 {len(picks)}，坏 {len(bad)}")
    return out


def run_verify(keys=None, sample=0, no_network=False, per_stock=0, write=True):
    manifest = {}
    if MANIFEST.exists():
        try:
            manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        except Exception:
            pass
    cal = None
    try:
        cal = trade_dates("19900101", today_tag())
    except Exception as e:
        if not no_network:
            raise
        log(f"[verify] 无日历缓存：{type(e).__name__}")
    entries, n_fail = {}, 0
    for e in REGISTRY:
        if keys and e["key"] not in keys:
            continue
        rec = {"file": e["file"], "freq": e["freq"], "source": e.get("source", "")}
        try:
            s, _ = load_entry(e)
        except FileNotFoundError:
            rec.update(verdict="FAIL", reasons=["文件缺失（新 clone 先跑 start_site.py）"])
            entries[e["key"]] = rec
            n_fail += 1
            continue
        except Exception as ex:
            rec.update(verdict="FAIL", reasons=[f"读取失败 {type(ex).__name__}: {str(ex)[:80]}"])
            entries[e["key"]] = rec
            n_fail += 1
            continue
        v1, r1, s = check_l1(e, s)
        v2, r2, rep = check_l2(e, s, cal, no_network)
        v3, r3, det = ("PASS", [], None)
        if sample and v1 != "FAIL":
            try:
                v3, r3, det = check_l3(e, s, sample, no_network)
            except Exception as ex:  # noqa: BLE001
                v3, r3, det = "WARN", [f"L3 未捕获异常 {type(ex).__name__}: {str(ex)[:100]}"], None
        verdict = "FAIL" if "FAIL" in (v1, v2, v3) else "WARN" if "WARN" in (v1, v2, v3) else "PASS"
        reasons = r1 + r2 + r3
        if e["key"] not in manifest:
            reasons.append("出处未知（无 manifest 登记，老版本/AI 数据嫌疑）")
            verdict = "WARN" if verdict == "PASS" else verdict
        rec.update(verdict=verdict, reasons=reasons, n=int(len(s)),
                   start=str(s.index.min().date()), end=str(s.index.max().date()))
        if rep:
            rec["continuity"] = {k: rep[k] for k in ("n_calendar", "n_present", "hard_gaps")}
            rec["continuity"]["interpolated_n"] = len(rep["interpolated"])
        if det:
            rec["l3"] = det
        entries[e["key"]] = rec
        n_fail += verdict == "FAIL"
        if write and verdict != "FAIL" and e["key"] in manifest:
            # 只给已有出处登记的数据盖校验章；不为「出处未知」的老数据新建条目，
            # 否则 WARN 会被自己掩盖。stamp_verified 只写 verified_*，不改 collected_*。
            stamp_verified(e["key"], verdict=verdict)
        log(f"  [{verdict:4s}] {e['key']:<18} {rec.get('n', 0):>5} 行  "
            f"{rec.get('start', '—')}~{rec.get('end', '—')}  {'；'.join(reasons[:3])}")
    ps = check_per_stock(per_stock, no_network) if per_stock else None
    if ps:
        n_fail += sum(len(v["bad"]) for v in ps.values())
    report = {"generated_at": datetime.now().isoformat(timespec="seconds"),
              "sample": sample, "no_network": no_network,
              "n_entries": len(entries), "n_fail": n_fail, "entries": entries,
              "per_stock": ps}
    if write:
        atomic_write_text(REPORT, json.dumps(report, ensure_ascii=False, indent=1))
        log(f"[verify] {len(entries)} 序列，FAIL {n_fail}，报告 {REPORT}")
    else:
        log(f"[verify] {len(entries)} 序列，FAIL {n_fail}（write=False，未写报告/未盖章）")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="数据校验（设计见 docs/VERIFY_REPAIR_DESIGN.md）")
    ap.add_argument("--sample", nargs="?", const=10, default=0, type=int,
                    help="启用 L3 出处抽样（默认 10 日；full 型源比对全重叠日）")
    ap.add_argument("--no-network", action="store_true", help="禁止联网（L3 跳过，日历走缓存）")
    ap.add_argument("--keys", default="", help="逗号分隔，只校验指定序列")
    ap.add_argument("--per-stock", nargs="?", const=20, default=0, type=int,
                    help="逐股缓存抽样校验（默认每目录 20 只）")
    a = ap.parse_args()
    keys = [k.strip() for k in a.keys.split(",") if k.strip()] or None
    rep = run_verify(keys=keys, sample=a.sample, no_network=a.no_network,
                     per_stock=a.per_stock)
    return 1 if rep["n_fail"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
