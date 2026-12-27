# -*- coding: utf-8 -*-
"""波动率曲面共享层：BS 数学、到期规则、多源解析（金融三源＋商品四所）与统一合约链 schema。

纯函数 + 源 fetching，不写页面产物。被 build_option_chain（收盘）与
services/option_feed（盘中）共用，保证单一口径。build_own_iv 的 BS 数学、
到期规则与 parse_strike_name 已于 2026-12-27 迁移至本模块（见
docs/OPTION_SECTION_DESIGN.md P2）；其采集/聚合逻辑仍在原模块。

schema（归一后每合约一行）：
    date, underlying, expiry(YYYY-MM-DD), cp(C/P), strike, iv(百分数),
    close, oi, oi_chg, volume, src(sse/szse/cffex/em/czce/shfe/gfex/dce), mode(eod/live)
缺失为 None，不填 0。
"""
from __future__ import annotations

import io
import json
import os
import gzip
import contextlib
import math
import re
import statistics
import threading
from workbench.core import atomic_write_text, retry, stamp_manifest, throttle
import time
import urllib.request
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from workbench.paths import DATA

R = 0.02
N = statistics.NormalDist()

CHAIN = DATA / "option_chain"
EOD = CHAIN / "cache" / "eod"
SSE_CACHE = CHAIN / "cache" / "sse"
EM_CACHE = CHAIN / "cache" / "em"

OWN_IV_CACHE = DATA / "own_iv" / "cache"

ETF = ("510050", "510300", "510500", "588000", "588080", "159915", "159919", "159922")
INDEX = {"000300": "sh000300", "000852": "sh000852", "000016": "sh000016"}
TARGETS = {
    "000852": {"name": "中证1000股指", "kind": "index", "ex": "cffex", "prod": "MO"},
    "000300": {"name": "沪深300股指", "kind": "index", "ex": "cffex", "prod": "IO"},
    "000016": {"name": "上证50股指", "kind": "index", "ex": "cffex", "prod": "HO"},
    "510050": {"name": "上证50ETF", "kind": "etf", "ex": "sse"},
    "510300": {"name": "沪深300ETF", "kind": "etf", "ex": "sse"},
    "510500": {"name": "中证500ETF", "kind": "etf", "ex": "sse"},
    "588000": {"name": "科创50ETF", "kind": "etf", "ex": "sse"},
    "588080": {"name": "科创板50ETF", "kind": "etf", "ex": "sse"},
    "159915": {"name": "创业板ETF", "kind": "etf", "ex": "szse"},
    "159919": {"name": "沪深300ETF(深)", "kind": "etf", "ex": "szse"},
    "159922": {"name": "中证500ETF(深)", "kind": "etf", "ex": "szse"},
}
COMMODITY = {
    # 上期所/能源中心
    "cu": {"name": "沪铜", "kind": "commodity", "ex": "shfe"},
    "al": {"name": "沪铝", "kind": "commodity", "ex": "shfe"},
    "au": {"name": "沪金", "kind": "commodity", "ex": "shfe"},
    "ag": {"name": "沪银", "kind": "commodity", "ex": "shfe"},
    "zn": {"name": "沪锌", "kind": "commodity", "ex": "shfe"},
    "pb": {"name": "沪铅", "kind": "commodity", "ex": "shfe"},
    "ni": {"name": "沪镍", "kind": "commodity", "ex": "shfe"},
    "sn": {"name": "沪锡", "kind": "commodity", "ex": "shfe"},
    "ao": {"name": "氧化铝", "kind": "commodity", "ex": "shfe"},
    "ad": {"name": "铸造铝合金", "kind": "commodity", "ex": "shfe"},
    "rb": {"name": "螺纹钢", "kind": "commodity", "ex": "shfe"},
    "hc": {"name": "热轧卷板", "kind": "commodity", "ex": "shfe"},
    "ss": {"name": "不锈钢", "kind": "commodity", "ex": "shfe"},
    "ru": {"name": "天然橡胶", "kind": "commodity", "ex": "shfe"},
    "br": {"name": "丁二烯橡胶", "kind": "commodity", "ex": "shfe"},
    "nr": {"name": "20号胶", "kind": "commodity", "ex": "shfe"},
    "sp": {"name": "纸浆", "kind": "commodity", "ex": "shfe"},
    "op": {"name": "胶版印刷纸", "kind": "commodity", "ex": "shfe"},
    "fu": {"name": "燃料油", "kind": "commodity", "ex": "shfe"},
    "bu": {"name": "石油沥青", "kind": "commodity", "ex": "shfe"},
    "sc": {"name": "原油", "kind": "commodity", "ex": "shfe"},
    "lu": {"name": "低硫燃料油", "kind": "commodity", "ex": "shfe"},
    "bc": {"name": "国际铜", "kind": "commodity", "ex": "shfe"},
    # 郑商所
    "SR": {"name": "白糖", "kind": "commodity", "ex": "czce"},
    "CF": {"name": "棉花", "kind": "commodity", "ex": "czce"},
    "TA": {"name": "PTA", "kind": "commodity", "ex": "czce"},
    "MA": {"name": "甲醇", "kind": "commodity", "ex": "czce"},
    "RM": {"name": "菜籽粕", "kind": "commodity", "ex": "czce"},
    "OI": {"name": "菜籽油", "kind": "commodity", "ex": "czce"},
    "PK": {"name": "花生", "kind": "commodity", "ex": "czce"},
    "UR": {"name": "尿素", "kind": "commodity", "ex": "czce"},
    "SA": {"name": "纯碱", "kind": "commodity", "ex": "czce"},
    "FG": {"name": "玻璃", "kind": "commodity", "ex": "czce"},
    "PF": {"name": "短纤", "kind": "commodity", "ex": "czce"},
    "PX": {"name": "对二甲苯", "kind": "commodity", "ex": "czce"},
    "SH": {"name": "烧碱", "kind": "commodity", "ex": "czce"},
    "PR": {"name": "瓶片", "kind": "commodity", "ex": "czce"},
    "PL": {"name": "丙烯", "kind": "commodity", "ex": "czce"},
    "SO": {"name": "葵花籽油", "kind": "commodity", "ex": "czce"},
    "AP": {"name": "苹果", "kind": "commodity", "ex": "czce"},
    "CJ": {"name": "红枣", "kind": "commodity", "ex": "czce"},
    "SF": {"name": "硅铁", "kind": "commodity", "ex": "czce"},
    "SM": {"name": "锰硅", "kind": "commodity", "ex": "czce"},
    "ZC": {"name": "动力煤", "kind": "commodity", "ex": "czce"},
    # 广期所
    "si": {"name": "工业硅", "kind": "commodity", "ex": "gfex"},
    "lc": {"name": "碳酸锂", "kind": "commodity", "ex": "gfex"},
    "ps": {"name": "多晶硅", "kind": "commodity", "ex": "gfex"},
    "li": {"name": "氢氧化锂", "kind": "commodity", "ex": "gfex"},
    "pd": {"name": "铂", "kind": "commodity", "ex": "gfex"},
    "pt": {"name": "钯", "kind": "commodity", "ex": "gfex"},
    # 大商所（sina 快照可覆盖的 9 个；棕榈油/塑料/PVC/PP/生猪/鸡蛋等无可用源）
    "m": {"name": "豆粕", "kind": "commodity", "ex": "dce"},
    "c": {"name": "玉米", "kind": "commodity", "ex": "dce"},
    "i": {"name": "铁矿石", "kind": "commodity", "ex": "dce"},
    "y": {"name": "豆油", "kind": "commodity", "ex": "dce"},
    "a": {"name": "黄大豆1号", "kind": "commodity", "ex": "dce"},
    "b": {"name": "黄大豆2号", "kind": "commodity", "ex": "dce"},
    "pg": {"name": "液化石油气", "kind": "commodity", "ex": "dce"},
    "eg": {"name": "乙二醇", "kind": "commodity", "ex": "dce"},
    "eb": {"name": "苯乙烯", "kind": "commodity", "ex": "dce"},
}
# 分层历史：代表品种保留全历史回填，其余品种仅最近 OPTION_EOD_RETAIN 个交易日
DEEP_HIST = {"cu", "al", "au", "ag", "SR", "CF", "TA", "MA", "si", "lc", "m", "c", "i"}
TARGETS.update(COMMODITY)
DCE_CACHE = CHAIN / "cache" / "dce"


def log(s):
    print(f"[option] {s}", flush=True)


_STAMP_LOCK = threading.Lock()
_STAMPED: set = set()


def stamp_once(key, *, source, collector, freq="D", start=None, **extra):
    """进程内每键一次出处登记：逐日写点高频调用时避免重写 manifest 与并发读改写竞态。"""
    with _STAMP_LOCK:
        if key in _STAMPED:
            return
        _STAMPED.add(key)
        stamp_manifest(key, source=source, collector=collector, freq=freq, start=start, **extra)


# ---------------------------------------------------------------- BS 数学
def norm_cdf(x):
    return N.cdf(x)


def bs_price(S, K, T, sig, call=True, r=R):
    if sig <= 0 or T <= 0:
        return max(0.0, (S - K) if call else (K - S))
    d1 = (math.log(S / K) + (r + 0.5 * sig * sig) * T) / (sig * math.sqrt(T))
    d2 = d1 - sig * math.sqrt(T)
    if call:
        return S * norm_cdf(d1) - K * math.exp(-r * T) * norm_cdf(d2)
    return K * math.exp(-r * T) * norm_cdf(-d2) - S * norm_cdf(-d1)


def bs_iv(price, S, K, T, call=True, r=R):
    if price is None or price <= 0 or T <= 0 or S is None or S <= 0 or K is None or K <= 0:
        return None
    intrinsic = max(0.0, (S - K) if call else (K - S))
    if price <= intrinsic + 1e-8:
        return None
    lo, hi = 1e-4, 3.0
    if bs_price(S, K, T, hi, call, r) < price:
        return None
    for _ in range(70):
        mid = (lo + hi) / 2
        if bs_price(S, K, T, mid, call, r) > price:
            hi = mid
        else:
            lo = mid
    return (lo + hi) / 2


def delta_iv(delta, S, K, T, call=True, r=R):
    d = abs(float(delta))
    if not (0.05 < d < 0.95) or T <= 0 or S <= 0 or K <= 0:
        return None
    d1 = N.inv_cdf(d) if call else -N.inv_cdf(d)
    L = math.log(S / K) + r * T
    disc = d1 * d1 - 2 * L
    if disc < 0:
        return None
    sig = (d1 + math.sqrt(disc)) / math.sqrt(T)
    return sig if 0.01 < sig < 3 else None


# ---------------------------------------------------------------- 到期规则
def fourth_wednesday(y, m):
    d = date(y, m, 1)
    d += timedelta(days=(2 - d.weekday()) % 7)
    d += timedelta(days=21)
    return d


def third_friday(y, m):
    d = date(y, m, 1)
    d += timedelta(days=(4 - d.weekday()) % 7)
    d += timedelta(days=14)
    return d


_CAL = None


def _trading_days(y, m):
    """完整 SSE 交易日历（含未来至年末），缓存按覆盖刷新；失败退 mood_hs300；再超范围退工作日近似。"""
    global _CAL
    if _CAL is None:
        p = CHAIN / "cache" / "trade_cal.csv"
        ds = []
        try:
            if p.exists():
                ds = sorted(pd.read_csv(p)["trade_date"].astype(str))
            horizon = (datetime.now() + timedelta(days=30)).strftime("%Y-%m-%d")
            if not ds or ds[-1] < horizon:
                import akshare as ak
                throttle()
                d = ak.calendar_trade_date_hist_sina()
                ds = sorted(pd.to_datetime(d["trade_date"]).dt.strftime("%Y-%m-%d"))
                p.write_text("trade_date\n" + "\n".join(ds), encoding="utf-8")
                stamp_once("option_trade_cal", source="sina calendar_trade_date_hist_sina",
                           collector="workbench.option_core._trading_days", start=ds[0])
        except Exception:
            if not ds:
                try:
                    d = pd.read_csv(DATA / "mood_hs300.csv", usecols=["date"])
                    ds = sorted(pd.to_datetime(d["date"], errors="coerce").dropna().dt.strftime("%Y-%m-%d"))
                except Exception:
                    ds = []
        _CAL = ds
    pre = f"{y:04d}-{m:02d}"
    days = [x for x in _CAL if x.startswith(pre)]
    if not days:
        days = [x.strftime("%Y-%m-%d") for x in pd.bdate_range(f"{pre}-01", periods=23)
                if x.strftime("%Y-%m") == pre]
    return days


def session_date():
    """当前快照所属会话日：交易时段内=当日，否则=最近一个已收盘交易日（用完整日历，不依赖上游 csv）。"""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    days = _trading_days(now.year, now.month)
    if today in days and now.hour * 60 + now.minute >= 9 * 60 + 15:
        return today
    hist = [d for d in days if d < today]
    if hist:
        return hist[-1]
    py, pm = _prev_month(now.year, now.month)
    return _trading_days(py, pm)[-1]


def _prev_month(y, m):
    return (y - 1, 12) if m == 1 else (y, m - 1)


def czce_expiry(y, m):
    """旧规则：标的月前月 ≤15 日（含）窗口内倒数第 3 个交易日（SR609→2026-08-12 边界实证）。"""
    py, pm = _prev_month(y, m)
    days = [d for d in _trading_days(py, pm) if int(d[8:]) <= 15]
    return days[-3] if len(days) >= 3 else (days[-1] if days else None)


CZCE_RULE2_DATE = "2026-11-06"  # 郑商所公告日：新挂牌合约改用前月第 13 个交易日


def czce_expiry_new(y, m):
    """2026-11-06 修订：新挂牌期货合约对应期权=标的月前月第 13 个交易日。"""
    py, pm = _prev_month(y, m)
    days = _trading_days(py, pm)
    return days[12] if len(days) >= 13 else (days[-1] if days else None)


_CZCE_SEEN = None
_CZCE_LOCK = threading.Lock()


def _czce_seen_load():
    global _CZCE_SEEN
    if _CZCE_SEEN is None:
        p = CHAIN / "cache" / "czce_first_seen.json"
        try:
            _CZCE_SEEN = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        except Exception:
            _CZCE_SEEN = {}
    return _CZCE_SEEN


def czce_first_seen(key):
    with _CZCE_LOCK:
        return _czce_seen_load().get(key)


def czce_seen_key(prefix, year):
    """3 位合约码 10 年一轮：登记键必须带解析年份，避免跨轮首见日串味。"""
    return f"{prefix}@{year}"


def czce_seed_registry():
    """从已缓存日档升序扫描首见日（分类稳健性见 _czce_note_seen）。"""
    with _CZCE_LOCK:
        seen = {}
        for p in sorted((CHAIN / "cache" / "czce").glob("*.json")):
            ds = f"{p.stem[:4]}-{p.stem[4:6]}-{p.stem[6:]}"
            try:
                recs = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            for r in recs:
                m = re.match(r"^([A-Z]{2})(\d{3})[CP]\d+$", str(r.get("合约代码", "")).strip())
                if not m:
                    continue
                year = _czce_year(int(m.group(2)[0]), int(m.group(2)[1:]), ds)
                key = czce_seen_key(m.group(1) + m.group(2), year)
                if key not in seen:
                    seen[key] = ds
        (CHAIN / "cache" / "czce_first_seen.json").write_text(
            json.dumps(seen, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        stamp_once("option_czce_first_seen", source="czce 官方日档派生合约首见登记",
                   collector="workbench.option_core.czce_seed_registry", freq="E")
        return len(seen)


def _czce_note_seen(prefix, date_s):
    """登记合约首见日（取更早者）。修订后挂牌的合约不可能出现在修订日之前的日档，
    故窗口乱序/回填升序下新旧规则分类仍稳健。"""
    with _CZCE_LOCK:
        seen = _czce_seen_load()
        old = seen.get(prefix)
        if old is not None and old <= date_s:
            return old
        seen[prefix] = date_s
        (CHAIN / "cache" / "czce_first_seen.json").write_text(
            json.dumps(seen, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        stamp_once("option_czce_first_seen", source="czce 官方日档派生合约首见登记",
                   collector="workbench.option_core._czce_note_seen", freq="E")
        return date_s


def shfe_expiry(y, m):
    """标的月前月倒数第 5 个交易日（al2609→2026-08-25 边界实证）。"""
    py, pm = _prev_month(y, m)
    days = _trading_days(py, pm)
    return days[-5] if len(days) >= 5 else (days[-1] if days else None)


def gfex_expiry(y, m):
    """标的月前月第 5 个交易日（si2609→2026-08-07 边界实证）。"""
    py, pm = _prev_month(y, m)
    days = _trading_days(py, pm)
    return days[4] if len(days) >= 5 else (days[-1] if days else None)


def dce_expiry(y, m):
    """标的月前月第 5 个交易日（合约细则口径，未做边界实证，见设计 §10）。"""
    return gfex_expiry(y, m)


def parse_strike_name(name):
    m = re.search(r"(\d+(?:\.\d+)?)\s*$", str(name))
    return float(m.group(1)) / 1000.0 if m else None


def _T(expiry_date, date_s):
    return (pd.Timestamp(expiry_date) - pd.Timestamp(date_s)).days / 365.0


# ---------------------------------------------------------------- 标的收盘价
def load_px(code):
    path = OWN_IV_CACHE / f"px_{code}.csv"
    old = None
    if path.exists():
        try:
            old = pd.read_csv(path, index_col=0, parse_dates=True).iloc[:, 0].dropna()
            old = old.sort_index()
        except Exception:
            old = None
    try:
        import akshare as ak
        throttle()
        if code in ETF:
            prefix = "sh" if code.startswith(("510", "588")) else "sz"
            d = ak.fund_etf_hist_sina(symbol=prefix + code)
            src = "sina fund_etf_hist_sina"
        else:
            d = ak.index_zh_daily_sina(symbol=INDEX[code])
            src = "sina index_zh_daily_sina"
        d["date"] = pd.to_datetime(d["date"])
        s = pd.to_numeric(d.set_index("date")["close"], errors="coerce").dropna()
        s.name = "close"
    except Exception as e:
        if old is not None and len(old):
            log(f"标的 {code} px 刷新失败（{type(e).__name__}），沿用缓存至 {old.index[-1].date()}")
            return old
        raise
    if old is not None and len(old):
        s = pd.concat([old, s])
        s = s[~s.index.duplicated(keep="last")].sort_index()
        s.name = "close"
    atomic_write_text(path, s.to_csv())
    if old is None or not len(old):
        stamp_once(f"option_px_{code}", source=src,
                   collector="workbench.option_core.load_px", start=str(s.index.min().date()))
    return s.sort_index()


def px_at(s, date_s):
    try:
        return float(s.loc[:pd.Timestamp(date_s)].iloc[-1])
    except Exception:
        return None


def load_all_px():
    px = {}
    for code in list(ETF) + list(INDEX):
        try:
            px[code] = load_px(code)
        except Exception as e:
            log(f"标的 {code} 收盘失败：{type(e).__name__}")
    return px


# ---------------------------------------------------------------- 30 日聚合（与 own_iv 同口径，用于互验门禁）
def aggregate_30d(df, S, date_s):
    if df is None or len(df) == 0 or S is None:
        return None
    d = df.copy()
    d["iv"] = pd.to_numeric(d["iv"], errors="coerce") / 100.0  # 链 schema 为百分数，归一到小数
    d["T"] = (pd.to_datetime(d["expiry"]) - pd.Timestamp(date_s)).dt.days / 365.0
    d = d[(d["T"] >= 5 / 365) & (d["T"] <= 1.2)]
    d["money"] = d["strike"] / S
    d = d[(d["money"] >= 0.90) & (d["money"] <= 1.10)]
    d = d[d["iv"].notna() & d["iv"].between(0.01, 2.0)]
    if d.empty:
        return None
    legs = {}
    for exp, g in d.groupby("expiry"):
        g = g.copy()
        g["dist"] = (g["money"] - 1).abs()
        g = g.sort_values("dist").head(12)
        otm = g[((g["cp"] == "C") & (g["money"] >= 1)) | ((g["cp"] == "P") & (g["money"] <= 1))]
        if len(otm) < 3:
            otm = g
        otm = otm.sort_values("dist").head(5)
        w = 1.0 / (1.0 + (otm["dist"] / 0.01) ** 2)
        legs[exp] = {"T": float(otm["T"].iloc[0]), "iv": float((otm["iv"] * w).sum() / w.sum())}
    if not legs:
        return None
    items = sorted(legs.items(), key=lambda kv: kv[1]["T"])
    before = [x for x in items if x[1]["T"] <= 30 / 365]
    after = [x for x in items if x[1]["T"] >= 30 / 365]
    if before and after:
        e1, v1 = before[-1]
        e2, v2 = after[0]
        if abs(v2["T"] - v1["T"]) < 1e-9:
            iv = v1["iv"]
        else:
            w = (v2["T"] - 30 / 365) / (v2["T"] - v1["T"])
            iv = math.sqrt(w * v1["iv"] ** 2 + (1 - w) * v2["iv"] ** 2)
        return iv * 100
    e, v = min(items, key=lambda kv: abs(kv[1]["T"] - 30 / 365))
    return v["iv"] * 100


# ---------------------------------------------------------------- 行归一
def _row(date_s, underlying, expiry, cp, strike, iv=None, close=None,
         oi=None, oi_chg=None, volume=None, src="", mode="eod"):
    return {"date": date_s, "underlying": underlying, "expiry": str(expiry),
            "cp": cp, "strike": strike,
            "iv": round(iv * 100, 3) if iv is not None else None,
            "close": close, "oi": oi, "oi_chg": oi_chg, "volume": volume,
            "src": src, "mode": mode}


# ---------------------------------------------------------------- 每到期月远期（parity 合成）
def parity_forwards(rows, S, date_s):
    """每到期月合成远期：近 ATM（|K/S−1|≤5%）双侧有价档 parity 中位数。

    单档 parity 噪声大；中位数稳健。缺失时退最近 ATM 单档，再缺退现货。
    股指期权定价锚是远期而非现货：用现货反推会在 ATM 两侧产生认沽/认购 IV 断崖。
    商品无现货序列（S=None）：bootstrap——当日双侧有成交档的 parity F 中位数，再取 ±5% 带内中位数。
    """
    out = {}
    by = {}
    for r in rows:
        by.setdefault(r["expiry"], {}).setdefault(r["strike"], {})[r["cp"]] = r.get("close")
    if S is None or S <= 0:
        vol = {}
        for r in rows:
            vol.setdefault(r["expiry"], {}).setdefault(r["strike"], {})[r["cp"]] = r.get("volume") or 0
        for exp, m in by.items():
            T = _T(exp, date_s)
            pairs = [(K, cp) for K, cp in m.items()
                     if cp.get("C") and cp.get("P") and cp["C"] > 0 and cp["P"] > 0]
            # 无现货锚时深档陈旧收盘价会污染中位数：优先当日双侧有成交的档
            vv = vol.get(exp, {})
            traded = [(K, cp) for K, cp in pairs
                      if (vv.get(K, {}).get("C") or 0) > 0 and (vv.get(K, {}).get("P") or 0) > 0]
            use = traded or pairs
            fs = [(cp["C"] - cp["P"]) * math.exp(R * T) + K for K, cp in use]
            if not fs:
                continue
            fs.sort()
            med = fs[len(fs) // 2]
            band = sorted(f for f in fs if abs(f / med - 1) <= 0.05)
            out[exp] = band[len(band) // 2] if band else med
        return out
    for exp, m in by.items():
        T = _T(exp, date_s)
        fs = []
        for K, cp in m.items():
            c, p = cp.get("C"), cp.get("P")
            if c and p and c > 0 and p > 0 and abs(K / S - 1) <= 0.05:
                fs.append((c - p) * math.exp(R * T) + K)
        if fs:
            fs.sort()
            out[exp] = fs[len(fs) // 2]
            continue
        cand = [(abs(K - S), K, cp) for K, cp in m.items() if cp.get("C") and cp.get("P")]
        if cand:
            _, K, cp = min(cand)
            out[exp] = (cp["C"] - cp["P"]) * math.exp(R * T) + K
    return out


def rebase_forward_iv(rows, fwd, date_s):
    """BS 反推源（cffex/em/shfe/gfex/dce）IV 改按每到期月远期；官方 IV 源（sse/szse/czce）不动。"""
    for r in rows:
        if r.get("src") not in ("cffex", "em", "shfe", "gfex", "dce"):
            continue
        F = fwd.get(r["expiry"])
        if F is None:
            continue
        iv = bs_iv(r.get("close"), F, r["strike"], _T(r["expiry"], date_s), r["cp"] == "C")
        r["iv"] = round(iv * 100, 3) if iv is not None else None
    return rows


def apply_forwards(rows, px_map, date_s):
    """按标的算 parity 远期并就地 rebase BS 反推 IV；返回 {code: {expiry: F}}。"""
    fwd = {}
    by = {}
    for r in rows:
        by.setdefault(r["underlying"], []).append(r)
    for code, rs in by.items():
        S = px_map.get(code)
        if isinstance(S, pd.Series):
            S = px_at(S, date_s)
        f = parity_forwards(rs, S, date_s)
        fwd[code] = f
        rebase_forward_iv(rs, f, date_s)
    return fwd


# ---------------------------------------------------------------- SSE 收盘
def sse_raw(date_s, force=False):
    cache = SSE_CACHE / f"{date_s.replace('-', '')}.json"
    if not force and has_day(cache):
        try:
            return read_json_any(cache)
        except Exception:
            pass
    import akshare as ak
    throttle()
    d = ak.option_risk_indicator_sse(date=date_s.replace("-", ""))
    rows = []
    if d is not None and len(d):
        d = d.copy()
        d["underlying"] = d["合约交易代码"].str.extract(r"^(\d{6})")[0]
        d["cp"] = d["合约交易代码"].str.extract(r"^\d{6}([CP])")[0]
        d["expiry"] = d["合约交易代码"].str.extract(r"^\d{6}[CP](\d{4})")[0]
        d["strike"] = d["合约简称"].map(parse_strike_name)
        d["iv"] = pd.to_numeric(d["隐含波动率"], errors="coerce")
        for t in d.itertuples():
            if t.underlying not in TARGETS or pd.isna(t.iv) or not (0.01 < t.iv < 2.0):
                continue
            if pd.isna(t.strike) or pd.isna(t.expiry):
                continue
            exp = fourth_wednesday(2000 + int(t.expiry[:2]), int(t.expiry[2:]))
            rows.append(_row(date_s, t.underlying, exp, t.cp, float(t.strike),
                             iv=float(t.iv), src="sse"))
    write_json_day(cache, rows)
    stamp_once("option_src_sse", source="sse option_risk_indicator_sse（官方隐含波动率）",
               collector="workbench.option_core.sse_raw")
    return rows


# ---------------------------------------------------------------- SZSE 收盘
def szse_raw(date_s, px):
    url = ("https://www.sse.org.cn/api/report/ShowReport?SHOWTYPE=xlsx"
           f"&CATALOGID=option_hyfxzb&TABKEY=tab1&txtSearchDate={date_s}")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                               "Referer": "https://www.sse.org.cn/option/"})
    throttle()
    raw = urllib.request.urlopen(req, timeout=30).read()
    d = pd.read_excel(io.BytesIO(raw))
    rows = []
    if len(d) == 0:
        return rows
    d = d.copy()
    d["underlying"] = d["合约代码"].str.extract(r"^(\d{6})")[0]
    d["cp"] = d["合约代码"].str.extract(r"^\d{6}([CP])")[0]
    d["expiry"] = d["合约代码"].str.extract(r"^\d{6}[CP](\d{4})")[0]
    d["strike"] = d["合约简称"].map(parse_strike_name)
    d["Delta"] = pd.to_numeric(d["Delta"], errors="coerce")
    for t in d.itertuples():
        if t.underlying not in TARGETS or pd.isna(t.strike) or pd.isna(t.expiry):
            continue
        S = px_at(px.get(t.underlying), date_s) if t.underlying in px else None
        if S is None:
            continue
        exp = fourth_wednesday(2000 + int(t.expiry[:2]), int(t.expiry[2:]))
        iv = delta_iv(t.Delta, S, float(t.strike), _T(exp, date_s), t.cp == "C")
        rows.append(_row(date_s, t.underlying, exp, t.cp, float(t.strike), iv=iv, src="szse"))
    return rows


# ---------------------------------------------------------------- CFFEX 收盘
def _cffex_zip(ym):
    path = OWN_IV_CACHE / "cffex" / f"{ym}.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    current = datetime.now().strftime("%Y%m")
    if (path.exists() and path.stat().st_size > 1000 and ym != current
            and zipfile.is_zipfile(path)):
        return path
    url = f"http://www.cffex.com.cn/sj/historysj/{ym}/zip/{ym}.zip"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        def pull():
            throttle()
            return urllib.request.urlopen(req, timeout=60).read()
        data = retry(pull, attempts=2, base=0.5, factor=1.0)
        if len(data) <= 1000 or not zipfile.is_zipfile(io.BytesIO(data)):
            raise ValueError("CFFEX zip 内容非法")
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()
        stamp_once("option_cffex_zip", source="cffex historysj 月度 zip",
                   collector="workbench.option_core._cffex_zip", freq="M")
        return path
    except Exception:
        if path.exists() and path.stat().st_size > 1000 and zipfile.is_zipfile(path):
            return path
        raise


def cffex_rows(date_s, px):
    ym = date_s[:7].replace("-", "")
    try:
        z = zipfile.ZipFile(_cffex_zip(ym))
    except Exception:
        return []
    name = next((n for n in z.namelist() if n.startswith(date_s.replace("-", ""))), None)
    if not name:
        return []
    try:
        d = pd.read_csv(io.StringIO(z.read(name).decode("gbk", "replace")))
    except Exception:
        return []
    d["code"] = d["合约代码"].astype(str).str.strip()
    d = d[d["code"].str.match(r"^(IO|MO|HO)\d{4}-[CP]-\d+$")].copy()
    if d.empty:
        return []
    d["product"] = d["code"].str.extract(r"^(IO|MO|HO)")[0]
    d["expiry"] = d["code"].str.extract(r"^(?:IO|MO|HO)(\d{4})")[0]
    d["cp"] = d["code"].str.extract(r"-([CP])-")[0]
    d["strike"] = d["code"].str.extract(r"-(\d+)$")[0].astype(float)
    for c in ("成交量", "今收盘", "今结算", "持仓量", "持仓变化"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d["price"] = d["今收盘"].where(d["今收盘"] > 0, d["今结算"])
    prod2code = {"IO": "000300", "MO": "000852", "HO": "000016"}
    rows = []
    for t in d.itertuples():
        code = prod2code.get(t.product)
        if not code:
            continue
        S = px_at(px.get(code), date_s) if code in px else None
        if S is None:
            continue
        exp = third_friday(2000 + int(t.expiry[:2]), int(t.expiry[2:]))
        iv = bs_iv(t.price, S, float(t.strike), _T(exp, date_s), t.cp == "C")
        rows.append(_row(date_s, code, exp, t.cp, float(t.strike), iv=iv,
                         close=float(t.price) if pd.notna(t.price) else None,
                         oi=int(t.持仓量) if pd.notna(t.持仓量) else None,
                         oi_chg=int(t.持仓变化) if pd.notna(t.持仓变化) else None,
                         volume=int(t.成交量) if pd.notna(t.成交量) else None,
                         src="cffex"))
    return rows


# ---------------------------------------------------------------- 商品收盘（四所）
def _fnum(v):
    if v is None:
        return None
    try:
        f = float(str(v).replace(",", "").strip())
        return f if f == f else None
    except (TypeError, ValueError):
        return None


def _comm_cache(ex, date_s):
    p = CHAIN / "cache" / ex / f"{date_s.replace('-', '')}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _gz(p: Path) -> Path:
    return p.with_name(p.name + ".gz")


def has_day(p: Path) -> bool:
    return p.exists() or _gz(p).exists()


def read_json_any(path):
    """读 .json 或 .json.gz（迁移期两种并存）。"""
    p = Path(path)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    gz = _gz(p)
    if gz.exists():
        with gzip.open(gz, "rt", encoding="utf-8") as f:
            return json.load(f)
    raise FileNotFoundError(str(p))


def write_json_day(path, obj) -> None:
    """写 .json，并删除同日旧 .json.gz，避免两代并存造成读取歧义。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")),
                 encoding="utf-8")
    gz = _gz(p)
    if gz.exists():
        with contextlib.suppress(OSError):
            gz.unlink()


def iter_day_files(directory):
    """返回 [(stem, path)]，同日 .json 优先于 .json.gz。"""
    d = Path(directory)
    out = {}
    if not d.exists():
        return []
    for p in sorted(d.glob("*.json")):
        out[p.stem] = p
    for p in sorted(d.glob("*.json.gz")):
        out.setdefault(p.name[:-8], p)
    return [(k, out[k]) for k in sorted(out)]


def _czce_daily(date_s, force=False):
    """郑商所官方日档整文件（ak option_hist_czce 同端点），按日缓存，全品种一次解析。
    force=True 跳过缓存读直接走网络（仍写缓存+盖章，节流不变），供 L3 真活源重抓。"""
    p = _comm_cache("czce", date_s)
    if not force and has_day(p):
        try:
            return read_json_any(p)
        except Exception:
            pass
    import requests
    stem = date_s.replace("-", "")
    url = (f"http://www.czce.com.cn/cn/DFSStaticFiles/Option/{date_s[:4]}/{stem}"
           "/OptionDataDaily.txt")
    def pull():
        throttle()
        r = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        return r
    r = retry(pull, attempts=2, base=0.5, factor=1.0,
              on_retry=lambda i, e: log(f"[czce] {date_s} 第{i+1}次失败 {type(e).__name__}"))
    try:
        txt = r.content.decode("utf-8")
    except UnicodeDecodeError:
        txt = r.content.decode("gbk", "replace")  # 早期归档为 gbk
    d = pd.read_table(io.StringIO(txt), encoding="utf-8", skiprows=1, sep="|")
    d.columns = ["合约代码", "昨结算", "今开盘", "最高价", "最低价", "今收盘", "今结算",
                 "涨跌1", "涨跌2", "成交量(手)", "持仓量", "增减量", "成交额(万元)",
                 "DELTA", "隐含波动率", "行权量"]
    recs = d.iloc[:-1].where(pd.notna(d.iloc[:-1]), None).to_dict("records")
    write_json_day(p, recs)
    stamp_once("option_src_czce", source="czce OptionDataDaily.txt 官方日档",
               collector="workbench.option_core._czce_daily")
    return recs


def _shfe_daily(date_s, force=False):
    """上期所官方日档整文件（ak option_hist_shfe 同端点），按日缓存。
    force=True 跳过缓存读直接走网络（仍写缓存+盖章，节流不变）。"""
    p = _comm_cache("shfe", date_s)
    if not force and has_day(p):
        try:
            return read_json_any(p)
        except Exception:
            pass
    import requests
    url = (f"https://www.shfe.com.cn/data/tradedata/option/dailydata/kx"
           f"{date_s.replace('-', '')}.dat")
    def pull():
        throttle()
        resp = requests.get(url, timeout=30, headers={"User-Agent": "Mozilla/5.0",
                                                      "Referer": "https://www.shfe.com.cn/"})
        resp.raise_for_status()
        return resp
    r = retry(pull, attempts=2, base=0.5, factor=1.0,
              on_retry=lambda i, e: log(f"[shfe] {date_s} 第{i+1}次失败 {type(e).__name__}"))
    recs = [x for x in (r.json().get("o_curinstrument") or [])
            if str(x.get("INSTRUMENTID", "")).strip() not in ("", "小计", "合计")]
    write_json_day(p, recs)
    stamp_once("option_src_shfe", source="shfe dailydata/kx 官方日档",
               collector="workbench.option_core._shfe_daily")
    return recs


def _gfex_daily(date_s, force=False):
    """广期所官方日档整表（ak option_hist_gfex 同端点），按日缓存。
    force=True 跳过缓存读直接走网络（仍写缓存+盖章，节流不变）。"""
    p = _comm_cache("gfex", date_s)
    if not force and has_day(p):
        try:
            return read_json_any(p)
        except Exception:
            pass
    import requests

    def pull():
        throttle()
        resp = requests.post("http://www.gfex.com.cn/u/interfacesWebTiDayQuotes/loadList",
                             data={"trade_date": date_s.replace("-", ""), "trade_type": "1"},
                             headers={"User-Agent": "Mozilla/5.0",
                                      "Referer": "http://www.gfex.com.cn/gfex/rihq/hqsj_tjsj.shtml",
                                      "X-Requested-With": "XMLHttpRequest"}, timeout=30)
        resp.raise_for_status()
        return resp
    r = retry(pull, attempts=2, base=0.5, factor=1.0,
              on_retry=lambda i, e: log(f"[gfex] {date_s} 第{i+1}次失败 {type(e).__name__}"))
    recs = r.json().get("data") or []
    write_json_day(p, recs)
    stamp_once("option_src_gfex", source="gfex loadList 官方日档",
               collector="workbench.option_core._gfex_daily")
    return recs


def _czce_year(digit, month, date_s):
    """郑商所 3 位合约码 10 年一轮：取不早于当前月的最近年份。"""
    y = 2000 + digit
    cur = pd.Timestamp(date_s)
    while date(y, month, 1) < date(cur.year, cur.month, 1):
        y += 10
    return y


def czce_rows(date_s):
    """郑商所官方日档：含官方隐含波动率（百分数）与持仓量/增减量。"""
    rows = []
    for r in _czce_daily(date_s):
        m = re.match(r"^([A-Z]{2})(\d{3})([CP])(\d+)$", str(r.get("合约代码", "")).strip())
        if not m or m.group(1) not in COMMODITY or COMMODITY[m.group(1)]["ex"] != "czce":
            continue
        mon = int(m.group(2)[1:])
        year = _czce_year(int(m.group(2)[0]), mon, date_s)
        first = _czce_note_seen(czce_seen_key(m.group(1) + m.group(2), year), date_s)
        exp = (czce_expiry_new(year, mon) if first >= CZCE_RULE2_DATE
               else czce_expiry(year, mon))
        if not exp:
            continue
        close, settle = _fnum(r.get("今收盘")), _fnum(r.get("今结算"))
        price = close if close and close > 0 else settle
        iv = _fnum(r.get("隐含波动率"))
        oi, chg, vol = _fnum(r.get("持仓量")), _fnum(r.get("增减量")), _fnum(r.get("成交量(手)"))
        rows.append(_row(date_s, m.group(1), exp, m.group(3), float(m.group(4)),
                         iv=iv / 100 if iv is not None and iv > 0 else None,
                         close=price if price and price > 0 else None,
                         oi=int(oi) if oi is not None else None,
                         oi_chg=int(chg) if chg is not None else None,
                         volume=int(vol) if vol is not None else None, src="czce"))
    return rows


def shfe_rows(date_s):
    """上期所官方日档：无 IV，BS 反推走远期 bootstrap；美式按欧式近似（披露）。"""
    rows = []
    for r in _shfe_daily(date_s):
        m = re.match(r"^([a-z]{1,2})(\d{4})([CP])(\d+)$", str(r.get("INSTRUMENTID", "")).strip())
        if not m or m.group(1) not in COMMODITY or COMMODITY[m.group(1)]["ex"] != "shfe":
            continue
        exp = shfe_expiry(2000 + int(m.group(2)[:2]), int(m.group(2)[2:]))
        if not exp:
            continue
        close, settle = _fnum(r.get("CLOSEPRICE")), _fnum(r.get("SETTLEMENTPRICE"))
        price = close if close and close > 0 else settle
        oi, chg, vol = _fnum(r.get("OPENINTEREST")), _fnum(r.get("OPENINTERESTCHG")), _fnum(r.get("VOLUME"))
        rows.append(_row(date_s, m.group(1), exp, m.group(3), float(m.group(4)),
                         close=price if price and price > 0 else None,
                         oi=int(oi) if oi is not None else None,
                         oi_chg=int(chg) if chg is not None else None,
                         volume=int(vol) if vol is not None else None, src="shfe"))
    return rows


def gfex_rows(date_s):
    """广期所官方日档：无 IV，BS 反推走远期 bootstrap。"""
    rows = []
    for r in _gfex_daily(date_s):
        m = re.match(r"^([a-z]{2})(\d{4})-([CP])-(\d+)$", str(r.get("delivMonth", "")).strip())
        if not m or m.group(1) not in COMMODITY or COMMODITY[m.group(1)]["ex"] != "gfex":
            continue
        exp = gfex_expiry(2000 + int(m.group(2)[:2]), int(m.group(2)[2:]))
        if not exp:
            continue
        close, settle = _fnum(r.get("close")), _fnum(r.get("clearPrice"))
        price = close if close and close > 0 else settle
        oi, chg, vol = _fnum(r.get("openInterest")), _fnum(r.get("diffI")), _fnum(r.get("volumn"))
        rows.append(_row(date_s, m.group(1), exp, m.group(3), float(m.group(4)),
                         close=price if price and price > 0 else None,
                         oi=int(oi) if oi is not None else None,
                         oi_chg=int(chg) if chg is not None else None,
                         volume=int(vol) if vol is not None else None, src="gfex"))
    return rows


def dce_rows(date_s):
    """大商所官方接口被拦（HTTP 412）：sina 当前快照，仅最新交易日可用。

    oi_chg 由逐日快照缓存差分（cache/dce/YYYYMMDD.json），首日为 None，无历史回填。
    """
    import akshare as ak
    stem = date_s.replace("-", "")
    prior = sorted(p for p in DCE_CACHE.glob("*.json") if p.stem < stem)
    prev = {}
    if prior:
        try:
            prev = json.loads(prior[-1].read_text(encoding="utf-8"))
        except Exception:
            prev = {}
    rows, cur = [], {}
    for code, meta in COMMODITY.items():
        if meta["ex"] != "dce":
            continue
        sym = meta["name"] + "期权"
        try:
            throttle()
            months = ak.option_commodity_contract_sina(symbol=sym)
        except Exception as e:
            log(f"DCE {code} 月份清单失败：{type(e).__name__}")
            continue
        for contract in months["合约"].astype(str):
            m = re.match(r"^([a-z]{1,2})(\d{2})(\d{2})$", contract)
            if not m or m.group(1) != code:
                continue
            exp = dce_expiry(2000 + int(m.group(2)), int(m.group(3)))
            if not exp:
                continue
            try:
                throttle()
                t = ak.option_commodity_contract_table_sina(symbol=sym, contract=contract)
            except Exception as e:
                log(f"DCE {contract} 快照失败：{type(e).__name__}")
                continue
            for r in t.to_dict("records"):
                K = _fnum(r.get("行权价"))
                if K is None or K <= 0:
                    continue
                for cp, pfx in (("C", "看涨"), ("P", "看跌")):
                    price = _fnum(r.get(f"{pfx}合约-最新价"))
                    oi = _fnum(r.get(f"{pfx}合约-持仓量"))
                    cc = str(r.get(f"{pfx}合约-{pfx}期权合约", "")).strip()
                    chg = int(oi - prev[cc]) if oi is not None and cc in prev else None
                    rows.append(_row(date_s, code, exp, cp, K,
                                     close=price if price and price > 0 else None,
                                     oi=int(oi) if oi is not None else None,
                                     oi_chg=chg, src="dce"))
                    if oi is not None and cc:
                        cur[cc] = int(oi)
    (DCE_CACHE / f"{stem}.json").write_text(
        json.dumps(cur, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    stamp_once("option_src_dce", source="sina option_commodity_contract_table_sina 快照（官方接口被拦）",
               collector="workbench.option_core.dce_rows", freq="E")
    return rows


# ---------------------------------------------------------------- 东财实时
_EM_HOSTS = ("push2.eastmoney.com", "82.push2.eastmoney.com", "23.push2.eastmoney.com")
_EM_UT = "bd1d9ddb04089700cf9c27f6f7426281"


def _em_get(url, params, timeout=15):
    import requests
    last = None
    for host in _EM_HOSTS:
        try:
            u = url.replace("{host}", host)
            throttle()
            return requests.get(u, params=params, timeout=timeout).json()
        except Exception as e:
            last = e
    raise last


def em_etf_snapshot():
    rows, total = [], None
    for pn in range(1, 20):
        p = {"pn": str(pn), "pz": "100", "po": "1", "np": "1", "ut": _EM_UT,
             "fltt": "2", "invt": "2", "fid": "f12", "fs": "m:10,m:12",
             "fields": "f2,f5,f12,f13,f14,f108,f161,f162,f163"}
        d = (_em_get("https://{host}/api/qt/clist/get", p).get("data") or {})
        batch = d.get("diff") or []
        rows += batch
        total = d.get("total", total)
        if not batch or (total and len(rows) >= total):
            break
    return rows


def em_cffex_snapshot():
    p = {"orderBy": "zdf", "sort": "desc", "pageSize": "20000", "pageIndex": "0",
         "token": "58b2fa8f54638b60b87d69b31969089c",
         "field": "dm,sc,name,p,vol,ccl,xqj,syr,rz", "blockName": "callback"}
    d = _em_get("https://futsseapi.eastmoney.com/list/option/221", p)
    return d.get("list") or []


def em_underlying_px():
    secids = ",".join(
        [("1." if c.startswith(("510", "588", "000")) else "0.") + c
         for c in list(ETF) + list(INDEX)])
    p = {"secids": secids, "fields": "f2,f12,f14", "ut": _EM_UT, "fltt": "2", "invt": "2"}
    d = (_em_get("https://{host}/api/qt/ulist.np/get", p).get("data") or {})
    out = {}
    for q in (d.get("diff") or []):
        v = q.get("f2")
        if isinstance(v, (int, float)) and v > 0:
            out[str(q.get("f12"))] = float(v)
    return out


def contract_registry():
    """numeric 合约编码 → underlying/cp/expiry/strike（当日合约清单，缓存按日）。"""
    today = datetime.now().strftime("%Y%m%d")
    cache = CHAIN / "cache" / f"registry_{today}.json"
    if cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except Exception:
            pass
    import akshare as ak
    reg = {}
    try:
        throttle()
        d = ak.option_current_day_sse()
        for t in d.itertuples():
            code = str(getattr(t, "合约交易代码", ""))
            m = re.match(r"^(\d{6})([CP])(\d{4})", code)
            if not m:
                continue
            exp = fourth_wednesday(2000 + int(m.group(3)[:2]), int(m.group(3)[2:]))
            reg[str(t.合约编码)] = {"underlying": m.group(1), "cp": m.group(2),
                                    "expiry": str(exp), "strike": float(t.行权价)}
    except Exception as e:
        log(f"SSE 合约清单失败：{type(e).__name__}")
    try:
        throttle()
        d = ak.option_current_day_szse()
        for t in d.itertuples():
            code = str(getattr(t, "合约代码", ""))
            m = re.match(r"^(\d{6})([CP])(\d{4})", code)
            if not m:
                continue
            reg[str(t.合约编码)] = {"underlying": m.group(1), "cp": m.group(2),
                                    "expiry": str(getattr(t, "到期日", ""))[:10],
                                    "strike": float(t.行权价)}
    except Exception as e:
        log(f"SZSE 合约清单失败：{type(e).__name__}")
    cache.write_text(json.dumps(reg, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    stamp_once("option_contract_registry", source="sse/szse option_current_day 合约清单",
               collector="workbench.option_core.contract_registry")
    return reg


def _num(v):
    return v if isinstance(v, (int, float)) else None


def official_oi_stats(date_s):
    """官方每日汇总未平仓持仓 {code: (total, call, put)}，SSE+SZSE，按日缓存。

    用作东财逐合约快照的信任锚（逐合约求和应等于官方汇总）。
    """
    cache = CHAIN / "cache" / "oi_stats" / f"{date_s.replace('-', '')}.json"
    if cache.exists():
        try:
            return {k: tuple(v) for k, v in json.loads(cache.read_text(encoding="utf-8")).items()}
        except Exception:
            pass
    import akshare as ak
    out = {}
    for fn, idx in ((ak.option_daily_stats_sse, (8, 9, 10)),
                    (ak.option_daily_stats_szse, (6, 7, 8))):
        try:
            throttle()
            d = fn(date=date_s.replace("-", ""))
        except Exception:
            continue
        cols = list(d.columns)
        for _, r in d.iterrows():
            code = str(r[cols[0]])
            vals = [_num(r[cols[i]]) for i in idx]
            if vals[0] is not None:
                out[code] = tuple(vals)
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    stamp_once("option_oi_stats", source="sse/szse option_daily_stats 官方汇总持仓",
               collector="workbench.option_core.official_oi_stats")
    return out


def live_chain(date_s, px_live=None, px_eod=None):
    """盘中链：东财快照 + 合约清单字典 + BS 反推 IV。陈旧报价（volume=0）不画 IV。"""
    px_live = px_live or {}
    px_eod = px_eod or {}
    reg = contract_registry()
    rows = []
    for q in em_etf_snapshot():
        info = reg.get(str(q.get("f12")))
        if not info or info["underlying"] not in TARGETS:
            continue
        code = info["underlying"]
        S = px_live.get(code) or px_at(px_eod.get(code), date_s) if code in px_eod else px_live.get(code)
        if S is None:
            continue
        K = float(q.get("f161") or info["strike"])
        T = _T(info["expiry"], date_s)
        vol = q.get("f5")
        vol = vol if isinstance(vol, (int, float)) else 0
        price = q.get("f2")
        price = price if isinstance(price, (int, float)) else None
        iv = bs_iv(price, S, K, T, info["cp"] == "C") if vol and vol > 0 and price is not None else None
        rows.append(_row(date_s, code, info["expiry"], info["cp"], K, iv=iv,
                         close=price,
                         oi=_num(q.get("f108")), oi_chg=_num(q.get("f163")), volume=vol,
                         src="em", mode="live"))
    prod2code = {"IO": "000300", "MO": "000852", "HO": "000016"}
    for q in em_cffex_snapshot():
        code_s = str(q.get("dm", "")).strip()
        m = re.match(r"^(IO|MO|HO)(\d{4})-([CP])-(\d+)$", code_s)
        if not m:
            continue
        code = prod2code[m.group(1)]
        S = px_live.get(code) or px_at(px_eod.get(code), date_s) if code in px_eod else px_live.get(code)
        if S is None:
            continue
        exp = third_friday(2000 + int(m.group(2)[:2]), int(m.group(2)[2:]))
        K = float(m.group(4))
        T = _T(exp, date_s)
        vol = q.get("vol")
        vol = vol if isinstance(vol, (int, float)) else 0
        price = q.get("p")
        price = price if isinstance(price, (int, float)) else None
        iv = bs_iv(price, S, K, T, m.group(3) == "C") if vol and vol > 0 and price is not None else None
        rows.append(_row(date_s, code, exp, m.group(3), K, iv=iv,
                         close=price,
                         oi=_num(q.get("ccl")), oi_chg=_num(q.get("rz")), volume=vol,
                         src="em", mode="live"))
    return rows


# ---------------------------------------------------------------- 收盘全链
def eod_chain(date_s, px):
    rows = []
    try:
        rows += sse_raw(date_s)
    except Exception as e:
        log(f"{date_s} SSE 失败：{type(e).__name__}")
    try:
        rows += szse_raw(date_s, px)
    except Exception as e:
        log(f"{date_s} SZSE 失败：{type(e).__name__}")
    rows += cffex_rows(date_s, px)
    for fn, tag in ((czce_rows, "CZCE"), (shfe_rows, "SHFE"), (gfex_rows, "GFEX")):
        try:
            rows += fn(date_s)
        except Exception as e:
            log(f"{date_s} {tag} 失败：{type(e).__name__}")
    fwd = apply_forwards(rows, px, date_s)
    return rows, fwd


def read_eod(date_s):
    p = EOD / f"{date_s}.json"
    if has_day(p):
        try:
            return read_json_any(p)
        except Exception:
            return None
    return None


def write_eod(date_s, rows, px, fwd=None):
    # px 可为序列（取 date_s 当日值）或已归一的标量（回写场景）
    out = {}
    for c, s in px.items():
        v = float(s) if isinstance(s, (int, float)) else px_at(s, date_s)
        if v is not None:
            out[c] = v
    obj = {"date": date_s, "px": out, "fwd": fwd or {},
           "iv_basis": "forward" if fwd else "spot", "rows": rows}
    write_json_day(EOD / f"{date_s}.json", obj)
    stamp_once("option_eod", source="四所官方日档+交易所官方IV 解析/远期rebase 派生",
               collector="workbench.option_core.write_eod")
    return obj


def eod_dates():
    return [k for k, _ in iter_day_files(EOD)]
