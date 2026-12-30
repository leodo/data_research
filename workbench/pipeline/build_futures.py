# -*- coding: utf-8 -*-
"""每日期指持仓（中金所前 20 会员）采集、聚合与页面产物。

源
--
中金所「成交持仓排名」逐日、逐品种 CSV：
    http://www.cffex.com.cn/sj/ccpm/YYYYMM/DD/{IF|IH|IC|IM}_1.csv
每个品种每个合约分别披露成交量、持买单量、持卖单量前 20 名会员及日增减。
另取中金所「日行情」整文件，用于主力合约结算价与全市场持仓对照：
    http://www.cffex.com.cn/sj/hqsj/rtj/YYYYMM/DD/YYYYMMDD_1.csv

口径
----
- 会员多单 = 该会员在各合约「持买单量」之和；空单 = 各合约「持卖单量」之和。
- 净持仓 = 多单 - 空单（正=净多，负=净空）。
- 净持仓变化 = 多单日增减 - 空单日增减；等价于今日净持仓 - 昨日净持仓，
  但当会员某日掉出前 20 时，披露口径会造成跳变（页面与文档均注明）。
- 「前 20 合计」不是全市场；只是每日披露的前 20 名会员之和（截图类产品常
  把这一列误写成「全部席位」）。页面用「前 20 合计 / 其他前 20 会员」表述。
- 净名义金额 = 净持仓 × 合约乘数 × 主力合约结算价；跨品种汇总时按金额相加。

产物
----
data/futures_holdings/cache/YYYYMMDD/rank_{product}.csv  源缓存（逐日、逐品种）
data/futures_holdings/cache/YYYYMMDD/quote.csv           源缓存（逐日全市场日行情）
data/futures_holdings/index.csv                          日期覆盖索引（L1/L2 用）
data/futures_net.csv                                     日频宽表（净持仓/净额）
data/futures_data.json / .js                             页面数据（window.FUTURES_DATA）
data/futures_audit.json                                  连续性审计

用法
----
    python -m workbench.pipeline.build_futures              # 增量补齐默认全窗口（2010-04-16 上市至今）
    python -m workbench.pipeline.build_futures --days 250   # 只补最近 250 日
    python -m workbench.pipeline.build_futures --no-fetch   # 只用已有缓存重算页面
    python -m workbench.pipeline.build_futures --force      # 重抓窗口内全部日期

格式
----
中金所排名 CSV 在 2020-03-16 前后格式不同：旧格式在排名表之前多一段 9 列
「会员类别」汇总（期货公司/非期货公司的总量与增减）。parse_rank_csv 统一
按排名表头行（同时含「排名」与「持买单量排名」）定位并跳过表头+子表头两行，
新旧格式均可解析；旧格式会员名无「(代客)」后缀，_member_row 已按前缀兼容。
"""
from __future__ import annotations

import argparse
import io
import json
import threading
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

from workbench.core import (DATA, today_tag, atomic_write_text, audit_daily_continuity,
                            log, stamp_manifest, throttle, trade_dates)
from workbench.clock import CLOSE
from workbench.factor_utils import write_json_js

# ---------------------------------------------------------------- 常量
RANK_URL = "http://www.cffex.com.cn/sj/ccpm/{ym}/{dd}/{product}_1.csv"
QUOTE_URL = "http://www.cffex.com.cn/sj/hqsj/rtj/{ym}/{dd}/{ds}_1.csv"
SOURCE = "cffex.com.cn 成交持仓排名（前20会员，逐合约）"
QUOTE_SOURCE = "cffex.com.cn 日行情（主力合约结算价/全市场持仓）"

PRODUCTS = {
    "IF": dict(name="沪深300", index_name="沪深300", multiplier=300,
               start="2010-04-16", color="#ff4713"),
    "IH": dict(name="上证50", index_name="上证50", multiplier=300,
               start="2015-04-16", color="#64748b"),
    "IC": dict(name="中证500", index_name="中证500", multiplier=200,
               start="2015-04-16", color="#8b5cf6"),
    "IM": dict(name="中证1000", index_name="中证1000", multiplier=200,
               start="2022-07-22", color="#0b6fc4"),
}
PRODUCT_ORDER = ["IF", "IH", "IC", "IM"]
CITIC = "中信期货(代客)"
GTJA = "国泰君安(代客)"
CITIC_PREFIX = "中信期货"
GTJA_PREFIX = "国泰君安"

# 全窗口：recent_trade_days 的日历起点即 IF 上市日 2010-04-16，4200 个交易日
# 覆盖至约 2027-08；超过后窗口随日历滚动。旧值 500（2024-11 起）于 2026-12-20 扩为全历史。
DEFAULT_DAYS = 4200
MIN_HISTORY = 20
# CFFEX 旧日期文件响应约 10s/请求；顺序抓全窗口需数十小时。并发仍走 core.throttle
# 全局节流（≥0.35s/请求），stamp_manifest 自带线程锁+文件锁，缓存按日分目录原子写。
FETCH_WORKERS = 24

HOLD = DATA / "futures_holdings"
CACHE = HOLD / "cache"
INDEX = HOLD / "index.csv"
NET = DATA / "futures_net.csv"
OUT = DATA / "futures_data"
AUDIT = DATA / "futures_audit.json"
HISTORY = DATA / "futures_history"

CACHE.mkdir(parents=True, exist_ok=True)
HISTORY.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------- 日期/网络
def _ds(ds) -> str:
    """任意日期写法 -> YYYYMMDD。"""
    s = str(ds).strip()
    s = s.replace("-", "").replace("/", "").replace(".", "")
    if len(s) != 8 or not s.isdigit():
        raise ValueError(f"非法日期: {ds!r}")
    return s


def _iso(ds) -> str:
    s = _ds(ds)
    return f"{s[:4]}-{s[4:6]}-{s[6:]}"


def _last_closed_day() -> str:
    """最近一个已收盘交易日（YYYYMMDD），统一走 Clock。"""
    from workbench.clock import clock

    try:
        return clock().last_closed().strftime("%Y%m%d")
    except Exception as e:  # noqa: BLE001
        log(f"[futures] 交易日历不可用，回退工作日：{type(e).__name__}")
    now = datetime.now()
    d = date.today() if (now.hour, now.minute) >= CLOSE else date.today() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d.strftime("%Y%m%d")


def recent_trade_days(n: int) -> list[str]:
    """最近 n 个已收盘交易日（升序，YYYYMMDD）。"""
    end = _last_closed_day()
    try:
        cal = trade_dates("20100416", today_tag())
        days = [d for d in cal if d <= end]
        if days:
            return days[-max(1, int(n)):]
    except Exception:  # noqa: BLE001
        pass
    # 兜底：只按工作日近似（不处理法定节假日）
    out, d = [], datetime.strptime(end, "%Y%m%d").date()
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
        d -= timedelta(days=1)
    return sorted(out)


def _http_get(url: str, retries: int = 3, headers: dict | None = None) -> bytes | None:
    """节流 + 重试；404 直接返回 None（产品未上市/非交易日）。"""
    last = None
    for i in range(retries):
        throttle()
        try:
            hdrs = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
            if headers:
                hdrs.update(headers)
            req = urllib.request.Request(
                url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=20) as r:
                if getattr(r, "status", 200) != 200:
                    return None
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            last = e
        except Exception as e:  # noqa: BLE001
            last = e
        if i < retries - 1:
            time.sleep(0.5 * (2 ** i))
    log(f"[futures] 请求失败 {url}：{type(last).__name__ if last else '未知'}")
    return None


# ---------------------------------------------------------------- 解析
def parse_rank_csv(raw: bytes, product: str, ds: str) -> pd.DataFrame:
    """中金所持仓排名 CSV -> 长表（date/product/contract/side/rank/member/oi/oi_chg）。"""
    text = raw.decode("gbk", errors="replace")
    lines = text.splitlines()
    # 旧格式（2020-03-16 前）排名表之前多一段 9 列「会员类别」汇总；新格式排名
    # 表头即首行。统一按排名表头行（同时含「排名」与「持买单量排名」）定位，
    # 跳过表头+子表头两行；找不到则退回原逻辑（首个含「交易日」的行 +2）。
    skip = 2
    for i, line in enumerate(lines[:16]):
        if "排名" in line and "持买单量排名" in line:
            skip = i + 2
            break
    else:
        for i, line in enumerate(lines[:8]):
            if "交易日" in line:
                skip = i + 2
                break
    df = pd.read_csv(io.StringIO(text), header=None, skiprows=skip)
    if df.shape[1] < 12:
        raise ValueError(f"{product} {ds} 列数不足: {df.shape[1]}")
    df = df.iloc[:, :12]
    df.columns = ["raw_date", "contract", "rank", "vol_member", "vol", "vol_chg",
                  "long_member", "long_oi", "long_chg",
                  "short_member", "short_oi", "short_chg"]
    df = df.dropna(subset=["contract", "rank"])
    if df.empty:
        return pd.DataFrame(columns=["date", "product", "contract", "side",
                                     "rank", "member", "oi", "oi_chg"])
    out = []
    for side, mcol, ocol, ccol in (
            ("long", "long_member", "long_oi", "long_chg"),
            ("short", "short_member", "short_oi", "short_chg")):
        sub = df[["contract", "rank", mcol, ocol, ccol]].copy()
        sub.columns = ["contract", "rank", "member", "oi", "oi_chg"]
        sub["side"] = side
        out.append(sub)
    out = pd.concat(out, ignore_index=True)
    out["date"] = _iso(ds)
    out["product"] = product
    out["contract"] = out["contract"].astype(str).str.strip()
    out["member"] = out["member"].astype(str).str.strip()
    out = out[~out["member"].isin(("", "nan", "None", "NaN"))]
    out["rank"] = pd.to_numeric(out["rank"], errors="coerce").fillna(999).astype(int)
    out["oi"] = pd.to_numeric(out["oi"], errors="coerce").fillna(0).astype(int)
    out["oi_chg"] = pd.to_numeric(out["oi_chg"], errors="coerce").fillna(0).astype(int)
    return out[["date", "product", "contract", "side", "rank", "member", "oi", "oi_chg"]]


def parse_quote_csv(raw: bytes, ds: str) -> pd.DataFrame:
    """中金所日行情 CSV -> IF/IH/IC/IM 期货合约行。"""
    df = pd.read_csv(io.BytesIO(raw), encoding="gbk")
    df.columns = [str(c).strip() for c in df.columns]
    need = ["合约代码", "今结算", "前结算", "持仓量", "持仓变化", "今收盘"]
    for c in need:
        if c not in df.columns:
            raise ValueError(f"日行情缺少列 {c}")
    code = df["合约代码"].astype(str).str.strip()
    df = df[code.str.match(r"^(IF|IH|IC|IM)\d{4}$")].copy()
    if df.empty:
        return pd.DataFrame()
    df["contract"] = df["合约代码"].astype(str).str.strip()
    df["product"] = df["contract"].str[:2]
    df["date"] = _iso(ds)
    for c in ("今结算", "前结算", "持仓量", "持仓变化", "今收盘", "成交量", "成交金额"):
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.rename(columns={"今结算": "settle", "前结算": "pre_settle", "今收盘": "close",
                            "持仓量": "oi", "持仓变化": "oi_chg", "成交量": "volume",
                            "成交金额": "amount"})
    keep = ["date", "product", "contract", "settle", "pre_settle", "close",
            "oi", "oi_chg", "volume", "amount"]
    return df[[c for c in keep if c in df.columns]].reset_index(drop=True)


# ---------------------------------------------------------------- 源缓存
def cache_dir(ds) -> Path:
    return CACHE / _ds(ds)


def _atomic_csv(df: pd.DataFrame, path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    df.to_csv(tmp, index=False, encoding="utf-8")
    tmp.replace(path)


def fetch_rank_day(ds, product: str, force: bool = False) -> pd.DataFrame | None:
    """抓取/读取单日单品种持仓排名。失败返回 None（不落空缓存）。"""
    ds = _ds(ds)
    if product not in PRODUCTS:
        return None
    if ds < PRODUCTS[product]["start"].replace("-", ""):
        return None
    p = cache_dir(ds) / f"rank_{product}.csv"
    if p.exists() and not force:
        try:
            return pd.read_csv(p)
        except Exception:
            pass
    url = RANK_URL.format(ym=ds[:6], dd=ds[6:], product=product)
    raw = _http_get(url)
    if not raw:
        return None
    try:
        df = parse_rank_csv(raw, product, ds)
    except Exception as e:  # noqa: BLE001
        log(f"[futures] {product} {ds} 解析失败：{type(e).__name__}: {e}")
        return None
    if df.empty:
        return None
    _atomic_csv(df, p)
    return df


def fetch_quote_day(ds, force: bool = False) -> pd.DataFrame | None:
    ds = _ds(ds)
    p = cache_dir(ds) / "quote.csv"
    if p.exists() and not force:
        try:
            return pd.read_csv(p)
        except Exception:
            pass
    url = QUOTE_URL.format(ym=ds[:6], dd=ds[6:], ds=ds)
    raw = _http_get(url)
    if not raw:
        return None
    try:
        df = parse_quote_csv(raw, ds)
    except Exception as e:  # noqa: BLE001
        log(f"[futures] quote {ds} 解析失败：{type(e).__name__}: {e}")
        return None
    if df.empty:
        return None
    _atomic_csv(df, p)
    return df


def fetch_day(ds, force: bool = False) -> dict | None:
    """抓取单日全部已上市品种 + 日行情；任一必需文件缺失则不落完整日。"""
    ds = _ds(ds)
    products = [p for p in PRODUCT_ORDER
                if ds >= PRODUCTS[p]["start"].replace("-", "")]
    if not products:
        return None
    missing = []
    for p in products:
        if fetch_rank_day(ds, p, force=force) is None:
            missing.append(p)
    if missing:
        log(f"[futures] {ds} 缺品种 {','.join(missing)}，跳过该日")
        return None
    q = fetch_quote_day(ds, force=force)
    if q is None:
        log(f"[futures] {ds} 缺日行情，跳过该日")
        return None
    stamp_manifest("futures_rank_src", source=SOURCE,
                   collector="workbench.pipeline.build_futures.fetch_day",
                   freq="D", start=_iso(ds))
    return {"date": _iso(ds), "products": products,
            "rank_rows": int(sum(len(pd.read_csv(cache_dir(ds) / f"rank_{p}.csv"))
                                 for p in products)),
            "quote_rows": int(len(q))}


def day_rank_rows(ds, force: bool = False) -> int:
    """L3 重抓用：单日全部品种的持仓排行行数（与 index.csv 的 n_rank_rows 对齐）。"""
    ds = _ds(ds)
    total = 0
    for p in PRODUCT_ORDER:
        df = fetch_rank_day(ds, p, force=force)
        if df is not None:
            total += len(df)
    return int(total)


def load_day(ds):
    """读单日缓存；不完整返回 (None, None)。"""
    ds = _ds(ds)
    d = cache_dir(ds)
    if not d.exists():
        return None, None
    ranks = []
    for p in PRODUCT_ORDER:
        f = d / f"rank_{p}.csv"
        if f.exists():
            try:
                ranks.append(pd.read_csv(f))
            except Exception:
                pass
    qf = d / "quote.csv"
    if not ranks or not qf.exists():
        return None, None
    try:
        return pd.concat(ranks, ignore_index=True), pd.read_csv(qf)
    except Exception:
        return None, None


def available_dates() -> list[str]:
    out = []
    if not CACHE.exists():
        return out
    for d in sorted(CACHE.iterdir()):
        if d.is_dir() and len(d.name) == 8 and d.name.isdigit():
            rank, quote = load_day(d.name)
            if rank is not None and quote is not None:
                out.append(d.name)
    return out


# ---------------------------------------------------------------- 聚合
def _member_row(m: pd.DataFrame, name: str, prefix: str) -> dict:
    """按全名取会员；兼容名称后缀变化（如某日无「(代客)」）。"""
    idx = None
    if name in m.index:
        idx = name
    else:
        cand = [x for x in m.index if str(x).startswith(prefix)]
        if cand:
            idx = cand[0]
    if idx is None:
        return dict(member=name, long_oi=0, short_oi=0, net_oi=0,
                    long_chg=0, short_chg=0, net_chg=0, listed=False)
    r = m.loc[idx]
    return dict(member=idx, long_oi=int(r["long_oi"]), short_oi=int(r["short_oi"]),
                net_oi=int(r["net_oi"]), long_chg=int(r["long_chg"]),
                short_chg=int(r["short_chg"]), net_chg=int(r["net_chg"]),
                listed=True)


def _action(long_chg: float, short_chg: float) -> str:
    if long_chg > 0 and short_chg < 0:
        return "多增空减"
    if long_chg < 0 and short_chg > 0:
        return "多减空增"
    if long_chg > 0 and short_chg > 0:
        return "双增"
    if long_chg < 0 and short_chg < 0:
        return "双减"
    if long_chg > 0:
        return "只增多"
    if short_chg > 0:
        return "只增空"
    if long_chg < 0:
        return "只减多"
    if short_chg < 0:
        return "只减空"
    return "持平"


def _stance(net_oi: float) -> str:
    if net_oi > 0:
        return "净多"
    if net_oi < 0:
        return "净空"
    return "平衡"


def _price_fields(q: pd.DataFrame, product: str) -> dict:
    if q is None or q.empty:
        return dict(price=None, price_chg_pct=None, price_contract=None,
                    price_change=None, market_oi=None)
    p = q[q["product"] == product].copy()
    if p.empty:
        return dict(price=None, price_chg_pct=None, price_contract=None,
                    price_change=None, market_oi=None)
    p = p.sort_values("oi", ascending=False)
    r = p.iloc[0]
    settle = float(r["settle"]) if pd.notna(r.get("settle")) else None
    pre = float(r["pre_settle"]) if pd.notna(r.get("pre_settle")) else None
    pct = ((settle / pre - 1) * 100) if (settle and pre) else None
    return dict(price=settle, price_chg_pct=round(pct, 4) if pct is not None else None,
                price_contract=str(r["contract"]), price_change=round(settle - pre, 4)
                if (settle is not None and pre is not None) else None,
                market_oi=int(r["oi"]) if pd.notna(r.get("oi")) else None)


def aggregate_product(rank: pd.DataFrame, quote: pd.DataFrame | None, product: str) -> dict:
    """单品种会员聚合 + 前20合计 + 中信/国君/其他。"""
    r = rank[rank["product"] == product]
    long = (r[r["side"] == "long"].groupby("member", as_index=True)
            .agg(long_oi=("oi", "sum"), long_chg=("oi_chg", "sum")))
    short = (r[r["side"] == "short"].groupby("member", as_index=True)
             .agg(short_oi=("oi", "sum"), short_chg=("oi_chg", "sum")))
    m = long.join(short, how="outer").fillna(0.0)
    m["net_oi"] = m["long_oi"] - m["short_oi"]
    m["net_chg"] = m["long_chg"] - m["short_chg"]
    m["gross"] = m["long_oi"] + m["short_oi"]
    m["net_ratio"] = np.where(m["gross"] > 0, m["net_oi"] / m["gross"] * 100, 0.0)
    m["rank_long"] = m["long_oi"].rank(ascending=False, method="min").astype(int)
    m["rank_short"] = m["short_oi"].rank(ascending=False, method="min").astype(int)
    m = m.sort_values("net_oi", ascending=True)

    # 净空席位合计：只汇总净持仓为负的会员，取绝对值（正数=净空手数）。
    # 与“前20合计”不同：后者把净多/净空相互抵消，这里保留空头一侧的规模。
    net_short = int(-m.loc[m["net_oi"] < 0, "net_oi"].sum())
    net_short_n = int((m["net_oi"] < 0).sum())

    total_long = float(m["long_oi"].sum())
    total_short = float(m["short_oi"].sum())
    total_net = total_long - total_short
    total_net_chg = float(m["net_chg"].sum())
    citic = _member_row(m, CITIC, CITIC_PREFIX)
    gtja = _member_row(m, GTJA, GTJA_PREFIX)
    other_net = total_net - citic["net_oi"] - gtja["net_oi"]
    other_net_chg = total_net_chg - citic["net_chg"] - gtja["net_chg"]
    pxf = _price_fields(quote, product)
    price = pxf.get("price")
    mult = PRODUCTS[product]["multiplier"]

    def amt(net):
        return round(net * mult * price / 1e8, 2) if price else None

    members = []
    for name, row in m.iterrows():
        members.append(dict(
            member=str(name),
            long_oi=int(row["long_oi"]), short_oi=int(row["short_oi"]),
            net_oi=int(row["net_oi"]), long_chg=int(row["long_chg"]),
            short_chg=int(row["short_chg"]), net_chg=int(row["net_chg"]),
            net_ratio=round(float(row["net_ratio"]), 2),
            rank_long=int(row["rank_long"]), rank_short=int(row["rank_short"]),
            stance=_stance(float(row["net_oi"])),
            action=_action(float(row["long_chg"]), float(row["short_chg"])),
        ))
    top5_long = float(m["long_oi"].nlargest(5).sum())
    top5_short = float(m["short_oi"].nlargest(5).sum())
    return dict(
        code=product, name=PRODUCTS[product]["name"],
        index_name=PRODUCTS[product]["index_name"],
        color=PRODUCTS[product]["color"],
        multiplier=mult, price=price, price_chg_pct=pxf.get("price_chg_pct"),
        price_contract=pxf.get("price_contract"), price_change=pxf.get("price_change"),
        market_oi=pxf.get("market_oi"),
        long_oi=int(total_long), short_oi=int(total_short), net_oi=int(total_net),
        net_ratio=round(total_net / (total_long + total_short) * 100, 2)
        if (total_long + total_short) else None,
        long_chg=int(m["long_chg"].sum()), short_chg=int(m["short_chg"].sum()),
        net_chg=int(total_net_chg),
        net_amt=amt(total_net), net_amt_chg=None,
        citic=dict(citic, net_amt=amt(citic["net_oi"]),
                   stance=_stance(citic["net_oi"]),
                   action=_action(citic["long_chg"], citic["short_chg"])),
        gtja=dict(gtja, net_amt=amt(gtja["net_oi"]),
                  stance=_stance(gtja["net_oi"]),
                  action=_action(gtja["long_chg"], gtja["short_chg"])),
        other=dict(member="其他前20会员", long_oi=int(total_long - citic["long_oi"] - gtja["long_oi"]),
                   short_oi=int(total_short - citic["short_oi"] - gtja["short_oi"]),
                   net_oi=int(other_net), net_chg=int(other_net_chg),
                   long_chg=int(m["long_chg"].sum() - citic["long_chg"] - gtja["long_chg"]),
                   short_chg=int(m["short_chg"].sum() - citic["short_chg"] - gtja["short_chg"]),
                   net_amt=amt(other_net), stance=_stance(other_net),
                   action=_action(float(m["long_chg"].sum() - citic["long_chg"] - gtja["long_chg"]),
                                  float(m["short_chg"].sum() - citic["short_chg"] - gtja["short_chg"]))),
        top5_long_share=round(top5_long / total_long * 100, 1) if total_long else None,
        top5_short_share=round(top5_short / total_short * 100, 1) if total_short else None,
        net_short=net_short, net_short_n=net_short_n,
        members=members,
    )


def aggregate_day(rank: pd.DataFrame, quote: pd.DataFrame) -> dict:
    return {p: aggregate_product(rank, quote, p) for p in PRODUCT_ORDER
            if p in set(rank["product"])}


# ---------------------------------------------------------------- 历史
def _price_norm(rows, product):
    """把逐日主力合约收益连乘成归一化价格（避免换月跳空）。"""
    norm, cur = [], 100.0
    for rec in rows:
        r = rec.get(f"{product}_price_chg")
        if r is not None and np.isfinite(r):
            cur *= (1 + r / 100.0)
        norm.append(round(cur, 4))
    return norm


def build_history(dates: list[str]) -> list[dict]:
    rows = []
    for ds in dates:
        rank, quote = load_day(ds)
        if rank is None:
            continue
        day = aggregate_day(rank, quote)
        rec = {"date": _iso(ds)}
        total_net = total_amt = total_long = total_short = total_chg = 0.0
        member_net: dict[str, int] = {}
        for p in PRODUCT_ORDER:
            a = day.get(p)
            if not a:
                continue
            rec[p] = a["net_oi"]
            rec[f"{p}_amt"] = a["net_amt"]
            rec[f"{p}_citic"] = int(a["citic"]["net_oi"])
            rec[f"{p}_gtja"] = int(a["gtja"]["net_oi"])
            rec[f"{p}_net_short"] = int(a["net_short"])
            rec[f"{p}_net_short_n"] = int(a["net_short_n"])
            rec[f"{p}_net_chg"] = a["net_chg"]
            rec[f"{p}_price"] = a["price"]
            rec[f"{p}_price_chg"] = a["price_chg_pct"]
            total_net += a["net_oi"]
            total_amt += a["net_amt"] or 0
            total_long += a["long_oi"]
            total_short += a["short_oi"]
            total_chg += a["net_chg"]
            for mm in a.get("members", []):
                name = mm["member"]
                member_net[name] = member_net.get(name, 0) + int(mm["net_oi"])
        rec["NET_SHORT"] = int(-sum(v for v in member_net.values() if v < 0))
        rec["NET_SHORT_N"] = int(sum(1 for v in member_net.values() if v < 0))
        rec["TOTAL"] = total_net
        rec["TOTAL_AMT"] = round(total_amt, 2)
        rec["TOTAL_LONG"] = total_long
        rec["TOTAL_SHORT"] = total_short
        rec["TOTAL_NET_CHG"] = total_chg
        rec["CITIC"] = sum(rec.get(f"{p}_citic", 0) for p in PRODUCT_ORDER)
        rec["GTJA"] = sum(rec.get(f"{p}_gtja", 0) for p in PRODUCT_ORDER)
        rec["OTHER"] = total_net - rec["CITIC"] - rec["GTJA"]
        rows.append(rec)
    rows.sort(key=lambda x: x["date"])
    for p in PRODUCT_ORDER:
        norm = _price_norm(rows, p)
        for rec, v in zip(rows, norm):
            rec[f"{p}_price_norm"] = v
    return rows


def _pct_rank(vals, cur):
    vals = [float(v) for v in vals if v is not None and np.isfinite(v)]
    if not vals or cur is None:
        return None
    return round(sum(1 for v in vals if v <= cur) / len(vals) * 100, 1)


def _zscore(vals, cur):
    vals = [float(v) for v in vals if v is not None and np.isfinite(v)]
    if len(vals) < MIN_HISTORY or cur is None:
        return None
    sd = float(np.std(vals, ddof=0))
    return round((float(cur) - float(np.mean(vals))) / sd, 2) if sd else None


def _streak_vals(vals):
    """连续同向（净增/净减）天数；0 变化不计。"""
    n, sign = 0, 0
    for v in reversed(vals):
        if v is None or not np.isfinite(v) or v == 0:
            break
        s = 1 if v > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            break
        n += 1
    return n


def _streak(rows, key):
    return _streak_vals([r.get(key) for r in rows])


def _price_net_div(price_chg, net_chg):
    if price_chg is None or net_chg is None:
        return "—"
    if abs(price_chg) < 1e-9 and net_chg == 0:
        return "价平仓平"
    if price_chg > 0 and net_chg < 0:
        return "价涨仓空"
    if price_chg < 0 and net_chg > 0:
        return "价跌仓多"
    if price_chg > 0 and net_chg > 0:
        return "价涨仓多"
    if price_chg < 0 and net_chg < 0:
        return "价跌仓空"
    return "价平仓变"


def _cross_members(rank: pd.DataFrame, latest: dict) -> tuple[list, dict]:
    """跨品种会员合计 + 今日净增多/净增空榜。"""
    allm = rank.copy()
    long = (allm[allm["side"] == "long"].groupby("member")
            .agg(long_oi=("oi", "sum"), long_chg=("oi_chg", "sum")))
    short = (allm[allm["side"] == "short"].groupby("member")
             .agg(short_oi=("oi", "sum"), short_chg=("oi_chg", "sum")))
    agg = long.join(short, how="outer").fillna(0.0)
    agg["net_oi"] = agg["long_oi"] - agg["short_oi"]
    agg["net_chg"] = agg["long_chg"] - agg["short_chg"]
    prod_members = {}
    for p, a in latest.items():
        for m in a.get("members", []):
            prod_members.setdefault(m["member"], {})[p] = m["net_oi"]
    member_all = []
    for name, r in agg.iterrows():
        by_product = {p: int(prod_members.get(str(name), {}).get(p, 0))
                      for p in PRODUCT_ORDER if p in prod_members.get(str(name), {})}
        member_all.append(dict(member=str(name), long_oi=int(r["long_oi"]),
                               short_oi=int(r["short_oi"]), net_oi=int(r["net_oi"]),
                               long_chg=int(r["long_chg"]), short_chg=int(r["short_chg"]),
                               net_chg=int(r["net_chg"]),
                               stance=_stance(float(r["net_oi"])),
                               action=_action(float(r["long_chg"]), float(r["short_chg"])),
                               by_product=by_product))
    member_all.sort(key=lambda x: x["net_chg"], reverse=True)
    movers = {
        "long_add": [x for x in member_all if x["net_chg"] > 0][:8],
        "short_add": [x for x in member_all if x["net_chg"] < 0][-8:][::-1],
        "long_level": sorted(member_all, key=lambda x: x["net_oi"], reverse=True)[:8],
        "short_level": sorted(member_all, key=lambda x: x["net_oi"])[:8],
    }
    return member_all, movers


def build_snapshot(rows: list[dict], idx: int) -> dict:
    """某交易日快照（只含该日截面，不含产品历史数组）；用于历史回看 JSON。

    百分位/连续天数只用 rows[:idx+1]（PIT，不看未来）。
    """
    if idx < 0:
        idx += len(rows)
    rec = rows[idx]
    date = rec["date"]
    rank, quote = load_day(date)
    if rank is None:
        raise RuntimeError(f"缺少 {date} 的持仓缓存")
    latest = aggregate_day(rank, quote)
    prefix = rows[:idx + 1]
    hist_total = [r.get("TOTAL") for r in prefix]
    hist_citic = [r.get("CITIC") for r in prefix]
    hist_gtja = [r.get("GTJA") for r in prefix]
    products = {}
    for p in PRODUCT_ORDER:
        a = latest.get(p)
        if not a:
            continue
        vals = [r.get(p) for r in prefix if r.get(p) is not None]
        cvals = [r.get(f"{p}_citic") for r in prefix if r.get(f"{p}_citic") is not None]
        gvals = [r.get(f"{p}_gtja") for r in prefix if r.get(f"{p}_gtja") is not None]
        a["net_pct"] = _pct_rank(vals, a["net_oi"])
        a["net_z"] = _zscore(vals, a["net_oi"])
        a["net_chg_streak"] = _streak_vals([r.get(f"{p}_net_chg") for r in prefix])
        a["price_net_div"] = _price_net_div(a.get("price_chg_pct"), a.get("net_chg"))
        cchg = [None] + [cvals[i] - cvals[i - 1] for i in range(1, len(cvals))] \
            if len(cvals) == len(prefix) else [None] * len(prefix)
        gchg = [None] + [gvals[i] - gvals[i - 1] for i in range(1, len(gvals))] \
            if len(gvals) == len(prefix) else [None] * len(prefix)
        a["citic"]["net_pct"] = _pct_rank(cvals, a["citic"]["net_oi"])
        a["citic"]["net_chg_streak"] = _streak_vals(cchg)
        a["gtja"]["net_pct"] = _pct_rank(gvals, a["gtja"]["net_oi"])
        a["gtja"]["net_chg_streak"] = _streak_vals(gchg)
        products[p] = a
    member_all, movers = _cross_members(rank, latest)
    total_net = rec["TOTAL"]
    total_amt = sum((rec.get(f"{p}_amt") or 0) for p in PRODUCT_ORDER)
    citic_net = rec["CITIC"]
    gtja_net = rec["GTJA"]
    summary = {
        "date": date,
        "total_net": int(total_net),
        "total_net_chg": int(rec["TOTAL_NET_CHG"]),
        "total_amt": round(total_amt, 2),
        "total_long": int(rec["TOTAL_LONG"]),
        "total_short": int(rec["TOTAL_SHORT"]),
        "total_long_chg": int(sum(products[p]["long_chg"] for p in products)),
        "total_short_chg": int(sum(products[p]["short_chg"] for p in products)),
        "net_ratio": round(total_net / (rec["TOTAL_LONG"] + rec["TOTAL_SHORT"]) * 100, 2)
        if (rec["TOTAL_LONG"] + rec["TOTAL_SHORT"]) else None,
        "net_pct": _pct_rank(hist_total, total_net),
        "net_z": _zscore(hist_total, total_net),
        "citic_net": int(citic_net),
        "citic_net_chg": int(sum(products[p]["citic"]["net_chg"] for p in products)),
        "citic_net_pct": _pct_rank(hist_citic, citic_net),
        "citic_share": round(citic_net / total_net * 100, 1) if total_net else None,
        "gtja_net": int(gtja_net),
        "gtja_net_chg": int(sum(products[p]["gtja"]["net_chg"] for p in products)),
        "gtja_net_pct": _pct_rank(hist_gtja, gtja_net),
        "net_short": int(rec.get("NET_SHORT") or 0),
        "net_short_n": int(rec.get("NET_SHORT_N") or 0),
        "other_net": int(total_net - citic_net - gtja_net),
        "other_net_chg": int(rec["TOTAL_NET_CHG"] - sum(products[p]["citic"]["net_chg"] for p in products)
                             - sum(products[p]["gtja"]["net_chg"] for p in products)),
        "stance": _stance(total_net),
        "net_chg_streak": _streak_vals([r.get("TOTAL_NET_CHG") for r in prefix]),
        "price_net_div": _price_net_div(rec.get("IF_price_chg"), rec.get("TOTAL_NET_CHG")),
        "price_net_div_if": _price_net_div(rec.get("IF_price_chg"), rec.get("IF_net_chg")),
    }
    return {"date": date, "summary": summary, "products": products,
            "members": member_all, "movers": movers}


def build_payload(dates: list[str]) -> dict:
    rows = build_history(dates)
    if not rows:
        raise RuntimeError("没有可用的期指持仓数据")
    last = rows[-1]
    latest_rank, latest_quote = load_day(dates[-1])
    latest = aggregate_day(latest_rank, latest_quote)
    hist_total = [r.get("TOTAL") for r in rows]
    hist_citic = [r.get("CITIC") for r in rows]
    hist_gtja = [r.get("GTJA") for r in rows]

    products = {}
    for p in PRODUCT_ORDER:
        a = latest.get(p)
        if not a:
            continue
        vals = [r.get(p) for r in rows if r.get(p) is not None]
        cvals = [r.get(f"{p}_citic") for r in rows if r.get(f"{p}_citic") is not None]
        gvals = [r.get(f"{p}_gtja") for r in rows if r.get(f"{p}_gtja") is not None]
        a["net_pct"] = _pct_rank(vals, a["net_oi"])
        a["net_z"] = _zscore(vals, a["net_oi"])
        a["net_chg_streak"] = _streak(rows, f"{p}_net_chg")
        a["price_net_div"] = _price_net_div(a.get("price_chg_pct"), a.get("net_chg"))
        cchg = [None] + [cvals[i] - cvals[i - 1] for i in range(1, len(cvals))] \
            if len(cvals) == len(rows) else [None] * len(rows)
        gchg = [None] + [gvals[i] - gvals[i - 1] for i in range(1, len(gvals))] \
            if len(gvals) == len(rows) else [None] * len(rows)
        a["citic"]["net_pct"] = _pct_rank(cvals, a["citic"]["net_oi"])
        a["citic"]["net_chg_streak"] = _streak_vals(cchg)
        a["gtja"]["net_pct"] = _pct_rank(gvals, a["gtja"]["net_oi"])
        a["gtja"]["net_chg_streak"] = _streak_vals(gchg)
        a["history"] = {
            "date": [r["date"] for r in rows],
            "net": [r.get(p) for r in rows],
            "net_chg": [r.get(f"{p}_net_chg") for r in rows],
            "citic_net": [r.get(f"{p}_citic") for r in rows],
            "citic_net_chg": cchg,
            "gtja_net": [r.get(f"{p}_gtja") for r in rows],
            "gtja_net_chg": gchg,
            "net_short": [r.get(f"{p}_net_short") for r in rows],
            "net_short_n": [r.get(f"{p}_net_short_n") for r in rows],
            "price": [r.get(f"{p}_price") for r in rows],
            "price_norm": [r.get(f"{p}_price_norm") for r in rows],
            "price_chg": [r.get(f"{p}_price_chg") for r in rows],
            "net_amt": [r.get(f"{p}_amt") for r in rows],
        }
        products[p] = a

    # 跨品种会员合计（用于「今日增减仓榜」）
    allm = latest_rank.copy()
    long = (allm[allm["side"] == "long"].groupby("member")
            .agg(long_oi=("oi", "sum"), long_chg=("oi_chg", "sum")))
    short = (allm[allm["side"] == "short"].groupby("member")
             .agg(short_oi=("oi", "sum"), short_chg=("oi_chg", "sum")))
    agg = long.join(short, how="outer").fillna(0.0)
    agg["net_oi"] = agg["long_oi"] - agg["short_oi"]
    agg["net_chg"] = agg["long_chg"] - agg["short_chg"]
    prod_members = {}
    for p, a in latest.items():
        for m in a.get("members", []):
            prod_members.setdefault(m["member"], {})[p] = m["net_oi"]
    member_all = []
    for name, r in agg.iterrows():
        by_product = {p: int(prod_members.get(str(name), {}).get(p, 0))
                      for p in PRODUCT_ORDER if p in prod_members.get(str(name), {})}
        member_all.append(dict(member=str(name), long_oi=int(r["long_oi"]),
                               short_oi=int(r["short_oi"]), net_oi=int(r["net_oi"]),
                               long_chg=int(r["long_chg"]), short_chg=int(r["short_chg"]),
                               net_chg=int(r["net_chg"]),
                               stance=_stance(float(r["net_oi"])),
                               action=_action(float(r["long_chg"]), float(r["short_chg"])),
                               by_product=by_product))
    member_all.sort(key=lambda x: x["net_chg"], reverse=True)
    movers = {
        "long_add": [x for x in member_all if x["net_chg"] > 0][:8],
        "short_add": [x for x in member_all if x["net_chg"] < 0][-8:][::-1],
        "long_level": sorted(member_all, key=lambda x: x["net_oi"], reverse=True)[:8],
        "short_level": sorted(member_all, key=lambda x: x["net_oi"])[:8],
    }

    total_net = last["TOTAL"]
    total_amt = sum((last.get(f"{p}_amt") or 0) for p in PRODUCT_ORDER)
    citic_net = last["CITIC"]
    gtja_net = last["GTJA"]
    summary = {
        "date": last["date"],
        "total_net": int(total_net),
        "total_net_chg": int(last["TOTAL_NET_CHG"]),
        "total_amt": round(total_amt, 2),
        "total_long": int(last["TOTAL_LONG"]),
        "total_short": int(last["TOTAL_SHORT"]),
        "total_long_chg": int(sum(latest[p]["long_chg"] for p in products)),
        "total_short_chg": int(sum(latest[p]["short_chg"] for p in products)),
        "net_ratio": round(total_net / (last["TOTAL_LONG"] + last["TOTAL_SHORT"]) * 100, 2)
        if (last["TOTAL_LONG"] + last["TOTAL_SHORT"]) else None,
        "net_pct": _pct_rank(hist_total, total_net),
        "net_z": _zscore(hist_total, total_net),
        "citic_net": int(citic_net),
        "citic_net_chg": int(sum(latest[p]["citic"]["net_chg"] for p in products)),
        "citic_net_pct": _pct_rank(hist_citic, citic_net),
        "citic_share": round(citic_net / total_net * 100, 1) if total_net else None,
        "gtja_net": int(gtja_net),
        "gtja_net_chg": int(sum(latest[p]["gtja"]["net_chg"] for p in products)),
        "gtja_net_pct": _pct_rank(hist_gtja, gtja_net),
        "net_short": int(last["NET_SHORT"]),
        "net_short_n": int(last["NET_SHORT_N"]),
        "other_net": int(total_net - citic_net - gtja_net),
        "other_net_chg": int(last["TOTAL_NET_CHG"] - sum(latest[p]["citic"]["net_chg"] for p in products)
                             - sum(latest[p]["gtja"]["net_chg"] for p in products)),
        "stance": _stance(total_net),
        "net_chg_streak": _streak(rows, "TOTAL_NET_CHG"),
        "price_net_div": _price_net_div(last.get("IF_price_chg"), last.get("TOTAL_NET_CHG")),
        "price_net_div_if": _price_net_div(last.get("IF_price_chg"), last.get("IF_net_chg")),
    }

    meta = {
        "date": last["date"],
        "data_date": last["date"],
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "start": rows[0]["date"],
        "n_dates": len(rows),
        "source": SOURCE,
        "source_url": "http://www.cffex.com.cn/ccpm/",
        "quote_source": QUOTE_SOURCE,
        "method": ("逐合约取前20名会员持买单/持卖单，按会员加总；净持仓=多单-空单；"
                   "净持仓变化=多单增减-空单增减；净名义金额=净持仓×合约乘数×主力合约结算价。"),
        "caveats": [
            "仅覆盖交易所每日披露的前20名会员，不是全市场；未上榜会员不计入（不代表其真实持仓为0）。",
            "会员某日掉出前20名时，披露口径会出现跳变；单日变化需结合上下榜情况看。",
            "「前20合计」是前20名会员之和，不是全市场持仓；截图类产品常把这一列称作「全部席位」。",
            "持仓数据为收盘后披露，T日数据通常T日傍晚可用；不构成任何操作建议。",
        ],
        "products": {p: dict(name=PRODUCTS[p]["name"], color=PRODUCTS[p]["color"],
                             multiplier=PRODUCTS[p]["multiplier"],
                             start=PRODUCTS[p]["start"]) for p in PRODUCT_ORDER},
        "n_members": len(member_all),
        "warnings": [],
    }
    history = {
        "date": [r["date"] for r in rows],
        "total_net": hist_total,
        "total_net_chg": [r.get("TOTAL_NET_CHG") for r in rows],
        "total_amt": [r.get("TOTAL_AMT") for r in rows],
        "citic_net": hist_citic,
        "gtja_net": hist_gtja,
        "net_short": [r.get("NET_SHORT") for r in rows],
        "net_short_n": [r.get("NET_SHORT_N") for r in rows],
        "other_net": [r.get("OTHER") for r in rows],
        "IF": [r.get("IF") for r in rows],
        "IH": [r.get("IH") for r in rows],
        "IC": [r.get("IC") for r in rows],
        "IM": [r.get("IM") for r in rows],
        "IF_price_chg": [r.get("IF_price_chg") for r in rows],
        "IF_price_norm": [r.get("IF_price_norm") for r in rows],
    }
    return {"meta": meta, "summary": summary, "products": products,
            "members": member_all, "movers": movers, "history": history}


# ---------------------------------------------------------------- 输出
def write_index(dates: list[str]) -> None:
    recs = []
    for ds in dates:
        rank, quote = load_day(ds)
        recs.append({"date": _iso(ds),
                     "n_rank_rows": int(len(rank)) if rank is not None else 0,
                     "n_quotes": int(len(quote)) if quote is not None else 0})
    pd.DataFrame(recs).to_csv(INDEX, index=False, encoding="utf-8")


def write_net_csv(rows: list[dict]) -> None:
    cols = ["date", "IF", "IH", "IC", "IM", "TOTAL", "CITIC", "GTJA", "OTHER", "NET_SHORT",
            "TOTAL_AMT", "TOTAL_NET_CHG"]
    for p in PRODUCT_ORDER:
        cols += [f"{p}_citic", f"{p}_gtja", f"{p}_net_short", f"{p}_net_chg", f"{p}_amt"]
    df = pd.DataFrame(rows)
    for c in cols:
        if c not in df.columns:
            df[c] = np.nan
    df[cols].to_csv(NET, index=False, encoding="utf-8")


def write_history_snapshots(rows: list[dict]) -> int:
    """写逐日回看快照 futures_history/YYYY-MM-DD.json + 覆盖索引。

    页面只按需 fetch 选中的一天，不把 500 日全量塞进首屏 payload。
    """
    recs = []
    for i, rec in enumerate(rows):
        snap = build_snapshot(rows, i)
        atomic_write_text(
            HISTORY / f"{rec['date']}.json",
            json.dumps(snap, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
        recs.append({"date": rec["date"], "n_members": len(snap["members"]),
                     "n_products": len(snap["products"])})
    atomic_write_text(HISTORY / "index.csv", pd.DataFrame(recs).to_csv(index=False))
    return len(recs)


def audit(dates: list[str], target: list[str]) -> dict:
    if not dates:
        return {"hard_gaps": [], "interpolated": []}
    pres = pd.Series(1.0, index=pd.to_datetime([_iso(d) for d in dates]), name="futures")
    try:
        cal = trade_dates(dates[0], max(dates[-1], target[-1] if target else dates[-1]))
    except Exception:
        cal = None
    if cal:
        _, rep = audit_daily_continuity(
            pres, cal, max_gap=7, label="futures", expected_start=_iso(dates[0]),
            raise_on_hard=False)
    else:
        rep = {"label": "futures", "start": _iso(dates[0]), "end": _iso(dates[-1]),
               "n_calendar": len(dates), "n_present": len(dates),
               "interpolated": [], "hard_gaps": [], "note": "无交易日历，跳过对照"}
    # audit 只看序列末日之前的内部缺口；目标日之后的尾部单独登记。
    if target and dates[-1] < target[-1]:
        tail = [d for d in target if d > dates[-1]]
        if tail:
            rep["hard_gaps"].append({"start": _iso(tail[0]), "end": _iso(tail[-1]),
                                     "n": len(tail), "tail": True})
    rep["generated_at"] = datetime.now().isoformat(timespec="seconds")
    atomic_write_text(AUDIT, json.dumps(rep, ensure_ascii=False, indent=1))
    return rep


def l3_fetch_day(ds: str):
    """L3 统一接口：单日四品种前20会员完整持仓行数。"""
    return float(day_rank_rows(ds, force=True))


def main() -> int:
    ap = argparse.ArgumentParser(description="每日期指持仓（CFFEX 前20会员）")
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS,
                    help=f"首次/窗口回看交易日数（默认 {DEFAULT_DAYS}）")
    ap.add_argument("--force", action="store_true", help="重抓窗口内已有缓存")
    ap.add_argument("--no-fetch", action="store_true", help="只用已有缓存重算页面")
    a = ap.parse_args()
    t0 = time.time()

    target = recent_trade_days(a.days)
    log(f"[futures] 目标窗口 {_iso(target[0])} ~ {_iso(target[-1])}（{len(target)} 日）")
    if not a.no_fetch:
        todo = [d for d in target if a.force or load_day(d)[0] is None]
        log(f"[futures] 需抓取 {len(todo)} 日（每日 4 个品种排名 + 1 个日行情，节流 0.35s）")
        done = [0]
        done_lock = threading.Lock()

        def _fetch_and_log(ds):
            try:
                got = fetch_day(ds, force=a.force)
            except Exception as e:  # noqa: BLE001
                log(f"[futures] {ds} 抓取异常：{type(e).__name__}: {e}")
                got = None
            with done_lock:
                done[0] += 1
                n = done[0]
            if n == 1 or n % 50 == 0 or n == len(todo):
                log(f"  {n}/{len(todo)} {_iso(ds)} {'OK' if got else 'MISS'}")

        with ThreadPoolExecutor(max_workers=FETCH_WORKERS) as ex:
            list(ex.map(_fetch_and_log, todo))

    # 只把目标窗口内的完整日期纳入产物；更早的零散测试缓存不参与历史/审计。
    dates = [d for d in available_dates() if d >= target[0]]
    if not dates:
        raise RuntimeError("没有可用的期指持仓缓存")
    write_index(dates)
    rows = build_history(dates)
    payload = build_payload(dates)
    write_net_csv(rows)
    n_snap = write_history_snapshots(rows)
    log(f"[futures] 回看快照 {n_snap} 日 -> {HISTORY}")

    rep = audit(dates, target)
    hard = rep.get("hard_gaps") or []
    if hard:
        payload["meta"]["warnings"].append(
            "连续性审计发现缺口：" + "；".join(f"{g['start']}~{g['end']}({g['n']})" for g in hard[:5]))
        log(f"[futures] 警告：连续性硬缺口 {len(hard)} 个")
    n1, n2 = write_json_js("futures_data", payload, "FUTURES_DATA")
    idx = pd.read_csv(INDEX)
    start = str(idx["date"].min())
    stamp_manifest("futures_rank_src", source=SOURCE,
                   collector="workbench.pipeline.build_futures.main", freq="D", start=start)
    stamp_manifest("futures_rank_cov", source="cffex 持仓排名日覆盖索引",
                   collector="workbench.pipeline.build_futures.main", freq="D", start=start)
    stamp_manifest("futures_history", source="CFFEX 前20会员派生：逐日回看快照覆盖索引",
                   collector="workbench.pipeline.build_futures.main", freq="D", start=start)
    for key, src in (("futures_net", "CFFEX 前20会员派生：四品种净持仓合计"),
                     ("futures_net_citic", "CFFEX 前20会员派生：中信期货净持仓"),
                     ("futures_net_gtja", "CFFEX 前20会员派生：国泰君安净持仓"),
                     ("futures_net_if", "CFFEX 前20会员派生：IF 净持仓"),
                     ("futures_net_ih", "CFFEX 前20会员派生：IH 净持仓"),
                     ("futures_net_ic", "CFFEX 前20会员派生：IC 净持仓"),
                     ("futures_net_im", "CFFEX 前20会员派生：IM 净持仓")):
        stamp_manifest(key, source=src, collector="workbench.pipeline.build_futures.main",
                       freq="D", start=start)
    log(f"[futures] 完成 {payload['meta']['date']}：{len(dates)} 日 / {len(payload['products'])} 品种，"
        f"净持仓 {payload['summary']['total_net']:,} 手（{payload['summary']['stance']}），"
        f"日变化 {payload['summary']['total_net_chg']:+,} 手，"
        f"json {n1}B / js {n2}B，用时 {time.time()-t0:.1f}s")
    for p in PRODUCT_ORDER:
        x = payload["products"].get(p)
        if x:
            log(f"  {p} {x['name']}: 净 {x['net_oi']:,} 手 / {x['net_amt']} 亿，"
                f"日变 {x['net_chg']:+,}，中信 {x['citic']['net_oi']:,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
