# -*- coding: utf-8 -*-
"""静态站点 Handler：旧页面 URL 302 到 /web/，其余按项目根直接提供。

302 而不是内部改写，是为了让浏览器基地址变成 /web/，
页面里的 app.css / cb.js / ../data / ../vendor 等相对路径才会正确解析。
"""
import datetime
import gzip
import hashlib
import io
import json
import logging
import os
import posixpath
import re
from http.server import SimpleHTTPRequestHandler
from pathlib import Path
from urllib.parse import unquote, urlsplit

from workbench.paths import ROOT

_LOG = logging.getLogger(__name__)

PAGE_MAP = {
    "/": "/web/index.html",
    "/favicon.ico": "/web/favicon.ico",
    "/apple-touch-icon.png": "/web/assets/brand/apple-touch-icon.png",
    "/index.html": "/web/index.html",
    "/refresh.html": "/web/refresh.html",
    "/indicators.html": "/web/indicators.html",
    "/mood.html": "/web/mood.html",
    "/daily.html": "/web/daily.html",
    "/review.html": "/web/review.html",
    "/sector.html": "/web/sector.html",
    "/storage.html": "/web/storage.html",
    "/futures.html": "/web/futures.html",
    "/futures_premium.html": "/web/futures_premium.html",
    "/vix.html": "/web/vix.html",
    "/option.html": "/web/option.html",
    "/cb.html": "/web/cb.html",
    "/us.html": "/web/us.html",
}


ALLOWED_ROOTS = ("web", "data", "vendor", "reports")
BLOCKED_PARTS = {".git", ".workbuddy", "workbench", "tests", "archive", "__pycache__"}
DATA_SUBDIRS = (
    "daily_reports/", "futures_history/", "mood_history/", "review/",
    "option_chain/cache/eod/", "option_chain/history/",
)

# ---------------------------------------------------------------- W5 Phase 2b：健康检查
#: /api/health 的 ``started_at``：进程导入本模块（start_site 启动链）的时刻。
STARTED_AT = datetime.datetime.now().replace(microsecond=0).isoformat()
#: 页面签名算法版本；``data/pages_sig``（构建时写）必须用同一算法才能对比。
PAGES_SIG_SCHEMA = "pages_sig:1"
#: git sha 环境变量兜底（打包/无 .git 部署可注入；只读、不写盘）。
GIT_SHA_ENV = "WORKBENCH_GIT_SHA"
#: (docroot, sorted PAGE_MAP items) -> sig；启动时预热一次，之后 /api/health 命中缓存。
_PAGES_SIG_CACHE: dict[tuple[str, tuple[tuple[str, str], ...]], str] = {}


def compute_pages_sig(root=None, page_map=None) -> str:
    """计算页面签名（纯函数，不缓存）：PAGE_MAP + ``web/*.html`` 的 (size, mtime_ns)。

    算法（``pages_sig:1``，跨平台稳定）：
    1. ``sha256("pages_sig:1\\n")`` 起步；
    2. 按路由名排序写入 ``route\\t<route>\\t<target>\\n``（PAGE_MAP 变了签名就变）；
    3. 按文件名排序写入 ``html\\t<name>\\t<size>\\t<st_mtime_ns>\\n``
       （页面增删/改内容都会变签名；只读 stat，不读文件内容，启动开销最小）。
    返回 64 位小写 hex；docroot 不存在时退化为只含 PAGE_MAP 的签名（不 crash）。
    """
    base = Path(ROOT if root is None else root)
    routes = PAGE_MAP if page_map is None else page_map
    digest = hashlib.sha256()
    digest.update(PAGES_SIG_SCHEMA.encode("utf-8") + b"\n")
    for route in sorted(routes):
        digest.update(f"route\t{route}\t{routes[route]}\n".encode("utf-8"))
    try:
        pages = sorted((base / "web").glob("*.html"), key=lambda item: item.name)
    except OSError:
        pages = []
    for page in pages:
        try:
            stat = page.stat()
        except OSError as exc:
            _LOG.warning("pages_sig 跳过不可读页面 %s: %s", page, exc)
            continue
        digest.update(
            f"html\t{page.name}\t{int(stat.st_size)}\t{int(stat.st_mtime_ns)}\n".encode("utf-8"))
    return digest.hexdigest()


def pages_sig(root=None, page_map=None) -> str:
    """返回页面签名；同一 docroot/PAGE_MAP 只算一次（启动时预热，之后走缓存）。"""
    base = Path(ROOT if root is None else root)
    routes = PAGE_MAP if page_map is None else page_map
    key = (str(base), tuple(sorted((str(name), str(target)) for name, target in routes.items())))
    cached = _PAGES_SIG_CACHE.get(key)
    if cached is None:
        if len(_PAGES_SIG_CACHE) >= 32:  # 只有测试会换 docroot；正常服务永远一条
            _PAGES_SIG_CACHE.clear()
        cached = compute_pages_sig(base, routes)
        _PAGES_SIG_CACHE[key] = cached
    return cached


def _short_sha(value: str) -> str | None:
    text = (value or "").strip().lower()
    return text[:12] if re.fullmatch(r"[0-9a-f]{7,64}", text) else None


def git_sha(root=None) -> str | None:
    """best-effort 读当前部署的 git sha（12 位）；无 .git/不可读返回 None。

    顺序：``WORKBENCH_GIT_SHA`` 环境变量 > ``.git/HEAD``（loose ref）> ``.git/packed-refs``；
    只读文件、不起子进程、不联网；detached HEAD 直接返回 HEAD 内容。
    """
    override = _short_sha(os.environ.get(GIT_SHA_ENV) or "")
    if override:
        return override
    git_dir = Path(ROOT if root is None else root) / ".git"
    try:
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
    except OSError as exc:
        _LOG.warning("读取 .git/HEAD 失败: %s", exc)
        return None
    if not head:
        return None
    if not head.startswith("ref:"):
        return _short_sha(head)  # detached HEAD：内容是裸 sha
    ref = head[len("ref:"):].strip()
    try:
        return _short_sha((git_dir / ref).read_text(encoding="utf-8"))
    except OSError as exc:
        _LOG.debug("读取 .git ref 失败: %s", exc)
    try:
        for line in (git_dir / "packed-refs").read_text(encoding="utf-8").splitlines():
            parts = line.strip().split(" ", 1)
            if len(parts) == 2 and parts[1].strip() == ref:
                return _short_sha(parts[0])
    except OSError as exc:
        _LOG.debug("读取 packed-refs 失败: %s", exc)
    return None


def health_payload() -> dict:
    """``GET /api/health`` 响应体：ok/started_at/pages_sig/git_sha（git 不可知为 None）。"""
    return {
        "ok": True,
        "started_at": STARTED_AT,
        "pages_sig": pages_sig(),
        "git_sha": git_sha(),
    }


try:  # 启动时算一次页面签名（失败不影响服务启动，/api/health 首访时再算）
    pages_sig()
except Exception as exc:  # noqa: BLE001 - 健康检查是增强项，绝不能拖垮静态站
    _LOG.warning("pages_sig 预热失败（health 仍可用）: %s", exc)


def _host_ok(host: str) -> bool:
    h = (host or "").strip().lower()
    if h.startswith("["):
        h = h.split("]", 1)[0] + "]"
    else:
        h = h.rsplit(":", 1)[0] if h.count(":") == 1 else h
    if h in ("localhost", "127.0.0.1", "[::1]"):
        return True
    # 远程部署放行清单：SITE_ALLOWED_HOSTS 逗号分隔（如公网 IP / 域名）。
    # 只放行显式登记的 Host，防 DNS rebinding；默认空=仅本机。
    extra = {x.strip().lower() for x in os.environ.get("SITE_ALLOWED_HOSTS", "").split(",") if x.strip()}
    return h in extra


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
    if rel.startswith("option_chain/cache/eod/") and rel.endswith(".json.gz"):
        return True
    if "/_before_" in rel or rel.endswith(".csv"):
        return False
    if len(parts) == 2 and parts[0] == "etf_day" and re.fullmatch(r"\d{8}\.js", parts[1]):
        return True  # 宽基 ETF 历史日产物：data/etf_day/<YYYYMMDD>.js
    if len(parts) == 1:
        return rel.endswith((".js", ".json"))
    return any(rel.startswith(prefix) and rel.endswith(".json") for prefix in DATA_SUBDIRS)


#: W5 Phase 2a：只读运维状态快照（与静态 /data 路由同根，属派生产物，可重建）。
OPS_STATUS_REL = ("data", "ops_status.json")


def _send_api_body(handler, code: int, body: bytes, content_type: str) -> None:
    """API 响应：显式 JSON 类型/长度 + no-store；客户端提前断开只关连接、不冒泡 traceback。"""
    try:
        handler.send_response(code)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
        handler.close_connection = True


def _send_api_json(handler, code: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    _send_api_body(handler, code, body, "application/json; charset=utf-8")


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
        if "\x00" in path or "\\" in path or ":" in path or path.startswith("//"):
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

    def _handle_health(self) -> bool:
        """GET /api/health：本机只读健康检查（Host 已由 do_GET 校验；no-store）。

        返回 ``{ok, started_at, pages_sig, git_sha}``；pages_sig 为启动时缓存值，
        与构建时 ``data/pages_sig``（同一 ``compute_pages_sig`` 算法）不一致即提示重启。
        """
        try:
            path = urlsplit(self.path).path
        except (TypeError, ValueError):
            return False
        if path != "/api/health":
            return False
        _send_api_json(self, 200, health_payload())
        return True

    def _handle_ops_status(self) -> bool:
        """GET /api/ops/status：只读原样返回 data/ops_status.json（Host 已由 do_GET 校验）。

        缺文件/坏文件返回 503 JSON（不回绝对路径、不触发重建）；其他 /api 路径返回
        False 交给既有安全边界处理（静态白名单外一律 404）。
        """
        try:
            path = urlsplit(self.path).path
        except (TypeError, ValueError):
            return False
        if path != "/api/ops/status":
            return False
        try:
            raw = Path(ROOT).joinpath(*OPS_STATUS_REL).read_bytes()
        except OSError:
            _send_api_json(self, 503, {"ok": False, "error": "ops status unavailable"})
            return True
        try:
            doc = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            doc = None
        if not isinstance(doc, dict):
            _send_api_json(self, 503, {"ok": False, "error": "ops status corrupted"})
            return True
        _send_api_body(self, 200, raw, "application/json; charset=utf-8")
        return True

    def do_GET(self):
        if not self._host_ok():
            self.send_error(403, "Forbidden host")
            return
        # W5 Phase 2b：只读健康检查（本机 + no-store；路由/安全边界不变）。
        if self._handle_health():
            return
        # 模块状态 API：只认本机 + 白名单路径，先于静态路由处理。
        from workbench.services import module_build
        if module_build.handle_api(self, "GET"):
            return
        # W5 Phase 2a：只读运维状态 API（同样仅本机）。
        if self._handle_ops_status():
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

    def do_POST(self):
        # 受控写接口：仅 localhost + 模块白名单（module_build 内校验）。
        if not self._host_ok():
            self.send_error(403, "Forbidden host")
            return
        from workbench.services import module_build
        if module_build.handle_api(self, "POST"):
            return
        try:
            path = urlsplit(self.path).path
        except (TypeError, ValueError):
            path = ""
        if path in ("/api/ops/status", "/api/health"):
            # 只读 API：明确 405，而不是落到静态路由的 404。
            _send_api_json(self, 405, {"ok": False, "error": "method not allowed"})
            return
        self.send_error(404)

    def send_head(self):
        if not self._host_ok() or not self._path_allowed(self.path):
            self.send_error(404)
            return None
        path = self.translate_path(self.path)
        if not Path(path).is_file():
            self.send_error(404)
            return None
        try:
            with open(path, "rb") as f:
                data = f.read()
            st = Path(path).stat()
        except OSError:
            self.send_error(404)
            return None
        lastmod = self.date_time_string(st.st_mtime)
        ims = self.headers.get("If-Modified-Since")
        if ims:
            try:
                from email.utils import parsedate_to_datetime
                ims_ok = parsedate_to_datetime(ims).timestamp() >= int(st.st_mtime)
            except (TypeError, ValueError, OverflowError):
                ims_ok = False
            if ims_ok:
                self.send_response(304)
                self.send_header("Last-Modified", lastmod)
                self.end_headers()
                return None
        is_gz = path.lower().endswith(".json.gz")
        encoded = b""
        if not is_gz and (Path(path).suffix.lower() in (".js", ".json", ".css", ".html", ".svg", ".txt")
                          and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
                          and len(data) > 1024):
            encoded = gzip.compress(data, 6)
        body = encoded or data
        if is_gz:
            ctype = "application/json; charset=utf-8"
        else:
            ct = self.guess_type(path)
            ctype = ct[0] if isinstance(ct, tuple) else (ct or "application/octet-stream")
            if ctype.startswith("text/") and "charset=" not in ctype:
                ctype += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Last-Modified", lastmod)
        if encoded or is_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.end_headers()
        return io.BytesIO(body)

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
        # 客户端提前断开（刷新/关闭标签）时 Windows 会抛 ConnectionAbortedError，
        # 只关闭连接，不要让 traceback 刷屏或影响其他请求线程。
        try:
            if self.path.startswith("/api/"):
                self.send_header("Cache-Control", "no-store")
            else:
                self.send_header("Cache-Control", "no-cache")
            super().end_headers()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            self.close_connection = True

    def log_message(self, fmt, *args):
        # 静默访问日志，保持控制台干净
        pass
