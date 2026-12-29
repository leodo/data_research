# -*- coding: utf-8 -*-
"""页面产品契约：每个 data/*.json 产物声明必需字段与数据日期。

用途：
- `run_steps` 在步骤成功后校验该步产物，缺字段/坏 JSON 直接判失败；
- `tests.products_check` 在本地校验生产数据、在 CI 校验 fixtures；
- 页面/文档引用同一份契约，避免“构建成功但卡片空白”。

设计上只做“便宜且确定”的检查：存在、可解析、顶层必需键、日期可解析、
日期不晚于最近收盘交易日（可选）。不做深字段/数值校验（那是 verify 的事）。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from workbench.paths import DATA


def _top(key: str):
    return lambda o: o.get(key)


def _meta(key: str):
    return lambda o: (o.get("meta") or {}).get(key)


def _today_date(o):
    return (o.get("today") or {}).get("date")


def _index_date(o):
    ds = [v.get("date") for v in (o.get("indices") or {}).values()
          if isinstance(v, dict) and v.get("date")]
    return max(ds) if ds else None


@dataclass(frozen=True)
class Product:
    key: str
    file: str
    step: str | None
    required: tuple[str, ...]
    date_of: Callable[[dict], object] | None = None
    max_lag_days: int = 7
    min_bytes: int = 16
    schema: int = 1


PRODUCTS: tuple[Product, ...] = (
    Product("mood", "mood_data.json", "mood", ("data_date", "composite", "panels", "order"),
            _top("data_date")),
    Product("index", "index_data.json", "fg", ("indices",), _index_date),
    Product("confirm", "confirm_data.json", "confirm", ("data_date", "cards"),
            _top("data_date")),
    Product("cn_stress", "cn_stress.json", "cn_stress",
            ("meta", "latest", "history", "components"), _meta("data_date")),
    Product("factor_matrix", "factor_matrix.json", "factor_matrix",
            ("meta", "transforms", "factors"), _meta("base_date")),
    Product("horizon_profile", "horizon_profile.json", "horizon_profile",
            ("meta", "factors")),
    Product("confidence", "confidence_data.json", "daily_confidence",
            ("meta", "today", "history"), _today_date),
    Product("rsi_breadth", "rsi_breadth.json", "rsi_breadth",
            ("meta", "today", "history"), _today_date),
    Product("daily_report", "daily_report.json", "daily_report",
            ("meta", "snapshot", "sections"), _meta("data_date")),
    # v3：序列身份只落 sections.evidence.rows，顶层 sources 换成 source_keys。
    # schema 必须与 workbench.review.contract.SCHEMA_VERSION 保持一致（review_contract 有断言）。
    Product("review", "review_data.json", "review",
            ("meta", "sections", "source_keys"), _meta("as_of"), schema=3),
    Product("cb", "cb_data.json", "cb", ("meta", "market", "bonds"), _meta("date")),
    Product("futures", "futures_data.json", "futures",
            ("meta", "products", "members"), _meta("data_date")),
    Product("futures_premium", "futures_premium_data.json", "futures_premium",
            ("meta", "products"), _meta("data_date")),
    Product("option_chain", "option_chain.json", "option_chain",
            ("meta", "chains"), _meta("data_date")),
    Product("own_iv", "own_iv.json", "own_iv", ("meta", "series"), _meta("data_date")),
    Product("vix_panel", "vix_panel.json", "vix_panel",
            ("meta", "cards", "series"), _meta("data_date")),
    Product("efficacy_audit", "efficacy_audit.json", "audit_efficacy",
            ("meta", "single"), _meta("base_date")),
    Product("composite_v2", "composite_v2.json", None, ("meta", "today", "history"),
            _today_date, max_lag_days=10),
    Product("home_summary", "home_summary.json", "home_summary",
            ("as_of", "fg", "mood", "futures", "cb"), _top("as_of")),
    Product("sector", "sector_crowding.json", "sector",
            ("meta", "latest", "series"), _meta("as_of")),
    Product("sector_emflow", "sector_emflow.json", "sector_emflow",
            ("meta", "rows"), _meta("as_of")),
    # 存储体检报告：纯派生只读快照，无数据日期（generated_at 是扫描时刻）。
    Product("storage", "storage_report.json", "storage",
            ("assets", "summary", "levels", "generated_at")),
    Product("etf_day", "etf_day.json", "etf_day", ("meta", "rows"), _meta("date")),
    Product("etf_structure", "etf_structure.json", "etf_structure",
            ("meta", "stack", "flow", "index_total", "fund_retention"), _meta("date")),
)

BY_KEY = {p.key: p for p in PRODUCTS}


_INVALID_DATES: list[str] = []


def _bad_date(raw, exc) -> None:
    """日期非法时留痕，不静默吞；调用方仍按 None 处理。"""
    _INVALID_DATES.append(f"{raw!r}: {type(exc).__name__}")


def _parse_date(v) -> date | None:
    if v is None:
        return None
    s = str(v).strip()[:10]
    try:
        return date.fromisoformat(s)
    except ValueError as e:
        return _bad_date(s, e)


def validate(key: str, data_dir=None, clk=None, now: datetime | None = None) -> list[str]:
    """返回问题列表；空列表 = 通过。clk 为 None 时只做结构/日期解析，不做时点比较。"""
    spec = BY_KEY[key]
    root = Path(data_dir or DATA)
    p = root / spec.file
    if not p.exists():
        return [f"文件缺失：{spec.file}"]
    if p.stat().st_size < spec.min_bytes:
        return [f"文件过小：{spec.file}（{p.stat().st_size} bytes）"]
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        return [f"JSON 解析失败：{type(e).__name__}: {e}"]
    if not isinstance(obj, dict):
        return ["顶层不是对象"]
    issues = [f"缺必需键：{k}" for k in spec.required if k not in obj]
    sv = obj.get("schema_version")
    if sv is not None:
        try:
            if int(sv) != spec.schema:
                issues.append(f"schema_version {sv} != {spec.schema}")
        except (TypeError, ValueError):
            issues.append(f"schema_version 非法：{sv!r}")
    if spec.date_of is not None:
        try:
            raw_date = spec.date_of(obj)
        except Exception as e:  # noqa: BLE001
            raw_date = None
            issues.append(f"日期读取失败：{type(e).__name__}")
        d = _parse_date(raw_date)
        if d is None:
            if not any(x.startswith("日期读取失败") for x in issues):
                issues.append("数据日期缺失或无法解析")
        elif clk is not None:
            last = clk.last_closed(now=now)
            if d > last:
                issues.append(f"数据日期 {d} 晚于最近收盘交易日 {last}")
            elif (last - d).days > spec.max_lag_days:
                issues.append(f"数据日期 {d} 落后 {last} 超过 {spec.max_lag_days} 天")
    return issues


def validate_all(data_dir=None, clk=None, now: datetime | None = None,
                 only_present: bool = False) -> dict[str, list[str]]:
    root = Path(data_dir or DATA)
    out: dict[str, list[str]] = {}
    for spec in PRODUCTS:
        if only_present and not (root / spec.file).exists():
            continue
        issues = validate(spec.key, data_dir=root, clk=clk, now=now)
        if issues:
            out[spec.key] = issues
    return out


def validate_step(step_key: str, data_dir=None) -> list[str]:
    """只做结构校验（不依赖日历/网络）；供 run_steps 成功后调用。"""
    out = []
    for spec in PRODUCTS:
        if spec.step != step_key:
            continue
        try:
            issues = validate(spec.key, data_dir=data_dir)
        except Exception as e:  # noqa: BLE001
            issues = [f"校验异常：{type(e).__name__}: {e}"]
        out.extend(f"{spec.key}: {x}" for x in issues)
    return out
