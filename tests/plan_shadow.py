# -*- coding: utf-8 -*-
"""计划器 shadow：旧 start_site.build_plan vs 新 entry.plan，20 个场景逐项一致。

旧实现从 `p2-baseline*` tag（或 `PLAN_SHADOW_COMMIT`）取出，加载为临时模块；两边注入同一份
步骤/状态/基准日/探针，比较 plan keys、rows、base。

运行：python -m tests.plan_shadow
"""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import tempfile
from pathlib import Path

from tests._harness import Suite, patched
from workbench.entry import start_site as ss
from workbench.entry.step import Step

ROOT = Path(__file__).resolve().parents[1]


def _old_commit():
    env = os.environ.get("PLAN_SHADOW_COMMIT", "").strip()
    if env:
        return env
    tags = subprocess.run(["git", "tag", "--list", "p2-baseline*"], cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8").stdout.split()
    if not tags:
        return None
    return tags[0]


OLD_COMMIT = _old_commit()


def load_old():
    if not OLD_COMMIT:
        return None
    src = subprocess.run(
        ["git", "show", f"{OLD_COMMIT}:workbench/entry/start_site.py"],
        capture_output=True, text=True, encoding="utf-8").stdout
    if not src.strip():
        return None
    p = Path(tempfile.mkdtemp()) / "old_start_site.py"
    p.write_text(src, encoding="utf-8")
    spec = importlib.util.spec_from_file_location("old_start_site", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def steps():
    return (
        Step("a", "g1", "A", "tests._ok_step", lambda: "2026-11-30"),
        Step("b", "g1", "B", "tests._ok_step", lambda: "2026-11-30",
             depends=("a",)),
        Step("c", "g2", "C", "tests._ok_step", lambda: "2026-11-30",
             audit="audit_c.json"),
    )


def scenario(s, title, old, new, st, *, force=False, only=(), state=None, audit_gaps=0):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        (tmp / "audit_c.json").write_text(
            json.dumps({"hard_gaps": [{}] * audit_gaps}), encoding="utf-8")
        (tmp / "state.json").write_text(
            json.dumps({"steps": state or {}}), encoding="utf-8")
        common = dict(STEPS=st, DATA=str(tmp), STEP_STATE=str(tmp / "state.json"),
                      MAX_ATTEMPTS=2, last_closed_trade_day=lambda: "2026-11-30",
                      expected_date=lambda lag: "2026-11-30")
        with patched(old, **common):
            op, orows, obase = old.build_plan(force_all=force, only=only,
                                              ignore_attempts=True)
        with patched(new, **common):
            np, nrows, nbase = new.build_plan(force_all=force, only=only,
                                              ignore_attempts=True)
        same = ([x["key"] for x in op] == [x["key"] for x in np]
                and orows == nrows and obase == nbase)
        s.check(f"场景 {title}", same, f"old={[x['key'] for x in op]} new={[x['key'] for x in np]}")


def main() -> int:
    s = Suite("plan shadow")
    old = load_old()
    if old is None:
        print("  SKIP  无可用的旧实现 commit（未找到 p2-baseline tag）")
        return 0
    st = steps()
    state_today = lambda: {"date": "2026-11-30"}  # noqa: E731
    scenarios = [
        ("全最新", dict(state={})),
        ("无产物", dict(state={}, only=())),
        ("全量 force", dict(force=True)),
        ("只 a", dict(only=("a",))),
        ("只 g2", dict(only=("g2",))),
        ("a 旧 1 天", dict(state={"a": {"date": "2026-11-30", "probe": "2026-11-29"}})),
        ("a 今日失败 1 次", dict(state={"a": {"date": "2026-11-30", "attempts": 1, "ok": False}})),
        ("a 今日失败 2 次", dict(state={"a": {"date": "2026-11-30", "attempts": 2, "ok": False}})),
        ("a 今日成功 2 次", dict(state={"a": {"date": "2026-11-30", "attempts": 2, "ok": True}})),
        ("c 审计硬缺口 1", dict(audit_gaps=1)),
        ("c 审计硬缺口 2", dict(audit_gaps=2)),
        ("b 依赖 a", dict(state={})),
        ("只 b（a 不在计划）", dict(only=("b",))),
        ("空 only 不匹配", dict(only=("nope",))),
        ("force + only", dict(force=True, only=("g1",))),
        ("state 昨日", dict(state={"a": {"date": "2026-11-29"}})),
        ("state 空 dict", dict(state={})),
        ("审计 + force", dict(force=True, audit_gaps=1)),
        ("审计 + only c", dict(only=("c",), audit_gaps=1)),
        ("全量 force + 审计", dict(force=True, audit_gaps=2)),
    ]
    for i, (title, kw) in enumerate(scenarios, 1):
        scenario(s, f"{i}. {title}", old, ss, st, **kw)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
