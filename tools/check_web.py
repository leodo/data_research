#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""前端静态门禁：日期串、空 catch、内联脚本体量、新增重复 helper。

重复 helper 用“基线允许表”而非一次清零：当前 36 组历史重复登记为 legacy，
新增同名函数即失败；后续逐步迁移到 web/lib/。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"

LEGACY_DUP = {
    "$", "applyTheme", "axisLabel", "axisLine", "bind", "bindEvents", "boot",
    "card", "cls", "cssVar", "cv", "disposeCharts", "draw", "esc", "f", "fmt",
    "groupOf", "hero", "init", "kpi", "kv", "med", "mk", "num", "pct", "poll",
    "quickNav", "render", "renderAll", "renderCharts", "roleBadge", "row",
    "signed", "spark", "splitLine", "stateColor", "tbl", "theme",
}

EMPTY_CATCH_BUDGET = 67   # 2026-11-30 基线；只允许下降


def js_files():
    return list(WEB.glob("*.js")) + list(WEB.glob("*.html"))


def main() -> int:
    bad = []
    names = {}
    empty_catch = 0
    for p in js_files():
        s = p.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"function\s+([A-Za-z_$][\w$]*)\s*\(", s):
            names.setdefault(m.group(1), set()).add(p.name)
        if "toISOString" in s:
            bad.append(f"{p.name}: toISOString 日期运算")
        empty_catch += len(re.findall(r"catch\s*\([^)]*\)\s*\{\s*\}", s))
        for m in re.finditer(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", s, re.S):
            n = m.group(1).count("\n") + 1
            if n > 400:
                bad.append(f"{p.name}: 内联脚本 {n} 行 (>400)")
    if empty_catch > EMPTY_CATCH_BUDGET:
        bad.append(f"空 catch {empty_catch} > 预算 {EMPTY_CATCH_BUDGET}")
    for k, files in names.items():
        if len(files) > 1 and k not in LEGACY_DUP:
            bad.append(f"新增重复函数 {k}: {', '.join(sorted(files))}")
    if bad:
        print("WEB CHECK FAILED")
        for b in bad:
            print("  -", b)
        return 1
    print(f"WEB CHECK OK：{len(names)} 个函数名，{len(LEGACY_DUP)} 组历史重复已登记；"
          f"空 catch {empty_catch}/{EMPTY_CATCH_BUDGET}；无 toISOString/超长内联")
    return 0


if __name__ == "__main__":
    sys.exit(main())
