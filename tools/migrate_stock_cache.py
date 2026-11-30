#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 breadth_prices(close) + crowding_amounts(amount) 合并为 stock_daily。

默认 dry-run，只出报告；--apply 才写新目录（旧目录保留，不删除）。
每个文件写后逐值校验 close/amount 与旧文件一致。

用法：
    python tools/migrate_stock_cache.py --limit 100
    python tools/migrate_stock_cache.py --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench import stockcache  # noqa: E402
from workbench.core import DATA, log  # noqa: E402

BREADTH = DATA / "breadth_prices"
CROWD = DATA / "crowding_amounts"
REPORT = DATA / "_stock_cache_migration.json"


def load(path: Path, col: str) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=["date", col])
    df = pd.read_csv(path)
    if "date" not in df.columns or col not in df.columns:
        return pd.DataFrame(columns=["date", col])
    df = df.dropna(subset=["date"])
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    df = df.dropna(subset=["date"])
    return df[["date", col]]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 只（演练）")
    a = ap.parse_args()

    bfiles = {p.stem: p for p in BREADTH.glob("*.csv")} if BREADTH.exists() else {}
    cfiles = {p.stem: p for p in CROWD.glob("*.csv")} if CROWD.exists() else {}
    codes = sorted(set(bfiles) | set(cfiles))
    if a.limit:
        codes = codes[:a.limit]
    log(f"[migrate] 股票 {len(codes)} 只（breadth {len(bfiles)} / crowding {len(cfiles)}）")

    stats = {"codes": len(codes), "rows": 0, "conflicts": 0, "missing_close": 0,
             "missing_amount": 0, "write_errors": 0, "verify_errors": 0}
    for i, code in enumerate(codes, 1):
        b = load(bfiles.get(code, Path("/nonexistent")), "close")
        c = load(cfiles.get(code, Path("/nonexistent")), "amount")
        raw_rows = len(b) + len(c)
        b = b.drop_duplicates("date", keep="last")
        c = c.drop_duplicates("date", keep="last")
        stats["conflicts"] += raw_rows - len(b) - len(c)
        merged = b.merge(c, on="date", how="outer").sort_values("date")
        merged["volume"] = pd.NA
        merged = merged[["date", "close", "amount", "volume"]]
        stats["rows"] += len(merged)
        stats["missing_close"] += int(merged["close"].isna().sum())
        stats["missing_amount"] += int(merged["amount"].isna().sum())
        if not a.apply:
            continue
        try:
            stockcache.write(code, merged)
            back = stockcache.read(code)
            ok = len(back) == len(merged)
            if ok:
                m = merged.set_index("date")
                n = back.set_index("date")
                for col in ("close", "amount"):
                    if not m[col].fillna(-1e308).equals(n[col].fillna(-1e308)):
                        ok = False
            if not ok:
                stats["verify_errors"] += 1
                log(f"  [校验失败] {code}")
        except Exception as e:  # noqa: BLE001
            stats["write_errors"] += 1
            log(f"  [写入失败] {code}: {type(e).__name__}: {e}")
        if i % 500 == 0:
            log(f"  进度 {i}/{len(codes)}")

    REPORT.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"[migrate] {'完成' if a.apply else 'dry-run'} {stats}")
    return 1 if (stats["write_errors"] or stats["verify_errors"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
