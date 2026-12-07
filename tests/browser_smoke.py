# -*- coding: utf-8 -*-
"""R8-02 可选浏览器冒烟：11 页 × 390/1440，控制台错误 + 截图。

运行：python -m tests.browser_smoke
无 playwright / 无 data 时 SKIP（CI 不强制）。
"""
from __future__ import annotations

import threading
from pathlib import Path

from tests._harness import Suite
from tests.frontend_budget import _Server
from workbench.web.server import SiteHandler

PAGES = ("index", "refresh", "indicators", "mood", "daily", "review", "vix", "option", "futures", "us", "cb")
OUT = Path(__file__).resolve().parents[1] / "reports" / "_browser_smoke"
# 无后端/无历史 eod 的预期 404；其余 console/网络错误视为失败
ALLOW = ("/api/option/state", "/api/usdark/state", "option_chain/cache/eod/")


def main() -> int:
    s = Suite("browser smoke")
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print("  SKIP  playwright 未安装")
        return s.finish()
    if not (Path(__file__).resolve().parents[1] / "data/mood_data.json").exists():
        print("  SKIP  无本地 data")
        return s.finish()
    OUT.mkdir(parents=True, exist_ok=True)
    httpd = _Server(("127.0.0.1", 0), SiteHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for width in (390, 1440):
                page = browser.new_page(viewport={"width": width, "height": 900})
                errors = []

                def _err(msg):
                    text = str(msg)
                    if not any(a in text for a in ALLOW):
                        errors.append(text)

                page.on("pageerror", _err)
                page.on("console", lambda m: _err(
                    f"{m.text} {(m.location or {}).get('url', '')}") if m.type == "error" else None)
                page.on("response", lambda r: _err(f"{r.status} {r.url}") if r.status >= 400 else None)
                for name in PAGES:
                    page.goto(f"http://127.0.0.1:{port}/{name}.html", wait_until="domcontentloaded")
                    page.wait_for_timeout(400)
                    s.check(f"{width}px {name}", not errors, "; ".join(errors[:2]))
                    page.screenshot(path=str(OUT / f"{name}-{width}.png"), full_page=False)
                    errors.clear()
                page.close()
            browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
