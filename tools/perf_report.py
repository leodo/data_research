#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""R7-05 性能/体积基线：只读测量，不写任何 data。"""
from __future__ import annotations

import gzip
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench.paths import DATA  # noqa: E402


def timed(fn):
    t = time.perf_counter()
    v = fn()
    return round((time.perf_counter() - t) * 1000, 1), v


def main() -> int:
    out = {}
    for name in ("mood_data.js", "mood_summary.js", "option_chain.js", "option_summary.js",
                 "option_chain/cache/history.csv"):
        p = DATA / name
        if p.exists():
            b = p.read_bytes()
            out[name] = {"bytes": len(b), "gzip": len(gzip.compress(b, 6))}
    hs = DATA / "mood_hs300.csv"
    if hs.exists():
        from workbench import core
        import pandas as pd
        s = pd.read_csv(hs, index_col=0, parse_dates=True).iloc[:, 0]
        ms, _ = timed(lambda: core.pct_rank(s))
        out["pct_rank_ms"] = {"rows": len(s), "ms": ms}
    for name in ("mood_summary.js", "option_summary.js"):
        p = DATA / name
        if p.exists():
            ms, _ = timed(lambda: json.loads(p.read_text(encoding="utf-8").split("=", 1)[1].rstrip(";")))
            out[f"json_{name}_ms"] = ms
    for key, path in (("breadth_prices", DATA / "breadth_prices"),
                      ("option_chain_cache", DATA / "option_chain"),
                      ("own_iv_cache", DATA / "own_iv"),
                      ("us_dark_cache", DATA / "us_dark"),
                      ("futures_history", DATA / "futures_history")):
        if path.exists():
            files = [p for p in path.rglob("*") if p.is_file()]
            out[key] = {"files": len(files), "bytes": sum(p.stat().st_size for p in files)}
    fh = DATA / "futures_history"
    if fh.exists():
        out["futures_snapshots"] = len(list(fh.glob("*.json")))
    mood = DATA / "mood_data.js"
    if mood.exists():
        def _dump():
            obj = json.loads(mood.read_text(encoding="utf-8").split("=", 1)[1].rstrip(";"))
            return len(json.dumps(obj, ensure_ascii=False))
        ms, n = timed(_dump)
        out["mood_full_json_dump_ms"] = {"ms": ms, "chars": n}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
