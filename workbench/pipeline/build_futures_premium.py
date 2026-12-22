# -*- coding: utf-8 -*-
"""股指期货升贴水（基差）/ 换月划算度：计算、现货缓存与页面产物。

整合自独立项目 index-futures-premium（原 127.0.0.1:8848），2026-12-21 并入本仓库
统一采集链。口径与原项目一致，数据源复用本仓库已有缓存，不重复抓取：

源
--
- 期货日线：复用 `workbench.pipeline.build_futures` 的逐日源缓存
  data/futures_holdings/cache/YYYYMMDD/quote.csv（中金所日行情，含各合约
  今收盘/今结算/持仓量）。原项目单独抓的中金所 index.xml 与这里有重叠，
  不再二次抓取；到期日按合约代码推算第三个周五（股指期指统一规则，
  原项目同样以此兜底），零网络、确定性。
- 现货指数：东方财富日 K 线（push2his，一次请求全历史），四指数各 1 请求，
  缓存 data/futures_spot/{hs300,szse50,zz500,zz1000}.csv（date,close），
  只增不减合并 + stamp_manifest 盖章。缓存末日已覆盖最近收盘交易日则跳过网络。
- 盘中实时（仅交易时段）：workbench.services.futures_premium_feed 按需轮询
  东财 CFFEX 期货列表 + 指数实时价，覆盖当日展示；历史图表始终用日线。

口径
----
- basis       = 期货收盘 − 现货收盘（点）。负=贴水，正=升水。收盘优先，缺失回退今结算。
- basis_rate  = basis / 现货收盘 × 100（%）。
- annual      = (现货 − 期货) / 期货 × 365 / 剩余自然日 × 100（%）。
  多头持有到期理论收敛：年化为正=贴水有利，数值越大换月到该合约机会成本越低。
- 期次标签按到期日升序：当月/下月/当季/下季；当日年化收益最高的合约标「最划算」。
- 当月−下月年化差值 = 换月展期的年化收益变化，用于两期贴水结构对比。

产物
----
data/futures_premium/index.csv                 逐日覆盖索引（L1/L2 用）
data/futures_premium.csv                       日频宽表（四品种 basis/rate/annual/价格）
data/futures_premium_data.json / .js           页面数据（window.FUTURES_PREMIUM_DATA）
data/futures_premium_audit.json                连续性审计（presence-only）
data/futures_spot/*.csv                        现货指数源缓存

用法
----
    python -m workbench.pipeline.build_futures_premium            # 增量补齐现货缓存 + 全量重算
    python -m workbench.pipeline.build_futures_premium --no-fetch # 不动网络，只用现有缓存重算
    python -m workbench.pipeline.build_futures_premium --force    # 现货缓存强制全量重抓
"""
from __future__ import annotations

import argparse
import calendar
import json
import re
import time
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from workbench.core import (DATA, atomic_write_text, audit_daily_continuity, log, stamp_manifest,
                            trade_dates, write_json_js)
from workbench.pipeline import build_futures as bf

# ---------------------------------------------------------------- 常量
SPOT_DIR = DATA / "futures_spot"
PREM_DIR = DATA / "futures_premium"
PREM_CSV = DATA / "futures_premium.csv"
PREM_JSON = DATA / "futures_premium_data"
AUDIT = DATA / "futures_premium_audit.json"
SPOT_DIR.mkdir(parents=True, exist_ok=True)
PREM_DIR.mkdir(parents=True, exist_ok=True)

# 品种 -> (东财现货 secid, 现货缓存代码, 指数代码)
INDEX_OF = {
    "IF": ("1.000300", "hs300", "000300"),
    "IH": ("1.000016", "szse50", "000016"),
    "IC": ("1.000905", "zz500", "000905"),
    "IM": ("1.000852", "zz1000", "000852"),
}
PROD_OF = {v[1]: k for k, v in INDEX_OF.items()}   # 缓存代码 zz1000 -> 品种 IM
PRODUCT_ORDER = bf.PRODUCT_ORDER
EASTMONEY_KLINE = (
    "https://push2his.eastmoney.com/api/qt/stock/kline/get"
    "?secid={secid}&fields1=f1,f2,f3&fields2=f51,f52,f53,f54,f55,f56"
    "&klt=101&fqt=0&beg=0&end=20500101"
)
SPOT_SOURCE = "sina 日K收盘（em push2his kline 降级备用）"
SINA_KLINE = (
    "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "CN_MarketData.getKLineData?symbol={symbol}&scale=240&ma=no&datalen=500"
)
# em 与 sina 收盘口径差超此比例视为分歧：以新鲜源为准覆盖旧值并登记（2026-12-22
# zz1000 12-21 em 给 6251.23、腾讯/新浪双源一致 6259.000，旧缓存带错值过门禁；
# 阈值取 1e-5 对齐 premium_full_recompute 的缓存==sina 口径断言，浮点尾差免登记）。
SPOT_DISAGREE_REL = 1e-5
TERM_LABELS = ["当月", "下月", "当季", "下季"]
ANNUAL_DAYS = 365
_INST_RE = re.compile(r"(IF|IH|IC|IM)(\d{2})(\d{2})")


# ---------------------------------------------------------------- 到期日推算
def third_friday(year: int, month: int) -> str:
    """某年某月第三个星期五，YYYYMMDD。中金所股指期指统一到期规则。"""
    fridays = [w[calendar.FRIDAY] for w in calendar.monthcalendar(year, month)
               if w[calendar.FRIDAY] != 0]
    return f"{year:04d}{month:02d}{fridays[2]:02d}"


def infer_expire(inst: str) -> str | None:
    """合约代码 -> 到期日：IF2501 -> 20250117（第三个周五）。"""
    m = _INST_RE.fullmatch(inst)
    if not m:
        return None
    yy, mm = int(m.group(2)), int(m.group(3))
    if not 1 <= mm <= 12:
        return None
    try:
        return third_friday(2000 + yy, mm)
    except Exception:
        return None


# ---------------------------------------------------------------- 现货缓存
def _spot_path(code: str) -> Path:
    return SPOT_DIR / f"{code}.csv"


def load_spot(code: str) -> dict[str, float]:
    p = _spot_path(code)
    if not p.exists():
        return {}
    try:
        df = pd.read_csv(p, dtype={"date": str})
        return {str(r["date"]).replace("-", ""): float(r["close"]) for _, r in df.iterrows()
                if pd.notna(r.get("close"))}
    except Exception:
        return {}


def _fetch_kline(secid: str) -> dict[str, float]:
    bf.throttle()
    raw = bf._http_get(EASTMONEY_KLINE.format(secid=secid))
    if raw is None:
        return {}
    obj = json.loads(raw.decode("utf-8"))
    out: dict[str, float] = {}
    for line in (obj.get("data") or {}).get("klines") or []:
        parts = line.split(",")
        if len(parts) < 3:
            continue
        try:
            out[parts[0].replace("-", "")] = float(parts[2])
        except ValueError:
            continue
    return out


def _merge_spot(code: str, fresh: dict[str, float]) -> dict[str, float]:
    """只增不减合并：新日期追加；已有日期与新鲜源分歧超阈值时覆盖并登记。"""
    old = load_spot(code)
    fixed = []
    for k, v in fresh.items():
        if k not in old:
            old[k] = v
        elif old[k] > 0 and abs(v - old[k]) / old[k] > SPOT_DISAGREE_REL:
            fixed.append(f"{k}: {old[k]:.2f}->{v:.2f}")
            old[k] = v
    if fixed:
        log(f"[premium] {code} 现货口径分歧覆盖 {len(fixed)} 日：{'; '.join(fixed)}")
    merged = dict(sorted(old.items()))
    # 落盘 ISO 日期（verify load_entry 的 pd.to_datetime 对纯数字 YYYYMMDD 会按纪元纳秒解析）
    df = pd.DataFrame({"date": [f"{k[:4]}-{k[4:6]}-{k[6:]}" for k in merged],
                        "close": [merged[k] for k in merged]})
    atomic_write_text(_spot_path(code), df.to_csv(index=False))
    stamp_manifest(f"futures_spot_{code}", source=SPOT_SOURCE,
                   collector="workbench.pipeline.build_futures_premium.fetch_spot_full",
                   freq="D", start=bf._iso(next(iter(merged))) if merged else None)
    return merged


def fetch_spot_full(code: str) -> pd.DataFrame:
    """全历史现货收盘：抓取 + 合并落盘，返回 DataFrame(date, close)。
    REGISTRY full 型 refetch 入口（verify L3 比对同口径序列）。"""
    secid = INDEX_OF[code][0]
    fresh = _fetch_spot(code)
    if not fresh:
        raise RuntimeError(f"现货 kline 双源均空：{secid}")
    merged = _merge_spot(code, fresh)
    return pd.DataFrame({"date": [f"{k[:4]}-{k[4:6]}-{k[6:]}" for k in merged],
                         "close": [merged[k] for k in merged]})


def _fetch_spot(code: str) -> dict[str, float]:
    """现货日K：新浪优先，东财降级（同口径官方收盘）。

    2026-12-22 仲裁：腾讯与新浪对四指数收盘逐日一致，东财 push2his 的 12-21 值
    全错（hs300 3989.98 vs 真值 3987.46 等）且 zz1000 整日缺失，故新浪升为主源；
    东财保留为降级通道并在合并时对分歧旧值覆盖自愈。"""
    prod = PROD_OF[code]
    try:
        fresh = _fetch_kline_sina("sh" + INDEX_OF[prod][2])
        if fresh:
            return fresh
        log(f"[premium] {code} 新浪日K空，降级东财")
    except Exception as e:
        log(f"[premium] {code} 新浪日K失败降级东财：{type(e).__name__}: {e}")
    return _fetch_kline(INDEX_OF[prod][0])


def _fetch_kline_sina(symbol: str) -> dict[str, float]:
    bf.throttle()
    raw = bf._http_get(SINA_KLINE.format(symbol=symbol),
                       headers={"Referer": "https://finance.sina.com.cn/"})
    if raw is None:
        return {}
    obj = json.loads(raw.decode("utf-8"))
    out: dict[str, float] = {}
    for bar in obj if isinstance(obj, list) else []:
        try:
            out[str(bar["day"]).replace("-", "")] = float(bar["close"])
        except (KeyError, TypeError, ValueError):
            continue
    return out


def fetch_spot_hs300() -> pd.DataFrame:
    return fetch_spot_full("hs300")


def fetch_spot_szse50() -> pd.DataFrame:
    return fetch_spot_full("szse50")


def fetch_spot_zz500() -> pd.DataFrame:
    return fetch_spot_full("zz500")


def fetch_spot_zz1000() -> pd.DataFrame:
    return fetch_spot_full("zz1000")


def l3_fetch_day(ds: str) -> float:
    """逐日活源复核：强制重抓该日中金所日行情，返回四品种合约行数。
    与 index.csv 的 n_quotes 同口径（同一解析函数）。"""
    df = bf.fetch_quote_day(ds, force=True)
    if df is None or df.empty:
        return 0.0
    codes = df.get("contract", pd.Series(dtype=str)).astype(str)
    return float(codes.str.fullmatch(r"(IF|IH|IC|IM)\d{4}").notna().sum())


# ---------------------------------------------------------------- 单品种单日计算
def _parse_day_quotes(ds: str) -> dict[str, list[dict]]:
    """读该日 quote.csv，按品种分组返回合约行情列表。"""
    p = bf.CACHE / ds / "quote.csv"
    if not p.exists():
        return {}
    try:
        df = pd.read_csv(p)
    except Exception:
        return {}
    out: dict[str, list[dict]] = {prod: [] for prod in PRODUCT_ORDER}
    for _, row in df.iterrows():
        inst = str(row.get("contract", "")).strip().upper()
        m = _INST_RE.fullmatch(inst)
        if not m:
            continue
        prod = m.group(1)
        close = _num(row.get("close"))
        settle = _num(row.get("settle"))
        out[prod].append({
            "instrument": inst,
            "future_close": close if close is not None else settle,
            "settle": settle,
            "expire_date": infer_expire(inst),
            "open_interest": _num(row.get("oi")),
        })
    return out


def _num(v):
    if v is None:
        return None
    try:
        f = float(v)
        return f if np.isfinite(f) and f > 0 else None
    except (TypeError, ValueError):
        return None


def compute_day(ds: str, spot: dict[str, dict[str, float]]) -> dict[str, list[dict]]:
    """某日四品种升贴水行：期次标签按到期日升序，年化收益按公式计算。"""
    quotes_by_prod = _parse_day_quotes(ds)
    result: dict[str, list[dict]] = {}
    for prod in PRODUCT_ORDER:
        quotes = quotes_by_prod.get(prod) or []
        spot_close = (spot.get(prod) or {}).get(ds)
        if not quotes or spot_close is None or spot_close <= 0:
            continue
        # 中金所日行情在到期日之后数日仍列已到期合约（交割收尾行，收盘为最后结算价）：
        # 过滤 expire_date >= ds，避免过期合约占据「当月」标签、宽表用陈旧价格对现值现货。
        dated = [q for q in quotes if q.get("expire_date") and q.get("future_close")
                 and q["expire_date"] >= ds]
        dated.sort(key=lambda q: q["expire_date"])
        rows = []
        for i, q in enumerate(dated):
            exp = q["expire_date"]
            fut = q["future_close"]
            dleft = (datetime.strptime(exp, "%Y%m%d")
                     - datetime.strptime(ds, "%Y%m%d")).days
            basis = fut - spot_close
            rate = basis / spot_close * 100.0
            annual = ((spot_close - fut) / fut * ANNUAL_DAYS / dleft * 100.0
                      if dleft > 0 else None)
            rows.append({
                "instrument": q["instrument"],
                "term_label": TERM_LABELS[i] if i < len(TERM_LABELS) else f"第{i+1}期",
                "expire_date": exp,
                "days_left": dleft,
                "future_close": round(fut, 4),
                "settle": round(q["settle"], 4) if q.get("settle") else None,
                "spot_close": round(spot_close, 4),
                "basis": round(basis, 4),
                "basis_rate": round(rate, 4),
                "annual_return": round(annual, 4) if annual is not None else None,
                "open_interest": int(q["open_interest"]) if q.get("open_interest") else None,
            })
        for r in rows:
            r["best"] = False
        cands = [r for r in rows if r["annual_return"] is not None]
        if cands:
            best = max(cands, key=lambda r: r["annual_return"])
            best["best"] = True
        result[prod] = rows
    return result


# ---------------------------------------------------------------- 产物组装
def build_payload(all_days: dict[str, dict[str, list[dict]]],
                  spot: dict[str, dict[str, float]]) -> dict:
    dates = sorted(all_days.keys())
    products: dict[str, dict] = {}
    for prod in PRODUCT_ORDER:
        rows_by_day = {d: all_days[d].get(prod) or [] for d in dates if prod in all_days.get(d, {})}
        days = [d for d in dates if rows_by_day.get(d)]
        if not days:
            continue
        cur = {d: next((r for r in rows_by_day[d] if r["term_label"] == "当月"), None)
               for d in days}
        nxt = {d: next((r for r in rows_by_day[d] if r["term_label"] == "下月"), None)
               for d in days}
        hist = {
            "date": [f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in days],
            "basis_rate": [cur[d]["basis_rate"] if cur[d] else None for d in days],
            "annual": [cur[d]["annual_return"] if cur[d] else None for d in days],
            "basis": [cur[d]["basis"] if cur[d] else None for d in days],
            "spot": [cur[d]["spot_close"] if cur[d] else None for d in days],
            "future": [cur[d]["future_close"] if cur[d] else None for d in days],
            "future_next": [nxt[d]["future_close"] if nxt[d] else None for d in days],
            "spread_pts": [
                round(cur[d]["future_close"] - nxt[d]["future_close"], 4)
                if cur[d] and nxt[d] and cur[d]["future_close"] is not None
                and nxt[d]["future_close"] is not None else None for d in days],
            "spread_annual": [
                round(cur[d]["annual_return"] - nxt[d]["annual_return"], 4)
                if cur[d] and nxt[d]
                and cur[d]["annual_return"] is not None and nxt[d]["annual_return"] is not None
                else None for d in days],
        }
        # 各期次趋势序列（供趋势图期次切换：当月/下月/当季/下季）
        terms = {"当月": cur, "下月": nxt}
        for lbl in ("当季", "下季"):
            terms[lbl] = {d: next((r for r in rows_by_day[d] if r["term_label"] == lbl), None)
                          for d in days}
        for lbl, pre in (("下月", "n"), ("当季", "q3"), ("下季", "q4")):
            td = terms[lbl]
            hist[f"{pre}_basis_rate"] = [td[d]["basis_rate"] if td[d] else None for d in days]
            hist[f"{pre}_annual"] = [td[d]["annual_return"] if td[d] else None for d in days]
            hist[f"{pre}_basis"] = [td[d]["basis"] if td[d] else None for d in days]
            hist[f"{pre}_close"] = [td[d]["future_close"] if td[d] else None for d in days]
        NEXTOF = {"当月": "下月", "下月": "当季", "当季": "下季", "下季": "当月"}
        for lbl, pre in (("当月", "cur"), ("下月", "n"), ("当季", "q3"), ("下季", "q4")):
            a, b = terms[lbl], terms[NEXTOF[lbl]]
            hist[f"sp{pre}_pts"] = [
                round(a[d]["future_close"] - b[d]["future_close"], 4)
                if a[d] and b[d] and a[d]["future_close"] is not None
                and b[d]["future_close"] is not None else None for d in days]
            hist[f"sp{pre}_ann"] = [
                round(a[d]["annual_return"] - b[d]["annual_return"], 4)
                if a[d] and b[d]
                and a[d]["annual_return"] is not None and b[d]["annual_return"] is not None
                else None for d in days]
        last = days[-1]
        last_cur = cur[last]
        # 最划算 = 当日全部期次中年化收益最高者（到期日当月年化无定义，仍可比下季）
        best_row = next((r for r in rows_by_day[last] if r.get("best")), None)
        if best_row is None:
            best_row = last_cur
        # 历史分位：只用截至当日的数据（PIT），与持仓页同口径。
        annual_pct = None
        vals = [hist["annual"][i] for i in range(len(days))
                if hist["annual"][i] is not None]
        if last_cur and last_cur["annual_return"] is not None and len(vals) >= 20:
            annual_pct = round(sum(1 for v in vals if v <= last_cur["annual_return"])
                               / len(vals) * 100, 1)
        spot_prev = spot.get(prod, {}).get(days[-2]) if len(days) > 1 else None
        spot_chg = None
        if last_cur and spot_prev and spot_prev > 0:
            spot_chg = round((last_cur["spot_close"] - spot_prev) / spot_prev * 100, 2)
        # 月度明细（近 18 个日历月，含当月进行中）：
        #   first_basis/first_yield = 当月首个交易日基差与收益率（当月换月时锁定的贴水）；
        #   avg_*_excl = 剔除到期前最后 5 个自然日后的月内日均（去除到期日收敛尖峰）。
        EXCL_DAYS_LEFT = 5

        def _yld(c):
            return (c["spot_close"] - c["future_close"]) / c["future_close"] * 100.0

        def _pct(sorted_vals, q):
            """线性插值分位数（sorted_vals 升序）。基差负=贴水：P20=深贴水端，P80=浅贴水端。"""
            if not sorted_vals:
                return None
            if len(sorted_vals) == 1:
                return sorted_vals[0]
            idx = (len(sorted_vals) - 1) * q
            lo = int(idx)
            hi = min(lo + 1, len(sorted_vals) - 1)
            frac = idx - lo
            return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac

        months_out = []
        for m in sorted({ds[:6] for ds in days})[-18:]:
            mdays = [ds for ds in days if ds[:6] == m and cur[ds]]
            if not mdays:
                continue
            first = cur[mdays[0]]
            excl = [cur[ds] for ds in mdays if (cur[ds]["days_left"] or 0) > EXCL_DAYS_LEFT]
            aa_vals = [c["annual_return"] for c in excl if c["annual_return"] is not None]
            ex_bases = sorted(c["basis"] for c in excl)
            months_out.append({
                "month": f"{m[:4]}-{m[4:]}",
                "instrument": first["instrument"],
                "partial": m == days[-1][:6],
                "first_basis": round(first["basis"], 2),
                "first_yield": round(_yld(first), 2),
                "p80": round(_pct(ex_bases, 0.80), 2) if ex_bases else None,
                "p20": round(_pct(ex_bases, 0.20), 2) if ex_bases else None,
                "avg_basis_excl": round(sum(c["basis"] for c in excl) / len(excl), 2) if excl else None,
                "avg_yield_excl": round(sum(_yld(c) for c in excl) / len(excl), 2) if excl else None,
                "avg_annual": round(sum(aa_vals) / len(aa_vals), 2) if aa_vals else None,
            })
        # 摘要行口径：近 12 个完整日历月（剔到期前最后 5 日）。主口径 = 月度 P80 的中位数
        # （稳健代表值）；辅助 = 月均与月均收益率。
        complete = [m for m in months_out if not m["partial"]]
        win = complete[-12:]
        if win:
            p80s = [m["p80"] for m in win if m["p80"] is not None]
            p20s = [m["p20"] for m in win if m["p20"] is not None]
            avg_m_basis = sum(m["avg_basis_excl"] for m in win if m["avg_basis_excl"] is not None) / max(
                1, sum(1 for m in win if m["avg_basis_excl"] is not None))
            avg_m_yield = sum(m["avg_yield_excl"] for m in win if m["avg_yield_excl"] is not None) / max(
                1, sum(1 for m in win if m["avg_yield_excl"] is not None))

            def _med(vals):
                if not vals:
                    return None
                s = sorted(vals)
                return s[len(s) // 2] if len(s) % 2 else (s[len(s) // 2 - 1] + s[len(s) // 2]) / 2

            p80_median = _med(p80s)
            p20_median = _med(p20s)
        else:
            avg_m_basis = avg_m_yield = p80_median = p20_median = None
        latest_full = next((m for m in reversed(complete)), None)
        # 换月日跨期价差：每月第三个周五换月日（当日到期合约 vs 下月/当季/下季）。
        # 持续多头换月利润 = 卖当月(高)买下月(低)的价差 + 下月更深贴水的收敛；
        # 价差年化 = (当月价−目标期价)/目标期价 × 365/目标期剩余天数 × 100。
        rolls_out = []
        for m in months_out:
            mm = m["month"].replace("-", "")
            exp_inst = m["instrument"]
            exp_day = None
            for ds in days:
                if ds[:6] != mm:
                    continue
                r0 = next((r for r in rows_by_day[ds] if r["instrument"] == exp_inst), None)
                if r0 and r0.get("expire_date") == ds:
                    exp_day = ds
                    break
            if exp_day is None:
                cand = [ds for ds in days if ds[:6] == mm
                        and next((r for r in rows_by_day[ds] if r["instrument"] == exp_inst), None)]
                exp_day = cand[-1] if cand else None
            if exp_day is None:
                continue
            cur_r = next((r for r in rows_by_day[exp_day] if r["instrument"] == exp_inst), None)

            def _px(r):
                # 换月价差用结算价口径：到期日收盘易受崩盘日低成交打印与收敛伪影污染
                # （实测 2026-11-20 IM2611 收盘升水+70.6、IM2612 收盘低于结算 55 点），
                # 结算价为中金所官方定价，更代表真实换月水平；结算缺失回退收盘。
                return r.get("settle") if r and r.get("settle") else (r.get("future_close") if r else None)

            entry = {"roll_date": f"{exp_day[:4]}-{exp_day[4:6]}-{exp_day[6:]}",
                     "expiring": exp_inst, "partial": m["partial"],
                     "cur_settle": _px(cur_r)}

            def _sp(row):
                cp, tp = _px(cur_r), _px(row)
                if not cp or not tp or not row.get("days_left"):
                    return None, None
                pts = cp - tp
                ann = pts / tp * 365.0 / row["days_left"] * 100.0
                return round(pts, 2), round(ann, 2) if ann is not None else None

            for label in ("next", "q3", "q4"):
                row = next((r for r in rows_by_day[exp_day] if r["term_label"] ==
                            {"next": "下月", "q3": "当季", "q4": "下季"}[label]), None)
                pts, ann = _sp(row)
                entry[f"{label}_inst"] = row["instrument"] if row else None
                entry[f"{label}_pts"] = pts
                entry[f"{label}_annual"] = ann
            # T−1 观察日价差：到期前最后一个交易日收盘口径（到期前干净水平，对照用）
            obs_day = None
            for ds in reversed(days):
                if ds >= exp_day:
                    continue
                rr = {r["instrument"]: r for r in rows_by_day[ds]}
                if exp_inst in rr and next((r for r in rows_by_day[ds] if r["term_label"] == "下月"), None):
                    obs_day = ds
                    break
            if obs_day:
                rr = {r["instrument"]: r for r in rows_by_day[obs_day]}
                nx = next((r for r in rows_by_day[obs_day] if r["term_label"] == "下月"), None)
                c0, n0 = rr.get(exp_inst), nx
                if c0 and n0 and c0.get("future_close") and n0.get("future_close") and n0.get("days_left"):
                    obs_pts = c0["future_close"] - n0["future_close"]
                    entry["obs_date"] = f"{obs_day[:4]}-{obs_day[4:6]}-{obs_day[6:]}"
                    entry["obs_pts"] = round(obs_pts, 2)
                    entry["obs_annual"] = round(obs_pts / n0["future_close"] * 365.0 / n0["days_left"] * 100.0, 2)
                else:
                    entry["obs_pts"] = entry["obs_annual"] = None
            else:
                entry["obs_pts"] = entry["obs_annual"] = None
            rolls_out.append(entry)
        roll_annuals = [e["next_annual"] for e in rolls_out
                        if not e["partial"] and e.get("next_annual") is not None][-12:]
        roll_avg = round(sum(roll_annuals) / len(roll_annuals), 2) if roll_annuals else None
        roll_sorted = sorted(roll_annuals)
        roll_med = (roll_sorted[len(roll_sorted) // 2] if len(roll_sorted) % 2
                    else (roll_sorted[len(roll_sorted) // 2 - 1] + roll_sorted[len(roll_sorted) // 2]) / 2
                    ) if roll_sorted else None
        # 进行中实时行：数据日当天的 当月−下月 对（不受第三个周五换月日约束），
        # 结算口径价差 + 当日收盘口径观察列；插在表首（最新在上）。
        live_rows = rows_by_day[last]
        live_cur = next((r for r in live_rows if r["term_label"] == "当月"), None)
        live_nxt = next((r for r in live_rows if r["term_label"] == "下月"), None)
        if live_cur:
            live_cp = _px(live_cur)
            le = {"roll_date": f"{last[:4]}-{last[4:6]}-{last[6:]}",
                  "expiring": live_cur["instrument"], "partial": False, "live": True,
                  "cur_settle": live_cp}
            for label, tl in (("next", "下月"), ("q3", "当季"), ("q4", "下季")):
                row = next((r for r in live_rows if r["term_label"] == tl), None)
                le[f"{label}_inst"] = row["instrument"] if row else None
                tp = _px(row)
                if row and live_cp and tp and row.get("days_left"):
                    le[f"{label}_pts"] = round(live_cp - tp, 2)
                    le[f"{label}_annual"] = round((live_cp - tp) / tp * 365.0 / row["days_left"] * 100.0, 2)
                else:
                    le[f"{label}_pts"] = le[f"{label}_annual"] = None
            if (live_nxt and live_cur.get("future_close") and live_nxt.get("future_close")
                    and live_nxt.get("days_left")):
                op = live_cur["future_close"] - live_nxt["future_close"]
                le["obs_date"] = f"{last[:4]}-{last[4:6]}-{last[6:]}"
                le["obs_pts"] = round(op, 2)
                le["obs_annual"] = round(op / live_nxt["future_close"] * 365.0 / live_nxt["days_left"] * 100.0, 2)
            else:
                le["obs_pts"] = le["obs_annual"] = None
            rolls_out.insert(0, le)
        # 展示合约的当月窗口统计：该合约历史上作为当月的全部交易日（剔到期前最后 5 日）。
        cur_close_last = cur[last]["future_close"] if cur.get(last) else None
        for r in rows_by_day[last]:
            if r["term_label"] != "当月" and cur_close_last and r.get("future_close") and r.get("days_left"):
                pts = cur_close_last - r["future_close"]
                r["vs_cur"] = {"pts": round(pts, 2),
                               "annual": round(pts / r["future_close"] * 365.0 / r["days_left"] * 100.0, 2)}
            else:
                r["vs_cur"] = None
            inst = r["instrument"]
            wdays = [ds for ds in days if cur[ds] and cur[ds]["instrument"] == inst]
            if not wdays:
                r["win"] = None
                continue
            firstc = cur[wdays[0]]
            exclc = [cur[ds] for ds in wdays if (cur[ds]["days_left"] or 0) > EXCL_DAYS_LEFT]
            exb = sorted(c["basis"] for c in exclc)
            r["win"] = {
                "first_basis": round(firstc["basis"], 2),
                "first_yield": round(_yld(firstc), 2),
                "p80": round(_pct(exb, 0.80), 2) if exb else None,
                "p20": round(_pct(exb, 0.20), 2) if exb else None,
                "avg_basis_excl": round(sum(c["basis"] for c in exclc) / len(exclc), 2) if exclc else None,
                "avg_yield_excl": round(sum(_yld(c) for c in exclc) / len(exclc), 2) if exclc else None,
                "win_days": len(wdays),
            }
        products[prod] = {
            "name": bf.PRODUCTS[prod]["name"],
            "date": f"{last[:4]}-{last[4:6]}-{last[6:]}",
            "rows": rows_by_day[last],
            "best_instrument": best_row["instrument"] if best_row else None,
            "best_annual": best_row["annual_return"] if best_row else None,
            "annual_pct": annual_pct,
            "spot_close": last_cur["spot_close"] if last_cur else None,
            "spot_chg_pct": spot_chg,
            "avg_month_basis_12m": round(avg_m_basis, 2) if avg_m_basis is not None else None,
            "avg_month_yield_12m": round(avg_m_yield, 2) if avg_m_yield is not None else None,
            "p80_month_median_12m": round(p80_median, 2) if p80_median is not None else None,
            "p20_month_median_12m": round(p20_median, 2) if p20_median is not None else None,
            "n_months_win": len(win),
            "latest_month": latest_full,
            "months": months_out,
            "rolls": rolls_out,
            "roll_next_annual_12m_avg": roll_avg,
            "roll_next_annual_12m_median": round(roll_med, 2) if roll_med is not None else None,
            "history": hist,
        }
    best_prod = max(
        ((p, x["best_annual"]) for p, x in products.items()
         if x["best_annual"] is not None),
        key=lambda t: t[1], default=(None, None))
    # best_annual 口径 = 当日最划算合约（非仅当月）；summary 同口径比较品种。
    return {
        "schema_version": 1,
        "meta": {
            "data_date": f"{dates[-1][:4]}-{dates[-1][4:6]}-{dates[-1][6:]}" if dates else None,
            "date": f"{dates[-1][:4]}-{dates[-1][4:6]}-{dates[-1][6:]}" if dates else None,
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "中金所日行情（复用 futures_holdings 缓存）+ 东财现货指数日K；"
                      "到期日按第三个周五推算；历史图表日线口径，盘中实时另经 "
                      "/api/futures_premium/state 覆盖",
        },
        "products": products,
        "summary": {
            "date": f"{dates[-1][:4]}-{dates[-1][4:6]}-{dates[-1][6:]}" if dates else None,
            "best_product": best_prod[0],
            "best_annual": best_prod[1],
            "n_days": len(dates),
        },
    }


def build_wide(all_days: dict[str, dict[str, list[dict]]]) -> pd.DataFrame:
    dates = sorted(all_days.keys())
    recs = []
    for ds in dates:
        row: dict = {"date": bf._iso(ds)}
        n_quotes = 0
        n_prods = 0
        for prod in PRODUCT_ORDER:
            rows = all_days.get(ds, {}).get(prod) or []
            n_quotes += len(rows)
            if rows:
                n_prods += 1
            cur = next((r for r in rows if r["term_label"] == "当月"), None)
            if cur:
                row[f"{prod}_basis"] = cur["basis"]
                row[f"{prod}_basis_rate"] = cur["basis_rate"]
                row[f"{prod}_annual"] = cur["annual_return"]
                row[f"{prod}_future"] = cur["future_close"]
                row[f"{prod}_spot"] = cur["spot_close"]
                row[f"{prod}_instrument"] = cur["instrument"]
                row[f"{prod}_term"] = cur["term_label"]
                row[f"{prod}_expire"] = cur["expire_date"]
                row[f"{prod}_days_left"] = cur["days_left"]
                row[f"{prod}_best"] = int(cur["best"])
        row["n_quotes"] = n_quotes
        row["n_products"] = n_prods
        recs.append(row)
    return pd.DataFrame(recs)


# ---------------------------------------------------------------- 主流程
def _expected_last() -> str | None:
    """最近已收盘交易日（日历可用时）；不可用返回 None 按缓存末日判断。"""
    try:
        cal = trade_dates("20100101")
        return cal[-1] if cal else None
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser(description="股指期货升贴水/换月划算度构建")
    ap.add_argument("--no-fetch", action="store_true", help="不动网络，只用现有缓存重算")
    ap.add_argument("--force", action="store_true", help="现货缓存强制全量重抓")
    args = ap.parse_args()

    t0 = time.time()
    cache_days = sorted(d.name for d in bf.CACHE.iterdir()
                        if d.is_dir() and re.fullmatch(r"\d{8}", d.name)
                        and (d / "quote.csv").exists())
    if not cache_days:
        raise RuntimeError("缺少期指日行情缓存，请先运行 python -m workbench.pipeline.build_futures")

    # ---- 现货缓存：末日已覆盖最近收盘交易日则跳过网络 ----
    spot: dict[str, dict[str, float]] = {}
    expected = _expected_last()
    for prod in PRODUCT_ORDER:
        code = INDEX_OF[prod][1]
        cur = load_spot(code)
        # 每日必刷：合并时对分歧旧值覆盖自愈（东财 12-21 错值类问题靠新鲜源发现）
        need = not args.no_fetch
        if need and not args.no_fetch:
            try:
                cur = _merge_spot(code, _fetch_spot(code))
                log(f"[premium] 现货 {prod}/{code} 已更新：{len(cur)} 日"
                    f"（末日 {max(cur) if cur else '—'}）")
            except Exception as e:
                log(f"[premium] 现货 {prod} 抓取失败（用旧缓存降级）：{type(e).__name__}: {e}")
        elif not cur:
            log(f"[premium] 现货 {prod}/{code} 无缓存且 --no-fetch，该品种跳过")
        spot[prod] = cur

    # ---- 全量重算（源缓存已在本地，零网络；逐日解析约数秒）----
    all_days: dict[str, dict[str, list[dict]]] = {}
    for ds in cache_days:
        day = compute_day(ds, spot)
        if day:
            all_days[ds] = day
    if not all_days:
        raise RuntimeError("所有缓存日均无法计算升贴水（现货缺失或行情全空）")

    wide = build_wide(all_days)
    dates = sorted(all_days.keys())

    # ---- 覆盖索引（L1/L2）----
    idx = wide[["date", "n_quotes", "n_products"]].copy()
    atomic_write_text(PREM_DIR / "index.csv", idx.to_csv(index=False))
    stamp_manifest("futures_premium_cov", source="cffex.com.cn 日行情逐日合约覆盖",
                   collector="workbench.pipeline.build_futures_premium.main",
                   freq="D", start=bf._iso(dates[0]))

    # ---- 日频宽表（派生序列盖章，与 build_futures 同惯例）----
    atomic_write_text(PREM_CSV, wide.to_csv(index=False))
    for prod in PRODUCT_ORDER:
        for col, src in ((f"{prod}_basis", "升贴水点数"), (f"{prod}_basis_rate", "升贴水率%"),
                          (f"{prod}_annual", "多头持有到期年化收益%")):
            stamp_manifest(f"futures_{col.lower()}",
                            source=f"build_futures_premium 派生：CFFEX 日行情收盘 vs 新浪现货日K收盘（{src}）",
                           collector="workbench.pipeline.build_futures_premium.main",
                           freq="D", start=bf._iso(dates[0]))

    # ---- 页面产物 ----
    payload = build_payload(all_days, spot)
    n1, n2 = write_json_js(PREM_JSON, payload, "FUTURES_PREMIUM_DATA")

    # ---- 连续性审计（presence-only；硬缺口由启动器判脏重跑）----
    try:
        # 与 build_futures.audit 同口径：日历窗口止于序列末日，尾部滞后由 futures
        # 步骤自身审计登记，不在此重复判脏（盘中会话期探针未前进会每小时刷失败告警）。
        cal = trade_dates(dates[0], dates[-1])
        pres = pd.Series(1.0, index=pd.to_datetime(dates), name="futures_premium")
        _, rep = audit_daily_continuity(pres, cal, max_gap=7, label="futures_premium",
                                        expected_start=bf._iso(dates[0]), raise_on_hard=False)
        rep["generated_at"] = datetime.now().isoformat(timespec="seconds")
        rep["source"] = "build_futures_premium 逐日覆盖（现货+日行情双在才计日）"
        atomic_write_text(AUDIT, json.dumps(rep, ensure_ascii=False, indent=2))
        if rep.get("hard_gaps"):
            log(f"[premium] 审计硬缺口 {len(rep['hard_gaps'])} 段（启动器将判脏重跑）")
    except Exception as e:
        log(f"[premium] 审计失败（不影响产物）：{type(e).__name__}: {e}")

    log(f"[premium] 完成 {payload['meta']['date']}：{len(dates)} 日 / "
        f"{len(payload['products'])} 品种，最划算 {payload['summary']['best_product'] or '—'} "
        f"年化 {payload['summary']['best_annual'] if payload['summary']['best_annual'] is not None else '—'}%，"
        f"json {n1}B / js {n2}B，用时 {time.time()-t0:.1f}s")
    for prod in PRODUCT_ORDER:
        x = payload["products"].get(prod)
        if x and x["rows"]:
            cur = next((r for r in x["rows"] if r["term_label"] == "当月"), None)
            if cur:
                log(f"  {prod} {x['name']}: 当月 {cur['instrument']} "
                    f"贴水 {cur['basis']:+.1f} 点（{cur['basis_rate']:+.2f}%），"
                    f"年化 {cur['annual_return'] if cur['annual_return'] is not None else '—'}%"
                    f"{'（最划算）' if cur['best'] else ''}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
