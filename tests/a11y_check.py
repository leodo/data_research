# -*- coding: utf-8 -*-
"""R6-02 关键可访问性：skip link/main、图表 aria、表头键盘、对比度变量。

运行：python -m tests.a11y_check
"""
from __future__ import annotations

import re
from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]
# 2026-12-18 agent-6 审查：原只覆盖 10 页，sector/storage/refresh 空过；补全 13 页。
PAGES = ("index", "indicators", "mood", "daily", "review", "vix", "option",
         "futures", "us", "cb", "sector", "refresh", "storage")


def main() -> int:
    s = Suite("a11y check")
    for name in PAGES:
        txt = (ROOT / "web" / f"{name}.html").read_text(encoding="utf-8")
        s.check(f"{name} skip link", 'class="skip-link"' in txt and 'href="#main"' in txt, name)
        s.check(f"{name} main role", 'role="main"' in txt and 'tabindex="-1"' in txt, name)
        s.check(f"{name} main 地标唯一（无嵌套双 main）", txt.count("<main") <= 1
                and txt.count('id="main"') + txt.count('role="main"') >= 1, name)
        # thead 列数与空态 colspan 对账（agent-6：sector 曾 colspan=6 对 10 列表头）
        for tm in re.finditer(r"<thead><tr>(.*?)</tr></thead>", txt, re.S):
            n_th = tm.group(1).count("<th")
            after = txt[tm.end():tm.end() + 400]
            cm = re.search(r'<td colspan="(\d+)" class="empty"', after)
            if cm:
                s.check(f"{name} 空态 colspan={cm.group(1)} 与表头 {n_th} 列一致",
                        int(cm.group(1)) == n_th, f"thead th={n_th}")
    css = (ROOT / "web/app.css").read_text(encoding="utf-8")
    s.check("浅色三级文字对比度变量", "--text-3:#5f6672" in css
            and "--chart-axis-label:#5f6672" in css)
    s.check("skip link 样式", ".skip-link" in css)
    js = (ROOT / "web/app.js").read_text(encoding="utf-8")
    s.check("图表 aria", "aria-label" in js and "role\", \"img" in js)
    s.check("表头键盘排序", "aria-sort" in js and "keydown" in js and "th.click" in js)
    s.check("modal dialog", "aria-modal" in js and "role\", \"dialog" in js)
    s.check("动态观察器在 body 后启动", "document.addEventListener(\"DOMContentLoaded\"" in js
            and "function watch()" in js)
    s.check("US 可见时区", "美东 ET" in (ROOT / "web/us.js").read_text(encoding="utf-8"))
    mood = (ROOT / "web/mood.js").read_text(encoding="utf-8")
    s.check("mood 详读默认折叠", mood.count('detail-box collapsed') >= 2,
            str(mood.count('detail-box collapsed')))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
