# -*- coding: utf-8 -*-
"""ops 告警规则（W5：离线可判、纯函数、dry-run）。

设计文档：``docs/design/OPS_ALERTING.md`` §4。

本模块实现设计文档全部 9 条规则（module/storage 用已有状态文件，输入缺失跳过）：

==========================  ================================================  ==========
id                          条件                                              severity
==========================  ================================================  ==========
``run:failed``              最近一轮 ``ok=false``（含 bootstrap partial 回退）     critical
``step:<key>:fail2``        某步连续 2 轮 ``ok=false``                         critical
``step:<key>:stale``        最近成功早于 ``max_lag + 1`` 天                     warn
``verify:fail``             ``_verify_report.n_fail > 0``                     critical
``research:refresh``        周频刷新 error，或超过 2 周未跑                      warn
``base:<key>:stale``        底座 ``state == "stale"``                         warn
``module:<id>:error``       模块构建 ``error`` 或 ``running`` 超 30 分钟       warn
``storage:high``            总占用超预算，或 U 类（未分类）占比 > 50%           warn
``server:restart``          ``pages_sig.built != pages_sig.live``             warn
==========================  ================================================  ==========

``evaluate(ctx)`` 只产出**当前仍成立**的告警（消除后自动消失），按 id 去重、按
severity（critical 在前）+ id 排序；``since`` 会从 ``ctx["previous_alerts"]`` 继承，
同一 id 持续存在时保持首次发现时间（只更新 title/detail）。

通知抑制不在 ``evaluate`` 里做——``data/ops_status.json`` 需要保留全部进行中告警；
``pending_notifications(alerts, ctx)`` 单独实现设计要求的「warn 6 小时内不重复通知，
critical 不抑制」，供 webhook/本地通知调用（见 :func:`workbench.ops.status.notify`）。

``ctx`` 字段（全部可选，缺失按 unknown 跳过对应规则）
----------------------------------------------------
* ``now``：datetime/ISO 字符串，缺失取当前时间；
* ``step_state`` / ``run_records`` / ``bootstrap`` / ``verify_report`` /
  ``base_assets_status``：同 :func:`workbench.ops.status.build_status`；
* ``research_refresh``：``{"last_run": iso, "error": str|None, "last_week": str|None}``
  （来自 ``data/research/refresh_state.json``）；
* ``pages_sig``：``{"built": str|None, "live": str|None}``（live 由
  ``GET /api/health`` 提供）；
* ``module_build_status``：``data/module_build_status.json``（单模块 dict 或
  ``{"modules": [...]}`` 列表；字段 state/module/error/updated_at/started_at/log）；
* ``storage_report``：``data/storage_report.json``（:func:`workbench.storage.scan`
  产物，含 summary.total_mb 与 assets[].mb/level）；
* ``step_max_lag_days``：``{step_key: 允许滞后自然日}``，缺该键的步骤不做 stale 判定；
* ``previous_alerts``：上一份 ``ops_status.json`` 的 alerts，用于继承 ``since``；
* ``notified_at``：``{alert_id: iso}``，最近一次通知时间（仅
  :func:`pending_notifications` 使用）。
"""
from __future__ import annotations

import datetime
import logging
from dataclasses import dataclass, replace

_LOG = logging.getLogger(__name__)

# 延迟导入（非疏漏）：status.py 在函数内反向导入本模块（见其 L661 注释），
# 顶层互导会成环，故本模块的 status 导入放在 _LOG 之后。
from workbench.ops.status import (  # noqa: E402
    as_int,
    assets_mapping,
    failure_streak,
    iso,
    last_run_summary,
    normalize_assets,
    normalize_runs,
    parse_ts,
    resolve_now,
    step_key,
    step_summaries,
)

#: 合法 severity；顺序即排序权重（越小越靠前）。
SEVERITIES = ("critical", "warn", "info")
SEVERITY_ORDER = {name: index for index, name in enumerate(SEVERITIES)}

#: warn 级告警的通知抑制窗口（设计：6 小时内不重复通知）。
WARN_SUPPRESS_HOURS = 6
WARN_SUPPRESS_WINDOW = datetime.timedelta(hours=WARN_SUPPRESS_HOURS)

#: research:refresh 判定阈值（超过 2 周未跑）。
RESEARCH_STALE_DAYS = 14

#: ``module:<id>:error``：running 超过该秒数视为构建中断（与 module_build 心跳一致）。
MODULE_RUNNING_STALE_SEC = 30 * 60

#: ``storage:high`` 总占用预算。
#: 2026-12-11 由 1536（W3 出口里程碑 ≤1.5GB）上调至 2304：post-W3 合法增长
#: ——stock_daily_adj +192MB（12-10 新增复权层）、option_chain 543MB 滚动缓存、
#: 快照累积 +55MB；实测 2015MB，其中 B+D+C 底层 1907MB、A 类可清理仅 99.5MB
#: （不足以回落），U 类占比 44% < 50% 阈值不变。2304 = 底层 + ~21% 增长余量。
#: 旧快照清理（W0/P2_BASE/R1_02_*，~40MB）涉 docs 证据引用，列为可选后续。
STORAGE_TOTAL_MB_MAX = 2304.0
#: ``storage:high`` U 类（未分类）资产占比上限（设计：U 类 > 50%）。
STORAGE_U_RATIO_MAX = 0.5


@dataclass(frozen=True)
class Alert:
    """一条告警。``id`` 稳定且不含时间，是去重/抑制的唯一键。"""

    id: str
    severity: str
    title: str
    detail: str
    since: str

    def __post_init__(self):
        if not self.id:
            raise ValueError("Alert.id 不能为空")
        if self.severity not in SEVERITY_ORDER:
            raise ValueError(f"非法 severity：{self.severity!r}（可选 {SEVERITIES}）")

    def as_dict(self, ack: bool = False) -> dict:
        """序列化成 ``ops_status.json`` 的 alerts 条目（含 ack 字段）。"""
        return {
            "id": self.id,
            "severity": self.severity,
            "title": self.title,
            "detail": self.detail,
            "since": self.since,
            "ack": bool(ack),
        }


# ---------------------------------------------------------------- 上下文工具
def _ctx_get(ctx, key, default=None):
    """兼容 dict / 带属性的 ctx 对象；None ctx 视为空上下文。"""
    if ctx is None:
        return default
    if isinstance(ctx, dict):
        return ctx.get(key, default)
    return getattr(ctx, key, default)


def _now_iso(now: datetime.datetime) -> str:
    return iso(now) or ""


def _severity_sort(alert: Alert) -> tuple:
    return (SEVERITY_ORDER[alert.severity], alert.id)


def merge_alerts(alerts, previous=None) -> list[Alert]:
    """按 id 去重 + 从上一份告警继承 ``since``，并稳定排序。

    * 同一 id 只保留一条（先出现者胜，保持规则产出顺序的确定性）；
    * 若上一份 alerts 里已有同 id，沿用旧 ``since``（条件持续时首次发现时间不变），
      title/detail 仍用本次最新值；
    * 上一份里已不成立的告警不会出现在结果里（消除后自动移除）。
    """
    previous_since: dict[str, str] = {}
    for item in previous or []:
        if isinstance(item, Alert):
            alert_id, since = item.id, item.since
        elif isinstance(item, dict):
            alert_id, since = item.get("id"), item.get("since")
        else:
            continue
        if not alert_id or not since or str(alert_id) in previous_since:
            continue
        previous_since[str(alert_id)] = str(since)

    deduped: dict[str, Alert] = {}
    for alert in alerts or []:
        if alert.id in deduped:
            continue
        inherited = previous_since.get(alert.id)
        deduped[alert.id] = replace(alert, since=inherited) if inherited else alert
    return sorted(deduped.values(), key=_severity_sort)


def _notified_time(notified_at, alert_id: str) -> datetime.datetime | None:
    if not isinstance(notified_at, dict):
        return None
    value = notified_at.get(alert_id)
    if isinstance(value, dict):
        value = value.get("at") or value.get("notified_at")
    return parse_ts(value)


def pending_notifications(alerts, ctx=None) -> list[Alert]:
    """按设计做通知抑制：critical 永不抑制；warn 6 小时内不重复通知。

    ``ctx["notified_at"]`` 为 ``{id: 上次通知时间}``；缺失/无法解析视为未通知过。
    ``info`` 级不在设计抑制范围内，原样返回。
    """
    now = resolve_now(_ctx_get(ctx, "now"))
    notified_at = _ctx_get(ctx, "notified_at")
    out: list[Alert] = []
    for alert in alerts or []:
        if alert.severity == "warn":
            last = _notified_time(notified_at, alert.id)
            if last is not None and (now - last) < WARN_SUPPRESS_WINDOW:
                continue
        out.append(alert)
    return out


# ---------------------------------------------------------------- 规则实现
def _rule_run_failed(last_run: dict, now: datetime.datetime) -> list[Alert]:
    if last_run.get("ok") is not False:
        return []
    failed = last_run.get("failed") or []
    n_failed = last_run.get("n_failed")
    n_plan = last_run.get("n_plan")
    bits = []
    if failed:
        names = ", ".join(str(key) for key in failed[:6])
        more = " 等" if len(failed) > 6 else ""
        bits.append(f"{n_failed if n_failed is not None else len(failed)} 步失败：{names}{more}")
    elif n_failed:
        bits.append(f"{n_failed} 步失败（明细未知）")
    else:
        bits.append("最近一轮 ok=false")
    bits.append("复盘/日报可能已跳过")
    if n_plan is not None:
        n_ok = last_run.get("n_ok")
        bits.append(f"本轮 {n_ok if n_ok is not None else '?'}/{n_plan} 步成功")
    since = last_run.get("finished") or last_run.get("started") or _now_iso(now)
    return [Alert(
        id="run:failed",
        severity="critical",
        title="最近一轮数据更新失败",
        detail="；".join(bits),
        since=str(since),
    )]


def _failure_reason(runs: list[dict], key: str, note: str | None) -> str:
    """最新一次失败的简短原因（超时/上游失败/退出码/step_state note）。"""
    latest = None
    for run in reversed(runs or []):
        for record in run.get("records") or []:
            if step_key(record) == key and record.get("ok") is False:
                latest = record
                break
        if latest is not None:
            break
    if latest is not None:
        if latest.get("timeout"):
            return "超时（已杀进程树）"
        if latest.get("blocked"):
            return "上游失败被跳过"
        rc = latest.get("rc")
        if rc is not None:
            return f"退出码 {rc}"
        duration = latest.get("duration_s")
        if isinstance(duration, (int, float)) and not isinstance(duration, bool):
            return f"进程失败（耗时 {duration:.1f}s）"
    if note:
        return str(note)
    return "见 data/_runs 日志"


def _rule_step_fail2(steps: dict, runs: list[dict], now: datetime.datetime) -> list[Alert]:
    alerts: list[Alert] = []
    for key in sorted(steps):
        summary = steps[key] if isinstance(steps[key], dict) else {}
        count = summary.get("consecutive_failures")
        if count is None or count < 2:
            continue
        streak = failure_streak(runs, key)
        since = streak.get("since") or summary.get("last_fail") or _now_iso(now)
        reason = _failure_reason(runs, key, summary.get("note"))
        alerts.append(Alert(
            id=f"step:{key}:fail2",
            severity="critical",
            title=f"{key} 连续 {count} 轮更新失败",
            detail=f"自动重试已耗尽：连续 {count} 轮失败；最新错误：{reason}；下游产物可能阻塞",
            since=str(since),
        ))
    return alerts


def _rule_step_stale(steps: dict, step_max_lag_days, now: datetime.datetime) -> list[Alert]:
    if not isinstance(step_max_lag_days, dict) or not step_max_lag_days:
        return []
    alerts: list[Alert] = []
    for key in sorted(step_max_lag_days):
        max_lag = as_int(step_max_lag_days.get(key))
        if max_lag is None or max_lag < 0:
            continue
        summary = steps.get(key)
        if not isinstance(summary, dict):
            continue
        last_ok = parse_ts(summary.get("last_ok"))
        if last_ok is None:
            # 从未成功或历史缺失：无法区分「没跑过」和「过期」，按 unknown 跳过。
            continue
        limit = datetime.timedelta(days=max_lag + 1)  # 设计：max_lag + 1 天
        age = now - last_ok
        if age <= limit:
            continue
        since = iso(last_ok + limit) or _now_iso(now)
        alerts.append(Alert(
            id=f"step:{key}:stale",
            severity="warn",
            title=f"数据过期：{key}",
            detail=(f"最近成功 {iso(last_ok)}；已 {age.total_seconds() / 86400:.1f} 天未更新"
                    f"（阈值 max_lag={max_lag} 天 → 允许 {max_lag + 1} 天）"),
            since=since,
        ))
    return alerts


def _rule_verify_fail(verify_report, now: datetime.datetime) -> list[Alert]:
    if not isinstance(verify_report, dict):
        return []
    n_fail = as_int(verify_report.get("n_fail"))
    if n_fail is None or n_fail <= 0:
        return []
    entries = verify_report.get("entries")
    bad = []
    if isinstance(entries, dict):
        bad = [str(key) for key, value in entries.items()
               if isinstance(value, dict) and value.get("verdict") == "FAIL"]
    detail = f"结构/值校验 FAIL {n_fail} 条"
    if bad:
        names = ", ".join(bad[:5])
        detail += f"：{names}{' 等' if len(bad) > 5 else ''}"
    if verify_report.get("generated_at"):
        detail += f"；报告时间 {verify_report.get('generated_at')}"
    since = iso(parse_ts(verify_report.get("generated_at"))) or _now_iso(now)
    return [Alert(
        id="verify:fail",
        severity="critical",
        title="数据校验未通过",
        detail=detail,
        since=since,
    )]


def _rule_research_refresh(research_refresh, now: datetime.datetime) -> list[Alert]:
    if not isinstance(research_refresh, dict) or not research_refresh:
        return []
    error = research_refresh.get("error")
    if not error and research_refresh.get("ok") is False:
        error = research_refresh.get("message") or "ok=false"
    last_run = parse_ts(research_refresh.get("last_run"))
    since = iso(last_run) or _now_iso(now)
    if error:
        return [Alert(
            id="research:refresh",
            severity="warn",
            title="研究周频刷新失败",
            detail=f"周频刷新异常：{str(error)[:200]}；后续 odds/IC/事件审计可能停更",
            since=since,
        )]
    if last_run is not None:
        stale_after = datetime.timedelta(days=RESEARCH_STALE_DAYS)
        age = now - last_run
        if age > stale_after:
            return [Alert(
                id="research:refresh",
                severity="warn",
                title="研究周频刷新停摆",
                detail=(f"最近刷新 {iso(last_run)}，已 {age.days} 天未跑"
                        f"（阈值 {RESEARCH_STALE_DAYS} 天）"),
                since=iso(last_run + stale_after) or _now_iso(now),
            )]
    return []


def _rule_base_stale(base_assets_status, now: datetime.datetime) -> list[Alert]:
    if not isinstance(base_assets_status, dict):
        return []
    raw_assets = assets_mapping(base_assets_status)
    if not raw_assets:
        return []
    generated = parse_ts(base_assets_status.get("generated_at"))
    since = iso(generated) or _now_iso(now)
    alerts: list[Alert] = []
    for key in sorted(raw_assets):
        raw = raw_assets[key] if isinstance(raw_assets[key], dict) else {}
        normalized = normalize_assets({key: raw}).get(key, {})
        if normalized.get("state") != "stale":
            continue
        bits = [f"state={normalized.get('state')}"]
        if raw.get("as_of"):
            bits.append(f"as_of={raw.get('as_of')}")
        stale_days = normalized.get("stale_days")
        if stale_days is not None:
            bits.append(f"stale_days={stale_days}")
        detail = f"底座 {key} 已过期：" + "，".join(bits) + "；研究/回测消费者应拒绝或显式 override"
        alerts.append(Alert(
            id=f"base:{key}:stale",
            severity="warn",
            title=f"底座数据过期：{key}",
            detail=detail,
            since=since,
        ))
    return alerts


def _module_entries(module_build_status) -> list[dict]:
    """把 module_build_status 归一成模块 dict 列表（单 dict / ``{"modules": …}`` / 列表）。

    当前服务端同一时刻只允许一个构建，状态文件是单模块 dict；多模块形状作为
    向前兼容接受，坏条目直接忽略（规则层不 crash）。
    """
    if isinstance(module_build_status, dict):
        modules = module_build_status.get("modules")
        if isinstance(modules, list):
            return [item for item in modules if isinstance(item, dict)]
        if isinstance(modules, dict):
            return [dict(value, module=value.get("module") or str(key))
                    for key, value in modules.items() if isinstance(value, dict)]
        return [module_build_status]
    if isinstance(module_build_status, list):
        return [item for item in module_build_status if isinstance(item, dict)]
    return []


def _rule_module_error(module_build_status, now: datetime.datetime) -> list[Alert]:
    """模块构建告警：``state=error`` 或 ``running`` 心跳超过 30 分钟（设计 §4）。

    输入 ``data/module_build_status.json``（单模块 dict；也容忍 ``{"modules": [...]}``
    或列表）。缺 state/时间戳按 unknown 跳过；id 用 ``module:<id>:error``，无 id 时
    退化为 ``module:unknown:error``（仍比静默好，但不会伪造模块名）。
    """
    entries = _module_entries(module_build_status)
    alerts: list[Alert] = []
    for entry in entries:
        state = str(entry.get("state") or "").strip().lower()
        if state not in ("error", "running"):
            continue
        module_id = str(entry.get("module") or entry.get("id") or "").strip() or "unknown"
        anchor = parse_ts(entry.get("updated_at")) or parse_ts(entry.get("started_at"))
        log_name = str(entry.get("log") or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
        if state == "error":
            reason = str(entry.get("error") or "").strip()[:200]
            bits = [f"模块 {module_id} 构建 error"]
            if reason:
                bits.append(f"原因：{reason}")
            else:
                bits.append("原因见 data/_runs/module_*.log")
            if log_name:
                bits.append(f"日志：{log_name}")
            alerts.append(Alert(
                id=f"module:{module_id}:error",
                severity="warn",
                title=f"模块构建失败：{module_id}",
                detail="；".join(bits),
                since=iso(anchor) or _now_iso(now),
            ))
            continue
        # running：无时间戳无法判超时（unknown），跳过；有则按心跳年龄判残留。
        if anchor is None:
            continue
        age = (now - anchor).total_seconds()
        if age <= MODULE_RUNNING_STALE_SEC:
            continue
        since = iso(anchor + datetime.timedelta(seconds=MODULE_RUNNING_STALE_SEC)) or _now_iso(now)
        detail = (f"模块 {module_id} 构建 running 已 {age / 60:.0f} 分钟"
                  f"（心跳超时阈值 {MODULE_RUNNING_STALE_SEC // 60} 分钟），可能已中断")
        if log_name:
            detail += f"；日志：{log_name}"
        alerts.append(Alert(
            id=f"module:{module_id}:error",
            severity="warn",
            title=f"模块构建可能中断：{module_id}",
            detail=detail,
            since=since,
        ))
    return alerts


def _as_float(value) -> float | None:
    """宽松浮点转换（bool/脏值返回 None）；存储报告里的 MB 字段用。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        _LOG.warning("storage 指标非数值 %r: %s", value, exc)
        return None


def _storage_metrics(storage_report) -> dict | None:
    """从 ``storage_report`` 提取 total/U 类占比；无法判定返回 None（规则跳过）。"""
    if not isinstance(storage_report, dict):
        return None
    summary = storage_report.get("summary")
    summary = summary if isinstance(summary, dict) else {}
    raw_assets = storage_report.get("assets")
    assets = [item for item in raw_assets if isinstance(item, dict)] if isinstance(raw_assets, list) else []
    total_mb = _as_float(summary.get("total_mb"))
    if total_mb is None and assets:
        total_mb = sum(_as_float(item.get("mb")) or 0.0 for item in assets)
    if total_mb is None:
        return None
    u_assets = [item for item in assets if str(item.get("level") or "").upper() == "U"]
    u_mb = sum(_as_float(item.get("mb")) or 0.0 for item in u_assets)
    u_bytes_ratio = u_mb / total_mb if total_mb > 0 and assets else None
    n_assets = len(assets) or as_int(summary.get("n_assets"))
    n_u = len(u_assets) if assets else as_int(summary.get("n_unclassified"))
    u_count_ratio = (n_u / n_assets) if n_assets and n_u is not None else None
    return {
        "total_mb": total_mb,
        "u_mb": u_mb,
        "u_bytes_ratio": u_bytes_ratio,
        "u_count_ratio": u_count_ratio,
        "n_u": n_u,
        "n_assets": n_assets,
    }


def _rule_storage_high(storage_report, now: datetime.datetime) -> list[Alert]:
    """存储治理告警（设计 §4）：总占用超预算，或 U 类（未分类）占比 > 50%。

    输入是 :func:`workbench.storage.scan` 的产物 ``data/storage_report.json``；
    ``summary.total_mb`` 缺失时用 assets 求和；连总量都判不了则跳过（不误报）。
    U 类按「占用字节占比」与「资产数量占比」任一 > 50% 判（两种口径都视为治理风险）。
    """
    metrics = _storage_metrics(storage_report)
    if metrics is None:
        return []
    reasons: list[str] = []
    total_mb = metrics["total_mb"]
    if total_mb > STORAGE_TOTAL_MB_MAX:
        reasons.append(f"总占用 {total_mb:.1f}MB 超过预算 {STORAGE_TOTAL_MB_MAX:.0f}MB")
    for label, ratio, extra in (
        ("占用", metrics["u_bytes_ratio"], f"{metrics['u_mb']:.1f}MB"),
        ("数量", metrics["u_count_ratio"],
         f"{metrics['n_u']}/{metrics['n_assets']} 项" if metrics["n_assets"] else ""),
    ):
        if ratio is not None and ratio > STORAGE_U_RATIO_MAX:
            suffix = f"（{extra}）" if extra else ""
            reasons.append(f"U 类（未分类）{label}占比 {ratio * 100:.1f}% "
                           f"超过 {STORAGE_U_RATIO_MAX * 100:.0f}%{suffix}")
    if not reasons:
        return []
    since = iso(parse_ts(storage_report.get("generated_at"))) or _now_iso(now)
    return [Alert(
        id="storage:high",
        severity="warn",
        title="存储占用/治理异常",
        detail="；".join(reasons) + "；可运行 python -m workbench.pipeline.build_storage_report 重建分级报告",
        since=since,
    )]


def _rule_server_restart(pages_sig, now: datetime.datetime) -> list[Alert]:
    if not isinstance(pages_sig, dict):
        return []
    built = str(pages_sig.get("built") or "").strip()
    live = str(pages_sig.get("live") or "").strip()
    if not built or not live or built == live:
        return []

    def _short(value: str) -> str:
        return value[:12] + ("…" if len(value) > 12 else "")

    return [Alert(
        id="server:restart",
        severity="warn",
        title="页面路由需重启服务",
        detail=(f"运行中 pages_sig={_short(live)} 与构建签名 {_short(built)} 不一致；"
                "重启 start_site.py 后生效（PAGE_MAP 启动时读取）"),
        since=_now_iso(now),
    )]


# ---------------------------------------------------------------- 入口
def evaluate(ctx=None) -> list[Alert]:
    """评估全部可离线规则，返回当前成立的告警（去重 + 继承 since + 稳定排序）。

    缺输入/缺字段的规则按 unknown 跳过，不抛异常；``ctx`` 允许为 None（返回 []）。
    """
    now = resolve_now(_ctx_get(ctx, "now"))
    run_records = _ctx_get(ctx, "run_records")
    runs = normalize_runs(run_records)
    steps = step_summaries(_ctx_get(ctx, "step_state"), run_records, now)
    last_run = last_run_summary(run_records, _ctx_get(ctx, "bootstrap"))

    alerts: list[Alert] = []
    alerts.extend(_rule_run_failed(last_run, now))
    alerts.extend(_rule_step_fail2(steps, runs, now))
    alerts.extend(_rule_step_stale(steps, _ctx_get(ctx, "step_max_lag_days"), now))
    alerts.extend(_rule_verify_fail(_ctx_get(ctx, "verify_report"), now))
    alerts.extend(_rule_research_refresh(_ctx_get(ctx, "research_refresh"), now))
    alerts.extend(_rule_base_stale(_ctx_get(ctx, "base_assets_status"), now))
    alerts.extend(_rule_module_error(_ctx_get(ctx, "module_build_status"), now))
    alerts.extend(_rule_storage_high(_ctx_get(ctx, "storage_report"), now))
    alerts.extend(_rule_server_restart(_ctx_get(ctx, "pages_sig"), now))
    return merge_alerts(alerts, _ctx_get(ctx, "previous_alerts"))


def main(argv=None) -> int:  # pragma: no cover - 规则层没有独立 CLI，保留便于 --help 排错
    """规则层无独立 CLI；``--dry-run`` 入口是 ``python -m workbench.ops.status``。"""
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m workbench.ops.rules",
        description="告警规则层；dry-run 请用 python -m workbench.ops.status --dry-run",
    )
    parser.parse_args(argv)
    print("请运行：python -m workbench.ops.status --dry-run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
