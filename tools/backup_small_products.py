#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""备份 <10MB 页面产物到 data/_backup/<YYYYMMDD>/，保留最近 N 天。

用法：python tools/backup_small_products.py [--keep 7] [--max-mb 10]
"""
from __future__ import annotations

import argparse
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench.products import PRODUCTS  # noqa: E402


def backup(data_dir: Path, out_root: Path, max_mb: float = 10.0,
           keep: int = 7) -> list[str]:
    stamp = datetime.now().strftime("%Y%m%d")
    dst = out_root / stamp
    dst.mkdir(parents=True, exist_ok=True)
    copied = []
    for p in PRODUCTS:
        src = data_dir / p.file
        if not src.exists() or src.stat().st_size > max_mb * 1024 * 1024:
            continue
        shutil.copy2(src, dst / src.name)
        copied.append(src.name)
    dirs = sorted([d for d in out_root.iterdir() if d.is_dir() and d.name.isdigit()])
    for d in dirs[:-keep] if keep > 0 else []:
        shutil.rmtree(d, ignore_errors=True)
    return copied


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", type=int, default=7)
    ap.add_argument("--max-mb", type=float, default=10.0)
    a = ap.parse_args()
    root = Path(__file__).resolve().parents[1] / "data"
    copied = backup(root, root / "_backup", max_mb=a.max_mb, keep=a.keep)
    print(f"[backup] {date.today()} 复制 {len(copied)} 个 <{a.max_mb}MB 产物 -> data/_backup")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
