#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""无损压缩期权逐日 JSON 缓存：<day>.json -> <day>.json.gz。

默认 dry-run；--apply 逐文件校验 gzip 回读 sha256 与原文件一致后才删除原文件。
写入 `data/option_chain/cache/_compressed_index.json`，供回滚工具使用。

用法：
    python tools/compress_option_cache.py --dry-run
    python tools/compress_option_cache.py --apply --before 20260901
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench import option_core as oc  # noqa: E402

DIRS = ("eod", "czce", "shfe", "gfex", "sse")
INDEX = oc.CHAIN / "cache" / "_compressed_index.json"


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--before", default="", help="只压缩 stem < 该日期的文件（YYYYMMDD）")
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    files = []
    for d in DIRS:
        root = oc.CHAIN / "cache" / d
        if not root.exists():
            continue
        for p in sorted(root.glob("*.json")):
            if a.before and p.stem >= a.before:
                continue
            files.append(p)
            if a.limit and len(files) >= a.limit:
                break
        if a.limit and len(files) >= a.limit:
            break
    total = sum(p.stat().st_size for p in files)
    print(f"[compress] {len(files)} 个文件，{total/1048576:.1f}MB")

    idx = {}
    if INDEX.exists():
        try:
            idx = json.loads(INDEX.read_text(encoding="utf-8"))
        except Exception:
            idx = {}
    n_done = n_skip = n_err = 0
    for i, p in enumerate(files, 1):
        gz = p.with_name(p.name + ".gz")
        if gz.exists():
            n_skip += 1
            continue
        raw = p.read_bytes()
        raw_hash = sha(raw)
        packed = gzip.compress(raw, compresslevel=9)
        if sha(gzip.decompress(packed)) != raw_hash:
            n_err += 1
            print(f"  [校验失败] {p}")
            continue
        if not a.apply:
            n_done += 1
            continue
        tmp = gz.with_name(gz.name + ".tmp")
        try:
            tmp.write_bytes(packed)
            os.replace(tmp, gz)
            p.unlink()
            rel = p.relative_to(oc.CHAIN).as_posix()
            idx[rel] = {"raw_sha256": raw_hash, "gz_sha256": sha(packed),
                        "raw_bytes": len(raw)}
            n_done += 1
        except Exception as e:  # noqa: BLE001
            n_err += 1
            print(f"  [写入失败] {p}: {type(e).__name__}: {e}")
            try:
                tmp.unlink()
            except OSError:
                pass
        if i % 200 == 0:
            print(f"  进度 {i}/{len(files)}")

    if a.apply:
        INDEX.write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[compress] {'完成' if a.apply else 'dry-run'}："
          f"压缩 {n_done}，已存在跳过 {n_skip}，失败 {n_err}")
    return 1 if n_err else 0


if __name__ == "__main__":
    raise SystemExit(main())
