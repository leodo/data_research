# -*- coding: utf-8 -*-
"""R6-02 关键可访问性：skip link/main、图表 aria、表头键盘、对比度变量。

运行：python -m tests.a11y_check
"""
from __future__ import annotations

from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]
PAGES = ("index", "indicators", "mood", "daily", "vix", "option", "futures", "us", "cb")


def main() -> int:
    s = Suite("a11y check")
    for name in PAGES:
        txt = (ROOT / "web" / f"{name}.html").read_text(encoding="utf-8")
        s.check(f"{name} skip link", 'class="skip-link"' in txt and 'href="#app"' in txt, name)
        s.check(f"{name} main role", 'role="main"' in txt, name)
    css = (ROOT / "web/app.css").read_text(encoding="utf-8")
    s.check("浅色三级文字对比度变量", "--text-3:#6b7280" in css)
    s.check("skip link 样式", ".skip-link" in css)
    js = (ROOT / "web/app.js").read_text(encoding="utf-8")
    s.check("图表 aria", "aria-label" in js and "role\", \"img" in js)
    s.check("表头键盘排序", "aria-sort" in js and "keydown" in js and "th.click" in js)
    s.check("modal dialog", "aria-modal" in js and "role\", \"dialog" in js)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
