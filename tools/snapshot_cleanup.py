#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""data/_snapshots 到期归档策略（默认只报告；--apply 只移入 _legacy_archive，可恢复）。

背景（2026-12-12 实测）：``tools/legacy_cleanup.py`` 只覆盖逐股缓存
（breadth_prices/crowding_amounts），**不管** ``data/_snapshots``——AGENTS 里
「迁移旧快照」那条规则此前没有对应工具。本脚本补上这一段。

规则：
  * 每个快照目录按其**内部最新 mtime** 计龄（目录里还有新文件就不算旧）；
  * 龄期 >= --days（默认 30）天才算到期；
  * ``--keep`` 可额外保护指定目录名（默认保护当前基线 P2_BASE_FINAL）；
  * ``--apply`` 需要同时给 ``--yes``，且只**移动**不删除（移入
    ``data/_legacy_archive/<时间戳>/<目录名>``，可恢复）；
  * 零网络、只读 data/，不触碰任何数值（遵循修数只准工具链）。

用法：python tools/snapshot_cleanup.py [--days 30] [--keep NAME ...] [--apply --yes]
"""
from __future__ import annotations

import argparse
import shutil
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench.paths import DATA  # noqa: E402

SNAPS = DATA / "_snapshots"
ARCHIVE = DATA / "_legacy_archive"
# 当前基线：composite_contract 的对照源，默认永不归档。
DEFAULT_KEEP = ("P2_BASE_FINAL",)


def _dir_age_days(p: Path, now: float) -> float | None:
    """目录内最新 mtime 的龄期；空目录返回 None。"""
    files = [f for f in p.rglob("*") if f.is_file()]
    if not files:
        return None
    newest = max(f.stat().st_mtime for f in files)
    return (now - newest) / 86400


def report(days: int = 30, keep=DEFAULT_KEEP, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    out = []
    if not SNAPS.exists():
        return out
    for p in sorted(d for d in SNAPS.iterdir() if d.is_dir()):
        age = _dir_age_days(p, now)
        protected = p.name in tuple(keep)
        out.append({
            "name": p.name,
            "age_days": None if age is None else round(age, 1),
            "protected": protected,
            "eligible": (age is not None) and age >= days and not protected,
            "n_files": len([f for f in p.rglob("*") if f.is_file()]),
        })
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--keep", nargs="*", default=list(DEFAULT_KEEP))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--yes", action="store_true")
    a = ap.parse_args()
    rows = report(a.days, a.keep)
    if not rows:
        print("[snapshots] data/_snapshots 不存在或为空，无需处理")
        return 0
    for r in rows:
        tag = "保护" if r["protected"] else ("到期" if r["eligible"] else "未到期")
        print(f"[snapshots] {r['name']:<22} {r['n_files']:>3} 文件 "
              f"龄期={r['age_days']} 天 -> {tag}")
    due = [r for r in rows if r["eligible"]]
    if not due:
        print(f"[snapshots] 无到期目录（阈值 {a.days} 天，保护 {', '.join(a.keep) or '无'}）")
        return 0
    total_mb = 0.0
    for r in due:
        p = SNAPS / r["name"]
        total_mb += sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1048576
    print(f"[snapshots] 到期 {len(due)} 个目录，合计 {total_mb:.1f} MB")
    if not a.apply:
        print("[snapshots] 只报告；真正移入 _legacy_archive 需 --apply --yes")
        return 0
    if not a.yes:
        print("[snapshots] 拒绝移动：缺少 --yes")
        return 1
    dest = ARCHIVE / ("snapshots-" + datetime.now().strftime("%Y%m%d-%H%M%S"))
    dest.mkdir(parents=True, exist_ok=True)
    for r in due:
        shutil.move(str(SNAPS / r["name"]), str(dest / r["name"]))
        print(f"[snapshots] 已移入 {dest.name}/{r['name']}（可恢复，非删除）")
    print(f"[snapshots] 完成：{len(due)} 个目录 -> {dest.relative_to(DATA.parent)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
