# -*- coding: utf-8 -*-
"""W5 Phase 0：``ops_status`` 纯函数与告警规则 known-answer 测试。

运行：``python -m tests.ops_status``

覆盖 ``docs/design/OPS_ALERTING.md`` §9 的 1/2/3/4/10 项：
1. ``build_status``：空输入、正常、单步失败、整轮失败；
2. 规则 known-answer：每个 id 触发/不触发各一例；
3. 去重：同 id 只一条；条件消除后移除；
4. 抑制：warn 6 小时内不重复通知，critical 不抑制；
10. ``ops_status`` schema 稳定（字段只增不改）。

全部纯函数 + 临时目录：零网络、不读写仓库 ``data/``、不写任何文件。
"""
from __future__ import annotations

import ast
import contextlib
import datetime
import io
import json
from pathlib import Path

from tests._harness import Suite, temp_dir
from workbench.ops import rules
from workbench.ops import status as S

NOW = datetime.datetime(2026, 12, 12, 23, 30, 0)
NOW_ISO = "2026-12-12T23:30:00"
ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------- 测试数据工具
def _rec(step, ok, started=None, duration=None, **extra):
    """一条 run log step 记录（字段与 workbench.entry.runner 一致）。"""
    record = {"step": step, "label": step, "ok": ok}
    if started is not None:
        record["started"] = started
    if duration is not None:
        record["duration_s"] = duration
    record.update(extra)
    return record


def _run(run_id, records, **extra):
    run = {"run_id": run_id, "records": records}
    run.update(extra)
    return run


def _ctx(**kwargs):
    ctx = {"now": NOW}
    ctx.update(kwargs)
    return ctx


def _ids(alerts):
    return [alert.id for alert in alerts]


def _by_id(alerts, alert_id):
    return [alert for alert in alerts if alert.id == alert_id]


# ---------------------------------------------------------------- 各段测试
def _check_empty(s: Suite):
    s.section("build_status：空输入按 unknown")
    empty = S.build_status(step_state=None, run_records=None, bootstrap=None,
                           verify_report=None, base_assets_status=None, now=NOW)
    s.check("schema 版本为 1", empty["_schema"] == 1)
    s.check("顶层字段稳定", tuple(empty.keys()) == S.TOP_LEVEL_KEYS, str(tuple(empty.keys())))
    s.check("generated_at 由 now 注入", empty["generated_at"] == NOW_ISO, empty["generated_at"])
    s.check("last_run 全 unknown", tuple(empty["last_run"]) == S.LAST_RUN_KEYS and all(
        empty["last_run"][key] is None
        for key in ("started", "finished", "ok", "n_plan", "n_ok", "n_failed")))
    s.check("last_run.failed 为空列表", empty["last_run"]["failed"] == [])
    s.check("steps/assets 为空", empty["steps"] == {} and empty["assets"] == {})
    s.check("verify 全 unknown", tuple(empty["verify"]) == S.VERIFY_KEYS
            and empty["verify"]["ok"] is None and empty["verify"]["n_fail"] is None)
    s.check("alerts 占位为空", empty["alerts"] == [])
    s.check("missing_inputs 列出全部五项", empty["missing_inputs"] == list(S.MISSING_INPUT_ORDER),
            str(empty["missing_inputs"]))
    s.check("JSON 往返一致", json.loads(json.dumps(empty, ensure_ascii=False)) == empty)
    s.check("now=None 不崩且时间可解析", S.parse_ts(S.build_status()["generated_at"]) is not None)


def _check_normal(s: Suite):
    s.section("build_status：正常一轮")
    step_state = {"steps": {
        "mood": {"date": "2026-12-12", "attempts": 1, "ok": True,
                 "at": "2026-12-12 23:12:00", "note": "产物 2026-12-12"},
        "crowding": {"date": "2026-12-12", "attempts": 1, "ok": True,
                     "at": "2026-12-12 23:11:00"},
    }}
    ok_runs = [_run("r1", [
        _rec("mood", True, "2026-12-12T23:10:00", 60.0),
        _rec("crowding", True, "2026-12-12T23:10:30", 30.0),
    ])]
    bootstrap_ready = {"state": "ready", "started_at": "2026-12-12 23:10:00",
                       "updated_at": "2026-12-12 23:20:00",
                       "total": 2, "done": 2, "failed": 0}
    base_ok = {"generated_at": "2026-12-12T23:25:00", "assets": {
        "stock_daily_adj": {"state": "ok", "stale_days": 1},
        "delisted": {"state": "ok", "stale_days": 3},
    }}
    verify_ok = {"generated_at": "2026-12-12T23:29:00", "n_entries": 59, "n_fail": 0}
    before = json.dumps([step_state, ok_runs, bootstrap_ready, verify_ok, base_ok],
                        sort_keys=True, ensure_ascii=False)
    normal = S.build_status(step_state=step_state, run_records=ok_runs,
                            bootstrap=bootstrap_ready, verify_report=verify_ok,
                            base_assets_status=base_ok, now=NOW)
    after = json.dumps([step_state, ok_runs, bootstrap_ready, verify_ok, base_ok],
                       sort_keys=True, ensure_ascii=False)

    last_run = normal["last_run"]
    s.check("last_run.ok=True", last_run["ok"] is True)
    s.check("last_run 计数", (last_run["n_plan"], last_run["n_ok"], last_run["n_failed"],
                              last_run["failed"]) == (2, 2, 0, []))
    s.check("last_run 起止时间由记录推算",
            (last_run["started"], last_run["finished"])
            == ("2026-12-12T23:10:00", "2026-12-12T23:11:00"),
            str((last_run["started"], last_run["finished"])))
    mood = normal["steps"]["mood"]
    s.check("mood last_ok 取 step_state 与 run log 最大值",
            mood["last_ok"] == "2026-12-12T23:12:00", mood["last_ok"])
    s.check("mood attempts_today 与 note", (mood["attempts_today"], mood["note"])
            == (1, "产物 2026-12-12"))
    s.check("crowding 连续失败为 0", normal["steps"]["crowding"]["consecutive_failures"] == 0)
    s.check("资产状态归一", normal["assets"] == {
        "delisted": {"state": "ok", "stale_days": 3},
        "stock_daily_adj": {"state": "ok", "stale_days": 1},
    }, str(normal["assets"]))
    s.check("verify 通过", normal["verify"] == {"ok": True, "n_fail": 0, "n_entries": 59,
                                                "generated_at": "2026-12-12T23:29:00"})
    s.check("无缺失输入", normal["missing_inputs"] == [])
    s.check("alerts 不在状态层求值", normal["alerts"] == [])
    s.check("纯函数不修改输入", before == after)


def _check_step_failure(s: Suite):
    s.section("build_status：单步失败 + 下游阻塞")
    step_state = {"steps": {"mood": {"date": "2026-12-12", "attempts": 2, "ok": False,
                                     "at": "2026-12-12 23:20:00", "note": "上游失败"}}}
    runs = [
        _run("r1", [_rec("mood", True, "2026-12-12T22:00:00", 10.0)]),
        _run("r2", [
            _rec("mood", False, "2026-12-12T23:15:00", 5.0, rc=1),
            {"step": "review", "label": "复盘", "ok": False, "blocked": True},
        ]),
    ]
    failed = S.build_status(step_state=step_state, run_records=runs, now=NOW)
    last_run = failed["last_run"]
    s.check("last_run.ok=False", last_run["ok"] is False)
    s.check("失败计数与明细", (last_run["n_plan"], last_run["n_ok"], last_run["n_failed"],
                              last_run["failed"]) == (2, 0, 2, ["mood", "review"]),
            str(last_run))
    s.check("last_run 结束时间取最后记录结束",
            (last_run["started"], last_run["finished"])
            == ("2026-12-12T23:15:00", "2026-12-12T23:15:05"))
    mood = failed["steps"]["mood"]
    s.check("mood last_fail 取最新", mood["last_fail"] == "2026-12-12T23:20:00", mood["last_fail"])
    s.check("mood last_ok 保留上次成功", mood["last_ok"] == "2026-12-12T22:00:10", mood["last_ok"])
    s.check("mood 连续失败 1 轮", mood["consecutive_failures"] == 1)
    review = failed["steps"]["review"]
    s.check("阻塞步骤记失败", (review["last_fail"], review["consecutive_failures"])
            == ("2026-12-12T23:15:05", 1), str(review))
    s.check("阻塞步骤无成功历史", review["last_ok"] is None and review["attempts_today"] == 0)


def _check_round_failure(s: Suite):
    s.section("build_status：整轮失败与 bootstrap 回退")
    all_fail = [_run("allfail", [
        _rec("mood", False, "2026-12-12T23:00:00", 5.0),
        _rec("review", False, "2026-12-12T23:00:10", 5.0),
    ])]
    failed = S.build_status(run_records=all_fail, now=NOW)
    s.check("整轮失败 ok=False", failed["last_run"]["ok"] is False)
    s.check("整轮失败无成功步", (failed["last_run"]["n_ok"], failed["last_run"]["n_failed"])
            == (0, 2))

    partial = {"state": "partial", "started_at": "2026-12-12 22:00:00",
               "updated_at": "2026-12-12 23:00:00", "total": 5, "done": 3, "failed": 2}
    fallback = S.build_status(bootstrap=partial, now=NOW)
    s.check("bootstrap partial 回退",
            (fallback["last_run"]["ok"], fallback["last_run"]["finished"])
            == (False, "2026-12-12T23:00:00"), str(fallback["last_run"]))
    s.check("bootstrap 计数回退",
            (fallback["last_run"]["n_plan"], fallback["last_run"]["n_ok"],
             fallback["last_run"]["n_failed"]) == (5, 3, 2))
    s.check("bootstrap 明细不可知为空列表", fallback["last_run"]["failed"] == [])

    ready = S.build_status(bootstrap={"state": "ready", "updated_at": "2026-12-12 23:00:00",
                                      "total": 5, "done": 5, "failed": 0}, now=NOW)
    s.check("bootstrap ready → ok=True", ready["last_run"]["ok"] is True)
    running = S.build_status(bootstrap={"state": "running", "started_at": "2026-12-12 23:00:00",
                                        "total": 5, "done": 1, "failed": 0}, now=NOW)
    s.check("bootstrap running → ok/finished unknown",
            running["last_run"]["ok"] is None and running["last_run"]["finished"] is None)
    empty_runs = S.build_status(run_records=[], bootstrap=partial, now=NOW)
    s.check("空 run 列表回退 bootstrap", empty_runs["last_run"]["ok"] is False)
    s.check("显式空 run 列表不算缺失", "run_records" not in empty_runs["missing_inputs"])


def _check_rule_known_answers(s: Suite):
    s.section("规则 known-answer：每条触发/不触发")

    # run:failed
    fail_runs = [
        _run("r1", [_rec("mood", True, "2026-12-12T22:00:00", 10.0)]),
        _run("r2", [
            _rec("mood", False, "2026-12-12T23:15:00", 5.0, rc=1),
            {"step": "review", "label": "复盘", "ok": False, "blocked": True},
        ]),
    ]
    run_hits = _by_id(rules.evaluate(_ctx(run_records=fail_runs)), "run:failed")
    s.check("run:failed 触发 critical", len(run_hits) == 1 and run_hits[0].severity == "critical")
    s.check("run:failed detail 含失败步骤", "mood" in run_hits[0].detail
            and "review" in run_hits[0].detail)
    s.check("run:failed since 取本轮结束时间",
            run_hits[0].since == "2026-12-12T23:15:05", run_hits[0].since)
    ok_runs = [_run("ok", [
        _rec("mood", True, "2026-12-12T23:00:00", 10.0),
        _rec("review", True, "2026-12-12T23:00:10", 10.0),
    ])]
    s.check("run:failed 不触发（全成功）",
            "run:failed" not in _ids(rules.evaluate(_ctx(run_records=ok_runs))))

    # step:<key>:fail2
    fail2_runs = [
        _run("a", [_rec("mood", True, "2026-12-11T10:00:00", 10.0)]),
        _run("b", [_rec("mood", False, "2026-12-12T10:00:00", 10.0, rc=1)]),
        _run("c", [_rec("mood", False, "2026-12-12T11:00:00", 10.0, rc=1)]),
    ]
    fail2_hits = _by_id(rules.evaluate(_ctx(run_records=fail2_runs)), "step:mood:fail2")
    s.check("fail2 触发 critical", len(fail2_hits) == 1 and fail2_hits[0].severity == "critical")
    s.check("fail2 since 是连续失败达 2 的那轮",
            fail2_hits[0].since == "2026-12-12T10:00:10", fail2_hits[0].since)
    s.check("fail2 detail 含轮数与错误", "连续 2 轮" in fail2_hits[0].detail
            and "退出码 1" in fail2_hits[0].detail)
    recovered = [
        _run("a", [_rec("mood", False, "2026-12-12T10:00:00", 10.0)]),
        _run("b", [_rec("mood", True, "2026-12-12T11:00:00", 10.0)]),
    ]
    s.check("fail2 不触发（最新一轮已成功）",
            "step:mood:fail2" not in _ids(rules.evaluate(_ctx(run_records=recovered))))
    single_fail = {"steps": {"mood": {"date": "2026-12-12", "attempts": 1, "ok": False,
                                      "at": "2026-12-12 23:00:00"}}}
    s.check("fail2 无 run 历史按 unknown 不触发",
            "step:mood:fail2" not in _ids(rules.evaluate(_ctx(step_state=single_fail))))

    # step:<key>:stale
    stale_state = {"steps": {"mood": {"date": "2026-12-02", "attempts": 1, "ok": True,
                                      "at": "2026-12-02T23:30:00"}}}
    stale_hits = _by_id(rules.evaluate(_ctx(step_state=stale_state,
                                            step_max_lag_days={"mood": 2})),
                        "step:mood:stale")
    s.check("stale 触发 warn", len(stale_hits) == 1 and stale_hits[0].severity == "warn")
    s.check("stale since = last_ok + (max_lag+1) 天",
            stale_hits[0].since == "2026-12-05T23:30:00", stale_hits[0].since)
    fresh_state = {"steps": {"mood": {"date": "2026-12-10", "attempts": 1, "ok": True,
                                      "at": "2026-12-10T23:30:00"}}}
    s.check("stale 不触发（阈值内）",
            "step:mood:stale" not in _ids(rules.evaluate(_ctx(step_state=fresh_state,
                                                              step_max_lag_days={"mood": 5}))))
    s.check("stale 无 lag 映射按 unknown 跳过",
            _ids(rules.evaluate(_ctx(step_state=stale_state))) == [])
    no_history = {"steps": {"mood": {"date": "2026-12-12", "ok": True}}}
    s.check("stale 无成功时间按 unknown 跳过",
            "step:mood:stale" not in _ids(rules.evaluate(_ctx(step_state=no_history,
                                                              step_max_lag_days={"mood": 0}))))

    # verify:fail
    verify_bad = {"generated_at": "2026-12-12T23:29:00", "n_fail": 2, "n_entries": 59,
                  "entries": {"a": {"verdict": "FAIL"}, "b": {"verdict": "FAIL"},
                              "c": {"verdict": "PASS"}}}
    verify_hits = _by_id(rules.evaluate(_ctx(verify_report=verify_bad)), "verify:fail")
    s.check("verify:fail 触发 critical", len(verify_hits) == 1
            and verify_hits[0].severity == "critical")
    s.check("verify:fail detail 含失败键", "a" in verify_hits[0].detail
            and "b" in verify_hits[0].detail)
    s.check("verify:fail since 取报告时间",
            verify_hits[0].since == "2026-12-12T23:29:00", verify_hits[0].since)
    s.check("verify:fail 不触发（0 FAIL）",
            "verify:fail" not in _ids(rules.evaluate(_ctx(
                verify_report={"generated_at": "2026-12-12T23:29:00", "n_fail": 0}))))

    # research:refresh（输入占位）
    research_err = _by_id(rules.evaluate(_ctx(
        research_refresh={"last_run": "2026-12-11T10:00:00", "error": "HTTPError: 503"})),
        "research:refresh")
    s.check("research:refresh error 触发 warn", len(research_err) == 1
            and research_err[0].severity == "warn" and "503" in research_err[0].detail)
    s.check("research:refresh 超 2 周触发", "research:refresh" in _ids(rules.evaluate(_ctx(
        research_refresh={"last_run": "2026-11-22T10:00:00"}))))
    s.check("research:refresh 2 周内不触发", "research:refresh" not in _ids(rules.evaluate(_ctx(
        research_refresh={"last_run": "2026-12-10T10:00:00"}))))
    s.check("research:refresh 无输入不触发",
            "research:refresh" not in _ids(rules.evaluate(_ctx())))

    # base:<key>:stale
    base_stale = {"generated_at": "2026-12-12T20:00:00", "assets": {
        "delisted": {"state": "stale", "stale_days": 46, "as_of": "2026-10-27"},
        "stock_daily_adj": {"state": "ok", "stale_days": 1},
    }}
    base_hits = _by_id(rules.evaluate(_ctx(base_assets_status=base_stale)),
                       "base:delisted:stale")
    s.check("base stale 触发 warn", len(base_hits) == 1 and base_hits[0].severity == "warn")
    s.check("base stale detail 含 as_of/stale_days",
            "2026-10-27" in base_hits[0].detail and "46" in base_hits[0].detail)
    s.check("base stale since 取状态生成时间",
            base_hits[0].since == "2026-12-12T20:00:00", base_hits[0].since)
    s.check("base stale 不触发（ok/partial）", not any(
        alert_id.startswith("base:") for alert_id in _ids(rules.evaluate(_ctx(
            base_assets_status={"assets": {"delisted": {"state": "ok", "stale_days": 1},
                                           "stock_daily_adj": {"state": "partial"}}})))))

    # server:restart（输入占位）
    restart_hits = _by_id(rules.evaluate(_ctx(
        pages_sig={"built": "a" * 16, "live": "b" * 16})), "server:restart")
    s.check("server:restart 触发 warn", len(restart_hits) == 1
            and restart_hits[0].severity == "warn")
    s.check("server:restart detail 提示重启", "重启" in restart_hits[0].detail)
    s.check("server:restart 不触发（签名一致）", "server:restart" not in _ids(
        rules.evaluate(_ctx(pages_sig={"built": "a" * 16, "live": "a" * 16}))))
    s.check("server:restart 不触发（缺 live）", "server:restart" not in _ids(
        rules.evaluate(_ctx(pages_sig={"built": "a" * 16, "live": None}))))


def _check_ordering(s: Suite):
    s.section("多规则同时成立：排序稳定、id 不含时间")
    rounds = [
        _run("r1", [_rec("mood", False, "2026-12-12T21:00:00", 5.0, rc=1),
                    _rec("review", False, "2026-12-12T21:00:10", 5.0, rc=1)]),
        _run("r2", [_rec("mood", False, "2026-12-12T22:00:00", 5.0, rc=1),
                    _rec("review", False, "2026-12-12T22:00:10", 5.0, rc=1)]),
    ]
    ctx = _ctx(
        step_state={"steps": {"mood": {"date": "2026-12-02", "attempts": 2, "ok": True,
                                       "at": "2026-12-02T23:30:00"}}},
        run_records=rounds,
        step_max_lag_days={"mood": 2},
        verify_report={"n_fail": 1, "n_entries": 59,
                       "entries": {"x": {"verdict": "FAIL"}}},
        research_refresh={"error": "boom", "last_run": "2026-12-11T10:00:00"},
        base_assets_status={"generated_at": "2026-12-12T20:00:00",
                            "assets": {"delisted": {"state": "stale", "stale_days": 46}}},
        pages_sig={"built": "a" * 16, "live": "b" * 16},
    )
    alerts = rules.evaluate(ctx)
    expected = [
        "run:failed",
        "step:mood:fail2",
        "step:review:fail2",
        "verify:fail",
        "base:delisted:stale",
        "research:refresh",
        "server:restart",
        "step:mood:stale",
    ]
    s.check("critical 在前、同级别按 id 排序", _ids(alerts) == expected, str(_ids(alerts)))
    s.check("id 稳定且不含时间", all(alert.id == alert.id and ":" in alert.id for alert in alerts)
            and not any("2026" in alert.id for alert in alerts))
    again = rules.evaluate(ctx)
    s.check("重复评估结果稳定", [(a.id, a.since) for a in again]
            == [(a.id, a.since) for a in alerts])
    s.check("evaluate(None) 返回空", rules.evaluate(None) == [])
    s.check("evaluate({}) 返回空", rules.evaluate({}) == [])


def _check_dedupe(s: Suite):
    s.section("去重、since 继承、消除后移除")
    first = rules.Alert("x:dup", "warn", "第一", "d1", "2026-12-12T00:00:00")
    second = rules.Alert("x:dup", "warn", "第二", "d2", "2026-12-12T01:00:00")
    merged = rules.merge_alerts([first, second])
    s.check("同 id 只保留一条", len(merged) == 1 and merged[0].title == "第一")

    fail_runs = [_run("r2", [_rec("mood", False, "2026-12-12T23:15:00", 5.0, rc=1)])]
    previous = [{"id": "run:failed", "severity": "critical", "title": "旧标题",
                 "detail": "旧详情", "since": "2026-12-01T00:00:00", "ack": False}]
    inherited = _by_id(rules.evaluate(_ctx(run_records=fail_runs,
                                          previous_alerts=previous)), "run:failed")
    s.check("持续告警继承旧 since",
            inherited[0].since == "2026-12-01T00:00:00", inherited[0].since)
    s.check("持续告警更新 title/detail",
            inherited[0].title == "最近一轮数据更新失败" and "mood" in inherited[0].detail)
    gone = rules.evaluate(_ctx(run_records=[
        _run("ok", [_rec("mood", True, "2026-12-12T23:15:00", 5.0)])],
        previous_alerts=previous + [{"id": "step:mood:stale",
                                     "since": "2026-12-01T00:00:00"}]))
    s.check("条件消除后从 alerts 移除", gone == [], str(_ids(gone)))

    ok_runs = [_run("ok", [_rec("mood", True, "2026-12-12T23:15:00", 5.0)])]
    visible_warn = rules.evaluate(_ctx(
        run_records=ok_runs,
        step_state={"steps": {"holder_change": {"date": "2026-12-02", "ok": True,
                                                "at": "2026-12-02T23:30:00"}}},
        step_max_lag_days={"holder_change": 2},
        notified_at={"step:holder_change:stale": (
            NOW - datetime.timedelta(hours=1)).isoformat(timespec="seconds")},
    ))
    s.check("evaluate 保留全部进行中告警（供 ops_status）",
            "step:holder_change:stale" in _ids(visible_warn))

    pending = rules.pending_notifications(
        visible_warn, {"now": NOW, "notified_at": {
            "step:holder_change:stale": (
                NOW - datetime.timedelta(hours=1)).isoformat(timespec="seconds")}})
    s.check("pending_notifications 抑制刚通知过的 warn",
            "step:holder_change:stale" not in _ids(pending))


def _check_suppression(s: Suite):
    s.section("通知抑制：warn 6 小时、critical 不抑制")
    warn_alert = rules.Alert("w:1", "warn", "warn", "d", NOW_ISO)
    critical_alert = rules.Alert("c:1", "critical", "crit", "d", NOW_ISO)
    alerts = [warn_alert, critical_alert]
    one_hour = (NOW - datetime.timedelta(hours=1)).isoformat(timespec="seconds")
    seven_hours = (NOW - datetime.timedelta(hours=7)).isoformat(timespec="seconds")
    exactly_six = (NOW - datetime.timedelta(hours=6)).isoformat(timespec="seconds")

    suppressed = rules.pending_notifications(
        alerts, {"now": NOW, "notified_at": {"w:1": one_hour}})
    s.check("warn 6 小时内不重复通知", _ids(suppressed) == ["c:1"], str(_ids(suppressed)))
    resent = rules.pending_notifications(
        alerts, {"now": NOW, "notified_at": {"w:1": seven_hours}})
    s.check("warn 超过 6 小时重新通知", {a.id for a in resent} == {"w:1", "c:1"})
    critical = rules.pending_notifications(
        alerts, {"now": NOW, "notified_at": {"c:1": one_hour}})
    s.check("critical 不抑制", "c:1" in _ids(critical))
    s.check("无通知记录时全部通知", {a.id for a in rules.pending_notifications(alerts, {"now": NOW})}
            == {"w:1", "c:1"})
    boundary = rules.pending_notifications(
        alerts, {"now": NOW, "notified_at": {"w:1": exactly_six}})
    s.check("恰好 6 小时不抑制", "w:1" in _ids(boundary))
    dict_form = rules.pending_notifications(
        alerts, {"now": NOW, "notified_at": {"w:1": {"at": one_hour}}})
    s.check("notified_at 支持 {at: ...} 结构", _ids(dict_form) == ["c:1"])


def _check_schema(s: Suite):
    s.section("schema 稳定（字段只增不改）")
    populated = S.build_status(
        step_state={"steps": {"mood": {"date": "2026-12-12", "attempts": 1, "ok": True,
                                       "at": "2026-12-12 23:12:00"}}},
        run_records=[_run("r1", [_rec("mood", True, "2026-12-12T23:10:00", 60.0)])],
        verify_report={"generated_at": "2026-12-12T23:29:00", "n_entries": 59, "n_fail": 0},
        base_assets_status={"assets": {"delisted": {"state": "ok", "stale_days": 3}}},
        now=NOW,
    )
    s.check("顶层字段集合", tuple(populated) == S.TOP_LEVEL_KEYS)
    s.check("last_run 字段集合", tuple(populated["last_run"]) == S.LAST_RUN_KEYS)
    s.check("steps 字段集合",
            all(tuple(summary) == S.STEP_KEYS for summary in populated["steps"].values()))
    s.check("assets 字段集合",
            all(tuple(summary) == S.ASSET_KEYS for summary in populated["assets"].values()))
    s.check("verify 字段集合", tuple(populated["verify"]) == S.VERIFY_KEYS)
    s.check("generated_at 可解析回 now", S.parse_ts(populated["generated_at"]) == NOW)
    s.check("schema 版本受控", populated["_schema"] == S.SCHEMA == 1)


def _check_input_shapes(s: Suite):
    s.section("输入形状容错（不 crash、不误判缺失）")
    flat = [{"step": "mood", "ok": True, "started": "2026-12-12T23:00:00",
             "duration_s": 10.0}]
    from_flat = S.build_status(run_records=flat, now=NOW)
    s.check("扁平单轮记录列表被接受",
            from_flat["last_run"]["n_plan"] == 1 and from_flat["last_run"]["ok"] is True)
    ok_runs = [_run("r1", [_rec("mood", True, "2026-12-12T23:10:00", 10.0)])]
    wrapped = S.build_status(run_records={"runs": ok_runs}, now=NOW)
    s.check("runs 包装被接受", wrapped["last_run"]["n_ok"] == 1)
    out_of_order = [
        _run("later", [_rec("mood", True, "2026-12-12T23:10:00", 10.0)]),
        _run("earlier", [_rec("mood", False, "2026-12-11T23:10:00", 10.0)]),
    ]
    ordered = S.build_status(run_records=out_of_order, now=NOW)
    s.check("乱序 run 按 started 排序",
            ordered["last_run"]["started"] == "2026-12-12T23:10:00"
            and ordered["last_run"]["ok"] is True, str(ordered["last_run"]))
    flat_assets = S.build_status(base_assets_status={
        "delisted": {"state": "ok", "stale_days": 3}}, now=NOW)
    s.check("扁平资产映射被接受",
            flat_assets["assets"] == {"delisted": {"state": "ok", "stale_days": 3}})
    dirty_assets = S.build_status(base_assets_status={
        "assets": {"weird": {"state": "??或空", "stale_days": "x"}}}, now=NOW)
    s.check("未知资产状态降为 unknown",
            dirty_assets["assets"]["weird"] == {"state": "unknown", "stale_days": None})
    partial = S.build_status(step_state={"steps": {}}, now=NOW)
    s.check("部分输入时其余标记缺失",
            set(partial["missing_inputs"]) == {"run_records", "bootstrap",
                                               "verify_report", "base_assets_status"},
            str(partial["missing_inputs"]))


def _check_cli(s: Suite):
    s.section("CLI --dry-run（只读、临时目录）")
    with temp_dir("wb_ops_status_") as tmp:
        (tmp / "step_state.json").write_text(json.dumps({"steps": {
            "mood": {"date": "2026-12-11", "attempts": 1, "ok": True,
                     "at": "2026-12-11T23:00:00"},
        }}, ensure_ascii=False), encoding="utf-8")
        runs_dir = tmp / "_runs"
        runs_dir.mkdir()
        (runs_dir / "20261212-230000-000.jsonl").write_text(
            json.dumps(_rec("mood", False, "2026-12-12T23:00:00", 5.0, rc=1)) + "\n"
            + json.dumps({"step": "review", "label": "复盘", "ok": False, "blocked": True}) + "\n",
            encoding="utf-8")
        (tmp / "_verify_report.json").write_text(json.dumps(
            {"generated_at": "2026-12-12T23:29:00", "n_fail": 0, "n_entries": 59}),
            encoding="utf-8")
        before = sorted(path.relative_to(tmp).as_posix() for path in tmp.rglob("*"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = S.main(["--dry-run", "--data-dir", str(tmp),
                           "--now", NOW_ISO, "--max-runs", "5"])
        after = sorted(path.relative_to(tmp).as_posix() for path in tmp.rglob("*"))
        s.check("CLI 退出码 0", code == 0, str(code))
        doc = json.loads(out.getvalue())
        s.check("CLI 输出 ops_status JSON",
                doc.get("_schema") == 1 and doc.get("generated_at") == NOW_ISO)
        s.check("CLI 合并规则告警", any(alert["id"] == "run:failed"
                                         and alert["severity"] == "critical"
                                         for alert in doc.get("alerts", [])))
        s.check("dry-run 不写文件", before == after,
                str(sorted(set(after) - set(before))))

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            no_dry = S.main(["--data-dir", str(tmp)])
        s.check("无 --dry-run 拒绝（Phase 0 只读）", no_dry == 2, str(no_dry))

    with temp_dir("wb_ops_empty_") as empty_dir:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = S.main(["--dry-run", "--data-dir", str(empty_dir), "--now", NOW_ISO])
        doc = json.loads(out.getvalue())
        s.check("空 data 目录仍 exit 0", code == 0)
        s.check("空 data 目录标记全部输入缺失",
                doc["missing_inputs"] == list(S.MISSING_INPUT_ORDER), str(doc["missing_inputs"]))
        s.check("空 data 目录告警为空", doc["alerts"] == [])


def _check_readonly_static(s: Suite):
    s.section("只读/零网络静态约束")
    network_modules = {"socket", "requests", "urllib", "httpx", "http", "aiohttp"}
    write_attrs = {"write_text", "write_bytes", "unlink", "mkdir", "makedirs",
                   "rmtree", "remove", "rename"}
    for name in ("status.py", "rules.py"):
        path = ROOT / "workbench" / "ops" / name
        tree = ast.parse(path.read_text(encoding="utf-8"))
        modules = set()
        write_calls: list[str] = []
        open_modes: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module.split(".")[0])
            elif isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name) and func.id == "open":
                    mode = "r"
                    if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                        mode = str(node.args[1].value)
                    open_modes.append(mode)
                elif isinstance(func, ast.Attribute) and func.attr in write_attrs:
                    write_calls.append(func.attr)
        s.check(f"{name} 不导入网络库", not (modules & network_modules),
                str(sorted(modules & network_modules)))
        s.check(f"{name} 不调用写盘 API", not write_calls, str(write_calls))
        s.check(f"{name} 只以读模式 open",
                all(not any(flag in mode for flag in "wax+") for mode in open_modes),
                str(open_modes))


def main() -> int:
    suite = Suite("ops_status（W5 Phase 0）")
    _check_empty(suite)
    _check_normal(suite)
    _check_step_failure(suite)
    _check_round_failure(suite)
    _check_rule_known_answers(suite)
    _check_ordering(suite)
    _check_dedupe(suite)
    _check_suppression(suite)
    _check_schema(suite)
    _check_input_shapes(suite)
    _check_cli(suite)
    _check_readonly_static(suite)
    return suite.finish()


if __name__ == "__main__":
    raise SystemExit(main())
