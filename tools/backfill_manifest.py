#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""为 REGISTRY 中缺失出处的序列回填 manifest 条目（backfilled=true）。

默认 dry-run，只打印计划；`--apply` 才写入。回填的 collected_at 取文件 mtime，
commit 记 "unknown"，并显式标 backfilled=true —— 这表示“非原始采集时间”，
不是伪造采集记录。

用法：
    python tools/backfill_manifest.py
    python tools/backfill_manifest.py --apply
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench import core, verify  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="回填缺失 manifest 出处")
    ap.add_argument("--apply", action="store_true", help="实际写入（默认只打印）")
    a = ap.parse_args()

    entries = core._read_manifest()
    if entries is None:
        print("[backfill] manifest 文件损坏，拒绝基于空表回填；请先备份并人工修复")
        return 2
    registry = {e["key"]: e for e in verify.REGISTRY}
    missing = [k for k in registry if k not in entries]
    print(f"[backfill] REGISTRY {len(registry)} 条，已有 {len(entries)} 条，缺 {len(missing)} 条")
    if not missing:
        print("[backfill] 无缺失，无需回填")
        return 0

    planned, skipped = [], []
    for key in missing:
        e = registry[key]
        p = core.DATA / e["file"]
        if not p.exists():
            skipped.append((key, str(e["file"])))
            continue
        mtime = datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")
        planned.append((key, e, mtime))

    for key, e, mtime in planned:
        print(f"  {'写入' if a.apply else '计划'} {key:<20} {e['file']:<40} mtime={mtime}")
    for key, f in skipped:
        print(f"  [跳过] {key:<20} 文件不存在：{f}")

    if not a.apply:
        print(f"[backfill] dry-run：将回填 {len(planned)} 条；加 --apply 执行")
        return 0

    for key, e, mtime in planned:
        core.stamp_collected(
            key, source=e.get("source", "unknown"),
            collector=f"{e.get('step', '?')}（backfilled，非原始采集）",
            freq=e.get("freq", "D"), start=e.get("start"),
            collected_at=mtime, commit="unknown",
            backfilled=True, backfilled_from="file mtime",
        )
    entries = core._read_manifest()
    covered = sum(1 for k in registry if k in entries)
    print(f"[backfill] 完成：REGISTRY 覆盖 {covered}/{len(registry)}，"
          f"manifest 共 {len(entries)} 条")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
