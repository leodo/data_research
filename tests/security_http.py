# -*- coding: utf-8 -*-
"""R4-01 静态站安全：docroot/`/data` 文件白名单、Host、目录列表、穿越。

运行：python -m tests.security_http
"""
from __future__ import annotations

import http.client
import socketserver
import threading

from tests._harness import Suite
from workbench.web.server import SiteHandler


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = False


def _get(port: int, path: str, host: str | None = None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    if host is None:
        c.request("GET", path)
    else:
        c.putrequest("GET", path, skip_host=True)
        c.putheader("Host", host)
        c.endheaders()
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, r.getheader("Location"), body


def main() -> int:
    s = Suite("security http")
    httpd = _Server(("127.0.0.1", 0), SiteHandler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        s.check("根路径 302 到 /web/index.html",
                _get(port, "/")[0] == 302 and _get(port, "/")[1] == "/web/index.html")
        s.check("页面 200", _get(port, "/web/index.html")[0] == 200)
        s.check("页面数据 200", _get(port, "/data/mood_data.js")[0] == 200)
        for p in ("/data/mood_qvix.csv", "/data/stock_daily/000001.csv",
                  "/data/_manifest.json", "/data/_verify_report.json",
                  "/.git/config", "/workbench/core.py", "/tests/../workbench/core.py",
                  "/data/", "/../web/index.html", "/%2e%2e/web/index.html",
                  "/web/%5c..%5cworkbench/core.py"):
            s.check(f"{p} 404", _get(port, p)[0] == 404, p)
        s.check("Host evil 403", _get(port, "/web/index.html", "evil.example")[0] == 403)
        s.check("/data/futures_history/index.csv 404",
                _get(port, "/data/futures_history/index.csv")[0] == 404)
        for p in ("/data/daily_reports/2026-11-30.json",
                  "/data/futures_history/2026-11-30.json",
                  "/data/option_chain/cache/eod/2026-11-30.json",
                  "/data/option_chain/cache/eod/2026-11-27.json.gz"):
            s.check(f"{p} 200", _get(port, p)[0] == 200, p)
    finally:
        httpd.shutdown()
        httpd.server_close()
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
