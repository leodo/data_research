# -*- coding: utf-8 -*-
"""R6-01 导航单一来源：web/ 下所有页面都加载 nav.js + app.js；nav.js 栏目与页面一一对应。

app.js 负责注入统一横向顶栏（.topnav），漏引会让该页比其他页少一整条导航。
运行：python -m tests.nav_contract
"""
from __future__ import annotations

import re
from pathlib import Path

from tests._harness import Suite

WEB = Path(__file__).resolve().parents[1] / "web"
PAGES = tuple(sorted(p.stem for p in WEB.glob("*.html")))


def main() -> int:
    s = Suite("nav contract")
    nav = (WEB / "nav.js").read_text(encoding="utf-8")
    for name in PAGES:
        txt = (WEB / f"{name}.html").read_text(encoding="utf-8")
        s.check(f"{name} 加载 nav.js", '<script src="nav.js"></script>' in txt, name)
        s.check(f"{name} 加载 app.js（统一顶栏）", '<script src="app.js"></script>' in txt, name)
        s.check(f"{name} 有 sidebar", 'class="sidebar"' in txt, name)
    hrefs = set(re.findall(r'\["([^"\]]+\.html)"', nav))
    s.check("nav 解析到栏目", len(hrefs) >= 10, str(sorted(hrefs)))
    for href in sorted(hrefs):
        s.check(f"nav 目标存在 {href}", (WEB / href).exists(), href)
    for name in PAGES:
        s.check(f"nav 覆盖页面 {name}.html", f"{name}.html" in hrefs, name)
    # 静态侧栏兜底对账（agent-6 审查 2026-12-18：无 JS 用户曾看到大面积漂移的旧导航，
    # sector 缺于 11/13 页、refresh 缺于 11/13、storage 缺于 12/13）。
    # 唯一来源 nav.js NAV；静态侧栏由 tools/sync_nav_aside.py 重生成，此处逐页对账。
    nav_flat = re.findall(
        r'\["([^"]+)",\s*"[^"]+",\s*"[^"]+"(?:,\s*"[^"]+")?\]', nav)
    aside_re = re.compile(r'<aside class="sidebar">.*?</aside>', re.S)
    for name in PAGES:
        txt = (WEB / f"{name}.html").read_text(encoding="utf-8")
        m = aside_re.search(txt)
        s.check(f"{name} 静态侧栏存在", m is not None, name)
        if m:
            static = re.findall(r'href="([^"]+)"', m.group(0))
            s.check(f"{name} 静态侧栏与 nav.js NAV 逐项一致（顺序+集合）",
                    static == nav_flat, f"{static} != {nav_flat}")
    s.check("nav 顺序：市场数据在工具指标前，工具指标在期权前",
            nav.find('"futures.html"') < nav.find('"indicators.html"') < nav.find('"option.html"'))
    s.check("nav 只声明一次", nav.count("var NAV =") == 1)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
