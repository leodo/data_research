# -*- coding: utf-8 -*-
"""从 web/nav.js 的 NAV 唯一来源重生成全部页面的静态侧栏兜底。

nav.js 客户端渲染是唯一来源；HTML 静态侧栏只作无 JS 兜底，但历史上大面积漂移
（sector 缺于 11/13 页、refresh 缺于 11/13、storage 缺于 12/13，agent-6 审查 2026-12-18）。
本工具按 NAV 分组/顺序/图标/徽标逐字生成，替换各页 <aside class="sidebar">…</aside>，
保留原 logo 标记。幂等可重跑。运行：python tools/sync_nav_aside.py [--apply]
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[1] / "web"
NAV_SRC = WEB / "nav.js"
ASIDE_RE = re.compile(r'<aside class="sidebar">.*?</aside>', re.S)
GROUP_RE = re.compile(r'title:\s*"([^"]+)",\s*items:\s*\[(.*?)\]\s*\}', re.S)
ITEM_RE = re.compile(r'\["([^"]+)",\s*"([^"]+)",\s*"([^"]+)"(?:,\s*"([^"]+)")?\]')


def parse_nav(nav_text: str):
    block = nav_text[nav_text.find("var NAV ="):]
    block = block[:block.find("];")]
    groups = []
    for title, items_src in GROUP_RE.findall(block):
        items = [(m[0], m[1], m[2], m[3]) for m in ITEM_RE.findall(items_src)]
        groups.append((title, items))
    return groups


def build_aside(groups, logo_html: str, current: str) -> str:
    out = ['<aside class="sidebar">', f"    {logo_html}"]
    for title, items in groups:
        out.append(f'    <div class="nav-group"><div class="nav-title">{title}</div>')
        for href, ico, label, tag in items:
            cls = "nav-item active" if href == current else "nav-item"
            tag_html = f'<span class="nav-tag">{tag}</span>' if tag else ""
            out.append(f'      <a class="{cls}" href="{href}">'
                       f'<span class="ico">{ico}</span> {label}{tag_html}</a>')
        out.append("    </div>")
    out.append("</aside>")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true", help="缺省只打印差异")
    a = ap.parse_args()
    groups = parse_nav(NAV_SRC.read_text(encoding="utf-8"))
    flat = [i[0] for _, items in groups for i in items]
    print(f"NAV: {len(groups)} 组 {len(flat)} 项: {flat}")
    for page in sorted(WEB.glob("*.html")):
        txt = page.read_text(encoding="utf-8")
        m = ASIDE_RE.search(txt)
        if not m:
            print(f"  !! {page.name} 无 aside.sidebar，跳过")
            continue
        logo_m = re.search(r'<div class="logo">.*?</div>', m.group(0), re.S)
        logo = logo_m.group(0) if logo_m else '<div class="logo">投研工作台</div>'
        current = page.stem
        new = build_aside(groups, logo, current)
        static_hrefs = re.findall(r'href="([^"]+)"', m.group(0))
        if static_hrefs != flat:
            print(f"  ~ {page.name}: 静态侧栏漂移 {static_hrefs} -> {flat}")
            if a.apply:
                page.write_text(txt.replace(m.group(0), new), encoding="utf-8")
        else:
            print(f"  = {page.name}: 一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
