# -*- coding: utf-8 -*-
"""自建 30 日期权隐含波动率（CFFEX / 上交所 / 深交所官方期权日线）。

目标：摆脱 optbbs QVIX 单点，给恐贪指数提供一条可复核、可缓存的本地 IV 序列。

数据源
------
- CFFEX：`http://www.cffex.com.cn/sj/historysj/YYYYMM/zip/YYYYMM.zip` 月度官方
  日行情 CSV，含 IO/MO/HO 全部期权合约的收盘/结算/成交量/Delta。
- 上交所：`option_risk_indicator_sse(date)` 官方期权风险指标，直接给每合约
  `隐含波动率`（小数，0.23=23%）。
- 深交所：`https://www.sse.org.cn/api/report/ShowReport` 的 `option_hyfxzb`
  官方合约风险指标（xlsx，一次一天全量），含 Delta/Gamma/Vega/Rho；
  没有直接 IV，用 Delta 反推（Black-Scholes，r=2%，q=0）。

口径
----
每个标的每个交易日：
1. 只取近月/次近月，剩余期限 ≥5 天；
2. ATM 附近 ±5% 行权价，优先虚值一侧，取最近 5 档；
3. 按 1/(1+d²) 距离加权平均 IV；
4. 用两个期限的方差按日历天线性插值到 30 天，`100*sqrt(var30)`。
这是自建近似 VIX，不是交易所官方指数；不处理分红/股息率（30 天影响小），
到期日按交易所规则近似（ETF=第四个周三，CFFEX=第三个周五）。

输出
----
`data/own_iv.json` / `.js`（`window.OWN_IV`），以及 `data/own_iv/<target>.csv`。
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import shutil
import statistics
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path

import akshare as ak
from workbench.core import atomic_write_text, retry, stamp_manifest, throttle
import numpy as np
import pandas as pd

from workbench.factor_utils import DATA, write_json_js

START = "2015-02-09"          # 上交所 50ETF 期权上市日；300 从 2019-12 起
CFFEX_START = "201912"        # CFFEX IO 2019-12 上市；更早月份无期权数据
R = 0.02
CACHE = DATA / "own_iv" / "cache"
DAYS = CACHE / "days"
CFFEX = CACHE / "cffex"

N = statistics.NormalDist()
ETF = ("510050", "510300", "510500", "588000", "588080", "159915", "159919", "159922")
INDEX = {"000300": "sh000300", "000852": "sh000852", "000016": "sh000016"}


def log(s):
    print(f"[own-iv] {s}", flush=True)


def _write_own_iv_csv(k: str, rows: list[dict]) -> None:
    """写 own_iv/<k>.csv：date 必须在文件里（verify 以首列为日期）。"""
    csv = pd.DataFrame(rows).set_index("date")
    atomic_write_text(DATA / "own_iv" / f"{k}.csv", csv.to_csv())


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
    if price is None or price <= 0 or T <= 0 or S <= 0 or K <= 0:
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
    """由 Black-Scholes Delta 反推 IV；q=0，r=2%。"""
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


def parse_strike_name(name):
    m = re.search(r"(\d+(?:\.\d+)?)\s*$", str(name))
    return float(m.group(1)) / 1000.0 if m else None


def trade_days():
    """交易日历取官方日历（workbench.clock），不再拿 mood_hs300.csv 的日期当日历。

    2026-12-04 修：hs300 是价格缓存，傍晚抓早一次就会被 20 小时 TTL 冻住；
    own_iv 借它当日期轴，于是停在旧交易日、探针不前进，fg / confirm / 日报
    整条链被「上游未前进」block 一整晚。日历必须来自官方交易日历；某日没有
    期权数据时循环里自然算不出该日，探针仍停在真实数据日，不会虚报。
    """
    from workbench.clock import clock
    c = clock()
    last = c.last_closed().strftime("%Y%m%d")
    start = START.replace("-", "")
    return [f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in c.calendar if start <= d <= last]


def load_px(code):
    """标的收盘价缓存：每次重抓并与旧缓存合并，避免“缓存存在就永远用旧价”。

    2026-11-30 修复：原先只在缓存缺失时抓取，导致 11-30 的 MO 仍用 11-27
    的 000852 收盘价 5982 反推 IV（48.4%），而正确收盘 6265 对应约 33.9%。
    """
    path = CACHE / f"px_{code}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    old = None
    if path.exists():
        try:
            old = pd.read_csv(path, index_col=0, parse_dates=True).iloc[:, 0].dropna()
            old = old.sort_index()
        except Exception:
            old = None
    try:
        if code in ETF:
            prefix = "sh" if code.startswith(("510", "588")) else "sz"
            throttle()
            d = ak.fund_etf_hist_sina(symbol=prefix + code)
        else:
            throttle()
            d = ak.index_zh_daily_sina(symbol=INDEX[code])
        d["date"] = pd.to_datetime(d["date"])
        s = pd.to_numeric(d.set_index("date")["close"], errors="coerce").dropna()
        s.name = "close"
        if old is not None and len(old):
            s = pd.concat([old, s])
            s = s[~s.index.duplicated(keep="last")].sort_index()
            s.name = "close"
        atomic_write_text(path, s.to_csv())
        return s.sort_index()
    except Exception as e:
        if old is not None and len(old):
            log(f"标的 {code} 刷新失败（{type(e).__name__}），沿用缓存至 {old.index[-1].date()}")
            return old
        raise


def px_at(s, date_s):
    try:
        return float(s.loc[:pd.Timestamp(date_s)].iloc[-1])
    except Exception:
        return None


def aggregate(df, S, date_s):
    """输入列：cp, strike, expiry_date, iv（小数）；输出 30 日 IV（百分数）。"""
    if df is None or len(df) == 0 or S is None:
        return None
    d = df.copy()
    d["T"] = (pd.to_datetime(d["expiry_date"]) - pd.Timestamp(date_s)).dt.days / 365.0
    d = d[(d["T"] >= 5 / 365) & (d["T"] <= 1.2)]
    d["money"] = d["strike"] / S
    d = d[(d["money"] >= 0.90) & (d["money"] <= 1.10)]
    d = d[d["iv"].notna() & d["iv"].between(0.01, 2.0)]
    if d.empty:
        return None
    legs = {}
    for exp, g in d.groupby("expiry_date"):
        g = g.copy()
        g["dist"] = (g["money"] - 1).abs()
        g = g.sort_values("dist").head(12)
        otm = g[((g["cp"] == "C") & (g["money"] >= 1)) | ((g["cp"] == "P") & (g["money"] <= 1))]
        if len(otm) < 3:
            otm = g
        otm = otm.sort_values("dist").head(5)
        w = 1.0 / (1.0 + (otm["dist"] / 0.01) ** 2)
        legs[exp] = {"T": float(otm["T"].iloc[0]), "iv": float((otm["iv"] * w).sum() / w.sum()),
                     "n": int(len(otm))}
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
        return {"iv": iv * 100, "e1": str(e1), "e2": str(e2), "n1": v1["n"], "n2": v2["n"]}
    e, v = min(items, key=lambda kv: abs(kv[1]["T"] - 30 / 365))
    return {"iv": v["iv"] * 100, "e1": str(e), "e2": None, "n1": v["n"], "n2": 0}


# ---------------------------------------------------------------- SSE
def sse_day(date_s, px):
    d = ak.option_risk_indicator_sse(date=date_s.replace("-", ""))
    if d is None or len(d) == 0:
        return {}
    d = d.copy()
    d["underlying"] = d["合约交易代码"].str.extract(r"^(\d{6})")[0]
    d["cp"] = d["合约交易代码"].str.extract(r"^\d{6}([CP])")[0]
    d["expiry"] = d["合约交易代码"].str.extract(r"^\d{6}[CP](\d{4})")[0]
    d["strike"] = d["合约简称"].map(parse_strike_name)
    d["iv"] = pd.to_numeric(d["隐含波动率"], errors="coerce")
    d["expiry_date"] = d["expiry"].map(lambda x: fourth_wednesday(2000 + int(x[:2]), int(x[2:])))
    out = {}
    for code in ("510050", "510300", "510500", "588000", "588080"):
        g = d[(d["underlying"] == code) & d["iv"].between(0.01, 2.0)]
        if len(g) == 0:
            continue
        S = px_at(px[code], date_s)
        r = aggregate(g, S, date_s)
        if r:
            out[code] = r
    return out


# ---------------------------------------------------------------- SZSE
def szse_day(date_s, px):
    ds = date_s
    url = ("https://www.sse.org.cn/api/report/ShowReport?SHOWTYPE=xlsx"
           f"&CATALOGID=option_hyfxzb&TABKEY=tab1&txtSearchDate={ds}")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                               "Referer": "https://www.sse.org.cn/option/"})
    throttle()
    raw = urllib.request.urlopen(req, timeout=30).read()
    d = pd.read_excel(io.BytesIO(raw))
    if len(d) == 0:
        return {}
    d = d.copy()
    d["underlying"] = d["合约代码"].str.extract(r"^(\d{6})")[0]
    d["cp"] = d["合约代码"].str.extract(r"^\d{6}([CP])")[0]
    d["expiry"] = d["合约代码"].str.extract(r"^\d{6}[CP](\d{4})")[0]
    d["strike"] = d["合约简称"].map(parse_strike_name)
    for c in ("Delta", "Theta", "Gamma", "Vega", "Rho"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d["expiry_date"] = d["expiry"].map(lambda x: fourth_wednesday(2000 + int(x[:2]), int(x[2:])))
    out = {}
    for code in ("159915", "159919", "159922"):
        g = d[d["underlying"] == code].copy()
        if len(g) == 0:
            continue
        S = px_at(px[code], date_s)
        if S is None:
            continue
        g["iv"] = [delta_iv(row.Delta, S, row.strike,
                            (row.expiry_date - date(int(date_s[:4]), int(date_s[5:7]), int(date_s[8:10]))).days / 365.0,
                            row.cp == "C") for row in g.itertuples()]
        r = aggregate(g, S, date_s)
        if r:
            out[code] = r
    return out


# ---------------------------------------------------------------- CFFEX
def _cffex_zip(ym):
    path = CFFEX / f"{ym}.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    current = datetime.now().strftime("%Y%m")
    if (path.exists() and path.stat().st_size > 1000 and ym != current
            and zipfile.is_zipfile(path)):
        return path
    url = f"http://www.cffex.com.cn/sj/historysj/{ym}/zip/{ym}.zip"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        throttle()
        data = urllib.request.urlopen(req, timeout=60).read()
        if len(data) <= 1000 or not zipfile.is_zipfile(io.BytesIO(data)):
            raise ValueError("CFFEX zip 内容非法")
        tmp = path.with_suffix(".tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()
        return path
    except Exception:
        if path.exists() and path.stat().st_size > 1000 and zipfile.is_zipfile(path):
            return path
        raise


def cffex_days(dates, px):
    want = {d.replace("-", "") for d in dates}
    out = {}
    months = sorted({d[:7].replace("-", "") for d in dates})
    months = [m for m in months if m >= CFFEX_START]
    for ym in months:
        try:
            z = zipfile.ZipFile(_cffex_zip(ym))
        except Exception as e:
            log(f"CFFEX {ym} 失败：{type(e).__name__} {str(e)[:80]}")
            continue
        for name in z.namelist():
            date_s = name[:8]
            if date_s not in want:
                continue
            ds = f"{date_s[:4]}-{date_s[4:6]}-{date_s[6:]}"
            try:
                text = z.read(name).decode("gbk", "replace")
                d = pd.read_csv(io.StringIO(text))
            except Exception:
                continue
            d["code"] = d["合约代码"].astype(str).str.strip()
            d = d[d["code"].str.match(r"^(IO|MO|HO)\d{4}-[CP]-\d+$")].copy()
            if d.empty:
                continue
            d["product"] = d["code"].str.extract(r"^(IO|MO|HO)")[0]
            d["expiry"] = d["code"].str.extract(r"^(?:IO|MO|HO)(\d{4})")[0]
            d["cp"] = d["code"].str.extract(r"-([CP])-")[0]
            d["strike"] = d["code"].str.extract(r"-(\d+)$")[0].astype(float)
            for c in ("成交量", "今收盘", "今结算"):
                d[c] = pd.to_numeric(d[c], errors="coerce")
            d["expiry_date"] = d["expiry"].map(lambda x: third_friday(2000 + int(x[:2]), int(x[2:])))
            d["price"] = d["今收盘"].where(d["今收盘"] > 0, d["今结算"])
            for prod, code in (("IO", "000300"), ("MO", "000852"), ("HO", "000016")):
                g = d[d["product"] == prod].copy()
                if g.empty:
                    continue
                S = px_at(px[code], ds)
                if S is None:
                    continue
                g["iv"] = [bs_iv(row.price, S, row.strike,
                                 (row.expiry_date - date(int(ds[:4]), int(ds[5:7]), int(ds[8:10]))).days / 365.0,
                                 row.cp == "C") for row in g.itertuples()]
                r = aggregate(g, S, ds)
                if r:
                    out.setdefault(ds, {})[prod] = r
    return out


def _day_worker(ds, px):
    path = DAYS / f"{ds}.json"
    if path.exists():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if cached.get("sse"):
                return ds, cached
        except Exception:
            pass
    out = {"sse": {}}
    try:
        out["sse"] = retry(lambda: sse_day(ds, px), attempts=2, base=0.5, factor=1.0,
                           on_retry=lambda i, e: log(
                               f"{ds} SSE 第{i+1}次失败：{type(e).__name__}"))
    except Exception as e:
        out["sse"] = {}
        log(f"{ds} SSE 失败：{type(e).__name__} {str(e)[:80]}")
    if out["sse"]:   # 失败不落空缓存：否则缺口被永久冻结，下次运行永不重试
        try:
            atomic_write_text(path, json.dumps(out, ensure_ascii=False, separators=(",", ":")))
        except Exception:
            pass
    return ds, out


def _validation(series):
    """和 QVIX 缓存 / k-chart 做重叠期对照。"""
    out = {}
    try:
        from workbench.core import DATA as CORE_DATA
    except Exception:
        return out
    pairs = {
        "hs300": ("fear_greed_qvix_300etf.csv", "IFL9"),
        "zz500": ("fear_greed_qvix_500etf.csv", None),
        "zz1000": (None, "IML9"),
        "50": (None, "IHL9"),
    }
    kdb_raw = (os.environ.get("KCHART_DB") or os.environ.get("KCHART_BARS") or "").strip()
    kdb = Path(kdb_raw) if kdb_raw else None
    for target, (qfile, ksym) in pairs.items():
        s = series.get(target) or {}
        if not s:
            continue
        ours = pd.Series({k: v["iv"] for k, v in s.items()}).sort_index()
        rows = []
        if qfile:
            p = DATA / qfile
            if p.exists():
                q = pd.read_csv(p, index_col=0, parse_dates=True).iloc[:, 0].dropna()
                q.index = q.index.strftime("%Y-%m-%d")
                idx = ours.index.intersection(q.index)
                if len(idx):
                    rows.append({"source": "QVIX", "n": len(idx),
                                 "mean_diff": round(float((ours.loc[idx] - q.loc[idx]).mean()), 2),
                                 "corr": round(float(ours.loc[idx].corr(q.loc[idx])), 3)})
        if ksym and kdb and kdb.exists():
            try:
                import sqlite3
                con = sqlite3.connect(str(kdb))
                q = pd.read_sql_query(
                    "select date,vix from vix_daily where symbol=? order by date", con, params=(ksym,))
                con.close()
                if len(q):
                    q = q.set_index("date")["vix"].astype(float)
                    idx = ours.index.intersection(q.index)
                    if len(idx):
                        rows.append({"source": f"k-chart {ksym}", "n": len(idx),
                                     "mean_diff": round(float((ours.loc[idx] - q.loc[idx]).mean()), 2),
                                     "corr": round(float(ours.loc[idx].corr(q.loc[idx])), 3)})
            except Exception:
                pass
        if rows:
            out[target] = rows
    return out


def main():
    t0 = time.time()
    log("加载交易日与标的收盘价…")
    dates = trade_days()
    if not dates:
        raise RuntimeError("没有交易日")
    px = {}
    for code in ETF:
        try:
            px[code] = load_px(code)
        except Exception as e:
            log(f"标的 {code} 收盘失败：{type(e).__name__} {str(e)[:80]}")
    for code in INDEX:
        try:
            px[code] = load_px(code)
        except Exception as e:
            log(f"指数 {code} 收盘失败：{type(e).__name__} {str(e)[:80]}")
    log(f"交易日 {len(dates)} 个（{dates[0]} ~ {dates[-1]}），标的 {len(px)} 个")

    log("CFFEX 月度 zip…")
    cf = cffex_days(dates, px)
    log(f"CFFEX 已解析 {len(cf)} 天")

    log("SSE / SZSE 官方风险指标（并发 6）…")
    day_data = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(_day_worker, ds, px): ds for ds in dates}
        done = 0
        for f in as_completed(futs):
            ds, out = f.result()
            day_data[ds] = out
            done += 1
            if done % 50 == 0 or done == len(futs):
                log(f"  完成 {done}/{len(futs)} 天")

    # 组装目标序列（创业板 SZSE 官方风险指标无 IV，另行用 RV20 兜底）
    series = {k: {} for k in ("hs300", "zz1000", "zz500", "kcb", "50", "allmarket")}
    for ds in dates:
        day = day_data.get(ds, {})
        c = cf.get(ds, {})
        sse = day.get("sse", {})
        if "IO" in c:
            series["hs300"][ds] = c["IO"]
        elif "510300" in sse:
            series["hs300"][ds] = sse["510300"]
        if "MO" in c:
            series["zz1000"][ds] = c["MO"]
        if "510050" in sse:
            series["50"][ds] = sse["510050"]
        elif "HO" in c:
            series["50"][ds] = c["HO"]
        if "510500" in sse:
            series["zz500"][ds] = sse["510500"]
        kcbs = [sse[x] for x in ("588000", "588080") if x in sse]
        if kcbs:
            series["kcb"][ds] = {"iv": sum(x["iv"] for x in kcbs) / len(kcbs),
                                 "e1": kcbs[0].get("e1"), "e2": kcbs[0].get("e2"),
                                 "n1": sum(x.get("n1", 0) for x in kcbs), "n2": sum(x.get("n2", 0) for x in kcbs)}
        comp = [sse[x]["iv"] for x in ("510050", "510300", "510500") if x in sse]
        if len(comp) == 3:
            series["allmarket"][ds] = {"iv": sum(comp) / len(comp), "e1": None, "e2": None, "n1": 0, "n2": 0}

    # 只保留有值的序列
    out_series = {}
    for k, s in series.items():
        if not s:
            continue
        out_series[k] = [{"date": d, "iv": round(float(v["iv"]), 2),
                          "e1": v.get("e1"), "e2": v.get("e2"),
                          "n1": v.get("n1"), "n2": v.get("n2")}
                         for d, v in sorted(s.items())]
        _write_own_iv_csv(k, out_series[k])

    all_dates = sorted({x["date"] for rows in out_series.values() for x in rows})
    if not all_dates:
        raise RuntimeError("没有任何自建 IV 结果")
    out = {
        "meta": {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "data_date": all_dates[-1],
            "start": all_dates[0],
            "n_dates": len(all_dates),
            "method": "官方期权日线；近月/次近月 ATM±5%、虚值 5 档、方差插值 30 天；r=2%，q=0",
            "sources": {
                "CFFEX": "cffex.com.cn 月度 zip（IO/MO，HO 作后备；Black-Scholes 反推）",
                "SSE": "query.sse.com.cn 期权风险指标（官方隐含波动率；上证50 优先 510050 长历史）",
                "SZSE": "官方风险指标仅 Greeks、无 IV；getQqReportData 只返回当前报价、不支持历史日期；创业板暂用 RV20 兜底",
            },
        },
        "series": out_series,
        "validation": _validation(series),
    }
    n1, n2 = write_json_js("own_iv", out, "OWN_IV")
    stamp_manifest("own_iv", source="cffex 月度 zip + sse 期权风险指标",
                   collector="workbench.pipeline.build_own_iv.main", start=all_dates[0])
    log(f"完成 {out['meta']['data_date']}：{len(out_series)} 条序列，"
        f"{len(all_dates)} 天，json {n1}B / js {n2}B，用时 {time.time()-t0:.0f}s")
    for k, v in out_series.items():
        log(f"  {k:10s} {v[0]['date']} ~ {v[-1]['date']}  {len(v)} 天  最新 {v[-1]['iv']:.2f}")


if __name__ == "__main__":
    main()
