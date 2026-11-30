#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""产品/序列 canonical 快照：给重构提供“改没改坏”的对照物。

用法：
    python tools/snapshot_products.py --out data/_snapshots/W0
    python tools/snapshot_products.py --out data/_snapshots/W0 --as-of 2026-11-27
    python tools/snapshot_products.py --out data/_snapshots/W0 --only mood,index

设计：
- JSON 产物：递归剔除易变字段（generated_at/built_at/...），sort_keys 后 sha256；
  同时把 canonical JSON gzip 存一份，diff 时可做字段级对比。
- CSV 序列：解析后按日期排序，对“列名 + date + 数值(10 位有效数字)”做语义 sha256；
  raw sha256 / 行数 / 起止日作为辅助信息。语义 hash 不受换行/浮点尾数格式影响。
- 文件 > MAX_MB 的原始缓存默认只记录大小，不做 canonical（避免把 56MB 源缓存读进内存）。
"""
from __future__ import annotations

import argparse
import fnmatch
import gzip
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench.paths import DATA  # noqa: E402

PRODUCTS = (
    "mood_data",
    "index_data",
    "confirm_data",
    "factor_matrix",
    "horizon_profile",
    "confidence_data",
    "rsi_breadth",
    "daily_report",
    "cb_data",
    "futures_data",
    "option_chain",
    "own_iv",
    "vix_panel",
    "efficacy_audit",
    "composite_v2",
    "home_summary",
)

SERIES_GLOBS = (
    "mood_*.csv",
    "fear_greed_*.csv",
    "futures_net.csv",
    "factor_matrix.csv",
    "option_chain/index_*.csv",
    "futures_holdings/index.csv",
    "futures_history/index.csv",
    "cb_cache/history.csv",
    "own_iv/*.csv",
)

VOLATILE_KEYS = {
    "generated_at", "built_at", "builtAt", "created_at",
    "exported_at", "verified_at",
}

MAX_MB = 8.0
DATE_NAMES = {"date", "Date", "DATE", "日期", "ds", "trade_date", "day"}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def strip_volatile(obj):
    if isinstance(obj, dict):
        return {k: strip_volatile(v) for k, v in obj.items() if k not in VOLATILE_KEYS}
    if isinstance(obj, list):
        return [strip_volatile(x) for x in obj]
    return obj


def canonical_json(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _fmt_value(v) -> str:
    if pd.isna(v):
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return f"{float(v):.10g}"
    return str(v)


def canonical_series(path: Path, as_of: str | None = None):
    """返回 (canonical_text, meta)；无法识别日期时降级为 raw 文本。"""
    raw = path.read_bytes()
    try:
        df = pd.read_csv(path)
    except Exception as e:
        return raw.decode("utf-8", "ignore"), {
            "fallback": "raw", "error": f"{type(e).__name__}: {e}",
            "bytes": len(raw),
        }
    if df.empty:
        return "", {"rows": 0, "columns": list(df.columns), "bytes": len(raw)}

    date_col = None
    for c in df.columns:
        if str(c).strip() in DATE_NAMES:
            date_col = c
            break
    if date_col is None:
        date_col = df.columns[0]
    dt = pd.to_datetime(df[date_col], errors="coerce")
    keep = dt.notna()
    if not keep.any():
        return raw.decode("utf-8", "ignore"), {
            "fallback": "raw", "reason": "no_parseable_date",
            "columns": [str(c) for c in df.columns], "bytes": len(raw),
        }
    df = df.loc[keep].copy()
    df["__date"] = dt[keep]
    if as_of:
        df = df[df["__date"] <= pd.Timestamp(as_of)]
    df = df.sort_values("__date", kind="mergesort")
    cols = [str(c) for c in df.columns if c not in (date_col, "__date")]
    lines = [",".join(cols)]
    for _, row in df.iterrows():
        vals = [_fmt_value(row[c]) for c in df.columns if str(c) not in (date_col, "__date")]
        lines.append(row["__date"].strftime("%Y-%m-%d") + "," + ",".join(vals))
    body = "\n".join(lines)
    return body, {
        "rows": int(len(df)),
        "start": str(df["__date"].min().date()) if len(df) else None,
        "end": str(df["__date"].max().date()) if len(df) else None,
        "columns": cols,
        "date_col": str(date_col),
        "bytes": len(raw),
    }


def _write_gz(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wb", compresslevel=9) as f:
        f.write(data)


def build_snapshot(out_dir: Path, as_of: str | None = None,
                   only: tuple[str, ...] = ()) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    index = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "as_of": as_of,
        "data_dir": str(DATA),
        "products": {},
        "series": {},
    }

    for key in PRODUCTS:
        if only and not any(fnmatch.fnmatch(key, pat) for pat in only):
            continue
        p = DATA / f"{key}.json"
        rec = {"path": p.name}
        if not p.exists():
            rec["missing"] = True
            index["products"][key] = rec
            continue
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
            canon = canonical_json(strip_volatile(obj))
        except Exception as e:
            rec.update(missing=False, error=f"{type(e).__name__}: {e}",
                       bytes=p.stat().st_size)
            index["products"][key] = rec
            continue
        rec.update(sha256=sha256_bytes(canon), bytes=p.stat().st_size,
                   canonical_bytes=len(canon))
        _write_gz(out_dir / "canonical" / f"{key}.json.gz", canon)
        index["products"][key] = rec

    for pattern in SERIES_GLOBS:
        for p in sorted(DATA.glob(pattern)):
            rel = p.relative_to(DATA).as_posix()
            key = rel[:-4] if rel.endswith(".csv") else rel
            if only and not any(fnmatch.fnmatch(key, pat) for pat in only):
                continue
            size = p.stat().st_size
            rec = {"path": rel, "bytes": size}
            if size > MAX_MB * 1024 * 1024:
                rec.update(skipped=f">{MAX_MB:g}MB")
                index["series"][key] = rec
                continue
            body, meta = canonical_series(p, as_of=as_of)
            canon = body.encode("utf-8")
            rec.update(meta)
            rec["sha256"] = sha256_bytes(canon)
            rec["raw_sha256"] = sha256_bytes(p.read_bytes())
            rec["canonical_bytes"] = len(canon)
            safe = key.replace("/", "__")
            _write_gz(out_dir / "canonical" / f"{safe}.csv.gz", canon)
            index["series"][key] = rec

    (out_dir / "index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=1, sort_keys=True),
        encoding="utf-8")
    return index


def main() -> int:
    ap = argparse.ArgumentParser(description="生成产品/序列 canonical 快照")
    ap.add_argument("--out", required=True, help="快照输出目录（建议 data/_snapshots/<name>）")
    ap.add_argument("--as-of", default=None, help="CSV 只截断到该日期（YYYY-MM-DD）")
    ap.add_argument("--only", default="", help="逗号分隔的 key/glob，只快照匹配项")
    a = ap.parse_args()
    only = tuple(x.strip() for x in a.only.split(",") if x.strip())
    idx = build_snapshot(Path(a.out), as_of=a.as_of, only=only)
    print(f"[snapshot] products={len(idx['products'])} series={len(idx['series'])} -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
