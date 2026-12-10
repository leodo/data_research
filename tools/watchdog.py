#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""start_site 守护进程：崩溃自动拉起，指数退避 + 熔断，不碰任何数据。

用法：
    python tools/watchdog.py                  # 前台守护：拉起 start_site 并等待
    python tools/watchdog.py --once           # 只检查/拉起一次，子进程退出后返回
    python tools/watchdog.py --dry-run        # 只打印将做什么（不取锁、不启动）
    python tools/watchdog.py --interval=10    # 发现已有实例时的轮询间隔（秒）
    python tools/watchdog.py -- --no-browser  # "--" 之后的参数透传给 start_site.py

行为：
- 单实例：watchdog 自身持有 ``data/_watchdog.lock``；start_site 用 ``data/_run.lock``。
  拉起前先探测后者，已有服务实例时等待（``--once`` 直接跳过），不重复拉起。
- 启动 ``python start_site.py``，前台等待其退出；正常退出（0）不重启。
- 非 0 退出：10s/30s/60s 指数退避重试，最近 1 小时最多拉起 5 次；
  超过即熔断（写 CRITICAL 日志，exit=3，不再拉起，防止重启风暴）。
- 退避计数持久化在 ``data/_runs/watchdog_state.json``：``--once`` 跨进程同样受限，
  外部计划任务也不会把熔断绕成无限重启。
- 日志 ``data/_runs/watchdog.log``；只负责拉起进程，不修改数据、不跳步、
  不杀已有实例。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench.core import DATA, atomic_write_text, try_lock  # noqa: E402

RUN_DIR = DATA / "_runs"
LOG_PATH = RUN_DIR / "watchdog.log"
STATE_PATH = RUN_DIR / "watchdog_state.json"
WATCHDOG_LOCK = DATA / "_watchdog.lock"
SITE_LOCK = DATA / "_run.lock"
START_SITE = ROOT / "start_site.py"

BACKOFF_SEC = (10.0, 30.0, 60.0)   # 指数退避 10/30/60s，之后封顶 60s
MAX_RESTARTS_PER_HOUR = 5          # 最近 1 小时最多拉起次数
WINDOW_SEC = 3600.0
POLL_SEC = 5.0                     # 已有实例时的轮询间隔
EXIT_FUSED = 3                     # 熔断退出码（0=正常，1=子进程失败，2=参数错误）

USAGE = ("用法：python tools/watchdog.py [--once|--dry-run] [--interval=秒] "
         "[-- <透传给 start_site.py 的参数>]")


def log(msg: str, level: str = "INFO", *, path=None) -> None:
    """追加一行到 watchdog.log 并回显；path=None 时只回显（dry-run 不落盘）。"""
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} [{level}] {msg}"
    print(line, flush=True)
    if path is None:
        return
    try:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as e:
        print(f"{datetime.now():%Y-%m-%d %H:%M:%S} [WARN] 写日志失败：{type(e).__name__}",
              flush=True)


def _console_python() -> str:
    """守护自身可能由 pythonw.exe（无窗口）启动；拉起站点时必须换回 python.exe。

    否则崩溃恢复出来的站点也会没有窗口，用户既看不到日志也无法关窗口停服务。
    """
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        candidate = Path(exe).with_name("python.exe")
        if candidate.exists():
            return str(candidate)
    return exe


def child_cmd(extra=()) -> list[str]:
    """拉起 start_site 的命令；extra 为用户透传参数。"""
    return [_console_python(), str(START_SITE), *extra]


def spawn_child(extra=()) -> subprocess.Popen:
    """拉起 start_site 子进程（工作目录=仓库根，与手动启动一致）。

    pythonw 父进程没有控制台，显式给站点新开一个控制台窗口；普通 python 父进程
    保持默认继承（测试与手动命令行启动的行为不变）。
    """
    flags = 0
    if sys.platform == "win32" and sys.executable.lower().endswith("pythonw.exe"):
        flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    return subprocess.Popen(child_cmd(extra), cwd=str(ROOT), creationflags=flags)


def backoff_delay(failures: int) -> float:
    """第 n 次连续失败后的退避秒数：10/30/60，之后封顶 60。"""
    try:
        idx = max(0, min(int(failures) - 1, len(BACKOFF_SEC) - 1))
    except (TypeError, ValueError):
        idx = 0
    return BACKOFF_SEC[idx]


def prune_restarts(restarts, *, now=None, window: float = WINDOW_SEC) -> list[float]:
    """只保留最近 window 秒内的拉起时间戳（升序、忽略脏值）。"""
    now = time.time() if now is None else now
    kept = []
    for raw in restarts or ():
        try:
            ts = float(raw)
        except (TypeError, ValueError):
            continue
        if 0 <= now - ts < window:
            kept.append(ts)
    return sorted(kept)


def is_fused(restarts, *, now=None) -> bool:
    """最近 1 小时拉起次数达到上限即熔断。"""
    return len(prune_restarts(restarts, now=now)) >= MAX_RESTARTS_PER_HOUR


def load_restarts(path=None) -> list[float]:
    """读持久化的拉起时间戳；缺失/损坏一律按空处理（不阻断守护）。"""
    target = Path(STATE_PATH if path is None else path)
    try:
        obj = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    raw = obj.get("restarts") if isinstance(obj, dict) else None
    return prune_restarts(raw)


def save_restarts(restarts, path=None) -> list[float]:
    """原子写回窗口内的拉起时间戳。"""
    target = Path(STATE_PATH if path is None else path)
    kept = prune_restarts(restarts)
    try:
        atomic_write_text(target, json.dumps({"_schema": 1, "restarts": kept},
                                             ensure_ascii=False))
    except OSError as e:
        log(f"状态文件写入失败：{type(e).__name__}", "WARN")
    return kept


def instance_running(lock_path=None) -> bool:
    """探测 start_site 是否已在运行：拿不到 data/_run.lock 即视为运行中。"""
    handle = try_lock(str(SITE_LOCK if lock_path is None else lock_path))
    if handle is None:
        return True
    handle.release()
    return False


def _record_failure(restarts) -> list[float]:
    """记一次拉起失败并持久化；返回窗口内的新列表。"""
    return save_restarts([*restarts, time.time()])


def _log_fused(restarts, path) -> None:
    log(f"熔断：最近 1 小时已拉起 {len(restarts)} 次（上限 {MAX_RESTARTS_PER_HOUR}），"
        "不再自动重启；请排查 start_site 日志后手动启动", "CRITICAL", path=path)


def _abnormal_exit_code(rc) -> int:
    """子进程退出码归一：0<rc<126 原样返回，其余（含负值）记 1。"""
    return rc if isinstance(rc, int) and 0 < rc < 126 else 1


def run_once(*, extra=(), log_path=None) -> int:
    """只拉起一次：成功/跳过返回 0；子进程非 0 返回其码；熔断返回 3。"""
    path = LOG_PATH if log_path is None else log_path
    if instance_running():
        log("已有 start_site 实例在运行（data/_run.lock 被占用），跳过本次拉起",
            path=path)
        return 0
    restarts = load_restarts()
    if is_fused(restarts):
        _log_fused(restarts, path)
        return EXIT_FUSED
    try:
        proc = spawn_child(extra)
    except (OSError, ValueError) as e:
        log(f"拉起 start_site 失败：{type(e).__name__}: {e}", "ERROR", path=path)
        restarts = _record_failure(restarts)
        if is_fused(restarts):
            _log_fused(restarts, path)
            return EXIT_FUSED
        return 1
    log(f"已拉起 start_site pid={proc.pid}；等待退出…", path=path)
    try:
        rc = proc.wait()
    except KeyboardInterrupt:
        log("watchdog 收到中断；不主动终止已在运行的 start_site", "WARN", path=path)
        return 0
    if rc == 0:
        log(f"start_site 正常退出 rc=0（pid={proc.pid}），不重启", path=path)
        return 0
    restarts = _record_failure(restarts)
    log(f"start_site 异常退出 rc={rc}；最近 1 小时已拉起 {len(restarts)} 次",
        "WARN", path=path)
    if is_fused(restarts):
        _log_fused(restarts, path)
        return EXIT_FUSED
    log(f"--once 模式不自动重试；如需再次拉起，建议至少等待 "
        f"{backoff_delay(len(restarts)):g}s（退避）", path=path)
    return _abnormal_exit_code(rc)


def run_loop(*, extra=(), log_path=None, interval: float = POLL_SEC,
             sleep=time.sleep) -> int:
    """前台守护：拉起→等待→异常退避重启；正常退出/熔断/中断时返回。"""
    path = LOG_PATH if log_path is None else log_path
    log(f"watchdog 启动（前台守护）；日志 {path}", path=path)
    waiting = False
    while True:
        if instance_running():
            if not waiting:
                log(f"已有 start_site 实例在运行，等待其退出（每 {interval:g}s 探测）",
                    path=path)
                waiting = True
            sleep(max(0.0, float(interval)))
            continue
        waiting = False
        restarts = load_restarts()
        if is_fused(restarts):
            _log_fused(restarts, path)
            return EXIT_FUSED
        try:
            proc = spawn_child(extra)
        except (OSError, ValueError) as e:
            log(f"拉起 start_site 失败：{type(e).__name__}: {e}", "ERROR", path=path)
            restarts = _record_failure(restarts)
            if is_fused(restarts):
                _log_fused(restarts, path)
                return EXIT_FUSED
            delay = backoff_delay(len(restarts))
            log(f"{delay:g}s 后重试拉起", path=path)
            sleep(delay)
            continue
        log(f"已拉起 start_site pid={proc.pid}；等待退出…", path=path)
        try:
            rc = proc.wait()
        except KeyboardInterrupt:
            log("watchdog 收到中断；不主动终止已在运行的 start_site", "WARN", path=path)
            return 0
        if rc == 0:
            log(f"start_site 正常退出 rc=0（pid={proc.pid}），不重启；watchdog 退出",
                path=path)
            return 0
        restarts = _record_failure(restarts)
        log(f"start_site 异常退出 rc={rc}；最近 1 小时已拉起 {len(restarts)} 次",
            "WARN", path=path)
        if is_fused(restarts):
            _log_fused(restarts, path)
            return EXIT_FUSED
        delay = backoff_delay(len(restarts))
        log(f"{delay:g}s 后重启", path=path)
        sleep(delay)


def parse_args(argv) -> dict:
    """解析命令行：未知选项报错；``--`` 之后原样透传给 start_site。"""
    opts = {"once": False, "dry_run": False, "interval": POLL_SEC, "extra": ()}
    extra: list[str] = []
    passthrough = False
    for arg in argv:
        if passthrough:
            extra.append(arg)
            continue
        if arg == "--":
            passthrough = True
        elif arg == "--once":
            opts["once"] = True
        elif arg == "--dry-run":
            opts["dry_run"] = True
        elif arg.startswith("--interval="):
            try:
                opts["interval"] = max(1.0, float(arg.split("=", 1)[1]))
            except ValueError as e:
                raise ValueError(f"--interval 需要数字：{arg}") from e
        elif arg in ("-h", "--help"):
            opts["help"] = True
        elif arg.startswith("-"):
            raise ValueError(f"未知参数：{arg}")
        else:
            extra.append(arg)
    opts["extra"] = tuple(extra)
    return opts


def _print_dry_run(opts) -> None:
    """dry-run 只打印，不取锁/不探测实例/不启动子进程/不写日志。"""
    print("[干跑] 只打印，不取锁、不探测实例、不启动子进程、不写日志。实际运行时：")
    print(f"  命令: {' '.join(child_cmd(opts['extra']))}")
    print(f"  start_site 实例锁: {SITE_LOCK}（已占用则等待/跳过）")
    print(f"  watchdog 单实例锁: {WATCHDOG_LOCK}")
    print(f"  日志: {LOG_PATH}")
    print(f"  退避状态: {STATE_PATH}")
    print(f"  失败退避: {'/'.join(f'{d:g}' for d in BACKOFF_SEC)} 秒；"
          f"最近 1 小时最多 {MAX_RESTARTS_PER_HOUR} 次，超限熔断 exit={EXIT_FUSED}")
    print(f"  模式: {'--once 只拉起一次' if opts['once'] else '前台守护（正常退出 0 即停止）'}")


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        opts = parse_args(argv)
    except ValueError as e:
        print(f"参数错误：{e}", flush=True)
        print(USAGE, flush=True)
        return 2
    if opts.get("help"):
        print(__doc__)
        return 0
    if opts["dry_run"]:
        _print_dry_run(opts)
        return 0

    # watchdog 自身单实例：第二个 watchdog 直接退出，避免双守护互抢拉起。
    handle = try_lock(str(WATCHDOG_LOCK))
    if handle is None:
        log("另一个 watchdog 实例正在运行（data/_watchdog.lock 被占用），退出",
            path=LOG_PATH)
        return 0
    try:
        log(f"watchdog 获取单实例锁 {WATCHDOG_LOCK}", path=LOG_PATH)
        if opts["once"]:
            return run_once(extra=opts["extra"], log_path=LOG_PATH)
        return run_loop(extra=opts["extra"], log_path=LOG_PATH,
                        interval=opts["interval"])
    except KeyboardInterrupt:
        log("watchdog 被中断（KeyboardInterrupt），退出", "WARN", path=LOG_PATH)
        return 0
    finally:
        handle.release()


if __name__ == "__main__":
    raise SystemExit(main())
