#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把旧索引格式的序列 CSV 迁移为统一 date 列格式（只改布局，不改数值）。

默认 dry-run；--apply 时先备份 `<name>.bak`，写回后逐值校验一致。

用法：
    python tools/migrate_series_format.py data/mood_turnover_rate.csv turnover_rate
    python tools/migrate_series_format.py data/mood_turnover_rate.csv turnover_rate --apply
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench import core  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("value_col")
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    p = Path(a.path)
    if not p.is_absolute():
        p = ROOT / p
    s = core.read_series(p, a.value_col)
    print(f"[migrate] {p}: {len(s)} 行 {s.index.min().date()} ~ {s.index.max().date()}")
    if not a.apply:
        print("[migrate] dry-run；加 --apply 执行")
        return 0
    bak = p.with_name(p.name + ".bak")
    shutil.copy2(p, bak)
    core.write_series(p, s, value_col=a.value_col)
    back = core.read_series(p, a.value_col)
    diff = (back - s).abs().max()
    scale = max(1.0, float(s.abs().max()))
    ok = diff <= 1e-12 * scale
    print(f"[migrate] 已写入，备份 {bak.name}，逐值最大差 {diff}（容差 {1e-12*scale:.3g}）")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
