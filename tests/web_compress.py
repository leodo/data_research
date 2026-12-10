# -*- coding: utf-8 -*-
"""W5/W6 服务端性能：静态资源 gzip + ``GET /api/health`` + pages_sig 稳定签名。

覆盖 ``docs/design/FRONTEND_DECOMPOSITION.md`` §4 Phase C（HTTP 压缩）与
``docs/design/OPS_ALERTING.md`` §8（健康检查/重启检测）：

1. 文本静态资源（.js/.json/.html/.css/.svg）在 ``Accept-Encoding`` 含 gzip 且
   >1KB 时内存压缩：``Content-Encoding: gzip`` + ``Vary: Accept-Encoding``，
   解压后与源文件逐字节一致、``Content-Length`` 与 body 一致；
2. 小文件（≤1KB）与 API 响应不压缩；预压缩 ``.json.gz`` 原样返回、不二次压缩；
   304 不带 ``Content-Encoding``；
3. ``/api/health``：``{ok, started_at, pages_sig, git_sha}``、本机限定、no-store、
   git_sha 可由 ``WORKBENCH_GIT_SHA`` 注入（不联网）；越权 Host/POST/未知子路径回归；
4. pages_sig：PAGE_MAP + ``web/*.html`` 的 (size, mtime) 稳定 sha256；重复调用稳定，
   PAGE_MAP/页面文件变化会变；启动计算一次并缓存（用计数 monkeypatch 证明不重算）。

零外部网络（只连 127.0.0.1 loopback 的临时 docroot 服务）；不写仓库 data/。
运行：python -m tests.web_compress
"""
from __future__ import annotations

import contextlib
import datetime
import functools
import gzip
import http.client
import json
import os
import socketserver
import threading
from pathlib import Path

from tests._harness import Suite, patched, temp_dir
from workbench.web import server as srv

BIG_TEXT = ("/* workbench gzip payload */\n" + "0123456789abcdef" * 400).encode("utf-8")
SMALL_JS = b"window.SMALL = 1;\n"
EXACT_1024 = b"a" * 1024
EXACT_1025 = b"b" * 1025


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = False


def _get(port: int, path: str, headers: dict | None = None, host: str | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    if host is None:
        conn.request("GET", path, headers=headers or {})
    else:
        conn.putrequest("GET", path, skip_host=True)
        conn.putheader("Host", host)
        for key, value in (headers or {}).items():
            conn.putheader(key, value)
        conn.endheaders()
    response = conn.getresponse()
    body = response.read()
    heads = dict(response.getheaders())
    conn.close()
    return response.status, heads, body


def _post(port: int, path: str):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", path)
    response = conn.getresponse()
    body = response.read()
    conn.close()
    return response.status, body


def _seed(root: Path) -> dict[str, bytes]:
    """临时 docroot：每个待测路径真实落文件（404 断言才可证伪）。"""
    files: dict[str, bytes] = {
        "web/index.html": b"<!doctype html><title>t</title>\n",
        "web/app.js": BIG_TEXT,
        "web/app.css": BIG_TEXT,
        "web/site.svg": BIG_TEXT,
        "web/page.html": BIG_TEXT,
        "web/small.js": SMALL_JS,
        "web/exact-1024.js": EXACT_1024,
        "web/exact-1025.js": EXACT_1025,
        "data/mood_data.js": BIG_TEXT,
        "data/big.json": BIG_TEXT,
        "data/small.json": b'{"ok":true}\n',
        "data/ops_status.json": json.dumps(
            {"_schema": 1, "generated_at": "2026-12-12T23:30:00",
             "alerts": [{"id": "run:failed", "severity": "critical"}]},
            ensure_ascii=False).encode("utf-8"),
        "data/option_chain/cache/eod/2026-11-27.json": b'{"eod":true}\n',
    }
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    # 预压缩历史产物：服务端必须原样返回，不能二次 gzip
    gz = root / "data/option_chain/cache/eod/2026-11-27.json.gz"
    gz.write_bytes(gzip.compress(b'{"eod":true,"packed":1}\n', 6, mtime=0))
    return files


@contextlib.contextmanager
def _env(key: str, value: str | None):
    old = os.environ.get(key)
    try:
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
        yield
    finally:
        if old is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = old


def _check_gzip(s: Suite, port: int, files: dict[str, bytes]):
    s.section("静态 gzip：文本资源压缩正确 + Vary")
    for rel in ("web/app.js", "web/app.css", "web/site.svg", "web/page.html",
                "data/mood_data.js", "data/big.json"):
        raw = files[rel]
        status, heads, body = _get(port, "/" + rel, {"Accept-Encoding": "gzip"})
        s.check(f"/{rel} 200 + gzip", status == 200
                and heads.get("Content-Encoding") == "gzip", f"{status} {heads}")
        s.check(f"/{rel} Vary: Accept-Encoding",
                "accept-encoding" in (heads.get("Vary") or "").lower(),
                str(heads.get("Vary")))
        s.check(f"/{rel} Content-Length == body", heads.get("Content-Length") == str(len(body)),
                f"{heads.get('Content-Length')} vs {len(body)}")
        try:
            decoded = gzip.decompress(body)
        except OSError:
            decoded = b""
        s.check(f"/{rel} 解压后逐字节一致", decoded == raw,
                f"{len(decoded)} vs {len(raw)}")

    status, heads, body = _get(port, "/web/app.js",
                               {"Accept-Encoding": "gzip, deflate, br"})
    s.check("Accept-Encoding 含 gzip（多值）也压缩",
            status == 200 and heads.get("Content-Encoding") == "gzip",
            f"{status} {heads.get('Content-Encoding')}")

    status, heads, body = _get(port, "/web/app.js", {"Accept-Encoding": "identity"})
    s.check("无 gzip 协商时不压缩且原文一致",
            status == 200 and "Content-Encoding" not in heads and body == BIG_TEXT,
            f"{status} {heads}")
    status, heads, body = _get(port, "/web/app.js")
    s.check("无 Accept-Encoding 时不压缩",
            status == 200 and "Content-Encoding" not in heads and body == BIG_TEXT,
            f"{status} {heads}")

    s.section("小文件/边界/304 不压缩")
    status, heads, body = _get(port, "/web/small.js", {"Accept-Encoding": "gzip"})
    s.check("≤1KB 小文件不压缩", status == 200
            and "Content-Encoding" not in heads and body == SMALL_JS,
            f"{status} {heads.get('Content-Encoding')} {len(body)}")
    status, heads, body = _get(port, "/web/index.html", {"Accept-Encoding": "gzip"})
    s.check("小页面不压缩", status == 200 and "Content-Encoding" not in heads
            and body == files["web/index.html"], f"{status} {heads.get('Content-Encoding')}")
    status, heads, body = _get(port, "/web/exact-1024.js", {"Accept-Encoding": "gzip"})
    s.check("恰好 1024B 不压缩（阈值 >1KB）",
            status == 200 and "Content-Encoding" not in heads and len(body) == 1024,
            f"{status} {heads.get('Content-Encoding')} {len(body)}")
    status, heads, body = _get(port, "/web/exact-1025.js", {"Accept-Encoding": "gzip"})
    s.check("1025B 压缩", status == 200 and heads.get("Content-Encoding") == "gzip",
            f"{status} {heads.get('Content-Encoding')}")
    status, heads, _body = _get(port, "/web/app.js",
                                {"Accept-Encoding": "gzip",
                                 "If-Modified-Since": "Wed, 01 Jan 2030 00:00:00 GMT"})
    s.check("304 重校验不带 Content-Encoding",
            status == 304 and "Content-Encoding" not in heads, f"{status} {heads}")

    s.section("已压缩历史产物：原样返回、不二次压缩")
    gz_rel = "data/option_chain/cache/eod/2026-11-27.json.gz"
    status, heads, body = _get(port, "/" + gz_rel, {"Accept-Encoding": "gzip"})
    s.check(".json.gz 200 + Content-Encoding gzip", status == 200
            and heads.get("Content-Encoding") == "gzip", f"{status} {heads}")
    s.check(".json.gz 不被二次压缩（body 即文件字节）",
            gzip.decompress(body) == b'{"eod":true,"packed":1}\n' and body[:2] == b"\x1f\x8b",
            f"{len(body)}")
    s.check(".json.gz Content-Type JSON",
            (heads.get("Content-Type") or "").startswith("application/json"),
            heads.get("Content-Type", ""))


def _check_api_not_compressed(s: Suite, port: int, files: dict[str, bytes]):
    s.section("API 响应不压缩（安全边界/JSON 语义不变）")
    status, heads, body = _get(port, "/api/health", {"Accept-Encoding": "gzip"})
    s.check("/api/health 200 且不 gzip",
            status == 200 and "Content-Encoding" not in heads, f"{status} {heads}")
    s.check("/api/health no-store", "no-store" in (heads.get("Cache-Control") or ""),
            heads.get("Cache-Control", ""))
    status, heads, body = _get(port, "/api/ops/status", {"Accept-Encoding": "gzip"})
    s.check("/api/ops/status 不 gzip", status == 200 and "Content-Encoding" not in heads,
            f"{status} {heads}")
    s.check("/api/ops/status 原样返回", body == files["data/ops_status.json"],
            f"{len(body)} vs {len(files['data/ops_status.json'])}")
    (Path(srv.ROOT) / "data/ops_status.json").unlink()
    status, heads, body = _get(port, "/api/ops/status", {"Accept-Encoding": "gzip"})
    s.check("API 503 错误体不 gzip", status == 503 and "Content-Encoding" not in heads,
            f"{status} {heads}")
    s.check("503 不泄露绝对路径", str(srv.ROOT) not in body.decode("utf-8", "replace"))


def _check_health(s: Suite, port: int, root: Path):
    s.section("/api/health：字段/本机限定/no-store")
    status, heads, body = _get(port, "/api/health")
    s.check("200 JSON", status == 200
            and (heads.get("Content-Type") or "").startswith("application/json"),
            f"{status} {heads.get('Content-Type')}")
    payload = json.loads(body.decode("utf-8"))
    s.check("字段为 ok/started_at/pages_sig/git_sha",
            set(payload) == {"ok", "started_at", "pages_sig", "git_sha"}, str(sorted(payload)))
    s.check("ok=True", payload.get("ok") is True)
    s.check("started_at 可解析", _parse_iso(payload.get("started_at")) is not None,
            str(payload.get("started_at")))
    s.check("started_at 等于进程启动时间", payload.get("started_at") == srv.STARTED_AT,
            str(payload.get("started_at")))
    sig = payload.get("pages_sig")
    s.check("pages_sig 是 64 位 hex sha256",
            isinstance(sig, str) and len(sig) == 64
            and all(ch in "0123456789abcdef" for ch in sig), str(sig))
    s.check("pages_sig == compute_pages_sig(docroot)",
            sig == srv.compute_pages_sig(root), str(sig))
    status2, _heads2, body2 = _get(port, "/api/health")
    payload2 = json.loads(body2.decode("utf-8"))
    s.check("重复请求签名/启动时间稳定",
            payload2.get("pages_sig") == sig and payload2.get("started_at") == payload.get("started_at"))

    with _env(srv.GIT_SHA_ENV, "deadbeef1234"):
        _status, _heads, body3 = _get(port, "/api/health")
        s.check("WORKBENCH_GIT_SHA 注入 git_sha",
                json.loads(body3.decode("utf-8")).get("git_sha") == "deadbeef1234",
                body3[:80].decode("utf-8", "replace"))
    with _env(srv.GIT_SHA_ENV, None):
        _status, _heads, body4 = _get(port, "/api/health")
        git_sha = json.loads(body4.decode("utf-8")).get("git_sha")
        s.check("无 git/无环境变量时 git_sha 为 null 或合法 sha",
                git_sha is None
                or (isinstance(git_sha, str) and len(git_sha) >= 7
                    and all(ch in "0123456789abcdef" for ch in git_sha)),
                str(git_sha))

    s.check("/api/health 坏 Host 403",
            _get(port, "/api/health", host="evil.example")[0] == 403)
    s.check("/api/health POST 405", _post(port, "/api/health")[0] == 405)
    s.check("/api/health 未知子路径 404",
            _get(port, "/api/health/extra")[0] == 404)
    s.check("/api/healthz 404（安全边界不变）", _get(port, "/api/healthz")[0] == 404)


def _parse_iso(value):
    try:
        return datetime.datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _check_pages_sig(s: Suite, root: Path):
    s.section("pages_sig：稳定 sha256 / 输入变化敏感 / 启动缓存一次")
    base = srv.compute_pages_sig(root)
    s.check("同 docroot 重复计算稳定", base == srv.compute_pages_sig(root))
    s.check("签名长度 64", len(base) == 64)

    changed_map = dict(srv.PAGE_MAP)
    changed_map["/extra.html"] = "/web/extra.html"
    s.check("PAGE_MAP 变化 → 签名变化",
            srv.compute_pages_sig(root, changed_map) != base)
    trimmed = dict(srv.PAGE_MAP)
    trimmed.pop(next(iter(trimmed)))
    s.check("PAGE_MAP 删除路由 → 签名变化",
            srv.compute_pages_sig(root, trimmed) != base)

    page = root / "web" / "index.html"
    st = page.stat()
    os.utime(page, (st.st_atime + 11, st.st_mtime + 11))
    s.check("页面 mtime 变化 → 签名变化", srv.compute_pages_sig(root) != base)
    after_content = srv.compute_pages_sig(root)
    page.write_bytes(page.read_bytes() + b"<!-- extra -->\n")
    s.check("页面 size 变化 → 签名变化", srv.compute_pages_sig(root) != after_content)
    (root / "web" / "brand-new.html").write_text("<html></html>", encoding="utf-8")
    s.check("新增页面 → 签名变化", srv.compute_pages_sig(root) != after_content)

    # 缓存契约：同一 (docroot, PAGE_MAP) 只算一次（/api/health 不重复扫描页面）
    calls = {"n": 0}
    real = srv.compute_pages_sig

    def counting(*args, **kwargs):
        calls["n"] += 1
        return real(*args, **kwargs)

    with patched(srv, compute_pages_sig=counting):
        first = srv.pages_sig(root, changed_map)
        second = srv.pages_sig(root, changed_map)
        third = srv.pages_sig(root, changed_map)
    s.check("pages_sig 同参数只计算一次（缓存命中）",
            first == second == third and calls["n"] == 1, f"calls={calls['n']}")
    s.check("缓存值与纯函数一致", first == real(root, changed_map))


def main() -> int:
    s = Suite("web compress / health（W6 服务端性能）")
    with temp_dir("wb_compress_") as root:
        files = _seed(root)
        with patched(srv, ROOT=root):
            httpd = _Server(("127.0.0.1", 0),
                            functools.partial(srv.SiteHandler, directory=str(root)))
            port = httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                _check_gzip(s, port, files)
                _check_api_not_compressed(s, port, files)
                _check_health(s, port, root)
                _check_pages_sig(s, root)
            finally:
                httpd.shutdown()
                httpd.server_close()
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
