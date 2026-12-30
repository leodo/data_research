# -*- coding: utf-8 -*-
"""36 只宽基 ETF 当日一览（kanpanba 式）：成交额 / 最放量半小时 / 较平时 / 份额变化 / 规模。

运行：python -m workbench.pipeline.build_etf_day [--date YYYYMMDD]

口径：
  * 收盘与涨跌：data/etf_price_daily.csv（已有日频序列，close vs 前一交易日 close）。
  * 当日成交额：东方财富 push2 快照 f48（最新交易日口径）；不可用时退回通达信
    分笔合计（price/10 × vol × 100，含 15:05–15:30 盘后定价）。
  * 最放量时段 / 较平时：通达信 get_history_transaction_data 分笔按 30 分钟分箱
    （09:30–10:00 … 14:30–15:00 共 8 段，盘后定价归入 14:30–15:00 段）；较平时 =
    目标日该段 ÷ 前 20 个有数据交易日同段平均。盘中目标日通达信历史分笔为空，
    改用东方财富分钟 K（klt=1）实时分箱，收盘后以通达信分笔重算。分箱结果缓存到
    data/cache/etf_day/tdx_bins_<code>_<date>.json，复跑免重拉。
  * 份额变化 / 规模：data/etf_share_wide.csv 截至目标日最后两行（单位：份）；
    份额变化 = 最新 − 上一公布日，规模 = 最新份额 × 目标日收盘，约合 = Δ份额 × 最新份额日收盘。
  * 沪深 300：data/mood_hs300.csv 截至目标日的最后两行（T+1 发布，可能滞后一日），
    meta.hs300_pct = 最新 vs 上一公布日涨跌。

产物：data/etf_day/<YYYYMMDD>.js（window.ETF_DAY_DATA）+ data/etf_day_index.js
（日期索引，供页面翻页）；最新日同时写 data/etf_day.js 兜底与 data/etf_day.json
（纯 JSON 镜像，供 workbench.products 契约校验）。
网络请求走 workbench.core.throttle（全局 ≥0.35s/请求）；东财偶发 RemoteDisconnected，
分钟 K 双域名轮换重试 10 次、快照重试 8 次。
"""
from __future__ import annotations

import argparse
import csv
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from workbench import core as _core
from workbench.etf_universe import FUNDS, BY_CODE
from workbench.paths import DATA

KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
KLINE_URL_ALT = "https://push2.eastmoney.com/api/qt/stock/kline/get"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"}
CACHE_DIR = DATA / "cache" / "etf_day"
SLOT_LABELS = ["09:30-10:00", "10:00-10:30", "10:30-11:00", "11:00-11:30",
               "13:00-13:30", "13:30-14:00", "14:00-14:30", "14:30-15:00"]
BASELINE_DAYS = 20
_TDX_PAGE = 2000  # 通达信每批上限
FIELDS1 = "f1,f2,f3,f4,f5,f6"
FIELDS2 = "f51,f52,f53,f54,f55,f56,f57,f58"


def _secid(code: str) -> str:
    return ("1." if BY_CODE[code][3] == "SSE" else "0.") + code


def _http_get_json(params: dict, hosts: tuple[str, ...] = (KLINE_URL, KLINE_URL_ALT)) -> dict | None:
    """东财接口偶发 RemoteDisconnected（约半数请求），双域名轮换重试 10 次。"""
    last_err: Exception | None = None
    for attempt in range(10):
        _core.throttle()
        try:
            req = urllib.request.Request(hosts[attempt % len(hosts)] + "?" + urllib.parse.urlencode(params), headers=HEADERS)
            with urllib.request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - 重试后返回 None
            last_err = exc
            time.sleep(1.0)
    print(f"[etf_day] 请求失败 {params.get('secid')} klt={params.get('klt')}: {last_err!r}", flush=True)
    return None


def _daily_turnover(code: str, date: str) -> float | None:
    obj = _http_get_json({"secid": _secid(code), "klt": "101", "fqt": "0",
                          "beg": date, "end": date, "lmt": "5",
                          "fields1": FIELDS1, "fields2": FIELDS2})
    klines = ((obj or {}).get("data") or {}).get("klines") or []
    for line in klines:
        parts = line.split(",")
        if len(parts) >= 7 and parts[0].replace("-", "") == date:
            try:
                return float(parts[6])
            except ValueError:
                return None
    return None


def _minute_klines(code: str, beg: str, end: str) -> list[str]:
    """分钟 K 原始行（带缓存）：beg/end 为 YYYYMMDD。"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / f"minute_{code}_{beg}_{end}.json"
    if cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except Exception:
            pass
    obj = _http_get_json({"secid": _secid(code), "klt": "1", "fqt": "0",
                          "beg": beg, "end": end, "lmt": "6000",
                          "fields1": FIELDS1, "fields2": FIELDS2})
    klines = ((obj or {}).get("data") or {}).get("klines") or []
    try:
        cache.write_text(json.dumps(klines, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return klines


def _slot_index(clock: str) -> int | None:
    try:
        hh, mm = clock.split(":")
        m = int(hh) * 60 + int(mm)
    except (ValueError, AttributeError):
        return None
    if 570 <= m < 690:
        return (m - 570) // 30
    if 780 <= m < 900:
        return 4 + (m - 780) // 30
    return None


def _bins_by_date(klines: list[str]) -> dict[str, list[float]]:
    """分钟行 → {YYYYMMDD: [8 个半小时成交额]}。"""
    out: dict[str, list[float]] = {}
    for line in klines:
        parts = line.split(",")
        if len(parts) < 7:
            continue
        try:
            date, clock = parts[0].split()
            idx = _slot_index(clock)
            if idx is None:
                continue
            out.setdefault(date.replace("-", ""), [0.0] * 8)[idx] += float(parts[6])
        except (ValueError, IndexError):
            continue
    return out


SNAPSHOT_URL = "https://push2.eastmoney.com/api/qt/stock/get"


def _fetch_snapshot_turnover(code: str) -> float | None:
    """东财快照 f48 = 当日累计成交额（元）。仅适用于目标日=最新交易日。"""
    q = {"secid": _secid(code),
         "fields": "f43,f44,f45,f47,f48,f49,f50,f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65,f66,f67,f68,f69,f70,f71,f72,f73,f74,f75,f76,f77,f78,f79,f80,f81,f82,f83,f84,f85,f86,f87,f88,f89,f90,f91,f92,f93,f94,f95,f96,f97,f98,f99,f100"}
    for _ in range(8):
        _core.throttle()
        try:
            req = urllib.request.Request(SNAPSHOT_URL + "?" + urllib.parse.urlencode(q),
                                         headers=HEADERS)
            with urllib.request.urlopen(req, timeout=15) as r:
                payload = json.loads(r.read().decode("utf-8", "replace"))
            data = payload.get("data") or {}
            val = data.get("f48")
            return float(val) if val not in (None, "-", "") else None
        except Exception as exc:  # noqa: BLE001
            print(f"[etf_day] 快照失败 {code}: {exc}", flush=True)
            time.sleep(1.0)
    return None


def _tdx_connect():
    """建一个通达信 API 并连上第一个可达服务器；失败返回 None。"""
    try:
        from pytdx.config import hosts as _hosts
        from pytdx.hq import TdxHq_API
    except ImportError:
        return None
    api = TdxHq_API(raise_exception=True)
    for h in _hosts.hq_hosts[:25]:
        try:
            api.connect(h[1], h[2])
            return api
        except Exception:  # noqa: BLE001
            continue
    return None


def _tdx_day_bins(api, code: str, date: str) -> list[float] | None:
    """通达信分笔 → 当日 8 个半小时成交额（元）；15:05–15:30 归入最后一箱。

    只有过去日期走缓存：今天盘中建档会把半日分箱冻住，收盘后重建必须重拉。
    """
    cache = CACHE_DIR / f"tdx_bins_{code}_{date}.json"
    if date < datetime.now().strftime("%Y%m%d") and cache.exists():
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            pass
    market = 1 if BY_CODE[code][3] == "SSE" else 0
    rows: list[dict] = []
    start = 0
    while True:
        try:
            batch = api.get_history_transaction_data(market, code, start, _TDX_PAGE, int(date))
        except Exception as exc:  # noqa: BLE001
            print(f"[etf_day] 通达信分笔失败 {code} {date}: {exc}", flush=True)
            return None
        if not batch:
            break
        rows.extend(batch)
        if len(batch) < _TDX_PAGE:
            break
        start += _TDX_PAGE
    bins = [0.0] * 8
    for r in rows:
        vol = int(r.get("vol") or 0)
        if vol <= 0:
            continue
        try:
            clock = r.get("time") or ""
            hh, mm = clock.split(":")
            m = int(hh) * 60 + int(mm)
        except (ValueError, AttributeError):
            continue
        if 570 <= m < 690:
            idx = (m - 570) // 30
        elif 780 <= m < 900:
            idx = 4 + (m - 780) // 30
        elif 885 <= m < 930:
            idx = 7
        else:
            continue
        bins[idx] += r.get("price", 0) / 10.0 * vol * 100
    if not any(bins):
        return None  # 源返回空（如盘中查历史日）：不缓存，避免把空箱冻住
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(bins), encoding="utf-8")
    return bins


def _em_day_bins(code: str, date: str) -> list[float] | None:
    """东方财富分钟 K（klt=1）→ 当日 8 个半小时成交额（元），盘中可用。

    今天不走缓存（_minute_klines 会把半日数据冻住），每次实时拉；过去日期走缓存。
    """
    if date == datetime.now().strftime("%Y%m%d"):
        obj = _http_get_json({"secid": _secid(code), "klt": "1", "fqt": "0",
                              "beg": date, "end": date, "lmt": "6000",
                              "fields1": FIELDS1, "fields2": FIELDS2})
        klines = ((obj or {}).get("data") or {}).get("klines") or []
    else:
        klines = _minute_klines(code, date, date)
    bins = _bins_by_date(klines).get(date)
    return bins if bins and any(bins) else None


def _tencent_day_bins(code: str, date: str) -> list[float] | None:
    """腾讯分钟接口（累计成交额差分）→ 当日 8 个半小时成交额（元），仅今天可用。

    东财 push2/push2his 偶发 RemoteDisconnected（约半数请求），分钟 K 全断时兜底。
    """
    if date != datetime.now().strftime("%Y%m%d"):
        return None
    qcode = ("sh" if BY_CODE[code][3] == "SSE" else "sz") + code
    url = f"https://web.ifzq.gtimg.cn/appstock/app/minute/query?code={qcode}"
    for _ in range(4):
        _core.throttle()
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=20) as resp:
                obj = json.loads(resp.read().decode("utf-8"))
            rows = ((obj or {}).get("data") or {}).get(qcode, {}).get("data", {})
            lines = rows.get("data") if isinstance(rows, dict) else None
        except Exception as exc:  # noqa: BLE001
            print(f"[etf_day] 腾讯分钟失败 {code}: {exc}", flush=True)
            time.sleep(1.0)
            continue
        bins = [0.0] * 8
        prev_cum = 0.0
        for line in lines or []:
            parts = line.split()
            if len(parts) < 4:
                continue
            try:
                hhmm, cum = int(parts[0]), float(parts[3])
            except ValueError:
                continue
            delta = cum - prev_cum
            prev_cum = cum
            m = (hhmm // 100) * 60 + hhmm % 100
            if 570 <= m <= 690:
                idx = min((m - 570) // 30, 2)
            elif 780 <= m <= 900:
                idx = min(4 + (m - 780) // 30, 7)
            else:
                continue
            bins[idx] += delta
        return bins if any(bins) else None
    return None


def _tencent_snapshot_turnover(code: str) -> float | None:
    """腾讯快照 qt.gtimg.cn 字段 35（price/vol/amount）→ 当日累计成交额（元）。"""
    qcode = ("sh" if BY_CODE[code][3] == "SSE" else "sz") + code
    for _ in range(3):
        _core.throttle()
        try:
            req = urllib.request.Request(f"http://qt.gtimg.cn/q={qcode}", headers=HEADERS)
            with urllib.request.urlopen(req, timeout=15) as resp:
                txt = resp.read().decode("gbk", "replace")
            body = txt.split('"')[1] if '"' in txt else ""
            parts = body.split("~")
            if len(parts) > 35:
                return float(parts[35].split("/")[-1])
        except Exception as exc:  # noqa: BLE001
            print(f"[etf_day] 腾讯快照失败 {code}: {exc}", flush=True)
            time.sleep(1.0)
    return None


def _load_prices() -> dict[str, list[tuple[str, float]]]:
    prices: dict[str, list[tuple[str, float]]] = {}
    with open(DATA / "etf_price_daily.csv", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                prices.setdefault(row["code"], []).append((row["date"], float(row["close"])))
            except (KeyError, ValueError):
                continue
    for v in prices.values():
        v.sort()
    return prices


def _price_on(series: list[tuple[str, float]], date: str) -> float | None:
    for d, close in reversed(series):
        if d <= date:
            return close
    return None


def _load_shares() -> dict[str, list[tuple[str, float]]]:
    """code -> [(date, shares)] 升序，只保留数值行。"""
    with open(DATA / "etf_share_wide.csv", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        out: dict[str, list[tuple[str, float]]] = {c: [] for c in BY_CODE}
        for row in reader:
            date = row.get("date") or ""
            for code in BY_CODE:
                raw = (row.get(code) or "").strip()
                if raw:
                    try:
                        out[code].append((date, float(raw)))
                    except ValueError:
                        pass
    return out


def _hs300_meta(date_dash: str) -> dict:
    """沪深 300 截至目标日的最后两行（mood_hs300.csv，T+1 发布可能滞后一日）。"""
    try:
        with open(DATA / "mood_hs300.csv", encoding="utf-8-sig", newline="") as f:
            rows = [(r["date"], float(r["hs300"])) for r in csv.DictReader(f)
                    if (r.get("date") or "") <= date_dash and (r.get("hs300") or "").strip()]
    except Exception:
        return {}
    if len(rows) < 2:
        return {}
    (d_old, v_old), (d_new, v_new) = rows[-2], rows[-1]
    if not v_old:
        return {}
    return {"hs300_date": d_new, "hs300_pct": round((v_new / v_old - 1) * 100, 4)}


def _share_caveats(fresh: int, stale: int, n_rows: int) -> list[str]:
    """份额注释：按当日已更新 / 仍取上一公布日的只数区分，避免把两种口径混成一句。"""
    if fresh == 0:
        return ["当日份额通常未公布，份额变化取最新已公布日。"]
    if stale > 0:
        return [f"份额部分更新：已更新 {fresh}/{n_rows} 只当日份额，其余取最新已公布日，"
                "待交易所发布后自动补齐。"]
    return []


def build(date: str | None = None) -> dict:
    prices = _load_prices()
    latest_date = max((d for v in prices.values() for d, _ in v), default="")
    today = datetime.now().strftime("%Y%m%d")
    if date is None:
        # 工作日且收盘表还没到今天 → 建今天的盘中档（分笔截至目前，close 待收盘表更新）；
        # 这样页面盘中就显示今天，而不是等 16:10 才有当日数据。
        date = today if (today > latest_date and datetime.now().weekday() < 5) else latest_date
    if not date:
        raise RuntimeError("etf_price_daily.csv 无数据")
    date = date.replace("-", "")
    shares = _load_shares()
    api = _tdx_connect()
    if api is None:
        print("[etf_day] 通达信行情服务器全部不可达，最放量时段/较平时留空", flush=True)
    date_dash = f"{date[:4]}-{date[4:6]}-{date[6:]}"
    is_latest = (date_dash == latest_date)

    rows = []
    agg_bins: list[float] = [0.0] * 8          # 目标日全市场（36 只）各段合计
    agg_baseline: list[float] = [0.0] * 8      # 各段前 20 日平均合计
    share_change_shares = 0.0
    share_change_amount = 0.0
    share_date = ""
    share_date_prev = ""
    share_fresh = 0          # 已更新到目标日的份额行数
    share_stale = 0          # 仍取最新已公布日（< 目标日）的份额行数
    for code, name, _group, _exch, _idx in FUNDS:
        # 东方财富口径：代码 + 指数 + ETF · 公司（name 为「公司 + 指数 + ETF」）
        company = name[:-3] if name.endswith("ETF") else name
        if _idx and company.endswith(_idx):
            company = company[: -len(_idx)]
        display = f"{code} {_idx}ETF · {company}"
        series = prices.get(code, [])
        close = _price_on(series, date_dash)
        prev_close = None
        if close is not None:
            for d, c in reversed(series):
                if d < date_dash:
                    prev_close = c
                    break
        pct = round((close / prev_close - 1) * 100, 4) if close and prev_close else None

        # 半小时分箱：目标日 + 前 20 个交易日（收盘表口径）走通达信分笔
        bins: dict[str, list[float]] = {}
        if api is not None:
            prev_dates = [d.replace("-", "") for d, _c in series if d < date_dash][-BASELINE_DAYS:]
            for d in [date, *prev_dates]:
                got = _tdx_day_bins(api, code, d)
                if got:
                    bins[d] = got
        if date == today:
            got = _em_day_bins(code, date)
            if got:
                bins[date] = got  # 盘中分钟 K 优先：通达信历史分笔盘中返回空
            if date not in bins:
                got = _tencent_day_bins(code, date)
                if got:
                    bins[date] = got  # 东财双域名全断时腾讯分钟兜底
        today_bins = bins.get(date)
        baseline_dates = sorted(d for d in bins if d < date)[-BASELINE_DAYS:]
        busiest_slot = busiest_ratio = None
        busiest_amount = None
        if today_bins:
            bi = max(range(8), key=lambda i: today_bins[i])
            busiest_slot = SLOT_LABELS[bi]
            busiest_amount = round(today_bins[bi], 2)
            base_vals = [bins[d][bi] for d in baseline_dates]
            if base_vals:
                avg = sum(base_vals) / len(base_vals)
                if avg > 0:
                    busiest_ratio = round(today_bins[bi] / avg, 3)
            for i in range(8):
                agg_bins[i] += today_bins[i]
                if baseline_dates:
                    agg_baseline[i] += sum(bins[d][i] for d in baseline_dates) / len(baseline_dates)

        # 收盘表已到当日或盘中建档（今天）都取实时快照 f48；通达信历史分笔只服务
        # 完整交易日，盘中为空，分箱/最放量时段待收盘后补齐。
        turnover = _fetch_snapshot_turnover(code) if (is_latest or date == today) else None
        if turnover is None and date == today:
            turnover = _tencent_snapshot_turnover(code)
        if turnover is None and today_bins:
            turnover = round(sum(today_bins), 2)  # 通达信分笔兜底
        share_change = share_amount = scale = None
        row_share_date = row_share_date_prev = None
        hist = [r for r in shares.get(code, []) if r[0] <= date_dash]
        if len(hist) >= 2:
            (d_new, sh_new), (d_old, sh_old) = hist[-1], hist[-2]
            row_share_date, row_share_date_prev = d_new, d_old
            if row_share_date == date_dash:
                share_fresh += 1
            else:
                share_stale += 1
            if not share_date or d_new > share_date:
                share_date, share_date_prev = d_new, d_old
            share_change = sh_new - sh_old
            share_change_shares += share_change
            ref_close = _price_on(series, d_new) or close
            if ref_close:
                share_amount = share_change * ref_close
                share_change_amount += share_amount
            if close:
                scale = sh_new * close
        rows.append({
            "code": code, "name": name, "group": _group, "display": display, "date": date,
            "close": close, "pct": pct,
            "turnover": turnover,
            "busiest_slot": busiest_slot, "busiest_amount": busiest_amount,
            "busiest_ratio": busiest_ratio,
            "share_change": share_change, "share_amount": share_amount,
            "scale": scale, "bins": today_bins,
            "share_date": row_share_date, "share_date_prev": row_share_date_prev,
        })
    rows.sort(key=lambda r: -(r["turnover"] or 0))

    agg_busiest = max(range(8), key=lambda i: agg_bins[i]) if any(agg_bins) else None
    meta = {
        "date": date, "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "n": len(rows),
        # 收盘表已到当日 = 全天口径完整；盘中档（close 未到）为 False，探针据此每小时重算
        "complete": is_latest,
        "total_turnover": round(sum(r["turnover"] for r in rows if r["turnover"]), 2),
        "busiest_slot": SLOT_LABELS[agg_busiest] if agg_busiest is not None else None,
        "busiest_amount": round(agg_bins[agg_busiest], 2) if agg_busiest is not None else None,
        "busiest_ratio": round(agg_bins[agg_busiest] / agg_baseline[agg_busiest], 3)
        if agg_busiest is not None and agg_baseline[agg_busiest] > 0 else None,
        "share_date": share_date,
        "share_date_prev": share_date_prev,
        "share_fresh_count": share_fresh,
        "share_stale_count": share_stale,
        "share_change_shares": share_change_shares,
        "share_change_amount": round(share_change_amount, 2),
        "source": "东方财富 push2 快照 f48（当日成交额）+ 通达信分笔（半小时分箱）+ data/etf_price_daily.csv + data/etf_share_wide.csv",
        "method": "成交额取当日快照 f48，不可用时用通达信分笔合计；最放量时段为 8 个半小时段中最大者；"
                  "较平时 = 该段 ÷ 前 20 个有数据交易日同段平均；份额变化为最新公布日 vs 上一公布日；"
                  "规模 = 最新份额 × 当日收盘；约合 = Δ份额 × 最新份额日收盘。",
        "caveats": _share_caveats(share_fresh, share_stale, len(rows))
        + ["快照成交额为最新交易日口径；历史日用通达信分笔合计兜底。"],
        **_hs300_meta(date_dash),
    }
    return {"meta": meta, "rows": rows}


def main() -> int:
    ap = argparse.ArgumentParser(description="构建 36 只宽基 ETF 当日一览 data/etf_day.js")
    ap.add_argument("--date", default=None, help="目标交易日 YYYYMMDD（默认收盘表最新日）")
    args = ap.parse_args()
    payload = build(args.date)
    date = payload["meta"]["date"]
    day_dir = DATA / "etf_day"
    day_dir.mkdir(parents=True, exist_ok=True)
    out = day_dir / f"{date}.js"
    out.write_text("window.ETF_DAY_DATA=" + json.dumps(payload, ensure_ascii=False,
                                                     separators=(",", ":")) + ";\n", encoding="utf-8")
    dates = sorted((p.stem for p in day_dir.glob("*.js")), reverse=True)
    (DATA / "etf_day_index.js").write_text(
        "window.ETF_DAY_INDEX=" + json.dumps(
            {"dates": dates, "latest": dates[0] if dates else ""},
            ensure_ascii=False, separators=(",", ":")) + ";\n", encoding="utf-8")
    if date == (dates[0] if dates else ""):
        (DATA / "etf_day.js").write_text(out.read_text(encoding="utf-8"), encoding="utf-8")
        (DATA / "etf_day.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[etf_day] {payload['meta']['date']} n={payload['meta']['n']} "
          f"total_turnover={payload['meta']['total_turnover']} -> {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
