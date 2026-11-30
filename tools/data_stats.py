#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""data/ 规模统计：文件数/体积，按一级目录排序。文档引用此输出，避免写死数字。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def main() -> int:
    total_n = total_b = 0
    rows = []
    for p in sorted(DATA.iterdir()):
        if p.is_dir():
            files = [x for x in p.rglob("*") if x.is_file()]
        else:
            files = [p]
        n = len(files)
        b = sum(x.stat().st_size for x in files)
        rows.append((p.name, n, b))
        total_n += n
        total_b += b
    for name, n, b in sorted(rows, key=lambda x: -x[2]):
        print(f"{name:<24} {n:>7} files {b/1048576:>9.1f} MB")
    print(f"{'TOTAL':<24} {total_n:>7} files {total_b/1048576:>9.1f} MB")
    print("-- 分类 --")
    for label, pattern in (("legacy 迁移备份", "*.bak"), ("logs", "*.log"),
                           ("stderr", "*.err"), ("截图", "*.png")):
        fs = [p for p in DATA.rglob(pattern) if p.is_file()]
        print(f"{label:<24} {len(fs):>7} files "
              f"{sum(p.stat().st_size for p in fs)/1048576:>9.1f} MB")
    for sub in ("_backup", "_quarantine", "_runs"):
        p = DATA / sub
        fs = [x for x in p.rglob("*") if x.is_file()] if p.exists() else []
        print(f"{sub:<24} {len(fs):>7} files "
              f"{sum(x.stat().st_size for x in fs)/1048576:>9.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
