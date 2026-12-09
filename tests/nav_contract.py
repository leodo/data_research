# -*- coding: utf-8 -*-
"""R6-01 导航单一来源：11 页都加载 nav.js；nav.js 含全部栏目且 option 在列。

运行：python -m tests.nav_contract
"""
from __future__ import annotations

from pathlib import Path

from tests._harness import Suite

WEB = Path(__file__).resolve().parents[1] / "web"
PAGES = ("index", "refresh", "indicators", "mood", "daily", "review", "vix", "option", "futures", "us", "cb")


def main() -> int:
    s = Suite("nav contract")
    nav = (WEB / "nav.js").read_text(encoding="utf-8")
    for name in PAGES:
        p = WEB / f"{name}.html"
        txt = p.read_text(encoding="utf-8")
        s.check(f"{name} 加载 nav.js", '<script src="nav.js"></script>' in txt, name)
        s.check(f"{name} 有 sidebar", 'class="sidebar"' in txt, name)
    for href in ("index.html", "refresh.html", "indicators.html", "mood.html", "daily.html",
                 "review.html", "vix.html", "option.html", "futures.html", "us.html", "cb.html"):
        s.check(f"nav 含 {href}", f'"{href}"' in nav, href)
    s.check("nav 顺序：市场数据在工具指标前，工具指标在期权前",
            nav.find('"futures.html"') < nav.find('"indicators.html"') < nav.find('"option.html"'))
    s.check("nav 只声明一次", nav.count("var NAV =") == 1)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
