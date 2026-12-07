# -*- coding: utf-8 -*-
"""R1-04 页面发布门禁：pipeline 不得直接写 data/<page>.json/.js。

允许：write_json_js / atomic_write_text / 非页面中间产物。
运行：python -m tests.page_publish_gate
"""
from __future__ import annotations

import ast
from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]
PIPELINE = ROOT / "workbench" / "pipeline"
PAGE_NAMES = (
    "mood_data", "cb_data", "index_data", "confirm_data", "confidence_data",
    "rsi_breadth", "horizon_profile", "daily_report", "futures_data",
    "option_chain", "own_iv", "vix_panel", "factor_matrix", "efficacy_audit",
    "home_summary", "composite_v2", "cn_stress", "review_data",
)


def _page_target(expr: str) -> str | None:
    s = expr.replace(" ", "")
    for name in PAGE_NAMES:
        if f"{name}.json" in s or f"{name}.js" in s:
            return name
    return None


def scan(path: Path) -> list[str]:
    bad = []
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        fname = fn.attr if isinstance(fn, ast.Attribute) else (
            fn.id if isinstance(fn, ast.Name) else "")
        if fname == "write_text":
            target = ast.unparse(fn.value) if isinstance(fn, ast.Attribute) else ""
            page = _page_target(target)
            if page:
                bad.append(f"{path.name}:{node.lineno} write_text -> {page}")
        elif fname == "open":
            mode = ""
            if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                mode = str(node.args[1].value)
            if "w" not in mode:
                continue
            target = ast.unparse(node.args[0]) if node.args else ""
            page = _page_target(target)
            if page:
                bad.append(f"{path.name}:{node.lineno} open(w) -> {page}")
    return bad


def main() -> int:
    s = Suite("page publish gate")
    files = sorted(PIPELINE.glob("*.py")) + [ROOT / "research" / "build_composite_v2.py"]
    bad = []
    for p in files:
        if p.exists():
            bad += scan(p)
    s.check(f"{len(files)} 个构建器无直接页面写", not bad, "; ".join(bad[:8]))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
