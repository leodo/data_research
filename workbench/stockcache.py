# -*- coding: utf-8 -*-
"""逐股日线缓存：date, close, amount, volume 四列统一。

背景：breadth_prices（close）与 crowding_amounts（amount）是同一个新浪接口
抓两遍、存两份。统一后一次抓取/一次快照即可同时服务宽度与拥挤度。

兼容/迁移：
  STOCK_CACHE_SOURCE=stock_daily|legacy   （默认 config，当前 stock_daily）
  STOCK_CACHE_DUAL=0|1                    （迁移窗口：主源写完后同步另一套）
  - stock_daily：唯一四列目录；
  - legacy：breadth_prices(close) + crowding_amounts(amount)，volume 为空；
  - dual=1：两边同时写；副源失败直接抛出，不允许“只告警”造成静默缺日。
"""
from __future__ import annotations

import os
from pathlib import Path

import pandas as pd

from workbench.config import STOCK_CACHE_DUAL, STOCK_CACHE_SOURCE
from workbench.core import DATA, atomic_write_text

STOCK_DIR = DATA / "stock_daily"
BREADTH_DIR = DATA / "breadth_prices"
CROWDING_DIR = DATA / "crowding_amounts"
COLUMNS = ("date", "close", "amount", "volume")


def source() -> str:
    """当前主源；环境变量优先，便于迁移/测试。"""
    return os.environ.get("STOCK_CACHE_SOURCE") or STOCK_CACHE_SOURCE


def dual() -> bool:
    raw = os.environ.get("STOCK_CACHE_DUAL", STOCK_CACHE_DUAL)
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _empty() -> pd.DataFrame:
    return pd.DataFrame(columns=list(COLUMNS))


def _norm(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or not len(df):
        return _empty()
    df = df.copy()
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = pd.NA
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    df = (df.dropna(subset=["date"])
            .drop_duplicates("date", keep="last")
            .sort_values("date"))
    return df[list(COLUMNS)].reset_index(drop=True)


def _read_csv(p: Path) -> pd.DataFrame:
    if not p.exists():
        return _empty()
    try:
        return pd.read_csv(p)
    except Exception:
        return _empty()


def _read_legacy(code: str) -> pd.DataFrame:
    """旧双目录合并：close 来自 breadth_prices，amount 来自 crowding_amounts。"""
    p = _read_csv(BREADTH_DIR / f"{code}.csv")
    a = _read_csv(CROWDING_DIR / f"{code}.csv")
    if len(p):
        p = _norm(p)[["date", "close"]]
    if len(a):
        a = _norm(a)[["date", "amount"]]
    if len(p) and len(a):
        return _norm(p.merge(a, on="date", how="outer"))
    if len(p):
        return _norm(p)
    if len(a):
        return _norm(a)
    return _empty()


def read(code: str, columns=None) -> pd.DataFrame:
    """读单只股票；缺失返回空表（列齐全）。columns 仅用于提示，返回仍是四列。"""
    if source() == "stock_daily":
        return _norm(_read_csv(STOCK_DIR / f"{code}.csv"))
    return _read_legacy(code)


def _read_unified(code: str) -> pd.DataFrame:
    return _norm(_read_csv(STOCK_DIR / f"{code}.csv"))


def _write_unified(code: str, df: pd.DataFrame) -> None:
    df = _norm(df)
    atomic_write_text(STOCK_DIR / f"{code}.csv", df.to_csv(index=False))


def _merge_cols(base: pd.DataFrame, fresh: pd.DataFrame, columns) -> pd.DataFrame:
    """只更新指定列，保留统一缓存里其它列（如 volume）。"""
    base = _norm(base)
    fresh = _norm(fresh)
    if base.empty:
        return fresh
    old = base.set_index("date")
    new = fresh.set_index("date")
    for d in new.index.difference(old.index):
        old.loc[d, :] = pd.NA
    for c in (columns or COLUMNS):
        if c in new.columns:
            old.loc[new.index, c] = new[c]
    return old[list(COLUMNS[1:])].sort_index().reset_index()


def _write_legacy(code: str, df: pd.DataFrame, columns) -> None:
    df = _norm(df)
    cols = set(columns or COLUMNS)
    if "close" in cols:
        part = df[["date", "close"]].dropna(subset=["close"])
        atomic_write_text(BREADTH_DIR / f"{code}.csv", part.to_csv(index=False))
    if "amount" in cols:
        part = df[["date", "amount"]].dropna(subset=["amount"])
        atomic_write_text(CROWDING_DIR / f"{code}.csv", part.to_csv(index=False))


def write(code: str, df: pd.DataFrame, columns=COLUMNS) -> None:
    """写主源；dual 时同步另一套。副源失败直接抛出，不静默降级。"""
    cols = tuple(columns or COLUMNS)
    if source() == "stock_daily":
        # 先写副源、最后写主源：副源失败时主源仍停在旧日，下次抓取会重试。
        if dual():
            _write_legacy(code, df, cols)
        _write_unified(code, df)
    else:
        # 先写副源统一缓存、最后写主源 legacy；同理保证失败可重试。
        if dual():
            _write_unified(code, _merge_cols(_read_unified(code), df, cols))
        _write_legacy(code, df, cols)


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
    if source() == "stock_daily":
        root = STOCK_DIR
        if not root.exists():
            return []
        return sorted(p.stem for p in root.glob("*.csv"))
    names = set()
    for root in (BREADTH_DIR, CROWDING_DIR):
        if root.exists():
            names.update(p.stem for p in root.glob("*.csv"))
    return sorted(names)


def append_snapshot(snap: dict, prev: str, today: str, codes_hint=None) -> set:
    """把当日全市场快照追加到缓存（只处理最后日期==prev 的代码）。

    返回已处理的代码集合；写入失败/停牌/无成交的代码不返回，由调用方回落逐只。
    dual 模式下副源写入失败会抛错，由调用方判该步失败。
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
        # legacy 源下两侧必须都存在，否则快路径会生成“单边 1 行文件”，
        # 之后 fetch_one 会误判 cached、无法回补深历史。
        if source() == "legacy" and not (
                (BREADTH_DIR / f"{code}.csv").exists()
                and (CROWDING_DIR / f"{code}.csv").exists()):
            continue
        try:
            df = read(code)
            if df.empty or str(df["date"].iloc[-1]) != prev:
                continue
            fresh = pd.DataFrame([{"date": today, "close": close,
                                   "amount": amount, "volume": vol}])
            write(code, merge(code, fresh, ["close", "amount", "volume"]),
                  columns=("close", "amount", "volume"))
            done.add(code)
        except Exception:
            # 副源失败必须让该步失败；由调用方捕获并判脏。
            raise
    return done
