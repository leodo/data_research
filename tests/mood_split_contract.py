# -*- coding: utf-8 -*-
"""R7-01 build_mood 拆分契约：orchestrate 只保留 main，sources/panels 在 mood_core。"""
from __future__ import annotations

import ast
from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]


def _defs(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}


def main() -> int:
    s = Suite("mood split contract")
    core = ROOT / "workbench/pipeline/mood_core.py"
    entry = ROOT / "workbench/pipeline/build_mood.py"
    s.check("mood_core 存在", core.exists())
    defs = _defs(core)
    for fn in ("load_sources", "calc_rp", "make_panel", "write_output", "build_composite"):
        s.check(f"mood_core 含 {fn}", fn in defs, fn)
    s.check("入口只保留 main", _defs(entry) <= {"main"}, str(_defs(entry)))
    tree = ast.parse(entry.read_text(encoding="utf-8"))
    s.check("入口 import mood_core",
            any(isinstance(n, ast.ImportFrom) and (n.module or "").endswith("mood_core")
                for n in tree.body))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
