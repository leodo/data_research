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
from workbench.registry import REGISTRY

REPORT = DATA / "_verify_report.json"
MANIFEST = DATA / "_manifest.json"
# R2-03 硬门禁：manifest 数据键 ⊆ REGISTRY ∪ 以下显式豁免。
# _trade_calendar / option_trade_cal 都是交易日历缓存的出处章（非 REGISTRY 数据序列），
# 前者由 core.trade_dates 盖、后者由 option_core._trading_days 盖；dag_contract 单独断言前者。
MANIFEST_EXEMPT = {
    # 2026-12-21 升贴水整合批补两键（逐键理由对齐既有格式）：
    # _schema：core.write_manifest 写入的元数据标量（{"_schema": 2, **entries}），非数据键。
    # zz2000_index_cache：东财 index_zh_hist_em 932000（中证2000）原始收盘缓存，
    # build_fear_greed.fetch_zz2000_index 消费后派生恐惧贪婪序列进 REGISTRY；
    # 源缓存本身无 value 列语义（同 futures_rank_src 先例）。
    "_schema", "zz2000_index_cache",
    # 2026-12-21 补一键：mood_bond10_raw——东财 bond_zh_us_yield_em 国债10Y原始收盘缓存，
    # mood_core.fetch 盖章登记、factor_formula_golden 与 composite 收益率组件消费后派生序列；
    # 源缓存本身无 value 列语义（同 zz2000_index_cache / futures_rank_src 先例）。
    "mood_bond10_raw",
    # 2026-12-18 agent-1 审查补逐键理由（对齐 option_oi_stats 格式）：
    # 期指会员排名源缓存：东财 futures_rank 原始快照，build_futures 消费后派生
    # futures_rank_cov 进 REGISTRY；源缓存本身无 value 列语义。
    "futures_rank_src",
    # CFFEX 官方 zip 包源缓存：中金所每日汇总文件原样落盘，解压后派生持仓序列进 REGISTRY。
    "option_cffex_zip",
    # 郑商所合约首次见到登记表：合约生命周期元数据（首见日），非数值序列。
    "option_czce_first_seen",
    # 期权盘中实时快照缓存：盘中抓取原样落盘，收盘官方链由 option_eod 派生进 REGISTRY。
    "option_live",
    # 期权合约登记表：合约代码→到期日/行权价元数据，非日频数值序列。
    "option_contract_registry",
    # 自建 IV 源缓存：交易所期权收盘隐含波动率原始行，build_own_iv 派生 own_iv_* 进 REGISTRY。
    "own_iv",
    "_trade_calendar", "option_trade_cal",
    # ETF 份额宽表源缓存：上交所/深交所/通达信三源原始份额落盘，派生 etf_share_total/index
    # 进 REGISTRY；宽表本身为盖章源缓存（同 mood_etf_shares_raw 先例）。
    "etf_share", "etf_share_tdx",
    # 官方每日聚合持仓量缓存（option_core.official_oi_stats，SSE+SZSE option_daily_stats）：
    # 按日 json 缓存 + stamp_once，作期权链核验的信任锚；无 probe/无 REGISTRY value 列，
    # 与 own_iv 同类内部缓存，不进 REGISTRY。2026-12-11 补登记（manifest 键 ⊆ 豁免 门禁）。
    "option_oi_stats",
    # 申万行业成分映射：字典型元数据（代码→行业），非日频数值序列，
    # 由 build_sector_cons 盖章；不进 REGISTRY（无 value 列/range/L2 语义）。
    "sw_industry_cons",
    # 申万点时行业历史：字典型元数据（股票→[(日期,行业)]），非日频序列，
    # 由 build_sector_hist 盖章；不进 REGISTRY。
    "sw_industry_hist",
    # 后复权收盘缓存 + 退市股名单：独立回测底座资产，非 REGISTRY 日频报告。
    "stock_daily_adj", "delisted_list",
    # 东财板块小单资金流源缓存：字典型元数据（板块代码→逐日资金流行），
    # 同 option_oi_stats 类内部缓存；由 build_sector_emflow 盖章，不进 REGISTRY。
    "em_sector_flow",
    # L0 因子宽表：纯派生宽表（24 卡片 history + hs300 对齐变换层），无单一 value 列语义，
    # 不进 REGISTRY；值级校验由 tests.research_golden 承担。2026-12-18 agent-1 P2 补登记。
    "factor_matrix",
}

# refetch = (模块, 函数, 类型)：L3 必须走与采集完全相同的函数。
# full = 一次返回全历史（比对全部重叠日）；daily = 逐日接口（只抓样本日，P3 接入）。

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
        elif any(g["start"] >= s0 and g["end"] <= s1
                 for s0, s1, _ in entry.get("registered_gaps", [])):
            reasons.append(f"已登记源侧洞 {g['start']}~{g['end']}({g['n']}日)")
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
