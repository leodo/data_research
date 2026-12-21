# -*- coding: utf-8 -*-
"""R8-01 CI 无 data 也能跑的静态冒烟：12 页 302/200 + app.css/js/nav.js。

运行：python -m tests.smoke_static
"""
from __future__ import annotations

import http.client
import socketserver
import threading

from tests._harness import Suite
from workbench.web.server import SiteHandler

PAGES = ("index", "refresh", "indicators", "mood", "daily", "review", "vix", "option", "futures", "futures_premium", "us", "cb")


class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


def get(port, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        c.request("GET", path)
        r = c.getresponse()
        return r.status, r.getheader("Location") or "", r.read()
    finally:
        c.close()


def main() -> int:
    s = Suite("smoke static")
    srv = Server(("127.0.0.1", 0), SiteHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for name in PAGES:
            st, loc, _ = get(port, f"/{name}.html")
            s.check(f"/{name}.html 302", st == 302 and loc.endswith(f"/web/{name}.html"), f"{st} {loc}")
            st, _, body = get(port, f"/web/{name}.html")
            s.check(f"/web/{name}.html 200", st == 200 and len(body) > 100, str(st))
        for path in ("/web/app.css", "/web/app.js", "/web/nav.js"):
            st, _, body = get(port, path)
            s.check(f"{path} 200", st == 200 and len(body) > 100, str(st))
        st, _, body = get(port, "/web/mood.html")
        s.check("mood 默认 summary + legacy",
                b"mood_summary.js" in body and b"mood_data.js" in body, str(st))
    finally:
        srv.shutdown()
        srv.server_close()
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
