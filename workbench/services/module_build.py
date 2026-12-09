# -*- coding: utf-8 -*-
"""模块按需构建：受控服务端接口 + 后台任务 + 状态轮询。

只处理 /api/module/build (POST) 与 /api/module/status (GET)。
安全：localhost 限定（由 SiteHandler._host_ok 保证）、同源 Origin 校验、
      模块 id 白名单（读 module_catalog.json）、单任务锁、错误不回异常文本。
共享数据：构建过程只通过现成 pipeline 函数（build_crowding.fetch_all 等）
      拉共享 asset，不自建采集/节流代码；消费者只读。
"""
from __future__ import annotations

import datetime
import json
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from workbench.core import DATA, atomic_write_text
from workbench.paths import ROOT

STATUS = DATA / "module_build_status.json"
CATALOG = DATA / "module_catalog.json"
ALLOWED_IDS = {"sector"}          # 白名单：只接受注册过的模块 id
# running 状态超过此秒数视为残留（服务重启/进程被杀后状态文件停在 running），
# 前端轮询否则永不结束也不报错。正常构建每步都会刷新 updated_at。
STALE_RUNNING_SEC = 1800
_lock = threading.Lock()
_current: str | None = None


def _same_origin(origin: str) -> bool:
    """Origin 必须是本机 HTTP 源；空/畸形/跨站一律 False。"""
    if not origin:
        return False
    try:
        p = urlsplit(origin)
        return (p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1")
                and not p.username and not p.password)
    except (ValueError, AttributeError):
        return False


def _json(handler, code: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    origin = handler.headers.get("Origin", "")
    allow = _same_origin(origin)
    try:
        handler.send_response(code)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store, max-age=0")
        if allow:
            handler.send_header("Access-Control-Allow-Origin", origin)
        handler.end_headers()
        handler.wfile.write(body)
    except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
        handler.close_connection = True


def _write_status(state: str, *, module: str = "", progress: int = 0,
                  message: str = "", error: str = "") -> None:
    atomic_write_text(STATUS, json.dumps({
        "state": state, "module": module, "progress": progress,
        "message": message, "error": error,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }, ensure_ascii=False, separators=(",", ":")))


def _run_build(module: str) -> None:
    global _current
    try:
        _write_status("running", module=module, progress=10, message="检查共享数据…")
        # 走专用构建入口：复用 build_crowding/build_sector_crowding 的现成
        # 采集/派生函数（统一节流+盖章），不自建第二套、不碰 start_site 全局锁。
        entry = {"sector": "workbench.pipeline.build_sector_module"}.get(module)
        if not entry:
            _write_status("error", module=module, error="unknown module")
            return
        cmd = [sys.executable, "-m", entry]
        _write_status("running", module=module, progress=35, message="拉取数据并构建（首次约 30–60 分钟）…")
        proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=7200)
        if proc.returncode != 0:
            _write_status("error", module=module, error="构建脚本返回非零")
            return
        _write_status("done", module=module, progress=100, message="构建完成")
    except Exception as e:  # noqa: BLE001
        print(f"[module] build failed {type(e).__name__}: {e}", flush=True)
        _write_status("error", module=module, error="构建失败，请查看服务日志")
    finally:
        with _lock:
            _current = None


def handle_api(handler, method: str) -> bool:
    global _current
    try:
        path = urlsplit(handler.path).path
    except Exception:
        return False
    if not path.startswith("/api/module/"):
        return False
    try:
        if method == "POST" and path == "/api/module/build":
            # 写操作强制同源 Origin：缺失（curl/跨站不带）或跨站一律拒绝。
            # CORS 响应头只挡读取、不挡请求发出，必须在入口就校验。
            if not _same_origin(handler.headers.get("Origin", "")):
                _json(handler, 403, {"ok": False, "error": "forbidden origin"})
                return True
            length = int(handler.headers.get("Content-Length", "0") or 0)
            if length <= 0 or length > 4096:
                _json(handler, 400, {"ok": False, "error": "bad request"})
                return True
            raw = handler.rfile.read(length)
            try:
                body = json.loads(raw.decode("utf-8"))
            except Exception:
                _json(handler, 400, {"ok": False, "error": "bad json"})
                return True
            mid = str(body.get("id", ""))
            if mid not in ALLOWED_IDS:
                _json(handler, 404, {"ok": False, "error": "unknown module"})
                return True
            with _lock:
                if _current:
                    _json(handler, 409, {"ok": False, "error": "another build running"})
                    return True
                _current = mid
            threading.Thread(target=_run_build, args=(mid,), daemon=True).start()
            _json(handler, 200, {"ok": True, "id": mid})
            return True

        if method == "GET" and path == "/api/module/status":
            qs = parse_qs(urlsplit(handler.path).query)
            mid = (qs.get("id") or [""])[0]
            if mid not in ALLOWED_IDS:
                _json(handler, 404, {"ok": False, "error": "unknown module"})
                return True
            if STATUS.exists():
                try:
                    st = json.loads(STATUS.read_text(encoding="utf-8"))
                except Exception:
                    st = {"state": "idle", "progress": 0}
            else:
                st = {"state": "idle", "progress": 0}
            # 进程重启后 _current 清空但状态文件可能仍是 running；超过阈值
            # 即判为残留并改成 error，让前端停止轮询、提示用户重试。
            if st.get("state") == "running" and _current is None:
                try:
                    upd = datetime.datetime.strptime(st["updated_at"], "%Y-%m-%d %H:%M:%S")
                    if (datetime.datetime.now() - upd).total_seconds() > STALE_RUNNING_SEC:
                        st = {"state": "error", "progress": 0,
                              "message": "", "error": "构建中断（服务重启），请重新建立"}
                except (KeyError, TypeError, ValueError):
                    st = {"state": "error", "progress": 0,
                          "message": "", "error": "状态异常，请重新建立"}
            _json(handler, 200, {**st, "ok": True, "request_id": secrets.token_hex(4)})
            return True

        _json(handler, 404, {"ok": False, "error": "unknown endpoint"})
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[module] api failed {type(e).__name__}: {e}", flush=True)
        _json(handler, 500, {"ok": False, "error": "internal error",
                             "request_id": secrets.token_hex(6)})
        return True
