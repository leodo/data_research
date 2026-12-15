# -*- coding: utf-8 -*-
"""回测底座状态与到期维护（W3 Phase 0 状态只读 + Phase 2 调度）。

设计依据：docs/design/BACKTEST_BASE_OPS.md §4（状态模型）、§4.1（索引文件）、
§5/§5.1（维护任务与调度）、§9（测试）。两阶段职责：

- **Phase 0（--status / --dry-run）**：只读扫描底座，回答「到哪天了、缺多少、
  落后几天」，生成 ``base_assets_status.json`` 与缺失索引；不抓网络、不跑构建；
- **Phase 2（--due）**：按 §5.1 判定「今天该维护哪些底座」，到期才用**子进程**
  调用现有 builder（``build_adj_close`` / ``build_delisted`` / ``build_sector_hist``），
  用独立锁 ``data/_base_assets.lock``，**不进 daily DAG**；超时/失败只写状态与日志，
  不退出站点、不删任何旧文件。本模块自身仍不抓网络、不做第二套采集/节流。

只读扫描对象
------------
- ``data/stock_daily_adj/``   优先复用 ``_index.json``；缺失/校验失败、或自报超期且索引生成后文件已推进才 glob 逐文件读首尾；
- ``data/delisted/``           ``list.json`` / ``quality.json`` / 逐股 csv；优先复用 ``index.json``；
- ``data/sw_industry_hist.json``、``data/sw_industry_cons.json`` 的 ``meta.as_of / meta.n_codes``；
- ``data/_manifest.json``      取 ``collected_at`` 作为 ``last_run``（采集出处章，只读）；
- ``data/_trade_calendar.csv`` 有则把 adj 的滞后换算成「交易日」，没有则退回自然工作日；
- ``data/stock_daily/``        仅 glob 文件名（不读内容）得到 adj 的 ``expected`` 基数，
                              与 ``build_adj_close.status()`` 口径一致（排除北交所）；
- ``data/stock_daily_adj_bad/``、``data/delisted_bad/`` 仅计数（索引的 quarantined/n_bad）。

派生产出（可重建、不入库；全部原子写）
------------------------------------
- ``data/base_assets_status.json``   ``_schema=1`` + ``assets[key]`` 状态模型；
- ``data/stock_daily_adj/_index.json`` 仅当缺失/校验失败、或自报超期且索引生成后文件已推进时由全量扫描重建；
- ``data/delisted/index.json``        同上。**已存在的有效索引不覆盖**；
- ``data/_base_assets.lock``           Phase 2 独立维护锁（不与 DAG 抢 ``_run.lock``）。

状态取值：设计 §4 的 ``ok | stale | partial | error``，Phase 0 再补两个不猜的
``unknown``（有产物但 as_of 不可判定）与 ``absent``（无任何产物）；无 data 不崩。

到期判定（设计 §5.1，``run_due`` / ``due_tasks``）
-------------------------------------------------
- 每日 18:10 后：``adj`` 增量（``build_adj_close``，已到最新则快路径跳过）；
- 周六 10:10 后：``delisted`` + ``adj`` 全量修复（``build_adj_close --repair``）；
  周六排了全量修复就不再排 ``adj`` 增量（互斥，避免重复扫 5000+ 文件）；
- 每月第一个周六 10:10 后：``sector_hist/cons``（``build_sector_hist``，内部含 cons）；
- 幂等：以 ``base_assets_status.json`` 的 ``last_run``（builder 采集出处章）判断
  「今天已成功跑过」，同一档期不重复执行；失败不更新 ``last_run``，下一轮重试。

新鲜度口径（as_of）
------------------
- ``stock_daily_adj``：行情末日（数据覆盖到哪天），滞后按交易日计（设计 3）；
- ``delisted``：名单刷新时间（``list.json`` meta.as_of）。退市股的价格序列不会再前进，
  用「最后一根 K 线日期」当 as_of 会把刚刷新过的池子误判成过期；索引 ``last_date``
  仍保留行情末日，供数据覆盖审计；
- ``sw_industry_hist`` / ``sw_industry_cons``：``meta.as_of``（产物刷新时间），自然日 45。

硬约束（AGENTS.md）：本模块自身不联网、不删改数据（不出现 unlink/rmtree/remove/rename
调用）；维护只通过子进程复用现有 builder（它们按设计只增/隔离）。测试全部临时目录。

用法：
    python -m workbench.entry.base_assets --dry-run   # 只算不写（验收/排查）
    python -m workbench.entry.base_assets --status    # 生成/刷新状态与缺失索引（默认）
    python -m workbench.entry.base_assets --due       # §5.1 到期才维护（调度器调用）
    python -m workbench.entry.base_assets --due --dry-run --now 2026-12-12T10:10:00
"""
from __future__ import annotations

import argparse
import calendar
import datetime
import json
import os
import re
import subprocess
import sys
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from workbench.core import DATA, atomic_write_text, log, try_lock
from workbench.entry.runner import _kill_tree   # 复用进程树终止（超时杀 builder 及子进程）
from workbench.paths import ROOT

SCHEMA = 1
STATUS_NAME = "base_assets_status.json"
ADJ_INDEX_NAME = "_index.json"
DELISTED_INDEX_NAME = "index.json"
CALENDAR_NAME = "_trade_calendar.csv"
MANIFEST_NAME = "_manifest.json"
LOCK_NAME = "_base_assets.lock"

# 资产 key 与设计文档 §3 一一对应（顺序即输出顺序）
ADJ = "stock_daily_adj"
DELISTED = "delisted"
SECTOR_HIST = "sw_industry_hist"
SECTOR_CONS = "sw_industry_cons"
ASSETS: tuple[str, ...] = (ADJ, DELISTED, SECTOR_HIST, SECTOR_CONS)

# 允许滞后：设计 §3。adj 以「交易日」计（消费者默认值），其余自然日。
MAX_LAG: dict[str, int] = {ADJ: 3, DELISTED: 45, SECTOR_HIST: 45, SECTOR_CONS: 45}
LAG_UNIT: dict[str, str] = {
    ADJ: "trading_day",
    DELISTED: "day",
    SECTOR_HIST: "day",
    SECTOR_CONS: "day",
}

STATE_OK = "ok"
STATE_STALE = "stale"
STATE_PARTIAL = "partial"
STATE_ERROR = "error"
STATE_UNKNOWN = "unknown"   # Phase 0 扩展：有产物但 as_of 不可判定
STATE_ABSENT = "absent"     # Phase 0 扩展：无任何产物
STATES: tuple[str, ...] = (
    STATE_OK, STATE_STALE, STATE_PARTIAL, STATE_ERROR, STATE_UNKNOWN, STATE_ABSENT,
)

# 索引字段（设计 §4.1，顺序即落盘顺序）
ADJ_INDEX_FIELDS: tuple[str, ...] = (
    "n_files", "expected", "last_date", "min_date", "coverage", "generated_at", "quarantined",
)
DELISTED_INDEX_FIELDS: tuple[str, ...] = (
    "n_codes", "last_date", "generated_at", "n_bad", "n_gap_flagged",
)

# 字典型底座的落盘文件名
SECTOR_FILES: dict[str, str] = {
    SECTOR_HIST: "sw_industry_hist.json",
    SECTOR_CONS: "sw_industry_cons.json",
}

# 资产 -> data/_manifest.json 里的采集登记 key（build_* 用 stamp_collected 登记）
_MANIFEST_KEYS: dict[str, str] = {
    ADJ: "stock_daily_adj",
    DELISTED: "delisted_list",
    SECTOR_HIST: "sw_industry_hist",
    SECTOR_CONS: "sw_industry_cons",
}

# ---------------------------------------------------------------------------
# Phase 2 调度（设计 §5.1）：时点 + 任务表
# ---------------------------------------------------------------------------
ADJ_SLOT = (18, 10)        # 每日 18:10 后：adj 增量
WEEKLY_SLOT = (10, 10)     # 周六 10:10 后：delisted + adj 全量修复（月首周六再加 sector）
TASK_TIMEOUT = 5400        # 单项超时 5400 秒（设计 §5.1）

TASK_ADJ_INCREMENTAL = "adj_incremental"
TASK_ADJ_FULL = "adj_full"
TASK_DELISTED = "delisted"
TASK_SECTOR = "sector"
TASK_ORDER: tuple[str, ...] = (
    TASK_ADJ_INCREMENTAL, TASK_ADJ_FULL, TASK_DELISTED, TASK_SECTOR,
)
# 任务表只声明「跑哪个现有 builder + 哪些资产 key」，命令在 task_command 统一拼。
# 注意：build_adj_close 当前默认语义就是增量（已到最新逐只快路径跳过），
# 全量修复走它已有的 --repair（先隔离坏文件再补）；Phase 1 若新增 --incremental
# /--full 开关，只需改这里 args，不改调度与状态逻辑。
TASKS: dict[str, dict[str, Any]] = {
    TASK_ADJ_INCREMENTAL: {
        "name": TASK_ADJ_INCREMENTAL, "label": "复权收盘增量（adj）",
        "keys": (ADJ,), "module": "workbench.pipeline.build_adj_close",
        "args": (), "timeout": TASK_TIMEOUT,
    },
    TASK_ADJ_FULL: {
        "name": TASK_ADJ_FULL, "label": "复权收盘全量修复（adj --repair）",
        "keys": (ADJ,), "module": "workbench.pipeline.build_adj_close",
        "args": ("--repair",), "timeout": TASK_TIMEOUT,
    },
    TASK_DELISTED: {
        "name": TASK_DELISTED, "label": "退市股池（delisted）",
        "keys": (DELISTED,), "module": "workbench.pipeline.build_delisted",
        "args": (), "timeout": TASK_TIMEOUT,
    },
    TASK_SECTOR: {
        "name": TASK_SECTOR, "label": "点时行业（sector_hist/cons）",
        "keys": (SECTOR_HIST, SECTOR_CONS), "module": "workbench.pipeline.build_sector_hist",
        "args": (), "timeout": TASK_TIMEOUT,
    },
}

_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
_TAG_DATE = re.compile(r"^(\d{4})(\d{2})(\d{2})$")

_MISSING = "-"


# ---------------------------------------------------------------------------
# 纯函数：时间 / 滞后 / 状态
# ---------------------------------------------------------------------------
def _to_date(value: Any) -> datetime.date | None:
    """把 date / datetime / 'YYYY-MM-DD...' / 'YYYYMMDD' 归一为 date；不认识返回 None。"""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    m = _ISO_DATE.match(text[:10])
    if m is None:
        m = _TAG_DATE.match(text[:8])
    if m is None:
        return None
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1 <= year <= 9999 and 1 <= month <= 12):
        return None
    if not (1 <= day <= calendar.monthrange(year, month)[1]):
        return None
    return datetime.date(year, month, day)


def _to_datetime(value: Any) -> datetime.datetime:
    """把 None / date / datetime / ISO 字符串归一为 datetime（None 取当前本地时间）。"""
    if value is None:
        return datetime.datetime.now()
    if isinstance(value, datetime.datetime):
        return value
    if isinstance(value, datetime.date):
        return datetime.datetime(value.year, value.month, value.day)
    if isinstance(value, str):
        text = value.strip()
        try:
            return datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as e:
            log(f"[base_assets] 时间非标准 ISO，按日期回退：{text!r}（{type(e).__name__}）")
        day = _to_date(text)
        if day is not None:
            return datetime.datetime(day.year, day.month, day.day)
    raise ValueError(f"无法解析时间：{value!r}")


def _generated_at(now: Any) -> str:
    """带本地时区的 ISO 时间戳（设计示例为 +08:00）；注入 naive 时间按本地时区处理。"""
    dt = _to_datetime(now)
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone().isoformat(timespec="seconds")


def _iso_day(value: Any) -> str | None:
    day = _to_date(value)
    return day.isoformat() if day is not None else None


def _weekday_days_after(as_of: datetime.date, now: datetime.date) -> int:
    """(as_of, now] 区间内周一~周五的自然工作日数（无交易日历时的最低精度回退）。"""
    n = 0
    day = as_of + datetime.timedelta(days=1)
    while day <= now:
        if day.weekday() < 5:
            n += 1
        day += datetime.timedelta(days=1)
    return n


def trading_days_between(as_of: datetime.date, now: datetime.date,
                         calendar: Iterable[Any] | None = None) -> int:
    """(as_of, now] 内经过的交易日数；日历缺失/为空时退回自然工作日。

    calendar 可注入 date / 'YYYYMMDD' / 'YYYY-MM-DD' 混合列表（测试与 CLI 共用同一纯函数）。
    日历缓存只覆盖到某天时，超出部分按自然工作日补齐，既不联网也不假装精确。
    """
    if as_of is None or now is None or now <= as_of:
        return 0
    days = [d for d in (_to_date(x) for x in (calendar or [])) if d is not None]
    if not days:
        return _weekday_days_after(as_of, now)
    total = sum(1 for d in days if as_of < d <= now)
    last = max(days)
    if now > last:
        total += _weekday_days_after(last, now)
    return total


def natural_days_between(as_of: datetime.date, now: datetime.date) -> int:
    """(as_of, now] 的自然日数；as_of 在未来（时钟偏差）时记 0，不产生负滞后。"""
    if as_of is None or now is None:
        return 0
    return max(0, (now - as_of).days)


def compute_state(*, as_of: Any, now: Any, max_lag: int, lag_unit: str = "day",
                  present: bool = True, partial: bool = False, error: bool = False,
                  calendar: Iterable[Any] | None = None) -> tuple[str, int | None]:
    """纯函数：产物信息 -> (state, stale_days)。不读盘、不取当前时间。

    优先级：error > absent > unknown > stale > partial > ok。
    ``partial`` 只表示「某次构建只补了一部分」，不掩盖超期——消费者最该看到 stale；
    partial 标记仍保留在状态记录的 ``partial`` 字段里。
    """
    day = _to_date(as_of)
    now_day = _to_date(now)
    stale_days: int | None = None
    if day is not None and now_day is not None:
        stale_days = (trading_days_between(day, now_day, calendar)
                      if lag_unit == "trading_day"
                      else natural_days_between(day, now_day))
    if not present:
        return STATE_ABSENT, stale_days
    if error:
        return STATE_ERROR, stale_days
    if stale_days is None:
        return STATE_UNKNOWN, None
    if stale_days > int(max_lag):
        return STATE_STALE, stale_days
    if partial:
        return STATE_PARTIAL, stale_days
    return STATE_OK, stale_days


def asset_record(key: str, *, now: Any, as_of: Any = None, present: bool = True,
                 n_files: int | None = None, expected: int | None = None,
                 coverage: float | None = None, last_run: str | None = None,
                 partial: bool = False, error: bool = False,
                 calendar: Iterable[Any] | None = None, note: str = "") -> dict[str, Any]:
    """单个资产的状态记录（设计 §4 字段 + Phase 0 自描述字段）。纯函数。"""
    lag_unit = LAG_UNIT.get(key, "day")
    max_lag = MAX_LAG.get(key, 45)
    state, stale_days = compute_state(
        as_of=as_of, now=now, max_lag=max_lag, lag_unit=lag_unit, present=present,
        partial=partial, error=error, calendar=calendar)
    n = int(n_files) if n_files is not None else None
    exp = int(expected) if expected is not None else None
    cov = coverage
    if cov is None and n is not None and exp:
        cov = n / exp
    record: dict[str, Any] = {
        "state": state,
        "as_of": _iso_day(as_of),
        "stale_days": stale_days,
        "n_files": n,
        "coverage": round(float(cov), 4) if cov is not None else None,
        "last_run": last_run,
        "partial": bool(partial),
        "note": note,
        "max_lag_days": max_lag,
        "lag_unit": lag_unit,
    }
    if exp is not None:
        record["expected"] = exp
    return record


def build_status(assets: dict[str, dict], *, now: Any = None) -> dict[str, Any]:
    """四个资产记录 -> 可落盘的 ``base_assets_status.json``（纯函数）。"""
    return {
        "_schema": SCHEMA,
        "generated_at": _generated_at(now),
        "assets": {key: assets[key] for key in ASSETS if key in assets},
    }


# ---------------------------------------------------------------------------
# 只读读取辅助
# ---------------------------------------------------------------------------
def _read_json(path: Path) -> Any | None:
    """只读 JSON；不存在/损坏返回 None（损坏只打一行日志，不猜内容）。"""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        log(f"[base_assets] 跳过不可读 JSON：{path.name}（{type(e).__name__}）")
        return None


def _count_files(path: Path) -> int:
    """目录下普通文件数（隔离区只计数，不遍历内容）；目录不存在返回 0。"""
    if not path.is_dir():
        return 0
    try:
        return sum(1 for p in path.iterdir() if p.is_file())
    except OSError as e:
        log(f"[base_assets] 隔离区不可读，按 0 计：{path.name}（{type(e).__name__}）")
        return 0


def _load_manifest_times(root: Path) -> dict[str, str | None]:
    """从 data/_manifest.json 取各底座最后一次采集时间（last_run，只读）。"""
    raw = _read_json(root / MANIFEST_NAME)
    if not isinstance(raw, dict):
        return {}
    out: dict[str, str | None] = {}
    for key, manifest_key in _MANIFEST_KEYS.items():
        rec = raw.get(manifest_key)
        value = rec.get("collected_at") if isinstance(rec, dict) else None
        out[key] = str(value) if value else None
    return out


def _load_calendar(root: Path) -> tuple[list[datetime.date] | None, str]:
    """读本地交易日历缓存（只读、零网络）；返回 (交易日列表或 None, 来源标签)。"""
    path = root / CALENDAR_NAME
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        log(f"[base_assets] 交易日历不可读，退回自然工作日（{type(e).__name__}）")
        return None, "weekday_fallback"
    days = [d for d in (_to_date(line.split(",", 1)[0].strip())
                        for line in text.splitlines()[1:]) if d is not None]
    if not days:
        return None, "weekday_fallback"
    return days, "local_cache"


def _expected_market_codes(root: Path) -> int | None:
    """adj / cons 的 expected 基数：stock_daily 非北交所逐股文件数（与 build_adj_close 同口径）。"""
    stock_dir = root / "stock_daily"
    if not stock_dir.is_dir():
        return None
    try:
        n = sum(1 for p in stock_dir.glob("*.csv") if not p.name.startswith("bj"))
    except OSError as e:
        log(f"[base_assets] stock_daily 不可读，expected 按未知计（{type(e).__name__}）")
        return None
    return n or None


def _tail_date(path: Path) -> str | None:
    """只读文件尾部 512 字节，取最后一条合法 ``YYYY-MM-DD``（不整表读 5200 个 CSV）。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 512))
            text = f.read().decode("utf-8", errors="replace")
    except OSError as e:
        log(f"[base_assets] CSV 尾部不可读，跳过日期：{path.name}（{type(e).__name__}）")
        return None
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line:
            continue
        day = _iso_day(line.split(",", 1)[0].strip())
        if day is not None:
            return day
    return None


def _head_date(path: Path) -> str | None:
    """只读文件头部 256 字节，取第一条数据行的日期。"""
    try:
        with open(path, "rb") as f:
            text = f.read(256).decode("utf-8", errors="replace")
    except OSError as e:
        log(f"[base_assets] CSV 头部不可读，跳过日期：{path.name}（{type(e).__name__}）")
        return None
    for line in text.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        day = _iso_day(line.split(",", 1)[0].strip())
        if day is not None:
            return day
    return None


def _scan_csv_dates(paths: Iterable[Path]) -> dict[str, Any]:
    """扫描一批 date,close CSV 的首尾日期：n_files / last_date / min_date / unreadable。"""
    n = 0
    last_date: str | None = None
    min_date: str | None = None
    unreadable = 0
    for path in paths:
        last = _tail_date(path)
        first = _head_date(path)
        if last is None or first is None:
            unreadable += 1
            continue
        n += 1
        if last_date is None or last > last_date:
            last_date = last
        if min_date is None or first < min_date:
            min_date = first
    return {"n_files": n, "last_date": last_date, "min_date": min_date,
            "unreadable": unreadable}


# ---------------------------------------------------------------------------
# 索引校验（已存在有效索引 -> 直接读取，不覆盖、不重扫 5000+ 文件）
# ---------------------------------------------------------------------------
def _valid_adj_index(obj: Any) -> bool:
    if not isinstance(obj, dict) or any(k not in obj for k in ADJ_INDEX_FIELDS):
        return False
    n_files = obj.get("n_files")
    quarantined = obj.get("quarantined")
    if not isinstance(n_files, int) or isinstance(n_files, bool) or n_files < 0:
        return False
    if not isinstance(quarantined, int) or isinstance(quarantined, bool) or quarantined < 0:
        return False
    if not isinstance(obj.get("generated_at"), str) or not obj["generated_at"]:
        return False
    for field in ("last_date", "min_date"):
        if obj.get(field) is not None and _to_date(obj[field]) is None:
            return False
    expected = obj.get("expected")
    if expected is not None and (not isinstance(expected, int) or expected < 0):
        return False
    coverage = obj.get("coverage")
    if coverage is not None and not isinstance(coverage, (int, float)):
        return False
    return True


def _adj_index_outdated(adj_dir: Path, idx: dict, now: datetime.datetime,
                        calendar: list[datetime.date] | None) -> bool:
    """有效索引是否已不可信：自报超期，且目录文件在索引生成后又有推进。

    状态机只关心是否越过容忍界：索引自报 as_of 在允许滞后内时直接复用
    （保留设计「索引是状态机唯一输入、避免重扫 5000+ 文件」与既有契约）；
    自报超期才 scandir 读 mtime 核对文件是否推进——文件未变说明上次扫描
    即真值（真实滞后），复用避免逐时重扫；文件已推进（或生成时间不可解析）
    返回 True，由调用方走全量扫描重建，使 stale 告警随数据推进自愈。
    """
    st, _lag = compute_state(as_of=_to_date(idx.get("last_date")), now=now,
                             max_lag=MAX_LAG[ADJ], lag_unit=LAG_UNIT[ADJ],
                             present=True, calendar=calendar)
    if st != STATE_STALE:
        return False
    try:
        gen_ts = datetime.datetime.fromisoformat(str(idx.get("generated_at"))).timestamp()
    except ValueError:
        return True
    try:
        for entry in os.scandir(adj_dir):
            name = entry.name
            if name.endswith(".csv") and not name.startswith("bj"):
                if entry.stat().st_mtime > gen_ts:
                    return True
    except OSError as e:
        log(f"[base_assets] adj 目录不可读，按索引过期处理：{adj_dir.name}（{type(e).__name__}）")
        return True
    return False


def _valid_delisted_index(obj: Any) -> bool:
    if not isinstance(obj, dict) or any(k not in obj for k in DELISTED_INDEX_FIELDS):
        return False
    for field in ("n_codes", "n_bad", "n_gap_flagged"):
        value = obj.get(field)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            return False
    if not isinstance(obj.get("generated_at"), str) or not obj["generated_at"]:
        return False
    if obj.get("last_date") is not None and _to_date(obj["last_date"]) is None:
        return False
    return True


# ---------------------------------------------------------------------------
# 各资产只读扫描 -> (状态记录, 待重建索引 | None)
# ---------------------------------------------------------------------------
def _scan_adj(root: Path, now: datetime.datetime, calendar: list[datetime.date] | None,
              last_run: str | None, expected_market: int | None
              ) -> tuple[dict[str, Any], dict[str, Any] | None]:
    adj_dir = root / ADJ
    index_path = adj_dir / ADJ_INDEX_NAME
    if not adj_dir.is_dir():
        return asset_record(ADJ, now=now, present=False, last_run=last_run,
                            calendar=calendar,
                            note="absent: data/stock_daily_adj 不存在"), None

    if index_path.exists():
        idx = _read_json(index_path)
        if _valid_adj_index(idx) and not _adj_index_outdated(adj_dir, idx, now, calendar):
            rec = asset_record(ADJ, now=now, as_of=idx.get("last_date"),
                               n_files=idx.get("n_files"), expected=idx.get("expected"),
                               coverage=idx.get("coverage"), last_run=last_run,
                               calendar=calendar, note="索引复用")
            rec["quarantined"] = idx.get("quarantined")
            return rec, None
        if _valid_adj_index(idx):
            note = "索引自报超期且文件已推进，扫描重建"
        else:
            note = "索引校验失败，扫描重建"
    else:
        note = "缺 _index.json，扫描重建"

    files = sorted(p for p in adj_dir.glob("*.csv") if not p.name.startswith("bj"))
    info = _scan_csv_dates(files)
    quarantined = _count_files(root / "stock_daily_adj_bad")
    payload = {
        "n_files": info["n_files"],
        "expected": expected_market,
        "last_date": info["last_date"],
        "min_date": info["min_date"],
        "coverage": (round(info["n_files"] / expected_market, 4)
                     if expected_market else None),
        "generated_at": _generated_at(now),
        "quarantined": quarantined,
    }
    if info["unreadable"]:
        note += f"；{info['unreadable']} 个 CSV 首尾日期不可读"
    if not info["n_files"]:
        note += "；产物为空（无 CSV），未写空索引"
        return asset_record(ADJ, now=now, as_of=None, n_files=0,
                            expected=expected_market, last_run=last_run,
                            calendar=calendar, note=note), None
    rec = asset_record(ADJ, now=now, as_of=info["last_date"], n_files=info["n_files"],
                       expected=expected_market, last_run=last_run,
                       calendar=calendar, note=note)
    rec["quarantined"] = quarantined
    return rec, {"path": index_path, "payload": payload}


def _delisted_member_count(list_path: Path) -> int | None:
    obj = _read_json(list_path)
    members = obj.get("members") if isinstance(obj, dict) else None
    return len(members) if isinstance(members, dict) else None


def _quality_gap_count(quality_path: Path) -> int:
    """quality.json 的 ``suspicious`` 代码数（极端跳空标记，不删数据）。"""
    obj = _read_json(quality_path)
    suspicious = obj.get("suspicious") if isinstance(obj, dict) else None
    return len(suspicious) if isinstance(suspicious, dict) else 0


def _delisted_refresh_day(list_path: Path) -> str | None:
    """退市池 as_of = 名单刷新时间（list.json meta.as_of）。

    退市股的价格序列不会再前进，用「最后一根 K 线日期」当 as_of 会把刚刷新过的
    池子误判成过期；与设计 §3「周频维护」的新鲜度语义对齐。索引里的 last_date
    仍保留行情末日（数据覆盖信息），两者用途不同。
    """
    obj = _read_json(list_path)
    meta = obj.get("meta") if isinstance(obj, dict) else None
    return _iso_day(meta.get("as_of")) if isinstance(meta, dict) else None


def _scan_delisted(root: Path, now: datetime.datetime,
                   calendar: list[datetime.date] | None, last_run: str | None
                   ) -> tuple[dict[str, Any], dict[str, Any] | None]:
    delisted_dir = root / DELISTED
    index_path = delisted_dir / DELISTED_INDEX_NAME
    expected = _delisted_member_count(delisted_dir / "list.json")
    refreshed = _delisted_refresh_day(delisted_dir / "list.json")
    if not delisted_dir.is_dir():
        return asset_record(DELISTED, now=now, present=False, last_run=last_run,
                            calendar=calendar,
                            note="absent: data/delisted 不存在"), None

    if index_path.exists():
        idx = _read_json(index_path)
        if _valid_delisted_index(idx):
            rec = asset_record(DELISTED, now=now, as_of=refreshed or idx.get("last_date"),
                               n_files=idx.get("n_codes"), expected=expected,
                               last_run=last_run, calendar=calendar, note="索引复用")
            rec["n_codes"] = idx.get("n_codes")
            rec["n_bad"] = idx.get("n_bad")
            rec["n_gap_flagged"] = idx.get("n_gap_flagged")
            return rec, None
        note = "索引校验失败，扫描重建"
    else:
        note = "缺 index.json，扫描重建"

    files = sorted(delisted_dir.glob("*.csv"))
    info = _scan_csv_dates(files)
    n_bad = _count_files(root / "delisted_bad")
    n_gap = _quality_gap_count(delisted_dir / "quality.json")
    payload = {
        "n_codes": info["n_files"],
        "last_date": info["last_date"],
        "generated_at": _generated_at(now),
        "n_bad": n_bad,
        "n_gap_flagged": n_gap,
    }
    if info["unreadable"]:
        note += f"；{info['unreadable']} 个 CSV 首尾日期不可读"
    if not info["n_files"]:
        note += "；产物为空（无 CSV），未写空索引"
        return asset_record(DELISTED, now=now, as_of=refreshed, n_files=0,
                            expected=expected, last_run=last_run,
                            calendar=calendar, note=note), None
    rec = asset_record(DELISTED, now=now, as_of=refreshed or info["last_date"],
                       n_files=info["n_files"], expected=expected, last_run=last_run,
                       calendar=calendar, note=note)
    rec["n_codes"] = info["n_files"]
    rec["n_bad"] = n_bad
    rec["n_gap_flagged"] = n_gap
    return rec, {"path": index_path, "payload": payload}


def _scan_meta_asset(root: Path, key: str, rel_name: str, now: datetime.datetime,
                     calendar: list[datetime.date] | None, last_run: str | None,
                     expected_market: int | None) -> dict[str, Any]:
    """字典型元数据底座（sw_industry_hist / sw_industry_cons）：读 meta.as_of。"""
    path = root / rel_name
    if not path.is_file():
        return asset_record(key, now=now, present=False, last_run=last_run,
                            calendar=calendar, note=f"absent: {rel_name} 不存在")
    obj = _read_json(path)
    if not isinstance(obj, dict):
        return asset_record(key, now=now, present=True, error=True, last_run=last_run,
                            calendar=calendar, note=f"error: {rel_name} 不可解析")
    meta = obj.get("meta") if isinstance(obj.get("meta"), dict) else {}
    as_of = meta.get("as_of")
    n_codes = meta.get("n_codes")
    coverage: float | None = None
    if key == SECTOR_HIST:
        raw_cov = meta.get("coverage_2015")
        if isinstance(raw_cov, (int, float)) and not isinstance(raw_cov, bool):
            coverage = float(raw_cov)
    elif key == SECTOR_CONS and isinstance(n_codes, int) and expected_market:
        coverage = n_codes / expected_market
    note = ""
    if _to_date(as_of) is None:
        note = "as_of 缺失或不可解析，无法判定新鲜度"
    rec = asset_record(key, now=now, as_of=as_of, n_files=1, coverage=coverage,
                       last_run=last_run, calendar=calendar, note=note)
    rec["n_codes"] = n_codes if isinstance(n_codes, int) else None
    return rec


# ---------------------------------------------------------------------------
# 扫描 / 运行 / CLI
# ---------------------------------------------------------------------------
def _merge_override(rec: dict | None, patch: dict | None) -> None:
    """把「本轮维护失败」叠加到扫描出的状态记录上（partial/error + note）。

    扫描反映数据现状（旧产物可能仍 ok），维护结果必须让消费者看到「这次没成功」：
    未超期时标 partial；明确无可用产物时可标 error（由调用方决定）。只升不降，
    不把 stale/absent/unknown 覆盖成 ok。
    """
    if not isinstance(rec, dict) or not isinstance(patch, dict):
        return
    note = patch.get("note")
    if note:
        rec["note"] = f"{rec['note']}；{note}" if rec.get("note") else str(note)
    if patch.get("partial"):
        rec["partial"] = True
        if rec.get("state") in (STATE_OK, STATE_PARTIAL):
            rec["state"] = STATE_PARTIAL
    if patch.get("error"):
        rec["state"] = STATE_ERROR


def scan(root: str | Path | None = None, *, now: Any = None,
         overrides: dict[str, dict] | None = None) -> dict[str, Any]:
    """只读扫描 + 纯函数算状态；**不写任何文件**（写盘动作由 run 做）。

    ``overrides`` 可把 run_due 的失败结果叠加到状态记录（见 :func:`_merge_override`），
    用于「旧产物还在但本轮构建失败」时让消费者看到 partial，而不是静默 ok。
    """
    root_path = Path(root) if root is not None else DATA
    now_dt = _to_datetime(now)
    calendar, calendar_source = _load_calendar(root_path)
    manifest = _load_manifest_times(root_path)
    expected_market = _expected_market_codes(root_path)

    assets: dict[str, dict] = {}
    index_writes: list[dict[str, Any]] = []

    adj_rec, adj_write = _scan_adj(root_path, now_dt, calendar, manifest.get(ADJ),
                                   expected_market)
    assets[ADJ] = adj_rec
    if adj_write is not None:
        index_writes.append(adj_write)

    delisted_rec, delisted_write = _scan_delisted(root_path, now_dt, calendar,
                                                  manifest.get(DELISTED))
    assets[DELISTED] = delisted_rec
    if delisted_write is not None:
        index_writes.append(delisted_write)

    assets[SECTOR_HIST] = _scan_meta_asset(
        root_path, SECTOR_HIST, SECTOR_FILES[SECTOR_HIST], now_dt, calendar,
        manifest.get(SECTOR_HIST), expected_market)
    assets[SECTOR_CONS] = _scan_meta_asset(
        root_path, SECTOR_CONS, SECTOR_FILES[SECTOR_CONS], now_dt, calendar,
        manifest.get(SECTOR_CONS), expected_market)

    for key, patch in (overrides or {}).items():
        _merge_override(assets.get(key), patch)

    return {
        "root": root_path,
        "calendar_source": calendar_source,
        "expected_market": expected_market,
        "status": build_status(assets, now=now_dt),
        "index_writes": index_writes,
        "status_path": root_path / STATUS_NAME,
    }


def _write_json(path: Path, obj: Any) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def run(*, dry_run: bool = False, data_dir: str | Path | None = None,
        now: Any = None, overrides: dict[str, dict] | None = None) -> dict[str, Any]:
    """Phase 0 入口：扫描 -> 重建缺失/损坏索引 -> 写状态。dry_run=True 时零写盘。

    ``overrides`` 透传给 :func:`scan`，用于把 run_due 的失败标成 partial/error。
    返回 ``{"status", "dry_run", "wrote", "pending_indexes", "status_path", ...}``；
    dry_run 下 ``wrote`` 为空、``pending_indexes`` 列出「将会写」的索引路径。
    """
    result = scan(data_dir, now=now, overrides=overrides)
    index_writes = result["index_writes"]
    status_path = result["status_path"]
    wrote: list[str] = []
    if not dry_run:
        for item in index_writes:
            _write_json(item["path"], item["payload"])
            wrote.append(str(item["path"]))
        _write_json(status_path, result["status"])
        wrote.append(str(status_path))
    return {
        "status": result["status"],
        "dry_run": dry_run,
        "wrote": wrote,
        "pending_indexes": [str(item["path"]) for item in index_writes],
        "status_path": str(status_path),
        "calendar_source": result["calendar_source"],
        "expected_market": result["expected_market"],
    }


def load_status(data_dir: str | Path | None = None) -> dict[str, Any] | None:
    """读已落盘的状态文件；不存在/损坏返回 None（供消费者与测试复用）。"""
    root = Path(data_dir) if data_dir is not None else DATA
    path = root / STATUS_NAME
    if not path.exists():
        return None
    obj = _read_json(path)
    return obj if isinstance(obj, dict) else None


# ---------------------------------------------------------------------------
# Phase 2：到期判定（纯函数）
# ---------------------------------------------------------------------------
def _status_assets(status: Any) -> dict[str, dict]:
    assets = status.get("assets") if isinstance(status, dict) else None
    return assets if isinstance(assets, dict) else {}


def _last_run_day(rec: Any) -> datetime.date | None:
    return _to_date(rec.get("last_run")) if isinstance(rec, dict) else None


def _ran_on(status: Any, key: str, day: datetime.date) -> bool:
    """该资产今天是否已有成功构建（last_run 来自 _manifest 采集出处章）。"""
    return _last_run_day(_status_assets(status).get(key)) == day


def _past_slot(now: datetime.datetime, slot: tuple[int, int]) -> bool:
    """当前时间是否已到/过了当天的 HH:MM 档（同一天内幂等由 last_run 保证）。"""
    return (now.hour, now.minute) >= slot


def _first_saturday_of_month(day: datetime.date) -> bool:
    return day.weekday() == 5 and day.day <= 7


def _sector_ran_today(status: Any, day: datetime.date) -> bool:
    return (_ran_on(status, SECTOR_HIST, day)
            and _ran_on(status, SECTOR_CONS, day))


def due_tasks(now: Any = None, *, status: dict[str, Any] | None = None
              ) -> list[dict[str, Any]]:
    """纯函数：按设计 §5.1 返回「现在到期」的维护任务（顺序即执行顺序）。

    - 每日 18:10 后：adj 增量；
    - 周六 10:10 后：delisted + adj 全量修复（互斥，不再排 adj 增量）；
    - 每月第一个周六 10:10 后：sector_hist/cons；
    - 今天已成功跑过的资产不再排（last_run 是 builder 落盘的采集时间）；
    - ``status=None``（状态文件缺失/损坏）时按「都没跑过」处理，到期即跑。
    """
    now_dt = _to_datetime(now)
    day = now_dt.date()
    out: list[dict[str, Any]] = []

    if day.weekday() == 5 and _past_slot(now_dt, WEEKLY_SLOT):
        if not _ran_on(status, DELISTED, day):
            out.append(dict(TASKS[TASK_DELISTED]))
        if not _ran_on(status, ADJ, day):
            out.append(dict(TASKS[TASK_ADJ_FULL]))
        if _first_saturday_of_month(day) and not _sector_ran_today(status, day):
            out.append(dict(TASKS[TASK_SECTOR]))

    weekly_adj = any(t["name"] == TASK_ADJ_FULL for t in out)
    if (_past_slot(now_dt, ADJ_SLOT) and not weekly_adj
            and not _ran_on(status, ADJ, day)):
        out.append(dict(TASKS[TASK_ADJ_INCREMENTAL]))
    return out


# ---------------------------------------------------------------------------
# Phase 2：子进程执行现有 builder（复用采集/节流，不自己抓网络）
# ---------------------------------------------------------------------------
def task_command(task: dict[str, Any]) -> list[str]:
    """任务 -> 子进程命令（经 logstamp 启动，控制台带时间戳，与 DAG runner 一致）。"""
    return [sys.executable, "-m", "workbench.logstamp", task["module"],
            *task.get("args", ())]


def _subprocess_runner(task: dict[str, Any], *, root: Path) -> dict[str, Any]:
    """默认 runner：子进程跑 builder，超时杀进程树，输出直通控制台（不 capture）。"""
    cmd = task_command(task)
    timeout = int(task.get("timeout") or TASK_TIMEOUT)
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONWARNINGS"] = "ignore"
    env["WORKBENCH_DATA"] = str(root)          # 数据目录随调用方注入（测试/演练隔离）
    log(f"[base_assets] 启动 {task['name']}（超时 {timeout}s）：{' '.join(cmd[1:])}")
    t0 = time.time()
    try:
        proc = subprocess.Popen(cmd, cwd=str(ROOT), env=env)
    except OSError as e:
        return {"ok": False, "rc": None, "timeout": False, "duration_s": 0.0,
                "error": f"builder 启动失败：{type(e).__name__}: {e}"}
    timed_out = False
    try:
        rc = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        log(f"[base_assets] {task['name']} 超时 {timeout}s，终止进程树（保留旧产物）")
        _kill_tree(proc)
        try:
            proc.wait(timeout=10)
        except (subprocess.TimeoutExpired, OSError) as e:
            log(f"[base_assets] 终止进程树后等待失败：{type(e).__name__}")
        rc = -1
    duration = round(time.time() - t0, 1)
    if rc == 0:
        return {"ok": True, "rc": 0, "timeout": False, "duration_s": duration,
                "error": ""}
    return {"ok": False, "rc": rc, "timeout": timed_out, "duration_s": duration,
            "error": (f"超时 {timeout}s" if timed_out else f"builder 退出码 {rc}")}


def _execute_task(task: dict[str, Any], *, runner: Any = None,
                  root: Path) -> dict[str, Any]:
    """跑单个任务；异常一律转成失败结果返回（维护失败不得影响站点/调用方）。"""
    try:
        raw = _subprocess_runner(task, root=root) if runner is None else runner(dict(task))
    except Exception as e:  # noqa: BLE001 - 失败只写状态/日志，不向上抛
        raw = {"ok": False, "rc": None, "timeout": False, "duration_s": 0.0,
               "error": f"{type(e).__name__}: {e}"}
    if not isinstance(raw, dict):
        raw = {"ok": False, "rc": None, "timeout": False, "duration_s": 0.0,
               "error": f"runner 返回非法类型 {type(raw).__name__}"}
    ok = raw.get("ok")
    if ok is None:
        ok = raw.get("rc") == 0
    rec = {
        "ok": bool(ok),
        "rc": raw.get("rc"),
        "timeout": bool(raw.get("timeout", False)),
        "duration_s": raw.get("duration_s"),
        "error": str(raw.get("error") or ""),
    }
    if rec["ok"]:
        log(f"[base_assets] {task['name']} 完成（{rec['duration_s']}s）")
    else:
        log(f"[base_assets] {task['name']} 失败：{rec['error'] or rec['rc']}；"
            "保留旧产物，状态标 partial，下一轮重试")
    return rec


def run_due(now: Any = None, *, data_dir: str | Path | None = None,
            dry_run: bool = False, runner: Any = None) -> dict[str, Any]:
    """设计 §5.1 入口：到期才用子进程调现有 builder；失败写状态/日志，不退出。

    - 独立锁 ``data/_base_assets.lock``（不与 DAG 抢 ``_run.lock``）；
    - ``busy=True`` 表示另一实例正在维护，本轮直接跳过；
    - ``dry_run=True`` 不取锁、不执行、不写任何文件，只报告到期任务与命令；
    - 跑完用 :func:`run` 重新扫描并写状态；失败的资产由 ``overrides`` 标 partial/error。
    """
    root = Path(data_dir) if data_dir is not None else DATA
    now_dt = _to_datetime(now)
    status = load_status(root)
    due = due_tasks(now_dt, status=status)
    result: dict[str, Any] = {
        "now": _generated_at(now_dt),
        "dry_run": bool(dry_run),
        "busy": False,
        "due": [t["name"] for t in due],
        "ran": [],
        "results": {},
        "wrote": [],
        "status_path": str(root / STATUS_NAME),
    }
    if dry_run:
        result["planned"] = [{"task": t["name"], "keys": list(t["keys"]),
                              "cmd": task_command(t)} for t in due]
        for t in due:
            log(f"[base_assets] 到期（dry-run 不执行）：{t['label']} -> "
                f"{' '.join(task_command(t)[1:])}")
        if not due:
            log("[base_assets] 无到期维护任务（dry-run）")
        return result

    if not due:
        log("[base_assets] 无到期维护任务（设计 §5.1：未到档期或今天已成功跑过）")
        return result

    lock = try_lock(root / LOCK_NAME)
    if lock is None:
        log("[base_assets] 另一实例正在维护（_base_assets.lock 被占用），本轮跳过")
        result["busy"] = True
        return result
    try:
        overrides: dict[str, dict] = {}
        for task in due:
            rec = _execute_task(task, runner=runner, root=root)
            result["ran"].append(task["name"])
            result["results"][task["name"]] = rec
            if not rec["ok"]:
                note = f"run_due {task['name']} 失败：{rec['error'] or rec['rc']}"
                for key in task["keys"]:
                    overrides[key] = {"partial": True, "note": note}
        try:
            refreshed = run(dry_run=False, data_dir=root, now=now_dt,
                            overrides=overrides)
            result["wrote"] = refreshed["wrote"]
            result["status_path"] = refreshed["status_path"]
        except (OSError, ValueError) as e:
            # 数据/磁盘异常：保留旧状态，仍不让维护失败拖垮站点
            result["status_error"] = f"{type(e).__name__}: {e}"
            log(f"[base_assets] 维护后写状态失败（保留旧状态）：{result['status_error']}")
    finally:
        lock.release()
    return result


def _print_due_summary(result: dict[str, Any]) -> None:
    due = "、".join(result["due"]) or "无"
    failed = [n for n, r in result["results"].items() if not (r or {}).get("ok")]
    state = "busy" if result["busy"] else ("partial" if failed else "done")
    log(f"[base_assets] run_due now={result['now']} 到期={due} 状态={state}")
    if result["dry_run"]:
        planned = result.get("planned") or []
        log(f"[base_assets] dry-run：未取锁、未执行、未写文件（计划 {len(planned)} 项）")
        return
    for name in result["ran"]:
        rec = result["results"].get(name) or {}
        log(f"  [{'ok' if rec.get('ok') else 'FAIL'}] {name} "
            f"rc={rec.get('rc')} {rec.get('duration_s')}s {rec.get('error') or ''}")
    if result["ran"]:
        log(f"[base_assets] 已刷新状态 {result['status_path']}"
            f"（写 {len(result['wrote'])} 个文件）")


def _parse_now_arg(raw: str) -> datetime.datetime:
    try:
        return _to_datetime(raw)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e


def _print_summary(result: dict[str, Any]) -> None:
    status = result["status"]
    log(f"[base_assets] generated_at {status['generated_at']}（交易日历：{result['calendar_source']}）")
    for key in ASSETS:
        rec = status["assets"][key]
        as_of = rec["as_of"] or _MISSING
        stale = _MISSING if rec["stale_days"] is None else str(rec["stale_days"])
        unit = "交易日" if rec["lag_unit"] == "trading_day" else "天"
        coverage = _MISSING if rec["coverage"] is None else f"{rec['coverage']:.4f}"
        log(f"  [{rec['state']:<7}] {key:<18} as_of={as_of:<10} "
            f"stale={stale}/{rec['max_lag_days']}{unit} n={rec['n_files']} "
            f"coverage={coverage}")
        if rec["note"]:
            log(f"           note: {rec['note']}")
    if result["dry_run"]:
        paths = result["pending_indexes"] + [result["status_path"]]
        log(f"[base_assets] dry-run：未写任何文件（将写 {len(paths)} 个：{paths}）")
    else:
        log(f"[base_assets] 已写 {len(result['wrote'])} 个文件：{result['wrote']}")


def main(argv: list[str] | None = None) -> int:
    """CLI：``--status``（默认）写状态；``--due`` 按 §5.1 到期才维护；``--dry-run`` 零写盘。"""
    parser = argparse.ArgumentParser(
        prog="python -m workbench.entry.base_assets",
        description="回测底座状态与到期维护（W3 Phase 0/2）：只读扫描复权/退市/点时行业，"
                    "生成 base_assets_status.json 与缺失索引；--due 到期才用子进程复用现有 "
                    "builder 维护（独立锁，不进 daily DAG）；不删改数据。")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--status", action="store_true",
                      help="生成/刷新状态与缺失索引（默认行为）")
    mode.add_argument("--due", action="store_true",
                      help="按设计 §5.1 判定到期任务并执行（调度器调用；失败不退出）")
    parser.add_argument("--dry-run", action="store_true",
                        help="只计算并打印，不写任何文件（--due 下也不取锁/不执行）")
    parser.add_argument("--data-dir", default=None,
                        help="data 目录（测试/演练隔离；默认仓库 data/）")
    parser.add_argument("--now", type=_parse_now_arg, default=None,
                        help="注入当前时间（ISO 字符串，复现/测试用）")
    args = parser.parse_args(argv)
    if args.due:
        try:
            result = run_due(now=args.now, data_dir=args.data_dir, dry_run=args.dry_run)
        except OSError as e:
            log(f"[base_assets] run_due 失败：{type(e).__name__}: {e}")
            return 1
        _print_due_summary(result)
        return 0
    try:
        result = run(dry_run=args.dry_run, data_dir=args.data_dir, now=args.now)
    except OSError as e:
        log(f"[base_assets] 写入失败：{type(e).__name__}: {e}")
        return 1
    _print_summary(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
