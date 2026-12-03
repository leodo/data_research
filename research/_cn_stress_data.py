# -*- coding: utf-8 -*-
"""Phase 0 数据准备：A 股压力面板所需的 4 类新增日频序列。

只落 data/_research/cn_stress/raw/，不写 data/mood_*.csv、不进 REGISTRY/manifest；
所有请求逐个 sleep ≥0.35s（仓库采集纪律），失败重试 2 次后保留旧缓存。

序列：
  shibor_3m / shibor_on   EM interest_rate_interbank_em，2006-10 起
  cbond_yield             中债国债/AAA 中短票/AAA 商业银行普通债，2015 起，长表
  usdcnh                  EM fx_hist_em，2010-08 起
  fdr007                  chinamoney 银银间回购定盘利率，近 1 年
"""
from __future__ import annotations

import os
import time

import pandas as pd

from workbench.core import throttle

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW = os.path.join(ROOT, "data", "_research", "cn_stress", "raw")


def log(s):
    print(f"[cn-stress-data] {s}", flush=True)


def _retry(fn, label, attempts=3):
    last = None
    for i in range(attempts):
        throttle()
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 - 研究脚本，记录后重试
            last = e
            log(f"{label} 第 {i + 1} 次失败：{type(e).__name__}: {str(e)[:160]}")
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{label} 失败：{last}")


def fetch_shibor():
    import akshare as ak

    out = {}
    for name, ind in (("shibor_3m", "3月"), ("shibor_on", "隔夜")):
        df = _retry(lambda: ak.interest_rate_interbank_em(
            market="上海银行同业拆借市场", symbol="Shibor人民币", indicator=ind), name)
        df = df.rename(columns={"报告日": "date", "利率": "value"})[["date", "value"]]
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        df = df.dropna().drop_duplicates("date").sort_values("date")
        path = os.path.join(RAW, f"{name}.csv")
        df.to_csv(path, index=False)
        out[name] = df
        log(f"{name}: {len(df)} 行，{df.date.iloc[0].date()} ~ {df.date.iloc[-1].date()}")
    return out


def fetch_cbond(start_year=2015):
    import akshare as ak

    frames = []
    for y in range(start_year, 2027):
        df = _retry(lambda y=y: ak.bond_china_yield(
            start_date=f"{y}0101", end_date=f"{y}1231"), f"cbond {y}")
        df = df.rename(columns={"日期": "date"})
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        frames.append(df.dropna(subset=["date"]))
        log(f"cbond {y}: {len(df)} 行")
    all_df = pd.concat(frames, ignore_index=True).drop_duplicates(["date", "曲线名称"])
    path = os.path.join(RAW, "cbond_yield.csv")
    all_df.to_csv(path, index=False)
    log(f"cbond 合并：{len(all_df)} 行，{all_df.date.min().date()} ~ {all_df.date.max().date()}")
    return all_df


def fetch_usdcnh():
    import akshare as ak

    df = _retry(lambda: ak.fx_hist_em(symbol="USDCNH"), "usdcnh")
    df = df.rename(columns={"日期": "date", "最新价": "value"})[["date", "value"]]
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna().drop_duplicates("date").sort_values("date")
    path = os.path.join(RAW, "usdcnh.csv")
    df.to_csv(path, index=False)
    log(f"usdcnh: {len(df)} 行，{df.date.iloc[0].date()} ~ {df.date.iloc[-1].date()}")
    return df


def fetch_fdr007():
    import akshare as ak

    df = _retry(lambda: ak.interest_rate_repo_query_cm(symbol="银银间回购定盘利率"), "fdr007")
    df = df.rename(columns={"date": "date"})
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"]).drop_duplicates("date").sort_values("date")
    path = os.path.join(RAW, "fdr007.csv")
    df.to_csv(path, index=False)
    log(f"fdr007: {len(df)} 行，{df.date.iloc[0].date()} ~ {df.date.iloc[-1].date()}")
    return df


def ensure(refresh=False):
    os.makedirs(RAW, exist_ok=True)
    todo = []
    for fname, fn in (("shibor_3m.csv", fetch_shibor), ("cbond_yield.csv", fetch_cbond),
                      ("usdcnh.csv", fetch_usdcnh), ("fdr007.csv", fetch_fdr007)):
        if refresh or not os.path.exists(os.path.join(RAW, fname)):
            todo.append((fname, fn))
    if not todo:
        log("缓存已存在，跳过（--refresh 可重抓）")
        return
    for fname, fn in todo:
        fn()


if __name__ == "__main__":
    import sys

    ensure(refresh="--refresh" in sys.argv)
