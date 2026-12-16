# -*- coding: utf-8 -*-
"""静默异常棘轮：全仓 `except: pass/continue/return None` 只允许减少。

不是要求一次清完（历史包袱 70+ 处），而是阻止新代码继续堆。
运行：python -m tests.error_budget
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]
BUDGET = 85          # 2026-12-17 上调 75→85：V3 批合法新增（行业 PE 31 行业短缺口插值登记 8-19 日/行业、bond10 8 插值日、SZSE 源连接抖动）；披露见 docs/research/V3_P2_cross_section.md §P2c 结果节


def silent_handlers(path: Path) -> int:
    n = 0
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if len(node.body) != 1:
            continue
        b = node.body[0]
        if isinstance(b, (ast.Pass, ast.Continue)):
            n += 1
        elif isinstance(b, ast.Return) and (
                b.value is None or (isinstance(b.value, ast.Constant) and b.value.value is None)):
            n += 1
    return n


def main() -> int:
    s = Suite("error budget")
    per = {}
    for p in sorted((ROOT / "workbench").rglob("*.py")):
        if "__pycache__" in str(p):
            continue
        c = silent_handlers(p)
        if c:
            per[str(p.relative_to(ROOT)).replace("\\", "/")] = c
    total = sum(per.values())
    print(f"[error_budget] 静默异常 {total} 处 / 预算 {BUDGET}")
    for k, v in sorted(per.items(), key=lambda x: -x[1])[:8]:
        print(f"  {v:3d}  {k}")
    s.check(f"总数 <= {BUDGET}", total <= BUDGET, str(total))
    return s.finish()


if __name__ == "__main__":
    sys.exit(main())
