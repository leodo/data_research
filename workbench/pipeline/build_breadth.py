# -*- coding: utf-8 -*-
"""
全A市场宽度：站上 200 / 60 / 30 日均线的个股占比（公开数据自算）
=====================================================================
口径：逐日横截面，统计当日收盘价 > 自身均线 的个股数 ÷ 当日有效股票数 × 100。
  - 200 日：主口径（趋势参与度）
  - 60 日：辅助（短中期宽度）
  - 30 日：辅助（更敏感的短周期宽度；用户参考阈值 10%）
  - 为保证可比，三条线使用同一批“上市满 200 个交易日”的股票
  - 未复权价格：除权日会有跳空，但每日除权股票占比极小，横截面统计影响有限
  - 30 日线只作为同一张宽度卡片的辅助线，不单独建卡、不计入综合情绪分

数据：全A列表取 ak.stock_zh_a_spot_sina()；个股 close 取 ak.stock_zh_a_hist_sina()
      （与 build_crowding.py 同一接口，但拥挤度缓存只有 date,amount，无法复用，故单独建缓存）
      新浪底层 mini_racer 非线程安全 → 多进程 + 每只独立 CSV，天然断点续抓

输出：data/mood_breadth.csv (date, pct_above_ma200, pct_above_ma60, pct_above_ma30, n_stocks, n_above)
用法：python build_breadth.py            # 增量抓取 + 计算
      python build_breadth.py compute   # 只用现有缓存重算
"""
import json
import sys
import time
from multiprocessing import Pool

import numpy as np
import pandas as pd

from workbench.config import (NPROC, START_BREADTH, MA_LONG, MA_SHORT,
                              BREADTH_MIN_STOCKS, STOCK_CACHE_SOURCE)
from workbench.core import (DATA, today_tag, atomic_write_text, audit_presence,
                            init_throttle, log, make_throttle_state, retry,
                            throttle, trade_dates)
from workbench import stockcache
from workbench import duckdb_cache

ADIR = stockcache.STOCK_DIR if STOCK_CACHE_SOURCE == "stock_daily" else DATA / "breadth_prices"
OUT = DATA / "mood_breadth.csv"


def get_universe():
    from workbench.pipeline.build_crowding import get_universe as _get
    return _get()


def fetch_one(code):
    """抓单只股票历史收盘价，存独立 CSV；已有文件则只增量补最新交易日。"""
    import akshare as ak
    if ADIR == stockcache.STOCK_DIR:
        old = stockcache.read(code)
        last_date = None
        if len(old):
            last_date = str(old["date"].iloc[-1]).replace("-", "")[:8]
            if last_date >= today_tag():
                return code, "cached"

        def pull_unified():
            start = START_BREADTH
            if last_date:
                start = (pd.Timestamp(last_date) - pd.Timedelta(days=7)).strftime("%Y%m%d")
            throttle()
            return ak.stock_zh_a_hist_sina(symbol=code, start_date=start, end_date=today_tag())

        try:
            d = retry(pull_unified, attempts=3, base=0.5, factor=2.0, max_sleep=1.5)
        except Exception:
            return code, "err"
        if d is None or len(d) == 0:
            return code, "empty"
        dt = pd.to_datetime(d["date"]).dt.strftime("%Y-%m-%d")
        cl = pd.to_numeric(d["close"], errors="coerce").values.astype("float64")
        new = pd.DataFrame({"date": dt.values, "close": cl})
        stockcache.write(code, stockcache.merge(code, new, ["close"]))
        return code, "ok" if old.empty else "updated"

    fp = ADIR / f"{code}.csv"
    last_date, old = None, None
    if fp.exists():
        try:
            old = pd.read_csv(fp)
            if len(old):
                if "close" not in old.columns:
                    old = None                 # 老格式文件，丢弃重抓
                else:
                    last_date = str(old["date"].iloc[-1]).replace("-", "")[:8]
                    if last_date >= today_tag():
                        return code, "cached"
        except Exception:
            old = None
    def pull():
        start = START_BREADTH
        if last_date:
            start = (pd.Timestamp(last_date) - pd.Timedelta(days=7)).strftime("%Y%m%d")
        throttle()
        return ak.stock_zh_a_hist_sina(symbol=code, start_date=start, end_date=today_tag())

    try:
        d = retry(pull, attempts=3, base=0.5, factor=2.0, max_sleep=1.5)
    except Exception:
        return code, "err"
    if d is None or len(d) == 0:
        return code, "empty"
    dt = pd.to_datetime(d["date"]).dt.strftime("%Y-%m-%d")
    cl = pd.to_numeric(d["close"], errors="coerce").values.astype("float64")
    new = pd.DataFrame({"date": dt.values, "close": cl})
    if old is not None and len(old):
        new = pd.concat([old, new], ignore_index=True)
    new = (new.dropna(subset=["date", "close"])
              .drop_duplicates("date", keep="last").sort_values("date"))
    if stockcache.dual():
        stockcache.write(code, stockcache.merge(code, new, ["close"]),
                         columns=("close",))
    else:
        atomic_write_text(fp, new.to_csv(index=False))
    return code, "ok" if old is None else "updated"


def fetch_all(codes):
    ADIR.mkdir(parents=True, exist_ok=True)
    existing = sum(1 for c in codes if (ADIR / f"{c}.csv").exists())
    log(f"全A股票 {len(codes)} 只，已有收盘价缓存 {existing} 只（逐只增量补齐至 {today_tag()}）")

    # 快照快路径：缓存只差最新一个交易日时，一次全市场快照即可补齐全部个股收盘价，
    # 不必逐只请求（5580 只逐只约 28 分钟，快照约 1 分钟）。不可用则回落逐只。
    fast = set()
    try:
        from workbench.snapshot import fill_one_day
        fast = fill_one_day(stockcache.STOCK_DIR, "close")
    except Exception as e:  # noqa: BLE001
        if stockcache.dual():
            raise RuntimeError(f"dual 快照写入失败，拒绝降级：{type(e).__name__}: {e}") from e
        log(f"快照快路径不可用（{type(e).__name__}），回落逐只抓取")
    if fast:
        log(f"快照快路径：已用全市场快照补齐 {len(fast)} 只的最新交易日收盘价")

    todo = [c for c in codes if c not in fast]
    if not todo:
        log("全部个股已到最新，无需逐只抓取")
        return
    if fast:
        log(f"剩余 {len(todo)} 只需逐只增量")

    t0, done, errs, n_upd = time.time(), 0, 0, 0
    with Pool(NPROC, initializer=init_throttle,
              initargs=make_throttle_state()) as p:
        for code, st in p.imap_unordered(fetch_one, todo, chunksize=8):
            done += 1
            if st == "err":
                errs += 1
            if st == "updated":
                n_upd += 1
            if done % 500 == 0:
                log(f"进度 {done}/{len(todo)}  已更新{n_upd}  失败{errs}  用时{time.time()-t0:.0f}s")
    log(f"抓取完成：{done} 只，失败 {errs}，用时 {time.time()-t0:.0f}s")


def _write_audit(out: pd.DataFrame, cal: list[str]) -> None:
    """把“按最小股票数丢日”显式登记，供 start_site 的 audit 探针判脏。"""
    if out.empty:
        return
    try:
        from workbench.clock import clock
        last_closed = clock().last_closed().strftime("%Y%m%d")
        cal_a = [d for d in cal if d <= last_closed]
    except Exception:
        cal_a = list(cal)
    first = str(out["date"].iloc[0]).replace("-", "")
    present = {str(d).replace("-", "") for d in out["date"]}
    audit = audit_presence(out["date"], cal_a, label="breadth", expected_start=first)
    audit["dropped_min_stocks"] = sorted(d for d in cal_a if d >= first and d not in present)
    atomic_write_text(DATA / "mood_breadth_audit.json",
                      json.dumps(audit, ensure_ascii=False, indent=1))


def compute(out_path=None):
    """按交易日历建立日期桶，用 bincount 向量化累加，避免千万级 Python 循环。"""
    out_path = out_path or OUT
    log("计算每日横截面市场宽度 ...")
    cal = trade_dates(START_BREADTH, today_tag())
    cal_iso = [f"{x[:4]}-{x[4:6]}-{x[6:]}" for x in cal]
    dmap = {d: i for i, d in enumerate(cal_iso)}
    n_days = len(cal_iso)
    total = np.zeros(n_days, dtype="float64")
    above_l = np.zeros(n_days, dtype="float64")
    above_s = np.zeros(n_days, dtype="float64")
    above_m30 = np.zeros(n_days, dtype="float64")

    files = stockcache.codes()
    log(f"读取 {len(files)} 只股票的收盘价，日期桶 {n_days} 个（{cal_iso[0]} ~ {cal_iso[-1]}）")
    preloaded = duckdb_cache.load_all()
    if preloaded is not None:
        log(f"DuckDB 快路径：{len(preloaded)} 只")
    used = 0
    bad = 0
    for code in files:
        try:
            d = (preloaded.get(code) if preloaded is not None
                 else stockcache.read(code, columns=("close",)))
            if d is None:
                continue
            if "close" not in d.columns or len(d) < MA_LONG + 1:
                continue
            s = pd.to_numeric(d["close"], errors="coerce")
            ma_l = s.rolling(MA_LONG, min_periods=MA_LONG).mean()
            ma_s = s.rolling(MA_SHORT, min_periods=MA_SHORT).mean()
            ma_30 = s.rolling(30, min_periods=30).mean()
            ok = ma_l.notna() & s.notna()
            d = d.loc[ok]
            if not len(d):
                continue
            s, ma_l, ma_s, ma_30 = s[ok], ma_l[ok], ma_s[ok], ma_30[ok]
            dates = d["date"].astype(str)
            idx = dates.map(dmap)
            valid = idx.notna()
            if not valid.any():
                continue
            codes = idx[valid].to_numpy(dtype="int64")
            total += np.bincount(codes, minlength=n_days)
            above_l += np.bincount(codes, weights=(s[valid] > ma_l[valid]).to_numpy(dtype="float64"),
                                   minlength=n_days)
            above_s += np.bincount(codes, weights=(s[valid] > ma_s[valid]).to_numpy(dtype="float64"),
                                   minlength=n_days)
            above_m30 += np.bincount(codes, weights=(s[valid] > ma_30[valid]).to_numpy(dtype="float64"),
                                     minlength=n_days)
            used += 1
        except Exception:
            bad += 1
            continue

    rows = []
    for i, dt in enumerate(cal_iso):
        n = int(total[i])
        if n < BREADTH_MIN_STOCKS:
            continue
        rows.append((dt, round(above_l[i] / n * 100, 4),
                     round(above_s[i] / n * 100, 4),
                     round(above_m30[i] / n * 100, 4), n, int(above_l[i])))
    out = pd.DataFrame(rows, columns=["date", "pct_above_ma200", "pct_above_ma60",
                                      "pct_above_ma30", "n_stocks", "n_above"])
    _write_audit(out, cal)
    atomic_write_text(out_path, out.to_csv(index=False))
    log(f"有效股票 {used} 只，读取失败 {bad} 只，输出 {len(out)} 行：{out['date'].iloc[0]} ~ {out['date'].iloc[-1]}")
    v = out["pct_above_ma200"].values
    log(f"200日宽度 min={v.min():.2f}% max={v.max():.2f}% 当前={v[-1]:.2f}%")
    log(f"当前辅助：60日宽度={out['pct_above_ma60'].iloc[-1]:.2f}%  "
        f"30日宽度={out['pct_above_ma30'].iloc[-1]:.2f}%  有效股票={out['n_stocks'].iloc[-1]}")


def main():
    if "compute" in sys.argv[1:]:
        compute()
        return
    codes = get_universe()
    fetch_all(codes)
    compute()


if __name__ == "__main__":
    main()
