# -*- coding: utf-8 -*-
"""
退市股历史池（回测专用，独立 asset）
====================================
用途：消除回测的幸存者偏差。现有 stock_daily/ 5583 只几乎全是"当前还活着"
      的股票（实测仅 3 只最后日期早于 2026-11），拿它回测会系统性偏乐观。
      本脚本抓退市股名单 + 历史 K 线，存独立目录，**不进共享层**。

为什么不进 stockcache/stock_daily：
  退市股在现代无数据，若混入统一层，breadth/crowding/sector 等看板消费者
  会在历史里突然计入退市股、页面数值全变，且多数退市股当日无价。
  正确定位是"严谨回测显式加载的专用池"，与看板隔离。

数据源：akshare stock_info_sh_delist / stock_info_sz_delist（名单）
        + stock_zh_a_hist_tx(adjust="hfq")（后复权收盘，避免除权跳空）。
落盘：data/delisted/
        - list.json     退市名单 + 退市日期（出处盖章）
        - {code}.csv    date,close（hfq 后复权）
      code 格式 sh600000 / sz000003，与 stockcache 一致。

共享约定：独立 asset，单一生产者维护；回测消费者显式读取，不污染看板。
用法：python -m workbench.pipeline.build_delisted [--status]
"""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

from workbench.config import NPROC
from workbench.core import (DATA, TODAY_TAG as TODAY, atomic_write_text,
                            init_throttle, log, make_throttle_state, retry,
                            throttle)
from workbench import stockcache

ADIR = DATA / "delisted"
LIST = ADIR / "list.json"
QUALITY = ADIR / "quality.json"
BAD = DATA / "delisted_bad"       # 负价等彻底不可用的隔离区
COLUMNS = ["date", "close"]


def quality_reason(df: pd.DataFrame) -> str | None:
    """负价/空数据不可用；极端跳空在退市股中可能是真实整理期行情，只标记不丢弃。"""
    if df is None or df.empty or "close" not in df:
        return "empty"
    close = pd.to_numeric(df["close"], errors="coerce")
    if close.isna().any() or (close <= 0).any():
        return "nonpositive"
    return None


def gap_dates(df: pd.DataFrame) -> list[dict[str, object]]:
    """列出单日绝对收益 >50% 的日期，供回测方显式剔除。"""
    if df is None or df.empty or "close" not in df:
        return []
    close = pd.to_numeric(df["close"], errors="coerce")
    r = close / close.shift(1) - 1
    hit = r.abs() > 0.5
    return [{"date": str(df["date"].iloc[i]),
             "return": round(float(r.iloc[i]), 4)}
            for i in df.index[hit.fillna(False)]]


def quarantine(fp: Path, reason: str) -> None:
    BAD.mkdir(parents=True, exist_ok=True)
    target = BAD / f"{fp.stem}.{reason}{fp.suffix}"
    if target.exists():
        target = BAD / f"{fp.stem}.{reason}.{int(time.time())}{fp.suffix}"
    fp.replace(target)
    log(f"[delisted] 隔离 {fp.name} → {target.name}")


def write_quality_report() -> None:
    """扫描落盘文件，给出可机读的跳空清单（单一生产者）。"""
    suspicious: dict[str, list[dict[str, object]]] = {}
    for fp in sorted(ADIR.glob("*.csv")):
        try:
            d = pd.read_csv(fp)
        except Exception:  # noqa: BLE001
            quarantine(fp, "unreadable")
            continue
        reason = quality_reason(d)
        if reason:
            quarantine(fp, reason)
            continue
        gaps = gap_dates(d)
        if gaps:
            suspicious[fp.stem] = gaps
    payload = {
        "meta": {"as_of": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "source": "akshare stock_zh_a_hist_tx(adjust=hfq)",
                 "gap_threshold": 0.5,
                 "policy": "负价文件隔离到 data/delisted_bad；极端跳空保留并在此标记"},
        "suspicious": suspicious,
    }
    atomic_write_text(QUALITY, json.dumps(payload, ensure_ascii=False,
                                          separators=(",", ":")))
    log(f"[delisted] 质量报告：{len(suspicious)} 只有跳空标记 → {QUALITY.name}")


def fetch_list() -> dict[str, dict[str, str]]:
    """沪+深退市名单 → {code6: {name, list_date, delist_date, exchange}}。"""
    import akshare as ak

    out: dict[str, dict[str, str]] = {}

    def pull(fn):
        throttle()
        d = getattr(ak, fn)()
        if d is None or d.empty:
            raise ValueError(f"{fn} 空")
        return d

    sh = retry(lambda: pull("stock_info_sh_delist"), attempts=3, base=0.5, max_sleep=2)
    for _, r in sh.iterrows():
        c = str(r["公司代码"]).zfill(6)
        out[c] = {"name": str(r["公司简称"]),
                  "list_date": str(r["上市日期"])[:10],
                  "delist_date": str(r["暂停上市日期"])[:10],
                  "exchange": "sh"}
    sz = retry(lambda: pull("stock_info_sz_delist"), attempts=3, base=0.5, max_sleep=2)
    for _, r in sz.iterrows():
        c = str(r["证券代码"]).zfill(6)
        out[c] = {"name": str(r["证券简称"]),
                  "list_date": str(r["上市日期"])[:10],
                  "delist_date": str(r["终止上市日期"])[:10],
                  "exchange": "sz"}
    return out


def _code6_to_prefix(code6: str, meta: dict) -> str:
    return meta["exchange"] + code6


def fetch_one(args: tuple[str, str, str]) -> tuple[str, str]:
    """抓单只退市股 hfq 收盘价。args=(prefix, code6, delist_date)。"""
    import akshare as ak

    code, code6, delist = args
    fp = ADIR / f"{code}.csv"
    if fp.exists() and fp.stat().st_size > 100:
        try:
            reason = quality_reason(pd.read_csv(fp))
        except Exception:  # noqa: BLE001
            reason = "unreadable"
        if not reason:
            return code, "cached"
        quarantine(fp, reason)

    end = delist.replace("-", "") if delist else TODAY

    def pull():
        throttle()
        d = ak.stock_zh_a_hist_tx(symbol=code, start_date="19900101",
                                   end_date=end, adjust="hfq")
        if d is None or len(d) == 0:
            raise ValueError("hfq 空")
        return d

    try:
        d = retry(pull, attempts=3, base=0.5, factor=2.0, max_sleep=1.5)
    except Exception as e:  # noqa: BLE001
        return code, f"err:{type(e).__name__}"

    dt = pd.to_datetime(d["date"]).dt.strftime("%Y-%m-%d")
    cl = pd.to_numeric(d["close"], errors="coerce")
    new = (pd.DataFrame({"date": dt.values, "close": cl.values})
           .dropna().drop_duplicates(subset=["date"], keep="last")
           .sort_values("date"))
    reason = quality_reason(new)
    if reason:
        return code, f"bad:{reason}"
    tmp = fp.with_suffix(".tmp")
    new[COLUMNS].to_csv(tmp, index=False, encoding="utf-8")
    tmp.replace(fp)
    return "ok:gaps" if gap_dates(new) else "ok"


def status() -> dict[str, int]:
    if not LIST.exists():
        return {"listed": 0, "have": 0, "missing": 0}
    lst = json.loads(LIST.read_text(encoding="utf-8"))["members"]
    have = sum(1 for c6, m in lst.items()
               if (ADIR / f"{_code6_to_prefix(c6, m)}.csv").exists())
    return {"listed": len(lst), "have": have, "missing": len(lst) - have}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    ADIR.mkdir(parents=True, exist_ok=True)
    lst = fetch_list()
    from workbench.core import stamp_collected
    atomic_write_text(LIST, json.dumps({
        "meta": {"n": len(lst), "as_of": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "source": "akshare stock_info_sh_delist + stock_info_sz_delist"},
        "members": lst,
    }, ensure_ascii=False, separators=(",", ":")))
    stamp_collected("delisted_list", source="akshare stock_info_sh/sz_delist",
                    collector="workbench.pipeline.build_delisted.fetch_list",
                    freq="E", start=time.strftime("%Y-%m-%d"))

    st = status()
    log(f"[delisted] 名单 {st['listed']} 只，已有 {st['have']}，缺 {st['missing']}")
    if args.status:
        return

    tasks = [(prefix, c6, m["delist_date"])
             for c6, m in lst.items()
             for prefix in [_code6_to_prefix(c6, m)]]
    t0 = time.time()
    done = errs = 0
    counts: dict[str, int] = {}
    with ProcessPoolExecutor(max_workers=NPROC, initializer=init_throttle,
                             initargs=make_throttle_state()) as ex:
        for code, stt in ex.map(fetch_one, tasks, chunksize=4):
            done += 1
            counts[stt] = counts.get(stt, 0) + 1
            if stt.startswith("err") or stt == "empty":
                errs += 1
            if done % 100 == 0:
                log(f"[delisted] {done}/{len(tasks)} 错误 {errs} 耗时 {time.time()-t0:.0f}s")
    log(f"[delisted] 完成 {done}，错误 {errs}，耗时 {time.time()-t0:.0f}s，明细 {counts}")
    write_quality_report()


if __name__ == "__main__":
    main()
