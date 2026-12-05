# -*- coding: utf-8 -*-
"""DAG runner：成功/超时/run log 字段。

运行：python -m tests.runner_check
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite, patched, temp_dir
from workbench.entry import start_site as ss


def main() -> int:
    s = Suite("runner check")
    with temp_dir("wb_runner_") as tmp:
        with patched(ss, STEP_STATE=str(tmp / "step_state.json"),
                     RUN_DIR=str(tmp / "runs")):
            fast = {"key": "fast", "label": "fast", "module": "tests._ok_step",
                    "probe": lambda: "2026-11-30", "timeout": 30}
            s.check("成功步骤 ok", ss.run_steps([fast]) is True)
            slow = {"key": "slow", "label": "slow", "module": "tests._slow_step",
                    "probe": lambda: None, "timeout": 1}
            s.check("超时步骤判失败", ss.run_steps([slow]) is False)
            same = {"key": "same", "label": "same", "module": "tests._ok_step",
                    "probe": lambda: "2026-11-30", "require_advance": True}
            s.check("探针未前进判失败", ss.run_steps([same]) is False)
            p1 = {"key": "p1", "label": "p1", "module": "tests._ok_step",
                  "probe": lambda: "2026-11-30"}
            p2 = {"key": "p2", "label": "p2", "module": "tests._ok_step",
                  "probe": lambda: "2026-11-30"}
            s.check("--workers=2 并行成功",
                    ss.run_steps([p1, p2], workers=2) is True)
            dep = {"key": "dep", "label": "dep", "module": "tests._ok_step",
                   "depends": ("slow",), "probe": lambda: "2026-11-30"}
            s.check("上游失败下游阻塞",
                    ss.run_steps([slow, dep], workers=2) is False)
            s.check("串行上游失败下游阻塞",
                    ss.run_steps([slow, dep], workers=1) is False)
        logs = list((tmp / "runs").glob("*.jsonl"))
        s.check("生成 run log", len(logs) == 6, str([p.name for p in logs]))
        recs = [json.loads(x) for p in logs for x in p.read_text(encoding="utf-8").splitlines()]
        by = {r["step"]: r for r in recs}
        s.check("log 字段完整", {"step", "rc", "duration_s", "ok", "probe_before",
                                 "probe_after", "timeout"} <= set(by["fast"]))
        s.check("成功记录 ok", by["fast"]["ok"] is True and by["fast"]["rc"] == 0)
        s.check("超时记录 timeout", by["slow"]["timeout"] is True and by["slow"]["rc"] == -1)
        blocked = [r for r in recs if r.get("blocked") and r.get("step") == "dep"]
        s.check("串行/并行均写 blocked 记录", len(blocked) >= 2, str(blocked))
        s.check("下游未产生执行记录", sum(1 for r in recs if r.get("step") == "dep"
                                         and not r.get("blocked")) == 0)
    src = (Path(__file__).resolve().parents[1] / "workbench/entry/runner.py").read_text(encoding="utf-8")
    s.check("子进程经 logstamp 启动（控制台带时间戳）", "workbench.logstamp" in src)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
