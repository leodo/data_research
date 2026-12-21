# -*- coding: utf-8 -*-
"""模块按需构建：受控服务端接口 + 后台任务 + 状态轮询。

只处理 /api/module/build (POST) 与 /api/module/status (GET)。
安全：localhost 限定（由 SiteHandler._host_ok 保证）、同源 Origin 校验、
      模块 id 白名单（读 module_catalog.json）、单任务锁、错误不回异常文本。
共享数据：构建过程只通过现成 pipeline 函数（build_crowding.fetch_all 等）
      拉共享 asset，不自建采集/节流代码；消费者只读。

构建加固（W5 Phase 2b）：
- 子进程 stdout/stderr 直接写 data/_runs/module_<id>.log，不把 30–60 分钟
  构建日志留在内存里；
- 子进程放入独立进程组/新会话，超时用进程树终止（Windows taskkill /T，
  POSIX killpg），避免只杀直接子进程留下孤儿；
- 等待期间每 HEARTBEAT_SEC 刷新一次 module_build_status.json 的 updated_at
  （心跳）；父线程/服务死亡后心跳停止，GET 按 STALE_RUNNING_SEC 判为中断；
- 状态字段含 progress/message/pid/log/started_at；错误仍只回通用文本，
  具体原因看 data/_runs/module_<id>.log。

多模块入口（W7）：
- ``ENTRY_MODULES`` 是模块 id → 现有 DAG 模块入口的有序映射，只允许白名单 id；
- 一个模块可包含多个入口（如 vix = own_iv + fg + vix_panel），串行执行；
- 单任务锁、单一日志文件、独立进程组、超时杀树、心跳语义保持不变。
"""
from __future__ import annotations

import contextlib
import datetime
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from workbench.core import DATA, atomic_write_text
from workbench.entry.runner import _kill_tree
from workbench.paths import ROOT
from workbench.pages import BUILDABLE_MODULE_IDS

STATUS = DATA / "module_build_status.json"
CATALOG = DATA / "module_catalog.json"
RUN_DIR = DATA / "_runs"
ALLOWED_IDS = set(BUILDABLE_MODULE_IDS)  # 白名单派生自 workbench.pages（W4）
# running 状态超过此秒数视为残留（服务重启/进程被杀后状态文件停在 running），
# 前端轮询否则永不结束也不报错。正常构建每 HEARTBEAT_SEC 刷新一次 updated_at。
STALE_RUNNING_SEC = 1800
BUILD_TIMEOUT_SEC = 7200          # 与 start_site 单步超时一致：2 小时 / 每个入口
HEARTBEAT_SEC = 30.0              # 父进程代子进程刷新 updated_at 的间隔
KILL_GRACE_SEC = 10               # 杀树后等待回收子进程的宽限
_lock = threading.Lock()
_current: str | None = None

# 模块 id → 按序执行的构建入口（**只允许白名单模块**）。
# 入口全部复用 `workbench.entry.start_site.STEPS_RAW` 里已登记的 DAG 模块
# （W7：option/vix 需要先补共享 asset 的 own_iv/fg 步），不新增采集代码；
# 每个入口都是 `python -m <module>`，子进程共享同一份日志/进程组/超时杀树。
# sector 保留 W5 的专用包装 build_sector_module（先补齐共享逐股缓存再派生），
# 因此它是唯一“不是 DAG 步原名”的入口。
# `tests.module_contract` 会把本映射与 STEPS_RAW 逐条对账，防止入口漂移。
ENTRY_MODULES: dict[str, tuple[str, ...]] = {
    "sector": ("workbench.pipeline.build_sector_module",),
    "option": ("workbench.pipeline.build_own_iv",
               "workbench.pipeline.build_option_chain"),
    "futures": ("workbench.pipeline.build_futures", "workbench.pipeline.build_futures_premium"),
    "cb": ("workbench.pipeline.build_cb",),
    "vix": ("workbench.pipeline.build_own_iv",
            "workbench.pipeline.build_fear_greed",
            "workbench.pipeline.build_vix_panel"),
}

# 白名单与入口映射必须一一对应：加/删模块只改 pages.MODULES + 这里一处，
# 漏改在导入期就报错，不把“POST 成功后无处可跑”留到运行时。
_unknown_entries = set(ENTRY_MODULES) - ALLOWED_IDS
_missing_entries = ALLOWED_IDS - set(ENTRY_MODULES)
if _unknown_entries or _missing_entries:
    raise RuntimeError(
        f"模块构建入口映射与白名单不一致：多余={sorted(_unknown_entries)} "
        f"缺失={sorted(_missing_entries)}")


def build_entries(module: str) -> tuple[str, ...]:
    """模块 id → 按序执行的模块入口；非白名单 id 返回空（调用方判 unknown module）。"""
    return ENTRY_MODULES.get(module, ())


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


def build_log_path(module: str) -> Path:
    """构建日志：data/_runs/module_<id>.log（追加，单文件保留历次构建）。"""
    return RUN_DIR / f"module_{module}.log"


def _build_env() -> dict:
    """子进程环境：与 runner 启动步骤一致（仓库根可 import、UTF-8 日志、少警告）。"""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONWARNINGS"] = "ignore"
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env


def _spawn_kwargs() -> dict:
    """子进程独立进程组/新会话：超时才能连带终止整棵树。"""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    return {"start_new_session": True}


def kill_tree(proc) -> None:
    """终止构建进程树：Windows 复用 runner._kill_tree（taskkill /T）；POSIX killpg。"""
    if os.name == "nt":
        _kill_tree(proc)
        return
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, OSError):
        _kill_tree(proc)          # 进程组拿不到时退回杀直接子进程


def _write_status(state: str, *, module: str = "", progress: int = 0,
                  message: str = "", error: str = "", pid: int = 0,
                  log: str = "", started_at: str = "") -> None:
    atomic_write_text(STATUS, json.dumps({
        "state": state, "module": module, "progress": progress,
        "message": message, "error": error,
        "pid": int(pid or 0), "log": log, "started_at": started_at,
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }, ensure_ascii=False, separators=(",", ":")))


def _write_running(module: str, progress: int, message: str, *, log_path: Path,
                   started_at: str, pid: int = 0) -> None:
    _write_status("running", module=module, progress=progress, message=message,
                  pid=pid, log=str(log_path), started_at=started_at)


def _wait_build(proc, module: str, log_path: Path, started_at: str) -> bool:
    """等待构建结束；每 HEARTBEAT_SEC 刷新 updated_at。超时返回 False。

    心跳由父线程代写：子进程只负责构建，不碰状态文件；父线程若随服务死亡，
    updated_at 停止前进，GET /api/module/status 会按 STALE_RUNNING_SEC 判中断。
    """
    deadline = time.monotonic() + BUILD_TIMEOUT_SEC
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            return False
        try:
            proc.wait(timeout=min(HEARTBEAT_SEC, left))
            return True
        except subprocess.TimeoutExpired:
            _write_running(module, 50, "构建中…", log_path=log_path,
                           started_at=started_at, pid=proc.pid)


def _run_build(module: str) -> None:
    global _current
    proc = None
    started_at = time.strftime("%Y-%m-%d %H:%M:%S")
    log_path = build_log_path(module)
    entries = build_entries(module)
    try:
        _write_running(module, 10, "检查共享数据…", log_path=log_path,
                       started_at=started_at)
        # 走专用构建入口：复用 build_crowding/build_sector_crowding、build_own_iv 等
        # 现成采集/派生函数（统一节流+盖章），不自建第二套、不碰 start_site 全局锁。
        # 多入口模块按 ENTRY_MODULES 顺序串行执行；前一步非 0 退出即中止。
        if not entries:
            _write_status("error", module=module, error="unknown module",
                          log=str(log_path), started_at=started_at)
            return
        n_steps = len(entries)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a", encoding="utf-8", errors="replace",
                  buffering=1) as logf:
            logf.write(f"=== {started_at} module_build {module} start ===\n")
            logf.flush()
            for index, entry in enumerate(entries, 1):
                progress = 35 if index == 1 else min(90, 35 + int(55 * (index - 1) / n_steps))
                if n_steps == 1:
                    message = "拉取数据并构建（首次约 30–60 分钟）…"
                else:
                    message = f"步骤 {index}/{n_steps}：{entry.rsplit('.', 1)[-1]}（拉取数据并构建）…"
                if index > 1:
                    logf.write(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} module_build "
                               f"{module} step {index}/{n_steps}: {entry} ===\n")
                    logf.flush()
                _write_running(module, progress, message, log_path=log_path,
                               started_at=started_at)
                cmd = [sys.executable, "-m", entry]
                # 不把 stdout/stderr 收进内存；直接落文件，长构建也只看文件尾部。
                proc = subprocess.Popen(cmd, cwd=str(ROOT), env=_build_env(),
                                        stdout=logf, stderr=subprocess.STDOUT,
                                        **_spawn_kwargs())
                _write_running(module, progress, message, log_path=log_path,
                               started_at=started_at, pid=proc.pid)
                if not _wait_build(proc, module, log_path, started_at):
                    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
                    logf.write(f"=== {stamp} timeout >{BUILD_TIMEOUT_SEC:g}s, kill tree ===\n")
                    logf.flush()
                    kill_tree(proc)
                    with contextlib.suppress(Exception):
                        proc.wait(timeout=KILL_GRACE_SEC)
                    _write_status("error", module=module, error="构建超时，已终止",
                                  pid=proc.pid, log=str(log_path), started_at=started_at)
                    return
                rc = proc.returncode
                logf.write(f"=== {time.strftime('%Y-%m-%d %H:%M:%S')} exit rc={rc} ===\n")
                logf.flush()
                if rc != 0:
                    _write_status("error", module=module, error="构建脚本返回非零",
                                  pid=proc.pid, log=str(log_path), started_at=started_at)
                    return
        _write_status("done", module=module, progress=100, message="构建完成",
                      pid=proc.pid if proc is not None else 0,
                      log=str(log_path), started_at=started_at)
    except Exception as e:  # noqa: BLE001
        if proc is not None:
            with contextlib.suppress(Exception):
                if proc.poll() is None:
                    kill_tree(proc)
        print(f"[module] build failed {type(e).__name__}: {e}", flush=True)
        _write_status("error", module=module, error="构建失败，请查看服务日志",
                      log=str(log_path), started_at=started_at)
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
