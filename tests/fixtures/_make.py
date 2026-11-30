#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成 tests/fixtures 下的最小合成数据（确定性、无网络、无时间戳）。

用途：给 CI 提供一套“不碰生产 data/、不需要 akshare”的夹具，供
contract/offline-pipeline 测试使用。产物入库，测试只读。

重新生成：
    python tests/fixtures/_make.py
"""
from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
N_DAYS = 120
START = date(2025, 1, 2)
SEED = 20261130


def business_days(n: int) -> list[date]:
    out, d = [], START
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def fmt(x: float, nd: int = 6) -> str:
    return f"{x:.{nd}f}".rstrip("0").rstrip(".")


def write_csv(path: Path, rows: list[list[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(",".join(r) + "\n")


def build_stocks(days: list[date]) -> None:
    out = HERE / "stocks"
    for i, code in enumerate(("000001", "000002", "000003")):
        rng = random.Random(SEED + i)
        px = 10.0 + i * 5
        rows = [["date", "close", "amount", "volume"]]
        for d in days:
            px *= 1.0 + rng.uniform(-0.02, 0.02)
            amount = rng.uniform(1e8, 5e8)
            volume = amount / px / 100.0
            rows.append([d.isoformat(), fmt(px, 4), fmt(amount, 2), fmt(volume, 2)])
        write_csv(out / f"{code}.csv", rows)


def build_series(days: list[date]) -> None:
    rng = random.Random(SEED + 10)
    hs, rows = 3500.0, [["date", "hs300"]]
    for d in days:
        hs *= 1.0 + rng.uniform(-0.015, 0.015)
        rows.append([d.isoformat(), fmt(hs, 4)])
    write_csv(HERE / "series" / "mood_hs300.csv", rows)

    rows = [["date", "pct_above_ma200", "pct_above_ma60", "pct_above_ma30",
             "n_stocks", "n_above"]]
    for d in days:
        p200 = rng.uniform(20, 80)
        rows.append([d.isoformat(), fmt(p200, 4), fmt(min(100, p200 + 5), 4),
                     fmt(min(100, p200 + 10), 4), "3", str(int(p200 / 100 * 3))])
    write_csv(HERE / "series" / "mood_breadth.csv", rows)

    rows = [["date", "turnover_rate"]]
    for d in days:
        rows.append([d.isoformat(), fmt(rng.uniform(0.5, 3.0), 6)])
    write_csv(HERE / "series" / "mood_turnover_rate.csv", rows)


def build_products(days: list[date]) -> None:
    out = HERE / "products"
    out.mkdir(parents=True, exist_ok=True)
    last = days[-1].isoformat()

    mood = {
        "data_date": last,
        "composite": 55.0,
        "panels": {
            "rp": {
                "name": "风险溢价",
                "reverse": False,
                "history": [
                    {"date": d.isoformat(), "value": 2.0 + i * 0.01, "pct": 50.0 + i * 0.1}
                    for i, d in enumerate(days[-20:])
                ],
            }
        },
        "order": ["rp"],
    }
    (out / "mood_data.json").write_text(
        json.dumps(mood, ensure_ascii=False, sort_keys=True, indent=1) + "\n",
        encoding="utf-8")

    index = {"indices": {"market": {"date": last, "value": 50.0}}}
    (out / "index_data.json").write_text(
        json.dumps(index, ensure_ascii=False, sort_keys=True, indent=1) + "\n",
        encoding="utf-8")

    confirm = {"data_date": last, "cards": []}
    (out / "confirm_data.json").write_text(
        json.dumps(confirm, ensure_ascii=False, sort_keys=True, indent=1) + "\n",
        encoding="utf-8")


def main() -> int:
    days = business_days(N_DAYS)
    build_stocks(days)
    build_series(days)
    build_products(days)
    print(f"[fixtures] {N_DAYS} 交易日 {days[0]} ~ {days[-1]} -> {HERE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
