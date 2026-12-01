# -*- coding: utf-8 -*-
"""可转债逐券历史缓存 I/O 与增量合并（从 build_cb 拆出）。

依赖注入 eligible/fetch_batch/log/stamp，避免与 build_cb 循环 import。
"""
from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

COLS = ["code", "date", "price", "premium", "pure_bond", "pure_prem"]
LONG_START = "2017-01-01"


def load(path: Path, cols=COLS) -> pd.DataFrame:
    if not Path(path).exists():
        return pd.DataFrame(columns=cols)
    try:
        df = pd.read_csv(path, dtype={"code": str}, parse_dates=["date"])
    except Exception:
        return pd.DataFrame(columns=cols)
    for c in cols:
        if c not in df.columns:
            df[c] = None
    df = df[cols].copy()
    df["code"] = df["code"].astype(str)
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    for c in ["price", "premium", "pure_bond", "pure_prem"]:
        if c in df:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.dropna(subset=["date", "price"])


def _atomic_write(df: pd.DataFrame, path: Path) -> None:
    tmp = Path(str(path) + ".tmp")
    try:
        df.to_csv(tmp, index=False, date_format="%Y-%m-%d")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def update(cache_path: Path, em_rows, trade_day, *, eligible, fetch_batch, log,
           stamp, force=False, long_start=LONG_START, cols=COLS) -> pd.DataFrame:
    """全量补历史 + 活跃券增量；返回合并结果。无全量券时仅追加，不重写 48MB 缓存。"""
    cache_path = Path(cache_path)
    cache = load(cache_path, cols)
    cached = set(cache["code"].astype(str)) if len(cache) else set()
    last_map = cache.groupby("code")["date"].max().to_dict() if len(cache) else {}
    eligible_rows = [r for r in em_rows if r.get("SECURITY_CODE") and eligible(r)]
    all_codes = list(dict.fromkeys(str(r.get("SECURITY_CODE")) for r in eligible_rows))
    active_set = {str(r.get("SECURITY_CODE")) for r in eligible_rows
                  if not r.get("DELIST_DATE") and r.get("SECURITY_CODE")}
    trade_ts = pd.Timestamp(trade_day)
    recent_cut = trade_ts - pd.Timedelta(days=30)
    full_codes, recent_codes = [], []
    for c in all_codes:
        if c not in cached:
            full_codes.append(c)
        elif c in active_set:
            last = last_map.get(c)
            if last is None or pd.isna(last) or last < recent_cut:
                full_codes.append(c)
            else:
                recent_codes.append(c)
    if force:
        full_codes, recent_codes = all_codes, []
    else:
        recent_codes = [c for c in recent_codes
                        if last_map.get(c) is None or pd.isna(last_map.get(c)) or last_map.get(c) < trade_ts]
    log(f"      历史缓存 {len(cache)} 行 / 全量 {len(full_codes)} 只 / 增量 {len(recent_codes)} 只")
    fetched = []
    if full_codes:
        fetched += fetch_batch(full_codes, None)
    if recent_codes:
        last_dates = [last_map.get(c) for c in recent_codes
                      if last_map.get(c) is not None and not pd.isna(last_map.get(c))]
        min_last = min(last_dates) if last_dates else (trade_ts - pd.Timedelta(days=30))
        since = (min_last - pd.Timedelta(days=3)).strftime("%Y-%m-%d")
        fetched += fetch_batch(recent_codes, since)
    if not fetched and len(cache):
        return cache
    new = pd.DataFrame(fetched, columns=cols)
    if len(new):
        new["date"] = pd.to_datetime(new["date"])
    # 无全量券时增量追加：48MB 缓存不整表重写；有全量券才原子重写。
    append_only = bool(len(cache) and not full_codes)
    if append_only and len(new):
        known = cache[["code", "date"]].drop_duplicates()
        add = new.merge(known, on=["code", "date"], how="left", indicator=True)
        add = add[add["_merge"] == "left_only"].drop(columns=["_merge"])
        add = add[(add["date"] >= long_start) & (add["date"] <= trade_ts)]
        add = add[add["price"] > 0].drop_duplicates(["code", "date"], keep="last")
        if len(add):
            add.sort_values(["date", "code"]).to_csv(
                cache_path, mode="a", header=False, index=False, date_format="%Y-%m-%d")
        hist = pd.concat([cache, add], ignore_index=True) if len(add) else cache
    else:
        keep = cache[~cache["code"].isin(set(full_codes))] if len(cache) else cache
        if len(new) and len(keep):
            hist = pd.concat([keep, new], ignore_index=True)
        elif len(new):
            hist = new
        else:
            hist = keep
        hist = hist[(hist["date"] >= long_start) & (hist["date"] <= trade_ts)]
        hist = hist.drop_duplicates(["code", "date"], keep="last")
        hist = hist[hist["price"] > 0].sort_values(["date", "code"])
        if len(hist):
            _atomic_write(hist, cache_path)
    if len(hist):
        stamp("cb_history", source="em RPTA_WEB_KZZ_LS 逐券（含退市券）",
              collector="workbench.pipeline.build_cb", freq="D",
              start=str(hist["date"].min().date()))
    return hist
