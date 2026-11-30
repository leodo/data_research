# -*- coding: utf-8 -*-
"""静态站点 Handler：旧页面 URL 302 到 /web/，其余按项目根直接提供。

302 而不是内部改写，是为了让浏览器基地址变成 /web/，
页面里的 app.css / cb.js / ../data / ../vendor 等相对路径才会正确解析。
"""
import os
import posixpath
from http.server import SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import unquote, urlsplit

from workbench.paths import ROOT

PAGE_MAP = {
    "/": "/web/index.html",
    "/favicon.ico": "/web/favicon.ico",
    "/apple-touch-icon.png": "/web/assets/brand/apple-touch-icon.png",
    "/index.html": "/web/index.html",
    "/indicators.html": "/web/indicators.html",
    "/mood.html": "/web/mood.html",
    "/daily.html": "/web/daily.html",
    "/futures.html": "/web/futures.html",
    "/vix.html": "/web/vix.html",
    "/option.html": "/web/option.html",
    "/cb.html": "/web/cb.html",
    "/us.html": "/web/us.html",
}


ALLOWED_ROOTS = ("web", "data", "vendor", "reports")
BLOCKED_PARTS = {".git", ".workbuddy", "workbench", "tests", "archive", "__pycache__"}
DATA_SUBDIRS = (
    "daily_reports/", "futures_history/", "mood_history/",
    "option_chain/cache/eod/", "option_chain/history/",
)


def _host_ok(host: str) -> bool:
    h = (host or "").strip().lower()
    if h.startswith("["):
        h = h.split("]", 1)[0] + "]"
    else:
        h = h.rsplit(":", 1)[0] if h.count(":") == 1 else h
    return h in ("localhost", "127.0.0.1", "[::1]")


def _data_allowed(parts: list[str]) -> bool:
    if not parts:
        return False
    rel = "/".join(parts)
    if parts[0].startswith(".") or any(x.startswith(".") for x in parts):
        return False
    if any(x in ("_snapshots", "_backup", "_quarantine", "_runs", "stock_daily",
                 "breadth_prices", "crowding_amounts") for x in parts):
        return False
    if any(x.startswith("_") for x in parts):
        return False
    if rel == "futures_history/index.csv":
        return True
    if "/_before_" in rel or rel.endswith(".csv"):
        return False
    if len(parts) == 1:
        return rel.endswith((".js", ".json"))
    return any(rel.startswith(prefix) and rel.endswith(".json") for prefix in DATA_SUBDIRS)


class SiteHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("directory", str(ROOT))
        super().__init__(*args, **kwargs)

    def _host_ok(self) -> bool:
        return _host_ok(self.headers.get("Host", ""))

    def _path_allowed(self, raw: str) -> bool:
        path = urlsplit(raw).path
        for _ in range(2):
            path = unquote(path)
        if "\x00" in path or path.startswith("//"):
            return False
        if path in PAGE_MAP:
            return True
        norm = posixpath.normpath(path)
        parts = [p for p in norm.split("/") if p not in ("", ".")]
        if not parts or any(p == ".." or p in BLOCKED_PARTS or p.startswith(".") for p in parts):
            return False
        if parts[0] not in ALLOWED_ROOTS:
            return False
        if ".." in path.replace("\\", "/").split("/"):
            return False
        if parts[0] == "data":
            return _data_allowed(parts[1:])
        return True

    def do_GET(self):
        if not self._host_ok():
            self.send_error(403, "Forbidden host")
            return
        if not self._path_allowed(self.path):
            self.send_error(404)
            return
        u = urlsplit(self.path)
        target = PAGE_MAP.get(u.path)
        if target:
            if u.query:
                target += "?" + u.query
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        super().do_GET()

    def send_head(self):
        if not self._host_ok() or not self._path_allowed(self.path):
            self.send_error(404)
            return None
        return super().send_head()

    def list_directory(self, path):
        self.send_error(404)
        return None

    def translate_path(self, path):
        if not self._path_allowed(path):
            return str(Path(ROOT) / "_forbidden_")
        p = Path(super().translate_path(path)).resolve()
        try:
            p.relative_to(Path(ROOT).resolve())
        except ValueError:
            return str(Path(ROOT) / "_forbidden_")
        return str(p)

    def end_headers(self):
        # 静态资源用 no-cache：保留 Last-Modified/304 重校验，避免每次跳页重下 5MB 数据；
        # API 仍 no-store（实时行情不应被缓存）。
        if self.path.startswith("/api/"):
            self.send_header("Cache-Control", "no-store")
        else:
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, fmt, *args):
        # 静默访问日志，保持控制台干净
        pass
