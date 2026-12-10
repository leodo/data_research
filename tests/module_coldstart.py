# -*- coding: utf-8 -*-
"""模块引导冷启动 / P0-P1 回归测试。

覆盖上一轮 review 修掉的 7 个缺陷，全部为独立断言：
  P0-1 新 clone（空 data/）边际量 327MB < 500MB 仍必须 consent（请求数超标）
  P0-2 data/ 清单缺失时入库默认清单可 fallback，且判定为需 consent
  P0-3 POST 无 Origin / 跨站 Origin 一律 403；同源放行
  P1-1 行业映射陈旧会重抓、失败沿用旧缓存
  P1-2 股票数下界单一常量，三处引用一致
  P1-3 catalog 刷新失败不再被静默吞掉
  P1-4 陈旧 running 状态被判为 error 而非无限轮询

运行：python -m tests.module_coldstart
"""
from __future__ import annotations

import datetime
import io
import json
import os
import subprocess
import sys
from pathlib import Path

from tests._harness import Suite, patched, temp_dir


class _H:
    """最小 handler：够 handle_api 用，不发真实网络。"""

    def __init__(self, path: str, origin: str = "", body: bytes = b""):
        self.path = path
        self.headers = {"Origin": origin} if origin else {}
        self.headers["Content-Length"] = str(len(body))
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.status = None
        self.sent: dict[str, str] = {}

    def send_response(self, code):
        self.status = code

    def send_header(self, k, v):
        self.sent[k] = v

    def end_headers(self):
        pass


def main() -> int:
    s = Suite("module coldstart / P0-P1")

    s.section("1/9 P0-1 新 clone 边际量小但仍需 consent")
    from workbench.pipeline import build_module_catalog as cat
    with temp_dir() as empty:
        with patched(cat, DATA=empty):
            m = cat.build()["modules"][0]
        s.check("空 data 边际体积 <500MB", m["marginal_mb"] < 500, str(m["marginal_mb"]))
        s.check("空 data 请求数 >500", m["est_requests"] > 500, str(m["est_requests"]))
        s.check("仍判定需 consent", m["consent_required"] is True)
        s.check("体积与请求数双超才更严", m["marginal_mb"] > 0 and m["est_requests"] > 0)

    s.section("2/9 P0-2 入库默认清单可冷启动 fallback（全部可构建模块）")
    default_path = cat.DEFAULT_OUT
    s.check("默认清单随代码入库存在", default_path.exists(), str(default_path))
    d = json.loads(default_path.read_text(encoding="utf-8"))
    dm = d["modules"][0]
    s.check("默认清单标记需 consent", dm["consent_required"] is True)
    s.check("默认清单所有资产视为缺失", all(not a["present"] for a in dm["assets"]))
    s.check("默认清单体积按最坏估计", dm["marginal_mb"] > 300, str(dm["marginal_mb"]))
    s.check("默认清单与注册表同 id", dm["id"] == cat.MODULES[0]["id"])
    s.check("默认清单模块顺序 == 派生清单",
            [m["id"] for m in d["modules"]] == [m["id"] for m in cat.MODULES],
            f"{[m['id'] for m in d['modules']]} vs {[m['id'] for m in cat.MODULES]}")
    s.check("默认清单不含只读模块（core/us/storage）",
            not ({m["id"] for m in d["modules"]} & {"core", "us", "storage"}),
            str(sorted(m["id"] for m in d["modules"])))
    required = {"id", "page", "title", "artifact", "assets", "build_step",
                "threshold_mb", "threshold_requests", "desc", "requires", "steps",
                "artifact_ready", "marginal_mb", "est_requests", "est_minutes",
                "consent_required"}
    s.check("默认清单字段兼容（含 requires/steps）",
            all(required <= set(m) for m in d["modules"]),
            str([sorted(required - set(m)) for m in d["modules"]]))
    s.check("默认清单 consent 公式一致",
            all(m["consent_required"] == ((not m["artifact_ready"]) and (
                m["marginal_mb"] > m["threshold_mb"]
                or m["est_requests"] > m.get("threshold_requests", 10**9)))
                for m in d["modules"]))
    s.check("option/futures/vix 冷启动需 consent",
            all(next(m for m in d["modules"] if m["id"] == mid)["consent_required"]
                for mid in ("option", "futures", "vix")))
    s.check("vix 冷启动含 own_iv + fg asset",
            [a["key"] for a in next(m for m in d["modules"] if m["id"] == "vix")["assets"]]
            == ["own_iv", "fg"])

    s.section("3/9 P0-3 POST 同源 Origin 强制校验 + 模块白名单")
    from workbench.services import module_build as mb
    from workbench.pages import BUILDABLE_MODULE_IDS
    body = b'{"id":"sector"}'
    with patched(mb, _current=None):
        h = _H("/api/module/build", origin="", body=body)
        mb.handle_api(h, "POST")
        s.check("无 Origin 拒绝 403", h.status == 403, str(h.status))
        h = _H("/api/module/build", origin="http://evil.example", body=body)
        mb.handle_api(h, "POST")
        s.check("跨站 Origin 拒绝 403", h.status == 403, str(h.status))
        h = _H("/api/module/build", origin="null", body=body)
        mb.handle_api(h, "POST")
        s.check("null Origin 拒绝 403", h.status == 403, str(h.status))
        h = _H("/api/module/status?id=sector", origin="")
        mb.handle_api(h, "GET")
        s.check("只读 GET 无 Origin 仍可用", h.status == 200, str(h.status))
    s.check("白名单 == BUILDABLE_MODULE_IDS", set(mb.ALLOWED_IDS) == set(BUILDABLE_MODULE_IDS),
            f"{sorted(mb.ALLOWED_IDS)} vs {sorted(BUILDABLE_MODULE_IDS)}")

    # 白名单受理只验证“进入后台任务”这一步：用假 Thread 记录，绝不真的起构建/写 data/。
    launched: list[tuple] = []

    class _NoThread:
        def __init__(self, target=None, args=(), kwargs=None, daemon=None, **_):
            self.args = tuple(args)

        def start(self):
            launched.append(self.args)

    for mid in ("option", "futures", "cb", "vix"):
        with patched(mb, _current=None), patched(mb.threading, Thread=_NoThread):
            h = _H("/api/module/build", origin="http://127.0.0.1:8000",
                   body=json.dumps({"id": mid}).encode())
            mb.handle_api(h, "POST")
            accepted = mb._current
        s.check(f"新模块 {mid} 可受理", h.status == 200 and accepted == mid,
                f"{h.status} current={accepted}")
    s.check("受理后进入后台任务（每个模块一次）",
            launched == [("option",), ("futures",), ("cb",), ("vix",)], str(launched))
    for mid in ("core", "us", "storage", "nope"):
        with patched(mb, _current=None):
            h = _H("/api/module/build", origin="http://127.0.0.1:8000",
                   body=json.dumps({"id": mid}).encode())
            mb.handle_api(h, "POST")
        s.check(f"非可构建 id {mid} 拒绝 404", h.status == 404, str(h.status))
    with patched(mb, _current="sector"):
        h = _H("/api/module/build", origin="http://127.0.0.1:8000",
               body=json.dumps({"id": "cb"}).encode())
        mb.handle_api(h, "POST")
        s.check("单任务锁：并发构建 409", h.status == 409, str(h.status))

    s.section("4/9 P1-1 行业映射陈旧检测")
    from workbench.pipeline import build_sector_cons as cons
    today = datetime.date(2026, 12, 10)
    s.check("无缓存视为陈旧", cons.is_stale(None, today))
    s.check("新缓存不陈旧",
            not cons.is_stale({"meta": {"as_of": "2026-12-09 00:00:00"}}, today))
    old = {"meta": {"as_of": "2026-11-01 00:00:00"}}
    s.check("超 7 天视为陈旧", cons.is_stale(old, today))
    s.check("坏 as_of 视为陈旧", cons.is_stale({"meta": {}}, today))
    # 真实行为：陈旧缓存 + 重抓失败 → 沿用旧缓存（源不可达不丢历史）
    stale = {"meta": {"as_of": "2026-11-01 00:00:00", "n_codes": 4902}}
    def boom():
        raise RuntimeError("源不可达")
    with patched(cons, load=lambda: stale, fetch=boom):
        got = cons.ensure()
    s.check("重抓失败沿用旧缓存", got is stale)
    src = __import__("pathlib").Path(cons.__file__).read_text(encoding="utf-8")
    s.check("ensure 有沿用旧缓存分支", "沿用旧缓存" in str(src))
    s.check("陈旧检测接入 ensure", "is_stale(cached)" in str(src))

    s.section("5/9 P1-2 股票数下界单一常量")
    from workbench.config import STOCK_FULL_CODES
    s.check("下界=5400", STOCK_FULL_CODES == 5400, str(STOCK_FULL_CODES))
    s.check("catalog 引用共享常量",
            cat.ASSETS["stock_daily"]["expect_files"] == STOCK_FULL_CODES)
    mod_src = __import__("pathlib").Path(
        "workbench/pipeline/build_sector_module.py").read_text(encoding="utf-8")
    cons_src = __import__("pathlib").Path(cons.__file__).read_text(encoding="utf-8")
    s.check("sector module 引用共享常量", "STOCK_FULL_CODES" in mod_src)
    s.check("行业映射引用共享常量", "STOCK_FULL_CODES" in cons_src)
    s.check("不再硬编码 4000", "< 4000" not in mod_src and "< 4000" not in cons_src)

    s.section("6/9 P1-3 catalog 刷新失败传播")
    crowd_src = __import__("pathlib").Path(
        "workbench/pipeline/build_sector_crowding.py").read_text(encoding="utf-8")
    s.check("刷新调用无 try 包裹", "try:" not in crowd_src.split("refresh_catalog()")[0][-120:])
    s.check("不再静默吞刷新异常", "刷新模块清单失败" not in crowd_src)

    s.section("7/9 P1-4 陈旧 running 状态重置")
    with temp_dir() as td:
        fake_status = td / "status.json"
        fake_status.write_text(json.dumps({
            "state": "running", "module": "sector", "progress": 35,
            "updated_at": "2026-12-01 00:00:00",
        }), encoding="utf-8")
        with patched(mb, STATUS=fake_status, _current=None):
            h = _H("/api/module/status?id=sector")
            mb.handle_api(h, "GET")
            out = json.loads(h.wfile.getvalue())
        s.check("陈旧 running 被判 error", out["state"] == "error", str(out))

    s.section("8/9 W5 Phase 2b 模块构建加固（日志落盘/进程组/超时杀树/心跳）")
    src = Path(mb.__file__).read_text(encoding="utf-8")
    s.check("构建日志路径 data/_runs/module_<id>.log",
            "_runs" in src and "module_{module}.log" in src)
    s.check("不再把全量构建日志留在内存", "capture_output" not in src)
    s.check("Popen 独立进程组/新会话",
            "start_new_session" in src and "CREATE_NEW_PROCESS_GROUP" in src)
    s.check("超时杀进程树（taskkill /T 复用 + POSIX killpg）",
            "_kill_tree" in src and "os.killpg" in src)
    s.check("心跳 30s、父进程 30 分钟判 stale",
            mb.HEARTBEAT_SEC == 30 and mb.STALE_RUNNING_SEC == 1800,
            f"{mb.HEARTBEAT_SEC} {mb.STALE_RUNNING_SEC}")

    with temp_dir("wb_mb_") as td:
        run_dir = td / "runs"
        status_path = td / "module_build_status.json"
        with patched(mb, RUN_DIR=run_dir):
            log_path = mb.build_log_path("sector")
        s.check("build_log_path = data/_runs/module_sector.log",
                log_path.parent == run_dir and log_path.name == "module_sector.log",
                str(log_path))

        # 8.1 正常路径：Popen 参数 / 日志文件 / 状态字段
        calls = []

        class _ProcOK:
            pid = 4321
            returncode = 0

            def wait(self, timeout=None):
                return 0

            def poll(self):
                return 0

        def _popen_ok(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return _ProcOK()

        with patched(mb, RUN_DIR=run_dir, STATUS=status_path,
                     BUILD_TIMEOUT_SEC=7200), \
                patched(mb.subprocess, Popen=_popen_ok):
            mb._run_build("sector")
        cmd, kwargs = calls[0]
        log_file = run_dir / "module_sector.log"
        done = json.loads(status_path.read_text(encoding="utf-8"))
        s.check("构建命令走模块入口",
                cmd == [sys.executable, "-m", "workbench.pipeline.build_sector_module"],
                str(cmd))
        s.check("Popen 无内存捕获参数", "capture_output" not in kwargs,
                str(list(kwargs)))
        s.check("stdout 落日志文件、stderr 合并",
                hasattr(kwargs.get("stdout"), "fileno")
                and kwargs.get("stderr") == subprocess.STDOUT,
                str({k: kwargs.get(k) for k in ("stdout", "stderr")}))
        if os.name == "nt":
            s.check("Windows 新进程组 CREATE_NEW_PROCESS_GROUP",
                    bool(kwargs.get("creationflags", 0)
                         & subprocess.CREATE_NEW_PROCESS_GROUP),
                    str(kwargs.get("creationflags")))
        else:
            s.check("POSIX 新会话 start_new_session",
                    kwargs.get("start_new_session") is True, str(kwargs))
        s.check("构建日志文件存在且含头部", log_file.exists()
                and "module_build sector start" in log_file.read_text(encoding="utf-8"),
                str(log_file))
        s.check("done 状态含 progress/pid/log/started_at/updated_at",
                done["state"] == "done" and done["progress"] == 100
                and done["pid"] == 4321 and done["log"].endswith("module_sector.log")
                and bool(done["started_at"]) and bool(done["updated_at"]), str(done))

        # 8.2 等待期间 TimeoutExpired 按心跳处理，刷新 updated_at 后继续等
        snaps = []

        class _ProcBeat(_ProcOK):
            def wait(self, timeout=None):
                snaps.append(json.loads(status_path.read_text(encoding="utf-8")))
                if len(snaps) == 1:
                    raise subprocess.TimeoutExpired(cmd="x", timeout=timeout)
                return 0

        with patched(mb, RUN_DIR=run_dir, STATUS=status_path,
                     BUILD_TIMEOUT_SEC=7200), \
                patched(mb.subprocess, Popen=lambda c, **k: _ProcBeat()):
            mb._run_build("sector")
        s.check("TimeoutExpired 视为心跳继续等待", len(snaps) >= 2, str(len(snaps)))
        s.check("心跳刷新 running/updated_at 且带 pid/log",
                snaps[0]["state"] == "running" and snaps[0]["progress"] == 35
                and snaps[1]["state"] == "running" and snaps[1]["progress"] == 50
                and snaps[1]["pid"] == 4321
                and str(snaps[1]["log"]).endswith("module_sector.log")
                and bool(snaps[1]["updated_at"]), str(snaps[1]))

        # 8.3 超时：进程树终止被调用 + error 状态（错误文本不回异常）
        killed = []

        class _ProcHang:
            pid = 999
            returncode = None

            def wait(self, timeout=None):
                return 0

            def poll(self):
                return None

        with patched(mb, RUN_DIR=run_dir, STATUS=status_path,
                     BUILD_TIMEOUT_SEC=0.0,
                     kill_tree=lambda proc: killed.append(proc)), \
                patched(mb.subprocess, Popen=lambda c, **k: _ProcHang()):
            mb._run_build("sector")
        timeout_st = json.loads(status_path.read_text(encoding="utf-8"))
        s.check("超时调用进程树终止", len(killed) == 1 and killed[0].pid == 999,
                str(len(killed)))
        s.check("超时状态 error 且不回异常文本",
                timeout_st["state"] == "error"
                and timeout_st["error"] == "构建超时，已终止"
                and "TimeoutExpired" not in timeout_st["error"]
                and "Traceback" not in timeout_st["error"], str(timeout_st))
        s.check("日志留超时痕迹",
                "kill tree" in log_file.read_text(encoding="utf-8"))

        # 8.4 非 0 退出：error 状态（错误文本仍为通用文案）
        class _ProcFail:
            pid = 7
            returncode = 2

            def wait(self, timeout=None):
                return 2

            def poll(self):
                return 2

        with patched(mb, RUN_DIR=run_dir, STATUS=status_path,
                     BUILD_TIMEOUT_SEC=7200), \
                patched(mb.subprocess, Popen=lambda c, **k: _ProcFail()):
            mb._run_build("sector")
        fail_st = json.loads(status_path.read_text(encoding="utf-8"))
        s.check("非 0 退出判 error 且不回异常文本",
                fail_st["state"] == "error"
                and fail_st["error"] == "构建脚本返回非零"
                and bool(fail_st["log"]), str(fail_st))

    s.section("9/9 W7 多模块 entry 映射（白名单 + 串行执行 + 中途失败中止）")
    s.check("ENTRY 覆盖全部可构建模块",
            set(mb.ENTRY_MODULES) == set(mb.ALLOWED_IDS),
            f"{sorted(mb.ENTRY_MODULES)} vs {sorted(mb.ALLOWED_IDS)}")
    s.check("vix 入口 = own_iv → fg → vix_panel（复用 DAG 模块入口）",
            mb.build_entries("vix") == (
                "workbench.pipeline.build_own_iv",
                "workbench.pipeline.build_fear_greed",
                "workbench.pipeline.build_vix_panel"),
            str(mb.build_entries("vix")))
    s.check("option 入口 = own_iv → option_chain",
            mb.build_entries("option") == (
                "workbench.pipeline.build_own_iv",
                "workbench.pipeline.build_option_chain"),
            str(mb.build_entries("option")))
    s.check("非白名单无入口", mb.build_entries("us") == () and mb.build_entries("nope") == ())

    with temp_dir("wb_mb_multi_") as td:
        run_dir = td / "runs"
        status_path = td / "status.json"
        calls: list[tuple[list[str], dict]] = []

        class _ProcOK2:
            pid = 1234
            returncode = 0

            def wait(self, timeout=None):
                return 0

            def poll(self):
                return 0

        def _popen_ok(cmd, **kwargs):
            calls.append((list(cmd), kwargs))
            return _ProcOK2()

        with patched(mb, RUN_DIR=run_dir, STATUS=status_path,
                     BUILD_TIMEOUT_SEC=7200), \
                patched(mb.subprocess, Popen=_popen_ok):
            mb._run_build("vix")
        cmds = [cmd for cmd, _ in calls]
        expect_cmds = [[sys.executable, "-m", entry] for entry in mb.build_entries("vix")]
        s.check("多入口按 ENTRY 顺序串行执行", cmds == expect_cmds,
                f"{cmds} vs {expect_cmds}")
        vix_log = run_dir / "module_vix.log"
        log_text = vix_log.read_text(encoding="utf-8")
        s.check("同一日志文件逐步骤留痕",
                "module_build vix start" in log_text
                and "step 2/3" in log_text and "step 3/3" in log_text,
                log_text[-300:])
        s.check("多入口每个子进程都直写同一日志（不捕获内存）",
                all(hasattr(kwargs.get("stdout"), "fileno")
                    and kwargs.get("stderr") == subprocess.STDOUT
                    for _, kwargs in calls),
                str({k: v for k, v in calls[0][1].items() if k in ("stdout", "stderr")}))
        vix_st = json.loads(status_path.read_text(encoding="utf-8"))
        s.check("多入口完成状态 done/100/日志路径",
                vix_st["state"] == "done" and vix_st["progress"] == 100
                and vix_st["log"].endswith("module_vix.log"), str(vix_st))

        # 中途失败：第 1 步非 0 退出即中止，不跑第 2 步。
        cmds.clear()

        class _ProcFirstFail(_ProcOK2):
            returncode = 3

        def _popen_first_fail(cmd, **kwargs):
            cmds.append(list(cmd))
            return _ProcFirstFail()

        with patched(mb, RUN_DIR=run_dir, STATUS=status_path,
                     BUILD_TIMEOUT_SEC=7200), \
                patched(mb.subprocess, Popen=_popen_first_fail):
            mb._run_build("option")
        abort_st = json.loads(status_path.read_text(encoding="utf-8"))
        s.check("前一步失败即中止（option 只跑 1/2 步）",
                len(cmds) == 1 and "build_option_chain" not in cmds[0][-1],
                f"cmds={cmds}")
        s.check("中途失败判 error 且不回异常文本",
                abort_st["state"] == "error"
                and abort_st["error"] == "构建脚本返回非零", str(abort_st))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
