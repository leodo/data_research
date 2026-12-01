# -*- coding: utf-8 -*-
"""两融逐股明细回填 + 每日横截面聚合（研究用，产出 data/_research/margin_detail_daily.csv）

为什么要逐股：中证数据只有市场汇总，切不出「杠杆资金往哪类股票走」。交易所逐股明细
是按**日期**返回当日全市场，不是按股票逐个取——每天 2 次请求（深 1 + 沪 1），
2014 年至今约 6300 次，节流 0.35s 约 40–60 分钟一次性回填完。

本脚本只存**每日聚合**，不落地逐股原始表（否则 3000 天 × 2 所 × 数千行 = 数 GB）。

每交易日聚合（金额单位：元）：
  n_sz/n_sse        当日有融资买入的深/沪标的数
  buy/bal           全市场融资买入额 / 融资余额合计
  hhi_buy           融资买入额 HHI = Σw²（w=个股占比），集中度
  top50_share       融资买入额前 50 名合计占比
  chinext_share     双创（300/301/688/689）融资买入额占比
  chinext_bal       双创融资余额占比
  turn_chinext      双创融资买入额 / 双创融资余额（杠杆换手）
  turn_main         主板融资买入额 / 主板融资余额
  turn_ratio        turn_chinext / turn_main（去市场整体波动的双创相对活跃度）
  small_buy_share   以当日自身融资余额后 50% 为「小盘代理」的买入额占比（自指，仅对照）

用法：
  python -m research._margin_detail_backfill                # 2014-01-01 起，增量续跑
  python -m research._margin_detail_backfill --start 20240101
"""
import argparse
import sys
import time
from pathlib import Path

import akshare as ak
import pandas as pd

from workbench.core import DATA, log, retry, throttle, trade_dates

OUT = DATA / "_research" / "margin_detail_daily.csv"
CACHE = DATA / "_research" / "margin_detail_days.csv"   # 逐日是否已抓（断点续跑）


def _num(s: pd.Series) -> pd.Series:
    return pd.to_numeric(s.astype(str).str.replace(",", ""), errors="coerce")


def fetch_day(ymd: str) -> pd.DataFrame | None:
    """抓取单日两市明细，返回 代码/买入额/余额 三列；当日无数据返回 None。"""
    frames = []
    try:
        throttle()
        sz = retry(lambda: ak.stock_margin_detail_szse(date=ymd), attempts=3, base=1.0,
                   factor=1.5, max_sleep=6,
                   on_retry=lambda i, e: log(f"    [SZ {ymd}] 重试 {i+1}: {type(e).__name__}"))
        if len(sz):
            frames.append(pd.DataFrame({
                "code": sz["证券代码"].astype(str).str.zfill(6),
                "buy": _num(sz["融资买入额"]),
                "bal": _num(sz["融资余额"]),
            }))
    except Exception as e:
        log(f"    [SZ {ymd}] 失败 {type(e).__name__}: {str(e)[:80]}")
    try:
        throttle()
        sh = retry(lambda: ak.stock_margin_detail_sse(date=ymd), attempts=3, base=1.0,
                   factor=1.5, max_sleep=6,
                   on_retry=lambda i, e: log(f"    [SSE {ymd}] 重试 {i+1}: {type(e).__name__}"))
        if len(sh):
            frames.append(pd.DataFrame({
                "code": sh["标的证券代码"].astype(str).str.zfill(6),
                "buy": _num(sh["融资买入额"]),
                "bal": _num(sh["融资余额"]),
            }))
    except Exception as e:
        log(f"    [SSE {ymd}] 失败 {type(e).__name__}: {str(e)[:80]}")
    if not frames:
        return None
    d = pd.concat(frames, ignore_index=True)
    d = d[d["buy"].notna() & (d["buy"] > 0)]
    return d if len(d) else None


def aggregate(ymd: str, d: pd.DataFrame) -> dict:
    """把单日逐股明细压成一行横截面聚合。"""
    buy, bal = d["buy"], d["bal"].fillna(0)
    total_buy = float(buy.sum())
    w = buy / total_buy
    chinext = d["code"].str.startswith(("300", "301", "688", "689"))
    cb = float(buy[chinext].sum())
    cbal = float(bal[chinext].sum())
    mb = float(buy[~chinext].sum())
    mbal = float(bal[~chinext].sum())
    # 「小盘代理」：当日自身融资余额排名后 50%
    rank = bal.rank(pct=True)
    small = rank <= 0.5
    row = {
        "date": ymd,
        "n": int(len(d)),
        "n_sz": int(d["code"].str.startswith(("0", "3")).sum()),
        "n_sse": int(d["code"].str.startswith(("5", "6")).sum()),
        "buy": total_buy,
        "bal": float(bal.sum()),
        "hhi_buy": float((w ** 2).sum()) * 1e4,
        "top50_share": float(w.nlargest(50).sum()) * 100,
        "chinext_share": cb / total_buy * 100 if total_buy else None,
        "chinext_bal": cbal / float(bal.sum()) * 100 if bal.sum() else None,
        "turn_chinext": cb / cbal * 100 if cbal else None,
        "turn_main": mb / mbal * 100 if mbal else None,
        "small_buy_share": float(buy[small].sum()) / total_buy * 100 if total_buy else None,
    }
    tc, tm = row["turn_chinext"], row["turn_main"]
    row["turn_ratio"] = tc / tm if (tc and tm) else None
    return row


def _load_existing() -> pd.DataFrame | None:
    """读已有聚合表。date 一律按字符串读：CSV 里 20261102 这种 8 位数字会被
    pandas 推成 int，与新行的 str 混在一起排序会抛 TypeError（2026-12-02 踩过）。"""
    if not OUT.exists():
        return None
    return pd.read_csv(OUT, dtype={"date": str})


def _merge(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    new = new.copy()
    new["date"] = new["date"].astype(str)
    if old is not None and len(old):
        old = old.copy()
        old["date"] = old["date"].astype(str)
        new = pd.concat([old, new], ignore_index=True)
    return new.drop_duplicates("date", keep="last").sort_values("date").reset_index(drop=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="20140101")
    ap.add_argument("--end", default=None)
    a = ap.parse_args()
    OUT.parent.mkdir(parents=True, exist_ok=True)

    days = trade_dates(a.start, a.end)
    old = _load_existing()
    done = set() if old is None else set(old["date"].astype(str))
    todo = [d for d in days if d not in done and d <= pd.Timestamp.today().strftime("%Y%m%d")]
    log(f"[detail] 日历 {len(days)} 日，已完成 {len(done)}，本次待抓 {len(todo)}")
    if not todo:
        log("[detail] 无待抓日期")
        return 0

    t0 = time.time()
    rows, ok, miss, fail = [], 0, 0, 0
    for i, ymd in enumerate(todo, 1):
        try:
            d = fetch_day(ymd)
        except Exception as e:
            log(f"  [{ymd}] 异常 {type(e).__name__}: {str(e)[:80]}")
            fail += 1
            continue
        if d is None:
            miss += 1
        else:
            rows.append(aggregate(ymd, d))
            ok += 1
        if i % 25 == 0 or i == len(todo):
            el = time.time() - t0
            rate = i / el if el else 0
            eta = (len(todo) - i) / rate / 60 if rate else 0
            log(f"  [{i}/{len(todo)}] {ymd} ok={ok} 空={miss} 失败={fail} "
                f"速度 {rate:.2f} 日/s ETA {eta:.0f} 分钟")
            if rows:
                _merge(_load_existing(), pd.DataFrame(rows)).to_csv(OUT, index=False)
                rows = []
    if rows:
        _merge(_load_existing(), pd.DataFrame(rows)).to_csv(OUT, index=False)
    log(f"[detail] 完成：ok={ok} 空={miss} 失败={fail} 用时 {(time.time()-t0)/60:.1f} 分钟 -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
