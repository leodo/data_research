# -*- coding: utf-8 -*-
"""data/ 卫生：不允许脚本/字节码混入产物目录；迁移备份单独计数。

运行：python -m tests.hygiene_check
"""
from __future__ import annotations

from pathlib import Path

from tests._harness import Suite

DATA = Path(__file__).resolve().parents[1] / "data"


def main() -> int:
    s = Suite("hygiene check")
    py = [p for p in DATA.rglob("*.py")]
    pyc = [p for p in DATA.rglob("*.pyc")] + [p for p in DATA.rglob("__pycache__")]
    bak = [p for p in DATA.rglob("*.bak")]
    s.check("data 无 .py 脚本", not py, str([str(p) for p in py[:3]]))
    s.check("data 无字节码/__pycache__", not pyc, str([str(p) for p in pyc[:3]]))
    # 迁移备份允许临时存在，但必须可枚举，不能混成常规数据
    s.check("迁移备份可枚举（≤20）", len(bak) <= 20, f"{len(bak)} 个")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
