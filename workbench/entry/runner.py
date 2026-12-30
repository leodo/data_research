# -*- coding: utf-8 -*-
"""DAG 执行器：按层并行跑子进程，超时杀进程树，写 JSONL run log。

与 `start_site` 解耦：路径、状态写入、产物校验都以回调注入，便于测试与复用。
"""
from __future__ import annotations

import contextlib
import datetime
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Callable

_LOG_LOCK = threading.Lock()


@dataclass
class RunnerContext:
    base: str
    step_state_path: str
    run_dir: str
    stamp_outputs: Callable
    record_state: Callable
    validate_step: Callable
    default_timeout: int = 1800
    workers: int = 1


def _run_log_path(ctx: RunnerContext) -> str:
    os.makedirs(ctx.run_dir, exist_ok=True)
    cutoff = time.time() - 30 * 86400
    for old in pathlib.Path(ctx.run_dir).glob("*.jsonl"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError as e:
            print(f"[提示] 清理旧 run log 失败：{type(e).__name__}", flush=True)
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    return os.path.join(ctx.run_dir, ts + ".jsonl")


def _append_jsonl(path: str, obj: dict) -> None:
    with _LOG_LOCK:
        try:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        except OSError as e:
            print(f"[提示] run log 写入失败：{type(e).__name__}", flush=True)


def _kill_tree(proc) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True)
        else:
            proc.kill()
    except Exception as e:  # noqa: BLE001
        print(f"[提示] 终止进程失败：{type(e).__name__}", flush=True)


def levels(plan) -> list[list]:
    """按 depends 分层；未在 plan 内的依赖视为已满足。"""
    keys = {s["key"]: s for s in plan}
    deps = {k: {d for d in s.get("depends", ()) if d in keys} for k, s in keys.items()}
    out, done = [], set()
    while len(done) < len(keys):
        lvl = [k for k in keys if k not in done and deps[k] <= done]
        if not lvl:
            # 依赖环兜底：不再静默合并成一层，显式报出环内步骤便于修 depends。
            lvl = [k for k in keys if k not in done]
            print(f"[levels] 依赖环：剩余 {len(lvl)} 步无法分层，合并一层执行："
                  f"{', '.join(lvl)}", flush=True)
        out.append([keys[k] for k in lvl])
        done |= set(lvl)
    return out


def _run_one(ctx: RunnerContext, s, idx, total, deep, force, run_log) -> dict:
    print(f"[更新 {idx}/{total}] {s['label']} ({s['module']})...", flush=True)
    t0 = time.time()
    started = datetime.datetime.now().isoformat(timespec="seconds")
    probe_before = s["probe"]()
    timed_out = False
    rc = None
    try:
        env = dict(os.environ)
        env["PYTHONPATH"] = ctx.base + os.pathsep + env.get("PYTHONPATH", "")
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONWARNINGS"] = "ignore"
        if ctx.workers > 1:
            env["WORKBENCH_GLOBAL_THROTTLE"] = "1"
        # 经 logstamp 启动：子进程的 print 也带 [MM-DD HH:MM:SS]（进度条回车刷新原样透传）
        cmd = [sys.executable, "-m", "workbench.logstamp", s["module"]]
        if deep:
            cmd.append("--force")
        timeout = int(s.get("timeout", ctx.default_timeout))
        proc = subprocess.Popen(cmd, cwd=ctx.base, env=env)
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            print(f"[超时] {s['label']} 超过 {timeout} 秒，终止进程树", flush=True)
            _kill_tree(proc)
            with contextlib.suppress(Exception):
                proc.wait(timeout=10)
            rc = -1
        ok = rc == 0
    except Exception as e:
        print(f"[错误] {s['label']} 更新进程启动失败：{e}", flush=True)
        ok = False
    if ok:
        issues = ctx.validate_step(s["key"])
        if issues:
            ok = False
            print(f"[契约] {s['label']} 产物不合格：{'；'.join(issues[:3])}", flush=True)
    got = s["probe"]()
    advanced = bool(got) and (not probe_before or str(got) > str(probe_before))
    # 上游触发的同日重算（计划器置 upstream_only）：探针运行前已到位，「前进」
    # 无从谈起；只要产物没有倒退就不判失败。倒退仍由契约校验与下一轮计划的
    # 落后判据兜底。
    holding = bool(got) and (not probe_before or str(got) >= str(probe_before))
    if (ok and s.get("require_advance") and not (deep or force)
            and not advanced and not (s.get("upstream_only") and holding)):
        ok = False
        print(f"[判据] {s['label']} 探针未前进（{probe_before or '—'} → {got or '—'}）", flush=True)
    if ok:
        ctx.stamp_outputs(s)
    duration = round(time.time() - t0, 1)
    ctx.record_state(s["key"], ok, f"产物 {got or '—'}")
    rec = {
        "step": s["key"], "label": s["label"], "module": s["module"],
        "started": started, "duration_s": duration, "rc": rc,
        "timeout": timed_out, "ok": ok, "advanced": advanced,
        "probe_before": probe_before, "probe_after": got,
    }
    _append_jsonl(run_log, rec)
    print(f"[{'完成' if ok else '失败'}] {s['label']} 耗时 {duration:.1f} 秒；数据 {got or '—'}",
          flush=True)
    return rec


def run_steps(plan, ctx: RunnerContext, deep=False, force=False, workers=1) -> bool:
    total = len(plan)
    t_all = time.time()
    run_log = _run_log_path(ctx)
    all_ok = True

    if workers <= 1:
        failed = set()
        for i, s in enumerate(plan, 1):
            blocked = set(s.get("depends", ())) & failed
            if blocked:
                failed.add(s["key"])
                all_ok = False
                ctx.record_state(s["key"], False, "上游失败")
                _append_jsonl(run_log, {"step": s["key"], "label": s["label"],
                                        "ok": False, "blocked": True})
                print(f"[跳过] {s['label']}：上游失败 {sorted(blocked)}", flush=True)
                continue
            rec = _run_one(ctx, s, i, total, deep, force, run_log)
            all_ok = all_ok and rec["ok"]
            if not rec["ok"]:
                failed.add(s["key"])
    else:
        failed = set()
        done = 0
        for level in levels(plan):
            ready = [s for s in level if not (set(s.get("depends", ())) & failed)]
            for s in level:
                if s in ready:
                    continue
                done += 1
                failed.add(s["key"])
                all_ok = False
                ctx.record_state(s["key"], False, "上游失败")
                _append_jsonl(run_log, {"step": s["key"], "label": s["label"],
                                        "ok": False, "blocked": True})
                print(f"[跳过] {s['label']}：上游失败", flush=True)
            if not ready:
                continue
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futs = {ex.submit(_run_one, ctx, s, done + j + 1, total,
                                  deep, force, run_log): s
                        for j, s in enumerate(ready)}
                for fut in as_completed(futs):
                    rec = fut.result()
                    all_ok = all_ok and rec["ok"]
                    if not rec["ok"]:
                        failed.add(rec["step"])
            done += len(ready)

    print(f"[汇总] {total} 步，总耗时 {(time.time() - t_all) / 60:.1f} 分钟，"
          f"并行 {max(1, int(workers))}，日志 {run_log}", flush=True)
    return all_ok
