#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""legacy 缓存 30 天迁移策略（默认只报告；--apply 只移入 _legacy_archive，可恢复）。

只有同时满足以下条件才允许 --apply：
  1) STOCK_CACHE_SOURCE=stock_daily
  2) STOCK_CACHE_DUAL=0
  3) breadth_prices/crowding_amounts 最后修改均 >=30 天
  4) stock_daily 覆盖 ≥1000 只
  5) 显式 --yes
用法：python tools/legacy_cleanup.py [--days 30] [--apply --yes]
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench.paths import DATA  # noqa: E402

LEGACY = ("breadth_prices", "crowding_amounts")
ARCHIVE = DATA / "_legacy_archive"


def report(days: int = 30, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    out = []
    for name in LEGACY:
        p = DATA / name
        if not p.exists():
            out.append({"name": name, "exists": False, "age_days": None, "eligible": False})
            continue
        age = (now - p.stat().st_mtime) / 86400
        out.append({"name": name, "exists": True, "age_days": round(age, 1),
                    "eligible": age >= days})
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    rows = report(a.days)
    for r in rows:
        print(f"{r['name']:<18} exists={r['exists']} age={r['age_days']} eligible={r['eligible']}")
    if not a.apply:
        print("[legacy] 只报告；真正移入 _legacy_archive 需 --apply --yes（且 dual=0/source=stock_daily）")
        return 0
    src = os.environ.get("STOCK_CACHE_SOURCE", "stock_daily")
    dual = os.environ.get("STOCK_CACHE_DUAL", "1")
    if src != "stock_daily" or dual not in ("0", "false", "no"):
        print(f"[legacy] 拒绝删除：source={src} dual={dual}（必须 stock_daily + dual=0）")
        return 1
    if not a.yes:
        print("[legacy] 拒绝删除：缺少 --yes")
        return 1
    from workbench import stockcache
    n = len(stockcache.codes())
    if n < 1000:
        print(f"[legacy] 拒绝移动：stock_daily 仅 {n} 只，覆盖度不足")
        return 1
    dest = ARCHIVE / datetime.now().strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=True)
    for r in rows:
        if r["eligible"]:
            shutil.move(str(DATA / r["name"]), str(dest / r["name"]))
            print(f"[legacy] 已移入 {dest.name}/{r['name']}（可恢复，非删除）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
