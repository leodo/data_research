# -*- coding: utf-8 -*-
"""DAG runner：成功/超时/run log 字段；upstream_only 豁免判据；计划器标记。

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
            up = {"key": "up", "label": "up", "module": "tests._ok_step",
                  "probe": lambda: "2026-11-30", "require_advance": True,
                  "upstream_only": True}
            s.check("上游触发的同日重算不因探针未前进判失败",
                    ss.run_steps([up]) is True)
            vals = iter(["2026-11-30", "2026-11-29"])
            reg = {"key": "reg", "label": "reg", "module": "tests._ok_step",
                   "probe": lambda: next(vals), "require_advance": True,
                   "upstream_only": True}
            s.check("上游重算但探针倒退仍判失败", ss.run_steps([reg]) is False)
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
        s.check("生成 run log", len(logs) == 8, str([p.name for p in logs]))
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
    # 计划级：upstream_only 由计划器写入（自身落后的上游 + 探针已到位的下游）
    from workbench.entry.step import Step
    with temp_dir("wb_planflag_") as tmp2:
        a = Step("a", "g", "A", "tests._ok_step", lambda: "2026-11-29")
        b = Step("b", "g", "B", "tests._ok_step", lambda: "2026-11-30",
                 depends=("a",), require_advance=True)
        with patched(ss, STEPS=(a, b), DATA=str(tmp2),
                     STEP_STATE=str(tmp2 / "state.json"),
                     last_closed_trade_day=lambda: "2026-11-30",
                     expected_date=lambda lag: "2026-11-30"):
            plan, _rows, _base = ss.build_plan()
        byk = {x.key: x for x in plan}
        s.check("计划含落后上游与其下游", set(byk) == {"a", "b"}, str(sorted(byk)))
        s.check("新鲜下游被标记 upstream_only", byk["b"].upstream_only is True)
        s.check("自身落后步骤不被标记", byk["a"].upstream_only is False)
    src = (Path(__file__).resolve().parents[1] / "workbench/entry/runner.py").read_text(encoding="utf-8")
    s.check("子进程经 logstamp 启动（控制台带时间戳）", "workbench.logstamp" in src)
    # levels 依赖环兜底：合并一层并打警告，不静默
    from workbench.entry.runner import levels
    import io
    import contextlib
    plan = [{"key": "a", "depends": ("b",)}, {"key": "b", "depends": ("a",)},
            {"key": "c", "depends": ()}]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        got = [[s["key"] for s in lvl] for lvl in levels(plan)]
    s.check("环兜底合并一层", got == [["c"], ["a", "b"]], str(got))
    s.check("环兜底打警告", "依赖环" in buf.getvalue() and "a" in buf.getvalue()
            and "b" in buf.getvalue(), buf.getvalue())
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
