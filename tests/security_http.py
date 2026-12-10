# -*- coding: utf-8 -*-
"""R4-01 静态站安全：docroot/`/data` 文件白名单、Host、目录列表、穿越。

用**临时 docroot**（不依赖本地 data/）跑：CI 的零网络作业没有 data，而安全边界
是「路径策略」而不是「文件是否存在」。为了让 404 断言真正可证伪，所有应当被拒的
路径都放了**诱饵文件**——若策略失效，它们会被 200 命中而不是因文件缺失而 404。

`SiteHandler.translate_path` 会把 docroot 与模块级 `ROOT` 做包含校验（防越界），
所以临时 docroot 必须同时替换 `server.ROOT`，并在整个请求期间保持 patch 生效。

W5 Phase 2a 的只读 `/api/ops/status` 边界（坏 Host 403、缺快照 503 JSON、
POST 405、未知子路径 404、错误体不泄露绝对路径）也在这里回归；W5 Phase 2b 的
`/api/health`（本机只读、no-store、API 不压缩、pages_sig 与 docroot 一致）同样回归。

运行：python -m tests.security_http
"""
from __future__ import annotations

import functools
import http.client
import json
import socketserver
import threading
from pathlib import Path

from tests._harness import Suite, patched, temp_dir
from workbench.web import server as srv


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = False


def _get(port: int, path: str, host: str | None = None, headers: dict | None = None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    if host is None:
        c.request("GET", path, headers=headers or {})
    else:
        c.putrequest("GET", path, skip_host=True)
        c.putheader("Host", host)
        for key, value in (headers or {}).items():
            c.putheader(key, value)
        c.endheaders()
    r = c.getresponse()
    body = r.read()
    headers_out = dict(r.getheaders())
    c.close()
    return r.status, r.getheader("Location"), body, headers_out


def _post(port: int, path: str):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("POST", path)
    r = c.getresponse()
    body = r.read()
    headers = dict(r.getheaders())
    c.close()
    return r.status, body, headers


# 允许命中的最小文件集
ALLOWED = {
    "web/index.html": "<!doctype html><title>t</title>\n",
    "data/mood_data.js": "window.MOOD={};\n",
    "data/daily_reports/2026-11-30.json": "{}\n",
    "data/futures_history/2026-11-30.json": "{}\n",
    "data/option_chain/cache/eod/2026-11-30.json": "{}\n",
}
# 必须被路径策略拒绝的诱饵（真实存在，命中 200 即策略失效）
DECOYS = {
    "data/mood_qvix.csv": "date,x\n",
    "data/stock_daily/000001.csv": "date,close\n",
    "data/_manifest.json": "{}\n",
    "data/_verify_report.json": "{}\n",
    "data/futures_history/index.csv": "date\n",
    ".git/config": "[core]\n",
    "workbench/core.py": "x = 1\n",
}


def _seed(root: Path) -> None:
    for rel, text in {**ALLOWED, **DECOYS}.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    gz = root / "data/option_chain/cache/eod/2026-11-27.json.gz"
    gz.parent.mkdir(parents=True, exist_ok=True)
    gz.write_bytes(b"\x1f\x8b\x08\x00\x00\x00\x00\x00")


def main() -> int:
    s = Suite("security http")
    with temp_dir("wb_sec_") as tmp:
        _seed(tmp)
        with patched(srv, ROOT=tmp):
            httpd = _Server(("127.0.0.1", 0),
                            functools.partial(srv.SiteHandler, directory=str(tmp)))
            port = httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                s.check("根路径 302 到 /web/index.html",
                        _get(port, "/")[0] == 302
                        and _get(port, "/")[1] == "/web/index.html")
                s.check("页面 200", _get(port, "/web/index.html")[0] == 200)
                s.check("页面数据 200", _get(port, "/data/mood_data.js")[0] == 200)
                for p in ("/data/mood_qvix.csv", "/data/stock_daily/000001.csv",
                          "/data/_manifest.json", "/data/_verify_report.json",
                          "/.git/config", "/workbench/core.py",
                          "/tests/../workbench/core.py", "/data/",
                          "/../web/index.html", "/%2e%2e/web/index.html",
                          "/web/%5c..%5cworkbench/core.py"):
                    s.check(f"{p} 404", _get(port, p)[0] == 404, p)
                s.check("Host evil 403",
                        _get(port, "/web/index.html", "evil.example")[0] == 403)
                # W5 Phase 2a 只读 API：坏 Host 先 403；缺快照 503 JSON 且不泄露路径；
                # 写方法 405；未知子路径仍走静态白名单 → 404（安全边界不变）。
                s.check("/api/ops/status 坏 Host 403",
                        _get(port, "/api/ops/status", "evil.example")[0] == 403)
                st, _loc, body, headers = _get(port, "/api/ops/status")
                s.check("/api/ops/status 缺快照 503",
                        st == 503
                        and (headers.get("Content-Type") or "").startswith("application/json"),
                        f"{st} {headers.get('Content-Type')}")
                s.check("/api/ops/status 503 不泄露绝对路径",
                        str(tmp) not in body.decode("utf-8", "replace"))
                s.check("/api/ops/status 只读（POST 405）",
                        _post(port, "/api/ops/status")[0] == 405)
                s.check("/api/ops/status 未知子路径 404",
                        _get(port, "/api/ops/status/extra")[0] == 404)
                # W5 Phase 2b：/api/health 只读健康检查（本机限定，API 不压缩/不缓存）。
                st, _loc, body, headers = _get(
                    port, "/api/health", headers={"Accept-Encoding": "gzip"})
                s.check("/api/health 200", st == 200, str(st))
                s.check("/api/health JSON",
                        (headers.get("Content-Type") or "").startswith("application/json"),
                        headers.get("Content-Type", ""))
                s.check("/api/health no-store",
                        "no-store" in (headers.get("Cache-Control") or ""),
                        headers.get("Cache-Control", ""))
                s.check("/api/health 不压缩（API/小文件不 gzip）",
                        "Content-Encoding" not in headers, str(headers))
                health = json.loads(body.decode("utf-8"))
                s.check("/api/health 字段 ok/started_at/pages_sig/git_sha",
                        set(health) == {"ok", "started_at", "pages_sig", "git_sha"},
                        str(sorted(health)))
                s.check("/api/health pages_sig 与 docroot 一致",
                        health.get("pages_sig") == srv.compute_pages_sig(tmp),
                        str(health.get("pages_sig"))[:16])
                s.check("/api/health 坏 Host 403",
                        _get(port, "/api/health", "evil.example")[0] == 403)
                s.check("/api/health POST 405",
                        _post(port, "/api/health")[0] == 405)
                s.check("/api/health 未知子路径 404",
                        _get(port, "/api/health/extra")[0] == 404)
                s.check("/api/health/../workbench/core.py 404",
                        _get(port, "/api/health/..%2fworkbench/core.py")[0] == 404)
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
