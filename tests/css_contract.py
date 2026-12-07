# -*- coding: utf-8 -*-
"""R6-03 公共 layout/nav 单份：页面不再重复 nav 规则；内联样式预算。

运行：python -m tests.css_contract
"""
from __future__ import annotations

import re
from pathlib import Path

from tests._harness import Suite

WEB = Path(__file__).resolve().parents[1] / "web"
BUDGET = 90 * 1024


def main() -> int:
    s = Suite("css contract")
    css = (WEB / "app.css").read_text(encoding="utf-8")
    for sel in (".logo{", ".nav-group{", ".nav-title{", ".nav-item{", ".nav-item.active{",
                ".layout{", ".sidebar{", ".main{", ".topbar{", "body{", "a{"):
        s.check(f"app.css 含 {sel}", sel in css, sel)
    total = 0
    for p in sorted(WEB.glob("*.html")):
        txt = p.read_text(encoding="utf-8")
        total += sum(len(x.encode()) for x in re.findall(r"<style>(.*?)</style>", txt, re.S))
        s.check(f"{p.name} 无 nav/layout 重复规则",
                not re.search(r"^\s*(\.nav-item\{|\.nav-title\{|\.logo\{|\.layout\{|"
                              r"\.sidebar\{|\.main\{|\.topbar\{|body\{|a\{)", txt, re.M))
    s.check("内联样式 ≤90KB", total <= BUDGET, f"{total/1024:.1f}KB")
    s.check("app.css 注释为 11 页", "11 页共用" in css)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
