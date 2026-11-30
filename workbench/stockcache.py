# -*- coding: utf-8 -*-
"""逐股日线缓存：date, close, amount, volume 四列统一。

背景：breadth_prices（close）与 crowding_amounts（amount）是同一个新浪接口
抓两遍、存两份。统一后一次抓取/一次快照即可同时服务宽度与拥挤度。

兼容：迁移期由 `STOCK_CACHE_SOURCE=legacy|stock_daily` 控制；旧目录只读保留。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from workbench.core import DATA, atomic_write_text, log

STOCK_DIR = DATA / "stock_daily"
COLUMNS = ("date", "close", "amount", "volume")


def path(code: str) -> Path:
    return STOCK_DIR / f"{code}.csv"


def read(code: str) -> pd.DataFrame:
    """读单只股票；缺失返回空表（列齐全）。"""
    p = path(code)
    if not p.exists():
        return pd.DataFrame(columns=list(COLUMNS))
    try:
        df = pd.read_csv(p)
    except Exception:
        return pd.DataFrame(columns=list(COLUMNS))
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = pd.NA
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    df = (df.dropna(subset=["date"])
            .drop_duplicates("date", keep="last")
            .sort_values("date"))
    return df[list(COLUMNS)].reset_index(drop=True)


def write(code: str, df: pd.DataFrame) -> None:
    atomic_write_text(path(code), df.to_csv(index=False))


def merge(code: str, fresh: pd.DataFrame, columns) -> pd.DataFrame:
    """按 date 只更新指定列：新日期追加，已有日期覆盖对应列，其余列保持。"""
    fresh = fresh.copy()
    fresh["date"] = pd.to_datetime(fresh["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    fresh = fresh.dropna(subset=["date"]).drop_duplicates("date", keep="last")
    for c in columns:
        if c not in fresh.columns:
            raise KeyError(f"fresh 缺列 {c}")
    old = read(code)
    if old.empty:
        base = fresh.set_index("date")
        for c in COLUMNS[1:]:
            if c not in base.columns:
                base[c] = pd.NA
    else:
        base = old.set_index("date")
        new = fresh.set_index("date")
        for d in new.index.difference(base.index):
            base.loc[d, :] = pd.NA
        for c in columns:
            base.loc[new.index, c] = new[c]
    base = base[list(COLUMNS[1:])].sort_index().reset_index()
    return base


def codes() -> list[str]:
    if not STOCK_DIR.exists():
        return []
    return sorted(p.stem for p in STOCK_DIR.glob("*.csv"))


def append_snapshot(snap: dict, prev: str, today: str, codes_hint=None) -> set:
    """把当日全市场快照追加到 stock_daily（只处理最后日期==prev 的代码）。

    返回已处理的代码集合；写入失败/停牌/无成交的代码不返回，由调用方回落逐只。
    """
    done = set()
    for code in (codes_hint or codes()):
        rec = snap.get(code)
        if not rec:
            continue
        vol = rec.get("volume") or 0.0
        close = rec.get("close")
        amount = rec.get("amount")
        if vol <= 0 or close is None or amount is None:
            continue
        try:
            df = read(code)
            if df.empty or str(df["date"].iloc[-1]) != prev:
                continue
            fresh = pd.DataFrame([{"date": today, "close": close,
                                   "amount": amount, "volume": vol}])
            write(code, merge(code, fresh, ["close", "amount", "volume"]))
            done.add(code)
        except Exception as e:  # noqa: BLE001
            log(f"    [stockcache] {code} 快照追加失败：{type(e).__name__}")
    return done
