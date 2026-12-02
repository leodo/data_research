# -*- coding: utf-8 -*-
"""研究用：补齐 CFFEX 日行情 quote CSV（2022-07 ~ 2024-11 缺失段）。

只写 research/_cffex_quotes/（研究复现用，不进 data/ 受治理缓存）；
请求复用 workbench.pipeline.build_futures._http_get（core.throttle ≥0.35s）。
"""
from __future__ import annotations

import json
import io
from pathlib import Path
from datetime import datetime

import pandas as pd

from workbench.core import trade_dates
from workbench.pipeline import build_futures as bf

OUT = Path(__file__).with_name("_cffex_quotes")
OUT.mkdir(exist_ok=True)
IDX = OUT / "index.json"

START, END = "20220701", "20241108"


def main():
    cal = trade_dates(START, END)
    have = {p.stem for p in OUT.glob("*.csv")}
    todo = [d for d in cal if d not in have]
    print(f"calendar {len(cal)} days, have {len(have)}, todo {len(todo)}", flush=True)
    stats = {"ok": 0, "empty": 0, "fail": []}
    for i, ds in enumerate(todo, 1):
        raw = bf._http_get(bf.QUOTE_URL.format(ym=ds[:6], dd=ds[6:], ds=ds))
        if not raw:
            stats["fail"].append(ds)
            continue
        try:
            df = bf.parse_quote_csv(raw, ds)
        except Exception as e:  # noqa: BLE001
            stats["fail"].append(ds)
            print(f"{ds} parse err {type(e).__name__}: {e}", flush=True)
            continue
        if df.empty:
            stats["empty"] += 1
            continue
        df.to_csv(OUT / f"{ds}.csv", index=False, encoding="utf-8")
        stats["ok"] += 1
        if i % 50 == 0 or i == len(todo):
            print(f"  {i}/{len(todo)} ok={stats['ok']} empty={stats['empty']} "
                  f"fail={len(stats['fail'])}", flush=True)
    stats["updated"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    stats["start"], stats["end"] = START, END
    IDX.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    print("done", stats["ok"], "fail", len(stats["fail"]), flush=True)


if __name__ == "__main__":
    main()
