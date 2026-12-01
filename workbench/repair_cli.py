# -*- coding: utf-8 -*-
"""repair CLI：唯一允许 import entry 的薄壳，避免 repair 核心反向依赖 entry。"""
from __future__ import annotations

import argparse

import workbench.entry.start_site as ss
from workbench.repair import exit_code, run_repair


def main() -> int:
    ap = argparse.ArgumentParser(description="数据修复（设计见 docs/VERIFY_REPAIR_DESIGN.md）")
    ap.add_argument("--deep", action="store_true", help="隔离全部注册源缓存并全量重采")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，零写入")
    ap.add_argument("--sample", type=int, default=10, help="L3 抽样日数")
    ap.add_argument("--per-stock", type=int, default=20, help="逐股目录抽样只数")
    a = ap.parse_args()
    out = run_repair(deep=a.deep, dry_run=a.dry_run, sample=a.sample, per_stock=a.per_stock,
                     steps=ss.STEPS, run_steps_fn=ss.run_steps)
    if a.dry_run:
        return 0
    return exit_code(out)


if __name__ == "__main__":
    raise SystemExit(main())
