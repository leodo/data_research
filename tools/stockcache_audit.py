# -*- coding: utf-8 -*-
"""逐股缓存迁移审计：stock_daily 与 legacy 双目录逐值对比。

用法：
    python tools/stockcache_audit.py --sample 100
    python tools/stockcache_audit.py --sample 0     # 全量（较慢）

退出码：0=一致；1=有差异/缺失，禁止关闭 dual。
"""
from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench import stockcache  # noqa: E402


def _read_field(root: Path, code: str, col: str) -> pd.Series:
    p = root / f"{code}.csv"
    if not p.exists():
        return pd.Series(dtype=float)
    d = pd.read_csv(p)
    if "date" not in d.columns or col not in d.columns:
        return pd.Series(dtype=float)
    d["date"] = pd.to_datetime(d["date"], errors="coerce")
    s = pd.to_numeric(d[col], errors="coerce")
    return pd.Series(s.values, index=d["date"]).dropna().sort_index()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=int, default=100,
                    help="抽样股票数；0=全量")
    a = ap.parse_args()

    codes = set(stockcache.codes())
    for root in (stockcache.STOCK_DIR, stockcache.BREADTH_DIR, stockcache.CROWDING_DIR):
        if root.exists():
            codes |= {p.stem for p in root.glob("*.csv")}
    codes = sorted(codes)
    if not codes:
        print("[audit] 逐股缓存为空")
        return 1
    picks = codes if a.sample <= 0 or a.sample >= len(codes) else \
        random.Random(42).sample(codes, a.sample)

    bad, checked, last_mismatch = [], 0, []
    for code in picks:
        uni = stockcache._read_unified(code)
        if uni.empty:
            bad.append({"code": code, "why": "stock_daily 缺失"})
            continue
        us = pd.Series(pd.to_numeric(uni["close"], errors="coerce").values,
                       index=pd.to_datetime(uni["date"], errors="coerce")).dropna()
        ua = pd.Series(pd.to_numeric(uni["amount"], errors="coerce").values,
                       index=pd.to_datetime(uni["date"], errors="coerce")).dropna()
        cs = _read_field(stockcache.BREADTH_DIR, code, "close")
        ca = _read_field(stockcache.CROWDING_DIR, code, "amount")
        if us.empty or cs.empty:
            bad.append({"code": code, "why": "close 缺失"})
            continue
        ov = us.index.intersection(cs.index)
        if not len(ov):
            bad.append({"code": code, "why": "close 无重叠日期"})
            continue
        diff = (us.loc[ov] - cs.loc[ov]).abs() > 1e-6 * cs.loc[ov].abs().clip(lower=1.0)
        if diff.any():
            bad.append({"code": code, "why": f"close {int(diff.sum())}/{len(ov)} 日不符"})
            continue
        if ca.empty:
            if not ua.empty:
                bad.append({"code": code, "why": "amount 缺失"})
                continue
        else:
            ov2 = ua.index.intersection(ca.index)
            if len(ov2):
                d2 = (ua.loc[ov2] - ca.loc[ov2]).abs() > 1e-6 * ca.loc[ov2].abs().clip(lower=1.0)
                if d2.any():
                    bad.append({"code": code, "why": f"amount {int(d2.sum())}/{len(ov2)} 日不符"})
                    continue
        checked += 1
        if str(us.index.max().date()) != str(cs.index.max().date()):
            last_mismatch.append((code, str(us.index.max().date()), str(cs.index.max().date())))
            bad.append({"code": code, "why": "last_date 不一致"})

    print(f"[audit] sampled={len(picks)} checked={checked} bad={len(bad)} "
          f"last_date_mismatch={len(last_mismatch)}")
    for x in bad[:10]:
        print("  BAD", x)
    for x in last_mismatch[:10]:
        print("  LAST", x)
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
