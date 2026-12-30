# -*- coding: utf-8 -*-
"""调度 next_fire：16–23 点每小时、周六 10:10、跨日与已过点。"""
from __future__ import annotations

from datetime import datetime
from unittest import mock

from tests._harness import Suite
from workbench.entry.scheduler import (
    HOURLY_SLOTS, is_hourly_slot, next_fire, slot_tag, slots_of,
)


def main() -> int:
    s = Suite("scheduler check")
    s.check("小时档共 9 个（00:10 + 16–23 点）", len(HOURLY_SLOTS) == 9 and
            HOURLY_SLOTS[0] == (0, 10) and HOURLY_SLOTS[-1] == (23, 10))
    s.check("周一 15:00 → 16:10",
            next_fire(datetime(2026, 11, 30, 15, 0)) == datetime(2026, 11, 30, 16, 10))
    s.check("周一 16:10 → 17:10（每小时）",
            next_fire(datetime(2026, 11, 30, 16, 10)) == datetime(2026, 11, 30, 17, 10))
    s.check("周一 18:10 → 19:10",
            next_fire(datetime(2026, 11, 30, 18, 10)) == datetime(2026, 11, 30, 19, 10))
    s.check("周一 22:10 → 23:10",
            next_fire(datetime(2026, 11, 30, 22, 10)) == datetime(2026, 11, 30, 23, 10))
    s.check("周一 23:10 → 次日 00:10（午夜档补深市 xlsx）",
            next_fire(datetime(2026, 11, 30, 23, 10)) == datetime(2026, 12, 1, 0, 10))
    s.check("次日 00:10 → 16:10",
            next_fire(datetime(2026, 12, 1, 0, 10)) == datetime(2026, 12, 1, 16, 10))
    s.check("周六 09:00 → 10:10",
            next_fire(datetime(2026, 11, 28, 9, 0)) == datetime(2026, 11, 28, 10, 10))
    s.check("周六 10:10 → 16:10",
            next_fire(datetime(2026, 11, 28, 10, 10)) == datetime(2026, 11, 28, 16, 10))
    s.check("周日 12:00 → 当日 16:10（非交易日也检查）",
            next_fire(datetime(2026, 11, 29, 12, 0)) == datetime(2026, 11, 29, 16, 10))
    s.check("slot_tag", slot_tag(datetime(2026, 11, 30, 16, 10)) == "2026-11-30-16:10")
    s.check("工作日只有小时档", slots_of(datetime(2026, 11, 30).date()) == HOURLY_SLOTS)
    s.check("周六多一个 10:10", slots_of(datetime(2026, 11, 28).date()) == ((10, 10),) + HOURLY_SLOTS)
    s.check("is_hourly_slot", is_hourly_slot(datetime(2026, 11, 30, 23, 10)) and
            not is_hourly_slot(datetime(2026, 11, 28, 10, 10)))
    # 定时档走 start_site 的包装函数，必须把 terse 透传到 plan 层
    from workbench.entry import start_site as ss
    with mock.patch("workbench.entry.plan.print_plan") as m:
        ss.print_plan([], "2026-12-02", [], terse=True)
        s.check("print_plan 透传 terse", m.call_args.kwargs.get("terse") is True)
    # 启动顺序契约：站点先绑定端口，采集在后台跑；定时检查在采集结束后才启用。
    import ast
    from workbench.paths import ROOT
    src = (ROOT / "workbench" / "entry" / "start_site.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    fn = next(n for n in tree.body
              if isinstance(n, ast.FunctionDef) and n.name == "_main_locked")
    def calls(node):
        return [(n.func.id, n.lineno) for n in ast.walk(node)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    serve = [ln for name, ln in calls(fn) if name == "ThreadedServer"]
    collect = [ln for name, ln in calls(fn) if name == "run_steps"]
    s.check("站点绑定先于后台采集", bool(serve) and bool(collect) and min(serve) < min(collect))
    inner = next(n for n in ast.walk(fn)
                 if isinstance(n, ast.FunctionDef) and n.name == "_bootstrap_collect")
    inner_calls = calls(inner)
    run_ln = min(ln for name, ln in inner_calls if name == "run_steps")
    sched_ln = min(ln for name, ln in inner_calls if name == "start_scheduler")
    holds_lock = any(isinstance(n, ast.Global) and "_REFRESH_BUSY" in n.names
                     for n in ast.walk(inner))
    s.check("后台采集持锁且结束后才启用定时", holds_lock and run_ln < sched_ln)
    # 状态落盘：done tag 与失败计数重启续跑（只认当日）
    from tests._harness import temp_dir
    with temp_dir("wb_sched_state_") as tmp:
        state_path = str(tmp / "_scheduler_done.json")
        with mock.patch.object(ss, "SCHED_STATE", state_path):
            ss._sched_save_done({"2026-12-18-16:10", "2026-12-17-16:10"})
            ss._SCHED_FAIL_DAY, ss._SCHED_FAIL_N = "2026-12-18", 2
            ss._sched_save_fail()
            st = ss._sched_state_load()
            s.check("done 落盘往返", sorted(st.get("done", [])) ==
                    ["2026-12-17-16:10", "2026-12-18-16:10"], str(st))
            s.check("失败计数落盘", st.get("fail_day") == "2026-12-18"
                    and st.get("fail_n") == 2, str(st))
    src_sched = src
    s.check("start_scheduler 读状态并当日过滤",
            "_sched_state_load()" in src_sched and "t.startswith(today)" in src_sched
            and "_sched_save_done(done)" in src_sched)
    s.check("自适应循环：逐步骤 next_probe_at + 时窗重算",
            "next_probe_at" in src_sched and "learn_windows" in src_sched
            and "time.sleep(30)" in src_sched)
    s.check("固定整点档兜底仍在（next_fire/slot_tag）",
            "slot_due = next_fire(" in src_sched and "slot_tag(slot_due)" in src_sched)
    s.check("仅窗口内才允许高频补数（窗口前预探只探不补）",
            'start_min"] <= now_min <= w["end_min"]' in src_sched
            and "只记录不补数" in src_sched)
    s.check("窗口内补数只跑当前步骤（不重跑整条 DAG）",
            "scheduled_refresh(only=(key,))" in src_sched)
    s.check("连续 miss 熔断：达到 MAX_FAST_MISSES 暂停快速重试",
            "MAX_FAST_MISSES" in src_sched and "suspended[key] = exp" in src_sched
            and "suspended.get(key) == exp" in src_sched)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
