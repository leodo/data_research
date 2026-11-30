#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""回滚期权缓存压缩：按 _compressed_index.json 把 .json.gz 解压回 .json。

用法：python tools/uncompress_option_cache.py --apply
"""
from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench import option_core as oc  # noqa: E402

INDEX = oc.CHAIN / "cache" / "_compressed_index.json"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args()
    if not INDEX.exists():
        print("[uncompress] 无压缩索引，跳过")
        return 0
    idx = json.loads(INDEX.read_text(encoding="utf-8"))
    n = 0
    for rel in sorted(idx):
        gz = oc.CHAIN / (rel + ".gz")
        raw = oc.CHAIN / rel
        if not gz.exists():
            continue
        data = gzip.decompress(gz.read_bytes())
        if a.apply:
            raw.write_bytes(data)
            gz.unlink()
        n += 1
    if a.apply:
        INDEX.unlink()
    print(f"[uncompress] {'完成' if a.apply else 'dry-run'}：{n} 个文件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
