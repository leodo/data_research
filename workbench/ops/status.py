# -*- coding: utf-8 -*-
"""运维状态快照生成器（W5 Phase 0 只读 + Phase 2a 落盘）。

设计文档：``docs/design/OPS_ALERTING.md`` §3–§5。

职责边界
--------
* :func:`build_status` 纯函数：把已有状态文件/内存结构压成一份可 JSON 序列化的
  dict；不联网、不写盘、不改输入，缺失输入按 unknown（``None`` / 空映射）处理，
  绝不 crash。
* ``alerts`` 由 :mod:`workbench.ops.rules` 单独评估；:func:`build_status` 只保留
  空数组占位，Phase 2a 由 :func:`write_status` 合并后落盘。
* :func:`write_status`：只读加载现有输入 → ``build_status`` + ``rules.evaluate``
  （从上一份 ``ops_status.json`` 继承 ``since``）→ 原子写
  ``data/ops_status.json``，并把当前仍成立的告警**追加**到 ``data/alerts.jsonl``
  （append-only，同一 ``id+since`` 只记一次）。只写这两个派生产物，不写业务数据。
* :func:`notify`：可选 webhook（环境变量 ``WORKBENCH_ALERT_WEBHOOK`` 存在才 POST，
  3 秒超时、失败只 log、不重试；默认关闭）；``write_status`` 末尾 best-effort 调用，
  未配置时零网络请求、不影响落盘。
* CLI：``--dry-run`` 只打印、不写任何文件；``--write`` 显式落盘；两者都不给时
  拒绝执行（不会默认写盘）。

输入形状（全部容忍 ``None`` / 缺字段 / 脏字段）
-----------------------------------------------
* ``step_state``：``data/step_state.json``，
  ``{"steps": {key: {"date", "attempts", "ok", "at", "note"}}}``；
* ``run_records``：最近若干轮 run log（``data/_runs/*.jsonl``）解析结果，
  ``[{"run_id", "started", "finished", "ok", "records": [step_rec, ...]}]``，
  按时间从旧到新；也接受「单轮 step 记录列表」。step_rec 字段见
  :mod:`workbench.entry.runner`；
* ``bootstrap``：``data/bootstrap_status.json``（:mod:`workbench.readiness`）；
* ``verify_report``：``data/_verify_report.json``（:mod:`workbench.verify`）；
* ``base_assets_status``：``data/base_assets_status.json``（BACKTEST_BASE_OPS），
  形如 ``{"assets": {key: {state, stale_days, ...}}}``；
* 规则专用（不进 ops_status schema）：``module_build_status``
  （``data/module_build_status.json``）与 ``storage_report``
  （``data/storage_report.json``，:func:`workbench.storage.scan` 产物）。

本模块的归一化函数（``normalize_runs`` / ``last_run_summary`` /
``step_summaries`` / ``failure_streak`` / ``normalize_assets`` / ``parse_ts`` 等）
同时被 :mod:`workbench.ops.rules` 复用，避免两套统计口径。
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import logging
import os
import re
import sys
from pathlib import Path

from workbench.paths import DATA

_LOG = logging.getLogger(__name__)

#: ``ops_status.json`` schema 版本；字段只增不改。
SCHEMA = 1

#: 顶层字段（顺序即写盘顺序；测试与 Phase 1 对账用）。
TOP_LEVEL_KEYS = (
    "_schema",
    "generated_at",
    "last_run",
    "steps",
    "assets",
    "verify",
    "alerts",
    "missing_inputs",
)
LAST_RUN_KEYS = ("started", "finished", "ok", "n_plan", "n_ok", "n_failed", "failed")
STEP_KEYS = ("last_ok", "last_fail", "consecutive_failures", "attempts_today", "note")
ASSET_KEYS = ("state", "stale_days")
VERIFY_KEYS = ("ok", "n_fail", "n_entries", "generated_at")

#: build_status 的输入名（缺失时按 unknown 处理并记入 missing_inputs）。
MISSING_INPUT_ORDER = (
    "step_state",
    "run_records",
    "bootstrap",
    "verify_report",
    "base_assets_status",
)

#: 底座状态枚举（BACKTEST_BASE_OPS §4）；未知值统一降为 "unknown"。
ASSET_STATES = ("ok", "stale", "partial", "error", "unknown")

#: Phase 2a 落盘产物（相对 data_dir）：只写这两个派生产物，不写业务数据。
STATUS_NAME = "ops_status.json"
ALERTS_NAME = "alerts.jsonl"

# ---------------------------------------------------------------- 可选 webhook（W5 §5）
#: 环境变量名：存在才 POST；默认关闭，不写任何密钥到仓库/产物。
WEBHOOK_ENV = "WORKBENCH_ALERT_WEBHOOK"
#: 单次 POST 超时（设计：3 秒），失败只记录、不重试（防重试风暴）。
WEBHOOK_TIMEOUT_S = 3.0
#: 单次推送最多携带的告警条数（防超大 body；当前告警远少于此）。
WEBHOOK_MAX_ALERTS = 50

_TS_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%d",
)


# ---------------------------------------------------------------- 时间工具
def parse_ts(value) -> datetime.datetime | None:
    """把各种时间写法归一成本地 naive ``datetime``；无法识别返回 None。

    支持 ``datetime`` / ``date`` / epoch 数字 / ISO 8601（含 ``Z`` 与 ``+08:00``）/
    ``YYYY-MM-DD HH:MM:SS`` / ``YYYY-MM-DD``。带时区的输入转成本地时间后去掉
    tzinfo，与 ``step_state.json``、run log 的本地时间口径一致。
    """
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        dt = value
    elif isinstance(value, datetime.date):
        return datetime.datetime(value.year, value.month, value.day)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.datetime.fromtimestamp(float(value))
        except (OverflowError, OSError, ValueError) as exc:
            _LOG.warning("parse_ts 非法时间戳 %r: %s", value, exc)
            return None
    else:
        text = str(value).strip()
        if not text or text.lower() in ("nan", "nat", "none", "null"):
            return None
        candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
        try:
            dt = datetime.datetime.fromisoformat(candidate)
        except ValueError:
            dt = None
            for fmt in _TS_FORMATS:
                try:
                    dt = datetime.datetime.strptime(text, fmt)
                except ValueError:
                    dt = None
                if dt is not None:
                    break
            if dt is None:
                return None
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def iso(dt: datetime.datetime | None) -> str | None:
    """datetime → ``YYYY-MM-DDTHH:MM:SS``（本地 naive，无时区后缀）。"""
    return None if dt is None else dt.isoformat(timespec="seconds")


def iso_ts(value) -> str | None:
    """任意时间写法 → 归一化 ISO 字符串（无法识别返回 None）。"""
    return iso(parse_ts(value))


def resolve_now(value=None) -> datetime.datetime:
    """把 ``now`` 入参归一成 datetime；缺失时取当前本地时间（CLI/测试可注入）。"""
    return parse_ts(value) or datetime.datetime.now()


def as_int(value) -> int | None:
    """宽松整数转换；bool / 无法解析返回 None（避免把 True 当成 1 计数）。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError) as exc:
        _LOG.warning("as_int 非法整数 %r: %s", value, exc)
        return None


# ---------------------------------------------------------------- run 记录归一
def step_key(record) -> str | None:
    """从 step 记录里取步骤 key（run log 用 ``step``，兼容 ``key``）。"""
    if not isinstance(record, dict):
        return None
    key = record.get("step") or record.get("key")
    if key is None or not str(key).strip():
        return None
    return str(key).strip()


def _record_started(record) -> datetime.datetime | None:
    return parse_ts(record.get("started")) if isinstance(record, dict) else None


def _record_end(record) -> datetime.datetime | None:
    """记录结束时间 = started + duration_s（run log 没有显式 finished）。"""
    started = _record_started(record)
    if started is None:
        return None
    duration = record.get("duration_s")
    if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration >= 0:
        started = started + datetime.timedelta(seconds=float(duration))
    return started


def _latest(ts, current):
    if ts is None:
        return current
    if current is None or ts > current:
        return ts
    return current


def normalize_runs(run_records) -> list[dict]:
    """把 ``run_records`` 归一成按时间从旧到新的 run 列表。

    每轮结构：``{"run_id", "started", "finished", "ok", "records"}``，
    ``started/finished`` 缺失时由记录里的 ``started + duration_s`` 推算；``ok``
    缺失时留 None 交给 :func:`last_run_summary` 判定。非法条目被忽略（不是异常）。
    """
    if run_records is None:
        return []
    if isinstance(run_records, dict):
        data = run_records.get("runs") if isinstance(run_records.get("runs"), list) else [run_records]
    elif isinstance(run_records, (list, tuple)):
        data = list(run_records)
    else:
        return []
    items = [item for item in data if isinstance(item, dict)]
    if not items:
        return []
    has_run_docs = any(
        isinstance(item.get("records"), list) or isinstance(item.get("steps"), list)
        for item in items
    )
    if not has_run_docs:
        items = [{"records": items}]

    runs: list[dict] = []
    for item in items:
        raw_records = item.get("records")
        if not isinstance(raw_records, list):
            raw_records = item.get("steps")
        records = [rec for rec in raw_records if isinstance(rec, dict)] if isinstance(raw_records, list) else []
        starts = [ts for ts in (_record_started(rec) for rec in records) if ts is not None]
        ends = [ts for ts in (_record_end(rec) for rec in records) if ts is not None]
        started = parse_ts(item.get("started")) or (min(starts) if starts else None)
        finished = parse_ts(item.get("finished")) or (max(ends) if ends else None)
        ok = item.get("ok") if isinstance(item.get("ok"), bool) else None
        runs.append({
            "run_id": item.get("run_id"),
            "started": iso(started),
            "finished": iso(finished),
            "ok": ok,
            "records": records,
        })
    parsed = [(parse_ts(run["started"]), index, run) for index, run in enumerate(runs)]
    if parsed and all(item[0] is not None for item in parsed):
        runs = [run for _ts, _index, run in sorted(parsed, key=lambda item: (item[0], item[1]))]
    return runs


def run_timestamp(run: dict) -> datetime.datetime | None:
    """一轮 run 的时间锚点：优先 finished（本轮跑完的时刻），否则 started。"""
    return parse_ts(run.get("finished")) or parse_ts(run.get("started"))


def _find_step_record(run: dict, key: str):
    for record in run.get("records") or []:
        if step_key(record) == key:
            return record
    return None


def failure_streak(runs: list[dict], key: str) -> dict:
    """某步自最新一轮往前连续失败的轮数与条件首次成立时间。

    返回 ``{"count": int, "since": iso|None}``。某轮计划里没有该步（例如因新鲜被
    跳过）不参与连续计数；``since`` 是连续失败数达到 2 的那一轮时间（告警条件首次
    成立的时刻），可用于保持稳定 ``since``。
    """
    count = 0
    since = None
    for run in reversed(runs or []):
        record = _find_step_record(run, key)
        if record is None:
            continue
        status = record.get("ok")
        if status is True:
            break
        if status is not False:
            break
        count += 1
        if count == 2:
            since = run_timestamp(run)
    return {"count": count, "since": iso(since)}


# ---------------------------------------------------------------- 各段摘要
def _step_state_steps(step_state) -> dict:
    """兼容 ``{"steps": {...}}`` 与直接 ``{key: {...}}`` 两种输入。"""
    if not isinstance(step_state, dict):
        return {}
    steps = step_state.get("steps")
    if isinstance(steps, dict):
        return steps
    return {str(key): value for key, value in step_state.items() if isinstance(value, dict)}


def step_summaries(step_state=None, run_records=None, now=None) -> dict:
    """每步摘要：``last_ok / last_fail / consecutive_failures / attempts_today / note``。

    ``last_ok/last_fail`` 取 step_state 当天记录与各轮 run log 中的最大时间；
    ``consecutive_failures`` 只在有 run 历史时可判（无 run 历史按 unknown=None）。
    """
    now_dt = resolve_now(now)
    state_steps = _step_state_steps(step_state)
    runs = normalize_runs(run_records)

    keys = set(state_steps)
    for run in runs:
        for record in run.get("records") or []:
            key = step_key(record)
            if key:
                keys.add(key)
    today = now_dt.date().isoformat()
    out: dict[str, dict] = {}
    for key in sorted(keys):
        raw = state_steps.get(key)
        record = raw if isinstance(raw, dict) else {}
        last_ok = last_fail = None
        rec_ok = record.get("ok")
        rec_at = parse_ts(record.get("at"))
        if rec_at is not None and isinstance(rec_ok, bool):
            if rec_ok:
                last_ok = rec_at
            else:
                last_fail = rec_at
        for run in runs:
            anchor = run_timestamp(run)
            for rec in run.get("records") or []:
                if step_key(rec) != key:
                    continue
                ts = _record_end(rec) or anchor
                if ts is None:
                    continue
                if rec.get("ok") is True:
                    last_ok = _latest(ts, last_ok)
                elif rec.get("ok") is False:
                    last_fail = _latest(ts, last_fail)
        attempts = None
        if step_state is not None:
            attempts = 0
            if record.get("date") == today:
                attempts = as_int(record.get("attempts")) or 0
        note = record.get("note") if isinstance(record.get("note"), str) and record.get("note") else None
        streak = failure_streak(runs, key)
        out[key] = {
            "last_ok": iso(last_ok),
            "last_fail": iso(last_fail),
            "consecutive_failures": streak["count"] if runs else None,
            "attempts_today": attempts,
            "note": note,
        }
    return out


def last_run_summary(run_records=None, bootstrap=None) -> dict:
    """最近一轮摘要；没有 run log 时退回 ``bootstrap_status``（fetch 进度）。

    输出字段与设计文档 ``last_run`` 一致。没有 run 记录时 ``ok`` 由本轮记录推断：
    有失败即 False，全部成功且至少一条成功为 True，否则 unknown=None。退回
    bootstrap 时 ``failed`` 明细不可知，按空列表处理（``n_failed`` 仍给计数）。
    """
    runs = normalize_runs(run_records)
    if runs:
        run = runs[-1]
        records = run.get("records") or []
        n_ok = sum(1 for record in records if record.get("ok") is True)
        n_failed = sum(1 for record in records if record.get("ok") is False)
        failed: list[str] = []
        for record in records:
            if record.get("ok") is False:
                key = step_key(record)
                if key and key not in failed:
                    failed.append(key)
        ok = run.get("ok")
        if ok is None and records:
            ok = n_failed == 0 and n_ok > 0
        return {
            "started": run.get("started"),
            "finished": run.get("finished"),
            "ok": ok,
            "n_plan": len(records),
            "n_ok": n_ok,
            "n_failed": n_failed,
            "failed": failed,
        }

    info = bootstrap if isinstance(bootstrap, dict) else None
    if info:
        state = str(info.get("state") or "").strip().lower() or None
        started = iso_ts(info.get("started_at"))
        updated = iso_ts(info.get("updated_at"))
        if state == "running":
            ok, finished = None, None
        elif state in ("ready", "partial"):
            ok, finished = state == "ready", updated
        else:
            ok, finished = None, None
        return {
            "started": started,
            "finished": finished,
            "ok": ok,
            "n_plan": as_int(info.get("total")),
            "n_ok": as_int(info.get("done")),
            "n_failed": as_int(info.get("failed")),
            "failed": [],
        }

    return {
        "started": None,
        "finished": None,
        "ok": None,
        "n_plan": None,
        "n_ok": None,
        "n_failed": None,
        "failed": [],
    }


def assets_mapping(base_assets_status) -> dict:
    """兼容 ``{"assets": {...}}`` 与扁平 ``{key: {...}}`` 的底座状态输入。"""
    if not isinstance(base_assets_status, dict):
        return {}
    assets = base_assets_status.get("assets")
    if isinstance(assets, dict):
        return assets
    return {str(key): value for key, value in base_assets_status.items() if isinstance(value, dict)}


def normalize_assets(base_assets_status) -> dict:
    """底座资产 → ``{key: {"state", "stale_days"}}``；未知状态降为 ``unknown``。"""
    out: dict[str, dict] = {}
    for key, value in assets_mapping(base_assets_status).items():
        if not isinstance(value, dict):
            continue
        state = str(value.get("state") or "").strip().lower()
        if state not in ASSET_STATES:
            state = "unknown"
        out[str(key)] = {"state": state, "stale_days": as_int(value.get("stale_days"))}
    return dict(sorted(out.items()))


def verify_summary(verify_report) -> dict:
    """``_verify_report.json`` → ``{ok, n_fail, n_entries, generated_at}``。"""
    if not isinstance(verify_report, dict):
        return {"ok": None, "n_fail": None, "n_entries": None, "generated_at": None}
    n_fail = as_int(verify_report.get("n_fail"))
    return {
        "ok": None if n_fail is None else n_fail == 0,
        "n_fail": n_fail,
        "n_entries": as_int(verify_report.get("n_entries")),
        "generated_at": iso_ts(verify_report.get("generated_at")),
    }


# ---------------------------------------------------------------- 纯函数入口
def build_status(*, step_state=None, run_records=None, bootstrap=None,
                 verify_report=None, base_assets_status=None, now=None) -> dict:
    """生成 ``ops_status.json`` 结构（纯函数；缺失输入按 unknown）。

    参数均为关键字传入（与设计文档签名一致）。``now`` 可为 datetime/ISO 字符串，
    缺失取当前本地时间；测试注入固定时间即可 known-answer。
    """
    now_dt = resolve_now(now)
    missing = [
        name for name in MISSING_INPUT_ORDER
        if {"step_state": step_state, "run_records": run_records, "bootstrap": bootstrap,
            "verify_report": verify_report,
            "base_assets_status": base_assets_status}[name] is None
    ]
    return {
        "_schema": SCHEMA,
        "generated_at": iso(now_dt),
        "last_run": last_run_summary(run_records, bootstrap),
        "steps": step_summaries(step_state, run_records, now_dt),
        "assets": normalize_assets(base_assets_status),
        "verify": verify_summary(verify_report),
        "alerts": [],
        "missing_inputs": missing,
    }


# ---------------------------------------------------------------- 只读输入加载
def _read_json(path: Path, warnings: list[str], label: str):
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except Exception as exc:  # noqa: BLE001 - 读坏文件不让 dry-run 崩，必须留痕
        warnings.append(f"{label} 读取失败：{type(exc).__name__}: {exc}")
        return None


def _read_text(path: Path, warnings: list[str], label: str) -> str | None:
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        warnings.append(f"{label} 读取失败：{type(exc).__name__}: {exc}")
        return None
    return text.strip() or None


def load_run_logs(run_dir, max_runs: int = 30, warnings: list[str] | None = None) -> list[dict]:
    """读取最近 ``max_runs`` 份 run log（``data/_runs/*.jsonl``）→ run 列表。

    返回按时间从旧到新的 run 文档；坏行/坏文件记入 warnings，不中断。
    """
    warn = warnings if warnings is not None else []
    root = Path(run_dir)
    try:
        files = sorted(root.glob("*.jsonl"), key=lambda path: path.name)
    except OSError as exc:
        warn.append(f"扫描 run log 失败：{type(exc).__name__}: {exc}")
        return []
    if max_runs > 0:
        files = files[-max_runs:]
    runs: list[dict] = []
    for path in files:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            warn.append(f"run log {path.name} 读取失败：{type(exc).__name__}: {exc}")
            continue
        records = []
        for line_no, line in enumerate(lines, 1):
            text = line.strip()
            if not text:
                continue
            try:
                record = json.loads(text)
            except ValueError as exc:
                warn.append(f"run log {path.name}:{line_no} 解析失败：{exc}")
                continue
            if isinstance(record, dict):
                records.append(record)
        if records:
            runs.append({"run_id": path.stem, "records": records})
    return normalize_runs(runs)


def load_inputs(data_dir, *, max_runs: int = 30, live_pages_sig: str | None = None,
                warnings: list[str] | None = None) -> tuple[dict, list[str]]:
    """从 ``data_dir`` 只读加载 build_status/rules 的全部输入（不写任何文件）。

    返回 ``(inputs, warnings)``；``inputs`` 键与 ``build_status`` 参数同名，另附
    ``research_refresh``（``data/research/refresh_state.json`` 的摘要占位）、
    ``pages_sig``（``data/pages_sig`` / 运行中签名，Phase 2 由 /api/health 提供）、
    ``module_build_status``（``data/module_build_status.json``）与
    ``storage_report``（``data/storage_report.json``）：后两者只供 rules 的
    module/storage 规则使用，不进 ``build_status``/``ops_status.json`` schema。
    """
    warn = warnings if warnings is not None else []
    root = Path(data_dir)
    refresh = _read_json(root / "research" / "refresh_state.json", warn, "research/refresh_state.json")
    research_refresh = None
    if isinstance(refresh, dict):
        research_refresh = {
            "last_run": refresh.get("last_run"),
            "last_week": refresh.get("last_week"),
            "error": refresh.get("error"),
        }
    built_sig = _read_text(root / "pages_sig", warn, "pages_sig")
    live_sig = (live_pages_sig or "").strip() or None
    pages_sig = None
    if built_sig or live_sig:
        pages_sig = {"built": built_sig, "live": live_sig}
    run_dir = root / "_runs"
    run_records = load_run_logs(run_dir, max_runs=max_runs, warnings=warn) if run_dir.is_dir() else None
    inputs = {
        "step_state": _read_json(root / "step_state.json", warn, "step_state.json"),
        "run_records": run_records,
        "bootstrap": _read_json(root / "bootstrap_status.json", warn, "bootstrap_status.json"),
        "verify_report": _read_json(root / "_verify_report.json", warn, "_verify_report.json"),
        "base_assets_status": _read_json(root / "base_assets_status.json", warn,
                                         "base_assets_status.json"),
        "research_refresh": research_refresh,
        "pages_sig": pages_sig,
        "module_build_status": _read_json(root / "module_build_status.json", warn,
                                          "module_build_status.json"),
        "storage_report": _read_json(root / "storage_report.json", warn,
                                     "storage_report.json"),
    }
    return inputs, warn


def dag_step_max_lag_days(warnings: list[str] | None = None) -> dict:
    """从 DAG 声明（``workbench.entry.start_site.STEPS``）取每步 lag → 自然日近似。

    lag 以交易日计，Phase 0 离线无交易日历，按 ``lag * 7 // 5`` 近似成自然日；
    ``step:<key>:stale`` 再按 ``max_lag + 1`` 天判定。导入失败（缺依赖等）时返回
    空映射并留痕，stale 规则按 unknown 跳过，不影响其余规则。
    """
    warn = warnings if warnings is not None else []
    try:
        from workbench.entry.start_site import STEPS
    except Exception as exc:  # noqa: BLE001 - 只读 CLI 不应因可选依赖整体失败
        warn.append(f"DAG 步骤 lag 不可用（step:*:stale 规则跳过）：{type(exc).__name__}: {exc}")
        return {}
    out = {}
    for step in STEPS:
        if not isinstance(step, dict):
            continue
        key = str(step.get("key") or "").strip()
        if not key:
            continue
        lag = as_int(step.get("lag", 0))
        if lag is None:
            lag = 0
        out[key] = max(0, lag) * 7 // 5
    return out


# ---------------------------------------------------------------- 落盘（Phase 2a）
def _default_data_dir() -> Path:
    return Path(DATA)


def status_path(data_dir=None) -> Path:
    """``<data_dir>/ops_status.json`` 路径（默认 ``workbench.paths.DATA``）。"""
    root = Path(data_dir) if data_dir is not None else _default_data_dir()
    return root / STATUS_NAME


def alerts_path(data_dir=None) -> Path:
    """``<data_dir>/alerts.jsonl`` 路径（默认 ``workbench.paths.DATA``）。"""
    root = Path(data_dir) if data_dir is not None else _default_data_dir()
    return root / ALERTS_NAME


def _input_names(inputs: dict) -> dict:
    """只取 ``build_status``/规则共享的五个标准输入（research/pages 是占位字段）。"""
    return {
        "step_state": inputs.get("step_state"),
        "run_records": inputs.get("run_records"),
        "bootstrap": inputs.get("bootstrap"),
        "verify_report": inputs.get("verify_report"),
        "base_assets_status": inputs.get("base_assets_status"),
    }


def _evaluate_doc(inputs: dict, now: datetime.datetime, warnings: list[str] | None = None,
                  previous_alerts=None) -> dict:
    """``build_status`` + 规则评估 → 最终 ops_status doc（dry-run/--write 共用入口）。"""
    from workbench.ops import rules  # 延迟导入：rules 反向依赖本模块，避免循环导入

    warn = warnings if warnings is not None else []
    status = build_status(**_input_names(inputs), now=now)
    ctx = {
        **_input_names(inputs),
        "now": now,
        "research_refresh": inputs.get("research_refresh"),
        "pages_sig": inputs.get("pages_sig"),
        "module_build_status": inputs.get("module_build_status"),
        "storage_report": inputs.get("storage_report"),
        "step_max_lag_days": dag_step_max_lag_days(warn),
        "previous_alerts": previous_alerts,
        "notified_at": None,
    }
    alerts = rules.evaluate(ctx)
    doc = dict(status)
    doc["alerts"] = [alert.as_dict() for alert in alerts]
    return doc


def _read_previous_alerts(root: Path, warnings: list[str] | None = None) -> list[dict]:
    """读上一份 ``ops_status.json`` 的 alerts（用于继承 ``since``）；坏文件按无历史处理。"""
    warn = warnings if warnings is not None else []
    doc = _read_json(Path(root) / STATUS_NAME, warn, STATUS_NAME)
    alerts = doc.get("alerts") if isinstance(doc, dict) else None
    return [item for item in alerts if isinstance(item, dict)] if isinstance(alerts, list) else []


def _seen_alert_keys(path: Path) -> set[tuple[str, str]]:
    """``alerts.jsonl`` 已落盘的 ``(id, since)`` 键；坏行/不可读文件一律容忍。"""
    seen: set[tuple[str, str]] = set()
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    item = json.loads(text)
                except ValueError:
                    item = None
                if not isinstance(item, dict):
                    continue
                alert_id = str(item.get("id") or "")
                if alert_id:
                    seen.add((alert_id, str(item.get("since") or "")))
    except OSError:
        return set()
    return seen


def _append_alerts(path: Path, alerts: list[dict], logged_at: str) -> int:
    """append-only 追加当前告警；同一 ``(id, since)`` 已存在则跳过；返回新增行数。"""
    if not alerts:
        return 0
    seen = _seen_alert_keys(path)
    lines: list[str] = []
    for alert in alerts:
        if not isinstance(alert, dict):
            continue
        key = (str(alert.get("id") or ""), str(alert.get("since") or ""))
        if not key[0] or key in seen:
            continue
        seen.add(key)
        lines.append(json.dumps({**alert, "logged_at": logged_at},
                                ensure_ascii=False, allow_nan=False, separators=(",", ":")))
    if not lines:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
    return len(lines)


def _redact(text: str, secret_url: str = "") -> str:
    """把日志里可能出现的 webhook URL（可能含 token）打码；限长防刷屏。"""
    out = str(text or "")
    if secret_url:
        out = out.replace(secret_url, "<webhook>")
    # 兜底：urllib 的错误文本常带完整 URL，统一把 http(s)://… 打码。
    return re.sub(r"https?://[^\s'\"<>]+", "<webhook>", out)[:200]


def webhook_target(env=None) -> str | None:
    """从 ``env``（默认 ``os.environ``）取 webhook URL；未配置/非 http(s) 返回 None。

    只认 http(s)（拒绝 file:// 等本地协议，避免被环境变量诱导读本地文件）；
    配置非法只 log，不抛异常。URL 不落盘、不写进 ops_status/alerts.jsonl。
    """
    source = os.environ if env is None else env
    try:
        raw = (source.get(WEBHOOK_ENV) or "").strip()
    except AttributeError as exc:  # 传入的不是 mapping：按未配置处理
        _LOG.warning("webhook env 非 mapping，按未配置处理: %s", exc)
        return None
    if not raw:
        return None
    if any(ch.isspace() or ord(ch) < 0x20 for ch in raw) or not raw.lower().startswith(
            ("http://", "https://")):
        _LOG.warning("告警 webhook 配置不是合法 http(s) URL，已跳过（不重试）")
        return None
    host = raw.split("://", 1)[1]
    if not host or host.startswith(("/", "?")):
        _LOG.warning("告警 webhook 配置缺少主机，已跳过（不重试）")
        return None
    return raw


def _alert_payload(alerts) -> dict:
    """把 alert 对象/字典压成 webhook JSON body（不携带任何密钥/本地路径）。"""
    items: list[dict] = []
    for alert in alerts or []:
        if hasattr(alert, "as_dict"):
            try:
                item = alert.as_dict()
            except Exception as exc:  # noqa: BLE001 - 单条坏告警不拖垮整次通知
                _LOG.warning("webhook 告警序列化失败，跳过该条: %s", exc)
                continue
        elif isinstance(alert, dict):
            item = dict(alert)
        else:
            continue
        items.append(item)
        if len(items) >= WEBHOOK_MAX_ALERTS:
            break
    return {"source": "workbench-ops", "count": len(items), "alerts": items}


def notify(alerts, env=os.environ) -> bool:
    """可选告警通道：``WORKBENCH_ALERT_WEBHOOK`` 存在才 POST JSON（W5 §5）。

    * 无告警 / 未配置 / URL 非 http(s) → 返回 False，不发任何请求；
    * 单次 POST、3 秒超时、**不重试**；失败只 ``_LOG.warning``（URL 打码），绝不抛异常；
    * 只从环境变量读地址，不写盘、不新增产物；payload 只含告警字段。
    """
    if not alerts:
        return False
    url = webhook_target(env)
    if not url:
        return False
    payload = _alert_payload(alerts)
    body = json.dumps(payload, ensure_ascii=False,
                      allow_nan=False, separators=(",", ":")).encode("utf-8")
    import urllib.request  # 延迟导入：未配置 webhook 的路径不依赖 urllib

    request = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json; charset=utf-8",
                 "User-Agent": "workbench-ops/1"})
    try:
        with urllib.request.urlopen(request, timeout=WEBHOOK_TIMEOUT_S) as response:
            response.read(1)  # 只读 1 字节确认连接成功，忽略响应体
        _LOG.info("告警 webhook 已推送 %d 条", len(payload["alerts"]))
        return True
    except Exception as exc:  # noqa: BLE001 - 通知失败绝不影响落盘/跑批
        _LOG.warning("告警 webhook 推送失败（不重试）：%s: %s",
                     type(exc).__name__, _redact(str(exc), url))
        return False


def write_status(data_dir=DATA, now=None, *, max_runs: int = 30,
                 live_pages_sig: str | None = None, webhook_env=None) -> dict:
    """读取现有输入 → 生成快照 → 落盘（W5 Phase 2a）。

    * 原子写 ``<data_dir>/ops_status.json``（同目录 tmp + ``os.replace``）；
    * 把当前仍成立的 alerts **追加**到 ``<data_dir>/alerts.jsonl``（append-only；
      同一 ``id+since`` 只记一次，历史永不改写）；
    * 可选 webhook：调用 :func:`notify`，仅当环境变量 ``WORKBENCH_ALERT_WEBHOOK``
      存在时 POST（3s 超时、失败只 log、不重试；默认关闭，不影响返回/落盘）；
    * 只读已有文件、不联网（webhook 除外且需显式配置）、不写业务数据；
      缺失/损坏输入按 unknown 处理，不 crash；
    * 返回写入的 doc（与 ``ops_status.json`` 内容一致），便于 CLI/测试对账。

    ``now`` 可注入固定时间（test/replay）；``live_pages_sig`` 为运行中页面签名
    （Phase 2b 由 ``GET /api/health`` 提供，与构建时 ``data/pages_sig`` 对比）；
    ``webhook_env`` 可注入环境映射（默认 ``os.environ``，测试用）。
    """
    root = Path(data_dir)
    warnings: list[str] = []
    inputs, warnings = load_inputs(root, max_runs=max_runs,
                                   live_pages_sig=live_pages_sig, warnings=warnings)
    previous = _read_previous_alerts(root, warnings)
    doc = _evaluate_doc(inputs, resolve_now(now), warnings, previous)

    from workbench.core import atomic_write_text  # 延迟导入：纯函数/--dry-run 不拖 pandas

    text = json.dumps(doc, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    atomic_write_text(root / STATUS_NAME, text)
    appended = _append_alerts(root / ALERTS_NAME, doc["alerts"], doc["generated_at"])
    # 可选告警通道：默认只看 os.environ；未配置/无告警时 notify 直接返回 False，
    # 不产生任何网络请求，也不影响上面已落盘的成功结果。
    notify(doc["alerts"], env=os.environ if webhook_env is None else webhook_env)

    for message in warnings:
        _LOG.warning("ops_status: %s", message)
    _LOG.info("ops_status 已写 %s（alerts=%d，新增 jsonl=%d）",
              root / STATUS_NAME, len(doc["alerts"]), appended)
    return doc


def main(argv=None) -> int:
    """CLI：``--dry-run`` 只打印；``--write`` 落盘（ops_status.json + alerts.jsonl）。"""
    parser = argparse.ArgumentParser(
        prog="python -m workbench.ops.status",
        description="生成 ops_status 快照（W5 Phase 2a：--dry-run 只读，--write 显式落盘）",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只打印，不写任何文件")
    mode.add_argument("--write", action="store_true",
                      help="写 data/ops_status.json 并追加 data/alerts.jsonl")
    parser.add_argument("--data-dir", default=None, help="数据目录（默认 workbench.paths.DATA）")
    parser.add_argument("--now", default="", help="覆盖生成时间（ISO 字符串，测试/回放用）")
    parser.add_argument("--max-runs", type=int, default=30, help="最多读取最近 N 份 run log")
    parser.add_argument("--live-pages-sig", default="",
                        help="运行中 pages_sig（Phase 2b 由 /api/health 提供；缺省视为 unknown）")
    args = parser.parse_args(argv)

    with contextlib.suppress(AttributeError, OSError, ValueError):
        sys.stdout.reconfigure(errors="replace")

    if not args.dry_run and not args.write:
        print("[ops] 请显式指定 --dry-run 或 --write（不会默认写盘）。", file=sys.stderr)
        return 2

    data_dir = Path(args.data_dir) if args.data_dir else _default_data_dir()
    now_value = args.now or None
    if args.write:
        doc = write_status(data_dir, now=now_value, max_runs=args.max_runs,
                           live_pages_sig=args.live_pages_sig or None)
        print(json.dumps(doc, ensure_ascii=False, indent=2))
        return 0

    warnings: list[str] = []
    inputs, warnings = load_inputs(data_dir, max_runs=args.max_runs,
                                   live_pages_sig=args.live_pages_sig or None,
                                   warnings=warnings)
    doc = _evaluate_doc(inputs, resolve_now(now_value), warnings)
    for message in warnings:
        print(f"[提示] {message}", file=sys.stderr)
    print(json.dumps(doc, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
