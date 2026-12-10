# -*- coding: utf-8 -*-
"""W5：``ops_status`` 纯函数、告警规则、落盘/API/健康检查与 webhook 测试。

运行：``python -m tests.ops_status``

覆盖 ``docs/design/OPS_ALERTING.md`` §9 的 1/2/3/4/5/10 项：
1. ``build_status``：空输入、正常、单步失败、整轮失败；
2. 规则 known-answer：每个 id 触发/不触发各一例（含 module/storage 两条新规则）；
3. 去重：同 id 只一条；条件消除后移除；
4. 抑制：warn 6 小时内不重复通知，critical 不抑制；
5. ``write_status`` 落盘：临时目录、只写两个派生产物、``alerts.jsonl`` append-only
   且同 ``id+since`` 不重复、坏输入容忍、CLI ``--write``/互斥；
6. ``GET /api/ops/status``：200/503/405、Host 校验、no-store、不泄露绝对路径；
7. daily 报告钩子：``main`` 末尾 best-effort 调用 ``write_status``（静态断言）；
8. ``ops_status`` schema 稳定（字段只增不改）；
9. webhook：默认关闭/3s 超时/失败只 log 不重试/URL 不落盘（mock，零网络）；
10. ``load_inputs`` 读取 module_build_status/storage_report 并参与规则评估。

全部零网络 + 临时目录：不读写仓库 ``data/``、不写任何真实产物。
"""
from __future__ import annotations

import ast
import contextlib
import datetime
import functools
import http.client
import io
import json
import logging
import os
import socketserver
import threading
from pathlib import Path
from unittest import mock

from tests._harness import Suite, patched, temp_dir
from workbench.ops import rules
from workbench.ops import status as S
from workbench.web import server as srv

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


def _write_run_file(root: Path, name: str, records: list[dict]) -> None:
    run_dir = Path(root) / "_runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records)
    (run_dir / name).write_text(text, encoding="utf-8")


def _seed_write_inputs(root: Path) -> None:
    """W5 Phase 2a 落盘测试的最小输入集：一轮失败 → ``run:failed`` critical。"""
    (Path(root) / "step_state.json").write_text(json.dumps({"steps": {
        "mood": {"date": "2026-12-12", "attempts": 2, "ok": False,
                 "at": "2026-12-12 23:20:00", "note": "上游失败"},
    }}, ensure_ascii=False), encoding="utf-8")
    _write_run_file(root, "20261211-220000-000.jsonl", [
        _rec("mood", True, "2026-12-11T22:00:00", 10.0),
    ])
    _write_run_file(root, "20261212-230000-000.jsonl", [
        _rec("mood", False, "2026-12-12T23:15:00", 5.0, rc=1),
        {"step": "review", "label": "复盘", "ok": False, "blocked": True},
    ])
    (Path(root) / "bootstrap_status.json").write_text(json.dumps({
        "state": "ready", "started_at": "2026-12-12 23:10:00",
        "updated_at": "2026-12-12 23:28:00", "total": 2, "done": 2, "failed": 0,
    }), encoding="utf-8")
    (Path(root) / "_verify_report.json").write_text(json.dumps({
        "generated_at": "2026-12-12T23:29:00", "n_entries": 59, "n_fail": 0,
    }), encoding="utf-8")
    (Path(root) / "base_assets_status.json").write_text(json.dumps({
        "generated_at": "2026-12-12T23:25:00",
        "assets": {"stock_daily_adj": {"state": "ok", "stale_days": 1}},
    }), encoding="utf-8")


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


class _FakeResponse:
    """最小 urlopen 响应替身：支持 with + read，证明 notify 会消费连接。"""

    def __init__(self) -> None:
        self.read_bytes = 0

    def read(self, size: int = -1) -> bytes:
        self.read_bytes += 1
        return b"ok"

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class _CaptureLog(logging.Handler):
    """收集日志记录，用来断言 webhook 失败只 log、且日志已脱敏。"""

    def __init__(self):
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@contextlib.contextmanager
def _webhook_env(value: str | None):
    """临时设置/清空 WORKBENCH_ALERT_WEBHOOK（测默认 env=os.environ 语义）。"""
    old = os.environ.get(S.WEBHOOK_ENV)
    try:
        if value is None:
            os.environ.pop(S.WEBHOOK_ENV, None)
        else:
            os.environ[S.WEBHOOK_ENV] = value
        yield
    finally:
        if old is None:
            os.environ.pop(S.WEBHOOK_ENV, None)
        else:
            os.environ[S.WEBHOOK_ENV] = old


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
        s.check("无 --dry-run/--write 拒绝（默认不写盘）", no_dry == 2, str(no_dry))

    with temp_dir("wb_ops_empty_") as empty_dir:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = S.main(["--dry-run", "--data-dir", str(empty_dir), "--now", NOW_ISO])
        doc = json.loads(out.getvalue())
        s.check("空 data 目录仍 exit 0", code == 0)
        s.check("空 data 目录标记全部输入缺失",
                doc["missing_inputs"] == list(S.MISSING_INPUT_ORDER), str(doc["missing_inputs"]))
        s.check("空 data 目录告警为空", doc["alerts"] == [])


def _check_write_status(s: Suite):
    s.section("write_status：临时目录落盘、alert 去重、append-only")
    with temp_dir("wb_ops_write_") as tmp:
        _seed_write_inputs(tmp)
        before = {path.relative_to(tmp).as_posix() for path in tmp.rglob("*") if path.is_file()}
        doc = S.write_status(tmp, now=NOW)
        after = {path.relative_to(tmp).as_posix() for path in tmp.rglob("*") if path.is_file()}
        ops = tmp / "ops_status.json"
        log_path = tmp / "alerts.jsonl"

        s.check("只新增 ops_status.json / alerts.jsonl",
                after - before == {S.STATUS_NAME, S.ALERTS_NAME}, str(sorted(after - before)))
        s.check("ops_status.json 与返回 doc 一致",
                ops.exists() and json.loads(ops.read_text(encoding="utf-8")) == doc)
        s.check("返回 doc schema/generated_at",
                doc["_schema"] == 1 and doc["generated_at"] == NOW_ISO,
                str(doc.get("generated_at")))
        s.check("全部输入就绪（missing_inputs 空）", doc["missing_inputs"] == [],
                str(doc["missing_inputs"]))
        alert_ids = [alert["id"] for alert in doc["alerts"]]
        s.check("合并出 run:failed critical", alert_ids == ["run:failed"], str(alert_ids))
        s.check("alert 字段齐全且 ack=False",
                doc["alerts"] and all(set(alert) == {"id", "severity", "title", "detail",
                                                     "since", "ack"}
                                      and alert["ack"] is False for alert in doc["alerts"]),
                str(doc["alerts"]))
        lines = _read_jsonl(log_path)
        s.check("alerts.jsonl 落 1 行", len(lines) == 1 and lines[0]["id"] == "run:failed",
                str(lines))
        s.check("alerts.jsonl 行含 logged_at", lines[0].get("logged_at") == NOW_ISO,
                str(lines[0].get("logged_at")))
        first_bytes = ops.read_bytes()

        again = S.write_status(tmp, now=NOW)
        s.check("重复写同一 now：快照逐字节稳定", ops.read_bytes() == first_bytes)
        s.check("重复写同一 now：同 id+since 不重复", len(_read_jsonl(log_path)) == 1)
        s.check("重复写返回同一快照", again == doc)

        # 恢复为全成功：告警消除，历史行保留
        _write_run_file(tmp, "20261213-100000-000.jsonl", [
            _rec("mood", True, "2026-12-13T10:00:00", 10.0),
            _rec("review", True, "2026-12-13T10:00:10", 10.0),
        ])
        recovered = S.write_status(tmp, now="2026-12-13T12:00:00")
        s.check("告警消除后 ops_status.alerts 为空", recovered["alerts"] == [],
                str(recovered["alerts"]))
        s.check("消除不删 alerts.jsonl 历史", len(_read_jsonl(log_path)) == 1)

        # 再次失败：since 变化 → 同一 id 允许追加新行（条件重新成立）
        _write_run_file(tmp, "20261213-220000-000.jsonl", [
            _rec("mood", False, "2026-12-13T22:00:00", 5.0, rc=2),
            {"step": "review", "label": "复盘", "ok": False, "blocked": True},
        ])
        reappeared = S.write_status(tmp, now="2026-12-13T23:00:00")
        reappeared_ids = [alert["id"] for alert in reappeared["alerts"]]
        s.check("条件重新成立后告警再次出现", reappeared_ids == ["run:failed"],
                str(reappeared_ids))
        lines = _read_jsonl(log_path)
        s.check("新 since 追加新行", len(lines) == 2
                and lines[-1]["since"] == reappeared["alerts"][0]["since"], str(lines))
        s.check("历史行不被改写",
                lines[0]["id"] == lines[-1]["id"] == "run:failed"
                and lines[0]["since"] != lines[-1]["since"])

        # 坏 ops_status.json：容忍（按无历史）并重建，同 (id, since) 仍不重复
        ops.write_text("{broken json", encoding="utf-8")
        repaired = S.write_status(tmp, now="2026-12-13T23:30:00")
        s.check("坏快照可容忍并重建",
                json.loads(ops.read_text(encoding="utf-8")) == repaired)
        s.check("坏快照不清空/不重复 jsonl 历史", len(_read_jsonl(log_path)) == 2)

        # 路径 helper + 默认参数契约（默认 DATA，不写仓库）
        s.check("write_status 默认 data_dir=DATA",
                S.write_status.__defaults__[:1] == (S.DATA,), str(S.write_status.__defaults__))
        s.check("status_path/alerts_path 派生自 data_dir",
                S.status_path(tmp) == tmp / S.STATUS_NAME
                and S.alerts_path(tmp) == tmp / S.ALERTS_NAME)

    # since 会随时间变化的告警（server:restart）：必须从上一份快照继承，才能去重
    with temp_dir("wb_ops_write_since_") as tmp:
        (tmp / "pages_sig").write_text("built-signature", encoding="utf-8")
        first = S.write_status(tmp, now="2026-12-12T23:30:00", live_pages_sig="live-signature")
        second = S.write_status(tmp, now="2026-12-12T23:45:00", live_pages_sig="live-signature")
        first_hits = [alert for alert in first["alerts"] if alert["id"] == "server:restart"]
        second_hits = [alert for alert in second["alerts"] if alert["id"] == "server:restart"]
        s.check("持续告警继承上一份 since",
                len(first_hits) == len(second_hits) == 1
                and second_hits[0]["since"] == first_hits[0]["since"],
                str((first_hits, second_hits)))
        s.check("继承 since 时 server:restart 不重复追加",
                len([line for line in _read_jsonl(tmp / "alerts.jsonl")
                     if line["id"] == "server:restart"]) == 1)

    with temp_dir("wb_ops_write_empty_") as empty_dir:
        missing_dir = empty_dir / "no_data_yet"
        doc = S.write_status(missing_dir, now=NOW_ISO)
        s.check("不存在的 data_dir 仍可落盘", (missing_dir / "ops_status.json").exists())
        s.check("空输入标记全部缺失",
                doc["missing_inputs"] == list(S.MISSING_INPUT_ORDER),
                str(doc["missing_inputs"]))
        s.check("空输入无告警", doc["alerts"] == [])
        s.check("无告警不创建 jsonl", not (missing_dir / "alerts.jsonl").exists())


def _check_cli_write(s: Suite):
    s.section("CLI --write（显式落盘、可与 dry-run 区分）")
    with temp_dir("wb_ops_cli_write_") as tmp:
        _seed_write_inputs(tmp)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = S.main(["--write", "--data-dir", str(tmp), "--now", NOW_ISO])
        s.check("--write 退出码 0", code == 0, str(code))
        doc = json.loads(out.getvalue())
        s.check("--write 输出落盘 doc", doc["_schema"] == 1
                and (tmp / "ops_status.json").exists() and (tmp / "alerts.jsonl").exists())
        s.check("--write 输出合并告警",
                [alert["id"] for alert in doc["alerts"]] == ["run:failed"],
                str([alert["id"] for alert in doc["alerts"]]))
        s.check("--write 落 1 行 alerts", len(_read_jsonl(tmp / "alerts.jsonl")) == 1)

        out2 = io.StringIO()
        with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(io.StringIO()):
            code2 = S.main(["--write", "--data-dir", str(tmp), "--now", NOW_ISO])
        s.check("重复 --write 不重复追加",
                code2 == 0 and len(_read_jsonl(tmp / "alerts.jsonl")) == 1, str(code2))

        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            try:
                S.main(["--write", "--dry-run", "--data-dir", str(tmp)])
                both = None
            except SystemExit as exc:
                both = exc.code
        s.check("--write/--dry-run 互斥（argparse 2）", both == 2, str(both))


class _ApiServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = False


def _api_get(port: int, path: str, host: str | None = None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    if host is None:
        conn.request("GET", path)
    else:
        conn.putrequest("GET", path, skip_host=True)
        conn.putheader("Host", host)
        conn.endheaders()
    response = conn.getresponse()
    body = response.read()
    headers = dict(response.getheaders())
    conn.close()
    return response.status, headers, body


def _api_send(port: int, method: str, path: str):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path)
    response = conn.getresponse()
    body = response.read()
    conn.close()
    return response.status, body


def _check_ops_api(s: Suite):
    s.section("GET /api/ops/status（localhost 只读 API）")
    with temp_dir("wb_ops_api_") as tmp:
        data_dir = tmp / "data"
        data_dir.mkdir()
        ops_file = data_dir / "ops_status.json"
        raw = json.dumps({"_schema": 1, "generated_at": NOW_ISO,
                          "alerts": [{"id": "run:failed", "severity": "critical"}]},
                         ensure_ascii=False).encode("utf-8")
        ops_file.write_bytes(raw)
        with patched(srv, ROOT=tmp):
            httpd = _ApiServer(("127.0.0.1", 0),
                               functools.partial(srv.SiteHandler, directory=str(tmp)))
            port = httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                status, headers, body = _api_get(port, "/api/ops/status")
                s.check("存在快照时 200", status == 200, str(status))
                s.check("原样返回文件内容", body == raw)
                s.check("Content-Type 为 JSON",
                        (headers.get("Content-Type") or "").startswith("application/json"),
                        headers.get("Content-Type", ""))
                s.check("Cache-Control no-store",
                        "no-store" in (headers.get("Cache-Control") or ""),
                        headers.get("Cache-Control", ""))
                s.check("返回 JSON 可解析", json.loads(body.decode("utf-8"))["_schema"] == 1)

                status, _headers, _body = _api_get(port, "/api/ops/status", "evil.example")
                s.check("坏 Host 403（Host 校验先于 API）", status == 403, str(status))

                status, body = _api_send(port, "POST", "/api/ops/status")
                s.check("POST 405 且 JSON",
                        status == 405
                        and json.loads(body.decode("utf-8")).get("ok") is False,
                        f"{status} {body[:80]!r}")

                status, _headers, _body = _api_get(port, "/api/ops/status/extra")
                s.check("API 未知子路径 404", status == 404, str(status))
                status, _headers, _body = _api_get(port, "/api/ops/unknown")
                s.check("未知 /api 路径 404（安全边界不变）", status == 404, str(status))

                ops_file.write_text("{broken", encoding="utf-8")
                status, headers, body = _api_get(port, "/api/ops/status")
                s.check("坏快照 503 JSON",
                        status == 503
                        and (headers.get("Content-Type") or "").startswith("application/json")
                        and json.loads(body.decode("utf-8")).get("ok") is False,
                        f"{status} {body[:80]!r}")
                s.check("503 不泄露绝对路径", str(tmp) not in body.decode("utf-8", "replace"))

                ops_file.unlink()
                status, headers, body = _api_get(port, "/api/ops/status")
                s.check("缺快照 503 JSON",
                        status == 503
                        and (headers.get("Content-Type") or "").startswith("application/json")
                        and json.loads(body.decode("utf-8")).get("ok") is False,
                        f"{status} {body[:80]!r}")
            finally:
                httpd.shutdown()
                httpd.server_close()


def _check_daily_hook(s: Suite):
    s.section("daily 报告钩子：main 末尾 best-effort 写 ops_status")
    path = ROOT / "workbench" / "pipeline" / "build_daily_report.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    main_fn = next((node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == "main"), None)
    s.check("build_daily_report.main 存在", main_fn is not None)
    last = main_fn.body[-1] if main_fn is not None else None
    s.check("钩子在 main 末尾（最后一条语句是 try）", isinstance(last, ast.Try),
            type(last).__name__)
    text = ast.unparse(last) if last is not None else ""
    s.check("try 内导入并调用 write_status",
            "from workbench.ops.status import write_status" in text
            and "write_status()" in text, text)
    s.check("失败只 log 不 raise（best-effort）",
            "except Exception" in text and "raise" not in text and "log(" in text, text)


def _check_module_storage_rules(s: Suite):
    s.section("规则 known-answer：module:<id>:error / storage:high（输入缺失跳过）")
    # module：error
    module_error = {"state": "error", "module": "sector", "error": "构建脚本返回非零",
                    "updated_at": "2026-12-12 22:00:00", "log": "data/_runs/module_sector.log"}
    hits = _by_id(rules.evaluate(_ctx(module_build_status=module_error)), "module:sector:error")
    s.check("module error 触发 warn", len(hits) == 1 and hits[0].severity == "warn", str(_ids(hits)))
    s.check("module error detail 含模块/日志",
            "sector" in hits[0].detail and "module_sector.log" in hits[0].detail, hits[0].detail)
    s.check("module error since 取 updated_at", hits[0].since == "2026-12-12T22:00:00", hits[0].since)
    # module：running 心跳年龄
    fresh = {"state": "running", "module": "sector", "updated_at": "2026-12-12 23:20:00"}
    s.check("module running 10 分钟内不触发",
            "module:sector:error" not in _ids(rules.evaluate(_ctx(module_build_status=fresh))))
    stale = {"state": "running", "module": "sector", "updated_at": "2026-12-12 22:59:00"}
    stale_hits = _by_id(rules.evaluate(_ctx(module_build_status=stale)), "module:sector:error")
    s.check("module running 超 30 分钟触发 warn",
            len(stale_hits) == 1 and stale_hits[0].severity == "warn")
    s.check("module running since = 心跳 + 30 分钟",
            stale_hits[0].since == "2026-12-12T23:29:00", stale_hits[0].since)
    boundary = {"state": "running", "module": "sector", "updated_at": "2026-12-12 23:00:00"}
    s.check("module running 恰好 30 分钟不触发（阈值严格 >）",
            "module:sector:error" not in _ids(rules.evaluate(_ctx(module_build_status=boundary))))
    s.check("module done/idle 不触发", not any(
        alert_id.startswith("module:") for alert_id in _ids(rules.evaluate(_ctx(
            module_build_status={"state": "done", "module": "sector"})))))
    s.check("module 缺时间戳的 running 按 unknown 跳过", not _by_id(
        rules.evaluate(_ctx(module_build_status={"state": "running", "module": "sector"})),
        "module:sector:error"))
    s.check("module 输入缺失不触发",
            not any(alert_id.startswith("module:") for alert_id in _ids(rules.evaluate(_ctx()))))
    s.check("module 无 id 退化为 unknown",
            bool(_by_id(rules.evaluate(_ctx(
                module_build_status={"state": "error", "error": "x"})),
                "module:unknown:error")))
    multi = {"modules": [{"state": "error", "module": "a", "error": "x"},
                         {"state": "done", "module": "b"}]}
    s.check("module modules 列表只报 error 项",
            _ids(rules.evaluate(_ctx(module_build_status=multi))) == ["module:a:error"],
            str(_ids(rules.evaluate(_ctx(module_build_status=multi)))))

    # storage：U 类占用/数量占比、总量预算
    u_bytes = {"generated_at": "2026-12-12T23:00:00",
               "summary": {"total_mb": 100.0, "n_assets": 10, "n_unclassified": 2},
               "assets": [{"mb": 60.0, "level": "U"}, {"mb": 40.0, "level": "A"}]}
    storage_hits = _by_id(rules.evaluate(_ctx(storage_report=u_bytes)), "storage:high")
    s.check("storage U 类占用 60% 触发 warn",
            len(storage_hits) == 1 and storage_hits[0].severity == "warn")
    s.check("storage detail 含 U 类占比", "60.0%" in storage_hits[0].detail, storage_hits[0].detail)
    s.check("storage since 取报告时间",
            storage_hits[0].since == "2026-12-12T23:00:00", storage_hits[0].since)
    u_count = {"summary": {"total_mb": 100.0, "n_assets": 10, "n_unclassified": 7}}
    s.check("storage U 类数量 70% 触发",
            "storage:high" in _ids(rules.evaluate(_ctx(storage_report=u_count))))
    total_high = {"generated_at": "2026-12-12T23:00:00",
                  "summary": {"total_mb": rules.STORAGE_TOTAL_MB_MAX + 10, "n_assets": 2},
                  "assets": [{"mb": 100.0, "level": "A"}]}
    total_hits = _by_id(rules.evaluate(_ctx(storage_report=total_high)), "storage:high")
    s.check("storage 总占用超预算触发",
            len(total_hits) == 1 and "超过预算" in total_hits[0].detail, total_hits[0].detail)
    storage_ok = {"summary": {"total_mb": 100.0, "n_assets": 2},
                  "assets": [{"mb": 60.0, "level": "A"}, {"mb": 40.0, "level": "B"}]}
    s.check("storage 正常不触发",
            "storage:high" not in _ids(rules.evaluate(_ctx(storage_report=storage_ok))))
    boundary_total = {"summary": {"total_mb": rules.STORAGE_TOTAL_MB_MAX}, "assets": []}
    s.check("storage 恰好预算值不触发（严格 >）",
            "storage:high" not in _ids(rules.evaluate(_ctx(storage_report=boundary_total))))
    boundary_u = {"summary": {"total_mb": 100.0},
                  "assets": [{"mb": 50.0, "level": "U"}, {"mb": 50.0, "level": "A"}]}
    s.check("storage U 类恰好 50% 不触发（严格 >）",
            "storage:high" not in _ids(rules.evaluate(_ctx(storage_report=boundary_u))))
    for label, value in (("None", None), ("空 dict", {}), ("缺 summary", {"assets": []})):
        s.check(f"storage 输入缺失跳过（{label}）",
                "storage:high" not in _ids(rules.evaluate(_ctx(storage_report=value))))
    bad_assets = {"summary": {"total_mb": 2000.0}, "assets": "坏数据"}
    s.check("storage assets 脏数据仍按 summary 判总量",
            "storage:high" in _ids(rules.evaluate(_ctx(storage_report=bad_assets))))


def _check_webhook(s: Suite):
    s.section("webhook notify：默认关闭 / POST JSON / 3s / 失败不重试 / 日志脱敏")
    alerts = [rules.Alert("run:failed", "critical", "最近一轮失败", "detail", NOW_ISO)]
    calls: list[tuple] = []

    def fake_urlopen(request, timeout=None):
        calls.append((request, timeout))
        return _FakeResponse()

    with _webhook_env(None):
        with mock.patch("urllib.request.urlopen", fake_urlopen):
            s.check("默认 env（未配置）不请求", S.notify(alerts) is False and not calls,
                    str(calls))
            s.check("无告警不请求",
                    S.notify([], env={S.WEBHOOK_ENV: "http://127.0.0.1:9/hook"}) is False
                    and not calls)
            s.check("空 env 不请求",
                    S.notify(alerts, env={}) is False and not calls)

    env = {S.WEBHOOK_ENV: "http://127.0.0.1:9/hook"}
    with mock.patch("urllib.request.urlopen", fake_urlopen):
        posted = S.notify(alerts, env=env)
        request, timeout = calls[0]
        body = json.loads(request.data.decode("utf-8"))
        s.check("有环境变量时成功 POST 一次", posted is True and len(calls) == 1,
                f"{posted} {len(calls)}")
        s.check("POST 方法 + JSON Content-Type",
                request.get_method() == "POST"
                and "application/json" in (request.get_header("Content-type") or ""),
                str(request.headers))
        s.check("3 秒超时", timeout == S.WEBHOOK_TIMEOUT_S == 3.0, str(timeout))
        s.check("payload 含告警且不含 URL/密钥",
                body["count"] == 1 and body["alerts"][0]["id"] == "run:failed"
                and "127.0.0.1" not in json.dumps(body, ensure_ascii=False), str(body))
        s.check("非 http(s) URL 拒绝且不请求",
                S.notify(alerts, env={S.WEBHOOK_ENV: "file:///etc/passwd"}) is False
                and len(calls) == 1)

    fail_calls: list[tuple] = []
    secret = "http://secret.example/token"

    def boom(request, timeout=None):
        fail_calls.append((request, timeout))
        raise OSError(f"connection refused: {secret}")

    capture = _CaptureLog()
    S._LOG.addHandler(capture)
    try:
        with mock.patch("urllib.request.urlopen", boom):
            failed = S.notify(alerts, env={S.WEBHOOK_ENV: secret})
    finally:
        S._LOG.removeHandler(capture)
    messages = [record.getMessage() for record in capture.records]
    s.check("失败返回 False 且不抛", failed is False)
    s.check("失败只发一次（无重试风暴）", len(fail_calls) == 1, str(len(fail_calls)))
    s.check("失败写 warning 日志", any(record.levelno == logging.WARNING
                                        and "webhook" in record.getMessage()
                                        for record in capture.records), str(messages))
    s.check("日志已脱敏（不含 URL/密钥）",
            not any("secret.example" in message or secret in message for message in messages),
            str(messages))


def _check_webhook_write_status(s: Suite):
    s.section("write_status 可选 webhook：当前告警推送、配置不落盘、失败不影响落盘")
    with temp_dir("wb_ops_webhook_") as tmp:
        _seed_write_inputs(tmp)
        env = {S.WEBHOOK_ENV: "http://127.0.0.1:9/hook", "SECRET_TOKEN": "secret-token"}
        posted: list[dict] = []

        def fake_urlopen(request, timeout=None):
            posted.append(json.loads(request.data.decode("utf-8")))
            return _FakeResponse()

        before = {path.relative_to(tmp).as_posix() for path in tmp.rglob("*") if path.is_file()}
        with mock.patch("urllib.request.urlopen", fake_urlopen):
            doc = S.write_status(tmp, now=NOW, webhook_env=env)
        after = {path.relative_to(tmp).as_posix() for path in tmp.rglob("*") if path.is_file()}
        s.check("write_status 推送当前告警",
                len(posted) == 1
                and [alert["id"] for alert in posted[0]["alerts"]] == ["run:failed"],
                str(posted))
        written = (tmp / S.STATUS_NAME).read_text(encoding="utf-8") + \
            (tmp / S.ALERTS_NAME).read_text(encoding="utf-8")
        s.check("webhook URL/密钥不落盘",
                "127.0.0.1:9" not in written and "secret-token" not in written)
        s.check("webhook 不额外产物",
                after - before == {S.STATUS_NAME, S.ALERTS_NAME},
                str(sorted(after - before)))

        posted.clear()
        with mock.patch("urllib.request.urlopen", fake_urlopen):
            S.write_status(tmp, now=NOW, webhook_env={})
        s.check("webhook_env 空映射不请求（默认关闭语义）", posted == [])

        with mock.patch("urllib.request.urlopen", side_effect=OSError("down")):
            robust = S.write_status(tmp, now=NOW, webhook_env=env)
        s.check("webhook 失败不影响落盘/返回",
                robust["_schema"] == 1 and (tmp / S.STATUS_NAME).exists()
                and json.loads((tmp / S.STATUS_NAME).read_text(encoding="utf-8")) == robust
                and [alert["id"] for alert in robust["alerts"]] == ["run:failed"])


def _check_extra_inputs(s: Suite):
    s.section("load_inputs/write_status 接线：module_build_status + storage_report")
    with temp_dir("wb_ops_extra_") as tmp:
        (tmp / "module_build_status.json").write_text(json.dumps({
            "state": "error", "module": "sector", "error": "构建脚本返回非零",
            "updated_at": "2026-12-12 22:00:00",
        }, ensure_ascii=False), encoding="utf-8")
        (tmp / "storage_report.json").write_text(json.dumps({
            "generated_at": "2026-12-12T23:00:00",
            "summary": {"total_mb": 2000.0, "n_assets": 3, "n_unclassified": 0},
            "assets": [{"mb": 2000.0, "level": "B"}],
        }, ensure_ascii=False), encoding="utf-8")
        inputs, warnings = S.load_inputs(tmp)
        s.check("load_inputs 读取 module_build_status",
                isinstance(inputs.get("module_build_status"), dict), str(inputs.keys()))
        s.check("load_inputs 读取 storage_report",
                isinstance(inputs.get("storage_report"), dict), str(inputs.keys()))
        doc = S.write_status(tmp, now=NOW, webhook_env={})
        ids = [alert["id"] for alert in doc["alerts"]]
        s.check("write_status 合并 module/storage 告警",
                ids == ["module:sector:error", "storage:high"], str(ids))
        s.check("新输入不进 ops_status schema 缺失清单",
                doc["missing_inputs"] == list(S.MISSING_INPUT_ORDER), str(doc["missing_inputs"]))
        s.check("module/storage 输入参与规则但不改 schema 字段",
                tuple(doc) == S.TOP_LEVEL_KEYS, str(tuple(doc)))

    with temp_dir("wb_ops_extra_empty_") as tmp:
        inputs, _warnings = S.load_inputs(tmp)
        s.check("新输入缺失时 load_inputs 给 None（规则跳过）",
                inputs.get("module_build_status") is None
                and inputs.get("storage_report") is None)


def _check_readonly_static(s: Suite):
    s.section("只读/零网络静态约束（status/rules 只允许白名单写盘）")
    network_modules = {"socket", "requests", "urllib", "httpx", "http", "aiohttp"}
    write_attrs = {"write_text", "write_bytes", "unlink", "mkdir", "makedirs",
                   "rmtree", "remove", "rename"}

    def _imports(nodes) -> set[str]:
        found: set[str] = set()
        for node in nodes:
            if isinstance(node, ast.Import):
                found.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                found.add(node.module.split(".")[0])
        return found

    def _scan(path: Path):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        module_imports = _imports(tree.body)
        per_func: dict[str, tuple[set[str], list[str], list[str]]] = {}
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            func_imports = _imports([sub for sub in ast.walk(node)
                                     if isinstance(sub, (ast.Import, ast.ImportFrom))])
            modes: list[str] = []
            calls: list[str] = []
            for sub in ast.walk(node):
                if not isinstance(sub, ast.Call):
                    continue
                func = sub.func
                if isinstance(func, ast.Name) and func.id == "open":
                    mode = "r"
                    if len(sub.args) > 1 and isinstance(sub.args[1], ast.Constant):
                        mode = str(sub.args[1].value)
                    modes.append(mode)
                elif isinstance(func, ast.Attribute) and func.attr in write_attrs:
                    calls.append(func.attr)
                elif isinstance(func, ast.Name) and func.id == "atomic_write_text":
                    calls.append(func.id)
            per_func[node.name] = (func_imports - module_imports, modes, calls)
        return module_imports, per_func

    for name in ("status.py", "rules.py"):
        module_imports, per_func = _scan(ROOT / "workbench" / "ops" / name)
        writers = {func for func, (_imports_, modes, calls) in per_func.items()
                   if calls or any(any(flag in mode for flag in "wax+") for mode in modes)}
        if name == "status.py":
            # webhook 是可选网络出口：只允许 notify 内延迟 import urllib，
            # 模块级导入必须保持零网络（无配置时 ops 链路完全不碰网络）。
            s.check("status.py 模块级不导入网络库",
                    not (module_imports & network_modules),
                    str(sorted(module_imports & network_modules)))
            networked = {func for func, (imports, _modes, _calls) in per_func.items()
                         if imports & network_modules}
            s.check("网络导入只允许在 notify（可选 webhook）",
                    networked == {"notify"}, str(sorted(networked)))
            notify_imports = per_func.get("notify", (set(), [], []))[0]
            s.check("notify 只用 urllib（http/https，延迟导入）",
                    notify_imports <= {"urllib"}, str(sorted(notify_imports)))
            s.check("写盘只发生在白名单函数",
                    writers <= {"write_status", "_append_alerts"}, str(sorted(writers)))
            s.check("atomic_write_text 只在 write_status",
                    {func for func, (_i, _modes, calls) in per_func.items()
                     if "atomic_write_text" in calls} == {"write_status"})
            s.check("唯一 append open 在 _append_alerts",
                    {func for func, (_i, modes, _calls) in per_func.items() if "a" in modes}
                    == {"_append_alerts"})
            overwrite = [(func, mode) for func, (_i, modes, _calls) in per_func.items()
                         for mode in modes if any(flag in mode for flag in "wx+")]
            s.check("无覆盖写 open 模式（append-only）", not overwrite, str(overwrite))
        else:
            func_network = {func for func, (imports, _modes, _calls) in per_func.items()
                            if imports & network_modules}
            s.check("rules.py 不导入网络库（模块级/函数内）",
                    not (module_imports & network_modules) and not func_network,
                    str(sorted((module_imports & network_modules) | func_network)))
            s.check("rules.py 不调用写盘 API",
                    not any(calls for _i, _modes, calls in per_func.values()))
            s.check("rules.py 只以读模式 open",
                    all(not any(flag in mode for flag in "wax+")
                        for _i, modes, _calls in per_func.values() for mode in modes))

    import inspect  # 延迟导入：保持测试顶部依赖精简
    signature = inspect.signature(S.notify)
    s.check("notify(alerts, env=os.environ) 签名契约",
            list(signature.parameters) == ["alerts", "env"]
            and signature.parameters["env"].default is os.environ,
            str(signature))
    s.check("webhook 默认关闭常量存在",
            S.WEBHOOK_ENV == "WORKBENCH_ALERT_WEBHOOK" and S.WEBHOOK_TIMEOUT_S == 3.0,
            f"{S.WEBHOOK_ENV} {S.WEBHOOK_TIMEOUT_S}")


def main() -> int:
    suite = Suite("ops_status（W5 状态/规则/健康检查/webhook）")
    _check_empty(suite)
    _check_normal(suite)
    _check_step_failure(suite)
    _check_round_failure(suite)
    _check_rule_known_answers(suite)
    _check_module_storage_rules(suite)
    _check_ordering(suite)
    _check_dedupe(suite)
    _check_suppression(suite)
    _check_schema(suite)
    _check_input_shapes(suite)
    _check_cli(suite)
    _check_write_status(suite)
    _check_cli_write(suite)
    _check_webhook(suite)
    _check_webhook_write_status(suite)
    _check_extra_inputs(suite)
    _check_ops_api(suite)
    _check_daily_hook(suite)
    _check_readonly_static(suite)
    return suite.finish()


if __name__ == "__main__":
    raise SystemExit(main())
