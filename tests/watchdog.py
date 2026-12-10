# -*- coding: utf-8 -*-
"""watchdog（tools/watchdog.py）：干跑/单实例/退避/熔断/锁冲突，全程 mock subprocess。

运行：python -m tests.watchdog

约束：零网络；不拉起真实 start_site；日志/状态/锁全部落临时目录；不写仓库 data/。
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import time
from pathlib import Path

from tests._harness import Suite, patched, temp_dir
from workbench.core import try_lock as real_try_lock

ROOT = Path(__file__).resolve().parents[1]
# tools/ 无 __init__.py（命名空间包），与 tests.ops_check 的导入方式一致。
from tools import watchdog as wd  # noqa: E402


class _FakeLock:
    """假锁句柄：记录 release，避免碰真实锁文件。"""

    def __init__(self):
        self.released = False

    def release(self):
        self.released = True


class _FakeProc:
    """假子进程：按脚本顺序返回退出码，记录 wait 调用次数。"""

    def __init__(self, rcs, pid: int = 4321):
        self._rcs = list(rcs)
        self.pid = pid
        self.calls = 0

    def wait(self, timeout=None):
        self.calls += 1
        return self._rcs.pop(0) if self._rcs else 0


def _paths(tmp: Path) -> dict:
    """把 watchdog 的所有落盘路径隔离到临时目录。"""
    return dict(LOG_PATH=tmp / "watchdog.log", STATE_PATH=tmp / "_state.json",
                WATCHDOG_LOCK=tmp / "_watchdog.lock", SITE_LOCK=tmp / "_run.lock")


def _no_spawn(*_a, **_k):
    raise AssertionError("本用例不应拉起子进程")


def _read_log(tmp: Path) -> str:
    path = tmp / "watchdog.log"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def main() -> int:
    s = Suite("watchdog")

    s.section("1/9 退避/窗口/熔断纯函数")
    s.check("第 1 次失败退避 10s", wd.backoff_delay(1) == 10, str(wd.backoff_delay(1)))
    s.check("第 2 次失败退避 30s", wd.backoff_delay(2) == 30)
    s.check("第 3 次失败退避 60s", wd.backoff_delay(3) == 60)
    s.check("退避封顶 60s", wd.backoff_delay(9) == 60)
    now = 1_000_000.0
    mixed = [now - 4000, "bad", now - 100, now - 30]
    kept = wd.prune_restarts(mixed, now=now)
    s.check("窗口裁剪旧记录/脏值", kept == [now - 100, now - 30], str(kept))
    s.check("4 次未熔断", not wd.is_fused([now - i for i in range(4)], now=now))
    s.check("5 次熔断", wd.is_fused([now - i for i in range(5)], now=now))
    s.check("窗口外不计入熔断",
            not wd.is_fused([now - 3601 - i for i in range(5)], now=now))
    with temp_dir("wb_wd_state_") as tmp:
        state_path = tmp / "state.json"
        real = time.time()
        kept = wd.save_restarts([real - 10, real - 7200], path=state_path)
        s.check("退避状态往返（窗口内保留/窗口外丢弃）",
                kept == [real - 10] and wd.load_restarts(state_path) == [real - 10],
                f"{kept} {wd.load_restarts(state_path)}")

    s.section("2/9 --dry-run 不取锁、不探测、不启动、不写日志")
    with temp_dir("wb_wd_") as tmp:
        calls = []

        def _forbidden(*a, **k):
            calls.append(a)
            raise AssertionError("dry-run 不应取锁/探测/启动子进程")

        buf = io.StringIO()
        with patched(wd, try_lock=_forbidden, instance_running=_forbidden,
                     spawn_child=_forbidden, **_paths(tmp)):
            with contextlib.redirect_stdout(buf):
                rc = wd.main(["--dry-run"])
        out = buf.getvalue()
        s.check("dry-run 返回 0", rc == 0, str(rc))
        s.check("dry-run 无任何副作用调用", not calls, str(calls[:2]))
        s.check("dry-run 打印计划", "干跑" in out and "start_site.py" in out, out[-300:])
        s.check("dry-run 不写日志/状态", not (tmp / "watchdog.log").exists()
                and not (tmp / "_state.json").exists())

    s.section("3/9 实例探测复用 data/_run.lock（真实文件锁）")
    with temp_dir("wb_wd_") as tmp:
        lock_file = tmp / "_run.lock"
        s.check("无实例时不占用锁", wd.instance_running(str(lock_file)) is False)
        held = real_try_lock(str(lock_file))
        try:
            s.check("锁被占用视为实例运行中", wd.instance_running(str(lock_file)) is True)
        finally:
            held.release()
        s.check("实例退出后恢复未运行", wd.instance_running(str(lock_file)) is False)

    s.section("4/9 --once：无实例时拉起一次，正常退出不重启")
    with temp_dir("wb_wd_") as tmp:
        proc = _FakeProc([0])
        spawned = []
        lock = _FakeLock()

        def _spawn(extra=()):
            spawned.append(extra)
            return proc

        with patched(wd, try_lock=lambda p: lock,
                     instance_running=lambda *a, **k: False,
                     spawn_child=_spawn, **_paths(tmp)):
            rc = wd.main(["--once"])
        text = _read_log(tmp)
        s.check("--once 拉起一次返回 0", rc == 0 and spawned == [()], f"{rc} {spawned}")
        s.check("获取并释放 watchdog 单实例锁", lock.released is True)
        s.check("日志记录拉起/正常退出", "已拉起 start_site pid=4321" in text
                and "不重启" in text, text[-300:])
        s.check("正常退出不写退避状态", not (tmp / "_state.json").exists())

    s.section("5/9 --once：已有实例时跳过")
    with temp_dir("wb_wd_") as tmp:
        with patched(wd, try_lock=lambda p: _FakeLock(),
                     instance_running=lambda *a, **k: True,
                     spawn_child=_no_spawn, **_paths(tmp)):
            rc = wd.main(["--once"])
        text = _read_log(tmp)
        s.check("有实例时 --once 跳过返回 0", rc == 0, str(rc))
        s.check("跳过时不拉起子进程", "跳过本次拉起" in text, text[-300:])

    s.section("6/9 watchdog 单实例锁冲突")
    with temp_dir("wb_wd_") as tmp:
        with patched(wd, try_lock=lambda p: None,
                     instance_running=_no_spawn, spawn_child=_no_spawn,
                     **_paths(tmp)):
            rc = wd.main(["--once"])
        text = _read_log(tmp)
        s.check("锁冲突返回 0 不拉起", rc == 0, str(rc))
        s.check("日志说明另一个 watchdog 在运行", "另一个 watchdog 实例" in text, text[-300:])

    s.section("7/9 前台守护：异常退出指数退避后恢复")
    with temp_dir("wb_wd_") as tmp:
        proc = _FakeProc([1, 1, 1, 0])
        spawns = []
        sleeps = []

        def _spawn(extra=()):
            spawns.append(extra)
            return proc

        with patched(wd, try_lock=lambda p: _FakeLock(),
                     instance_running=lambda *a, **k: False,
                     spawn_child=_spawn, **_paths(tmp)):
            rc = wd.run_loop(log_path=tmp / "watchdog.log", interval=0.0,
                             sleep=lambda d: sleeps.append(d))
        text = _read_log(tmp)
        s.check("3 次异常后退避并最终返回 0", rc == 0, str(rc))
        s.check("共拉起 4 次", len(spawns) == 4, str(len(spawns)))
        s.check("退避序列 10/30/60s", sleeps == [10.0, 30.0, 60.0], str(sleeps))
        s.check("每次异常退避都写日志", text.count("异常退出 rc=1") == 3, text[-500:])
        state = json.loads((tmp / "_state.json").read_text(encoding="utf-8"))
        s.check("失败次数持久化", len(state["restarts"]) == 3, str(state))

    s.section("8/9 前台守护：1 小时 5 次上限熔断")
    with temp_dir("wb_wd_") as tmp:
        proc = _FakeProc([1, 1, 1, 1, 1])
        spawns = []
        sleeps = []

        def _spawn(extra=()):
            spawns.append(extra)
            return proc

        with patched(wd, try_lock=lambda p: _FakeLock(),
                     instance_running=lambda *a, **k: False,
                     spawn_child=_spawn, **_paths(tmp)):
            rc = wd.run_loop(log_path=tmp / "watchdog.log", interval=0.0,
                             sleep=lambda d: sleeps.append(d))
        text = _read_log(tmp)
        s.check("第 5 次异常后熔断返回 3", rc == 3, str(rc))
        s.check("熔断前最多拉起 5 次", len(spawns) == 5, str(len(spawns)))
        s.check("第 5 次失败后不再退避等待", sleeps == [10.0, 30.0, 60.0, 60.0],
                str(sleeps))
        s.check("熔断写 CRITICAL 日志", "[CRITICAL] 熔断" in text, text[-300:])
        state = json.loads((tmp / "_state.json").read_text(encoding="utf-8"))
        s.check("熔断后状态保留 5 次记录", len(state["restarts"]) == 5, str(state))

    s.section("9/9 持久化熔断与 --once 失败语义")
    with temp_dir("wb_wd_") as tmp:
        state = {"_schema": 1, "restarts": [time.time() - i for i in range(5)]}
        (tmp / "_state.json").write_text(json.dumps(state), encoding="utf-8")
        with patched(wd, try_lock=lambda p: _FakeLock(),
                     instance_running=lambda *a, **k: False,
                     spawn_child=_no_spawn, **_paths(tmp)):
            rc = wd.main(["--once"])
        s.check("跨进程已熔断时 --once 返回 3", rc == 3, str(rc))
        s.check("跨进程熔断日志", "熔断" in _read_log(tmp), _read_log(tmp)[-300:])

    with temp_dir("wb_wd_") as tmp:
        proc = _FakeProc([7])
        with patched(wd, try_lock=lambda p: _FakeLock(),
                     instance_running=lambda *a, **k: False,
                     spawn_child=lambda extra=(): proc, **_paths(tmp)):
            rc = wd.main(["--once"])
        state = json.loads((tmp / "_state.json").read_text(encoding="utf-8"))
        s.check("--once 子进程异常码透传", rc == 7, str(rc))
        s.check("--once 异常退出记录退避状态", len(state["restarts"]) == 1, str(state))

    s.section("附加：mock subprocess.Popen 校验子命令/工作目录/参数透传")
    calls = []

    class _P:
        pid = 999

    def _fake_popen(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return _P()

    with patched(wd.subprocess, Popen=_fake_popen), \
            patched(wd, START_SITE=ROOT / "start_site.py"):
        child = wd.spawn_child(("--no-browser",))
    cmd, kwargs = calls[0]
    s.check("mock subprocess.Popen 被调用", len(calls) == 1 and child.pid == 999)
    s.check("命令为 python start_site.py 且透传参数",
            cmd[0] == sys.executable and cmd[1].endswith("start_site.py")
            and cmd[2] == "--no-browser", str(cmd))
    s.check("cwd=仓库根", str(Path(kwargs.get("cwd", ""))) == str(ROOT),
            str(kwargs.get("cwd")))

    s.section("附加：参数校验")
    s.check("未知参数返回 2", wd.main(["--bogus"]) == 2)
    s.check("--interval 非数字返回 2", wd.main(["--interval=abc"]) == 2)
    parsed = wd.parse_args(["--once", "--", "--no-browser"])
    s.check("--once 解析", parsed["once"] is True and parsed["extra"] == ("--no-browser",),
            str(parsed))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
