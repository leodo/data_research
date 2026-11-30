# -*- coding: utf-8 -*-
"""R5-01 首屏预算：mood/option summary decoded ≤3MB、gzip ≤1.2MB；回滚开关存在。

运行：python -m tests.frontend_budget
"""
from __future__ import annotations

import gzip
import http.client
import socketserver
import threading
from pathlib import Path

from tests._harness import Suite
from workbench.web.server import SiteHandler

DATA = Path(__file__).resolve().parents[1] / "data"
MAX_DECODED = 3 * 1024 * 1024
MAX_GZIP = int(1.2 * 1024 * 1024)


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = False


def main() -> int:
    s = Suite("frontend budget")
    checks = (("mood_summary.js", "mood_data.js"), ("option_summary.js", "option_chain.js"))
    missing = [a for a, _ in checks if not (DATA / a).exists()]
    if missing:
        print(f"  SKIP  缺少 summary: {missing}")
        return s.finish()
    for summary, full in checks:
        b = (DATA / summary).read_bytes()
        gz = gzip.compress(b, 6)
        s.check(f"{summary} decoded ≤3MB", len(b) <= MAX_DECODED, f"{len(b)/1048576:.2f}MB")
        s.check(f"{summary} gzip ≤1.2MB", len(gz) <= MAX_GZIP, f"{len(gz)/1048576:.2f}MB")
        s.check(f"{full} 旧完整产物保留", (DATA / full).exists())
    mood_html = (Path(__file__).resolve().parents[1] / "web/mood.html").read_text(encoding="utf-8")
    opt_html = (Path(__file__).resolve().parents[1] / "web/option.html").read_text(encoding="utf-8")
    s.check("mood 默认 summary + legacy 回滚",
            "mood_summary.js" in mood_html and "mood_data.js" in mood_html and "legacy=1" in mood_html)
    s.check("option 默认 summary + legacy 回滚",
            "option_summary.js" in opt_html and "option_chain.js" in opt_html and "legacy=1" in opt_html)

    httpd = _Server(("127.0.0.1", 0), SiteHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/data/mood_summary.js", headers={"Accept-Encoding": "gzip"})
        r = c.getresponse()
        body = r.read()
        c.close()
        s.check("summary 静态 gzip", r.getheader("Content-Encoding") == "gzip"
                and len(body) <= MAX_GZIP, f"{len(body)/1048576:.2f}MB")
        s.check("gzip 解压后是 MOOD_DATA",
                gzip.decompress(body).startswith(b"window.MOOD_DATA="))
    finally:
        httpd.shutdown()
        httpd.server_close()
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
