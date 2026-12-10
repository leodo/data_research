# -*- coding: utf-8 -*-
"""回测底座状态（W3 Phase 0：只读扫描 + 派生状态/索引，零网络）。

设计依据：docs/design/BACKTEST_BASE_OPS.md §4（状态模型）、§4.1（索引文件）、
§11（首次上线只生成状态与索引，不接调度）。本模块是 **Phase 0**：
只回答「底座到哪天了、缺多少、落后几天」，不抓网络、不跑构建、不改调度。

只读扫描对象
------------
- ``data/stock_daily_adj/``   优先复用 ``_index.json``；缺失/校验失败才 glob 逐文件读首尾；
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
- ``data/stock_daily_adj/_index.json`` 仅当缺失/校验失败时由全量扫描重建；
- ``data/delisted/index.json``        同上。**已存在的有效索引不覆盖**。

状态取值：设计 §4 的 ``ok | stale | partial | error``，Phase 0 再补两个不猜的
``unknown``（有产物但 as_of 不可判定）与 ``absent``（无任何产物）；无 data 不崩。

新鲜度口径（as_of）
------------------
- ``stock_daily_adj``：行情末日（数据覆盖到哪天），滞后按交易日计（设计 3）；
- ``delisted``：名单刷新时间（``list.json`` meta.as_of）。退市股的价格序列不会再前进，
  用「最后一根 K 线日期」当 as_of 会把刚刷新过的池子误判成过期；索引 ``last_date``
  仍保留行情末日，供数据覆盖审计；
- ``sw_industry_hist`` / ``sw_industry_cons``：``meta.as_of``（产物刷新时间），自然日 45。

硬约束（AGENTS.md）：零网络、只读数据；不删除/移动任何文件（不出现
unlink/rmtree/remove/rename 调用）；本模块不做第二套采集/节流。

用法：
    python -m workbench.entry.base_assets --dry-run   # 只算不写（验收/排查）
    python -m workbench.entry.base_assets --status    # 生成/刷新状态与缺失索引（默认）
"""
from __future__ import annotations

import argparse
import calendar
import datetime
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from workbench.core import DATA, atomic_write_text, log

SCHEMA = 1
STATUS_NAME = "base_assets_status.json"
ADJ_INDEX_NAME = "_index.json"
DELISTED_INDEX_NAME = "index.json"
CALENDAR_NAME = "_trade_calendar.csv"
MANIFEST_NAME = "_manifest.json"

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
        if _valid_adj_index(idx):
            rec = asset_record(ADJ, now=now, as_of=idx.get("last_date"),
                               n_files=idx.get("n_files"), expected=idx.get("expected"),
                               coverage=idx.get("coverage"), last_run=last_run,
                               calendar=calendar, note="索引复用")
            rec["quarantined"] = idx.get("quarantined")
            return rec, None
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
def scan(root: str | Path | None = None, *, now: Any = None) -> dict[str, Any]:
    """只读扫描 + 纯函数算状态；**不写任何文件**（写盘动作由 run 做）。"""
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
        now: Any = None) -> dict[str, Any]:
    """Phase 0 入口：扫描 -> 重建缺失/损坏索引 -> 写状态。dry_run=True 时零写盘。

    返回 ``{"status", "dry_run", "wrote", "pending_indexes", "status_path", ...}``；
    dry_run 下 ``wrote`` 为空、``pending_indexes`` 列出「将会写」的索引路径。
    """
    result = scan(data_dir, now=now)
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
    """CLI：``--dry-run`` 只算不写；``--status``（默认）生成状态与缺失索引。"""
    parser = argparse.ArgumentParser(
        prog="python -m workbench.entry.base_assets",
        description="回测底座状态（W3 Phase 0）：只读扫描复权/退市/点时行业，"
                    "生成 base_assets_status.json 与缺失索引；零网络、不删改数据。")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true",
                      help="只计算并打印，不写任何文件（验收/排查）")
    mode.add_argument("--status", action="store_true",
                      help="生成/刷新状态与缺失索引（默认行为）")
    parser.add_argument("--data-dir", default=None,
                        help="data 目录（测试/演练隔离；默认仓库 data/）")
    parser.add_argument("--now", type=_parse_now_arg, default=None,
                        help="注入当前时间（ISO 字符串，复现/测试用）")
    args = parser.parse_args(argv)
    try:
        result = run(dry_run=args.dry_run, data_dir=args.data_dir, now=args.now)
    except OSError as e:
        log(f"[base_assets] 写入失败：{type(e).__name__}: {e}")
        return 1
    _print_summary(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
