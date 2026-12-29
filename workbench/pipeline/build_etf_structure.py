# -*- coding: utf-8 -*-
"""36 只宽基 ETF 份额结构（从每日复盘第 8 节拆出，结构层常驻 etf.html）。

运行：python -m workbench.pipeline.build_etf_structure [--date YYYYMMDD]

口径：复用 workbench.review.sections.etf_share.build（同一份已落盘份额宽表
data/etf_share_wide.csv + 季末锚点 + 审计，零网络、零新序列）。只取结构性
内容：指数分组份额走势（周频抽样、各组独立不堆叠）、近 21 日净买卖合计、
指数分组同口径留存比、逐只留存比、数据血缘；每日复盘只保留 lines 叙述结论。

产物：data/etf_structure.js（window.ETF_STRUCTURE）+ data/etf_structure.json
（纯 JSON 镜像，供 workbench.products 契约校验）。as_of 默认宽表最新日期。
"""
from __future__ import annotations

import argparse
import csv
import json
from types import SimpleNamespace

import pandas as pd

from workbench.paths import DATA
from workbench.review import sources
from workbench.review.sections import etf_share


def _latest_wide_date() -> str | None:
    """宽表 data/etf_share_wide.csv 的最大日期（YYYYMMDD）。"""
    p = DATA / "etf_share_wide.csv"
    if not p.exists():
        return None
    best = None
    with p.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            d = str(row.get("date") or "").replace("-", "")[:8]
            if len(d) == 8 and d.isdigit() and (best is None or d > best):
                best = d
    return best


def build(date: str | None = None) -> dict:
    target = date or _latest_wide_date()
    if not target or len(target) != 8 or not target.isdigit():
        raise ValueError(f"无法确定目标日期：{target!r}")
    as_of = pd.Timestamp(target)
    loaded = sources.load_etf_share(as_of)
    errors: list[str] = []
    ctx = SimpleNamespace(
        raw={"_etf_share": loaded},
        date=as_of.date().isoformat(),
        note_error=lambda key, exc: errors.append(f"{key}: {type(exc).__name__}: {exc}"),
    )
    sec = etf_share.build(ctx)
    # flow.days 的 date 是 Timestamp（复盘层序列化时转字符串，这里先归一）
    for day in (sec.get("flow") or {}).get("days") or []:
        if "date" in day:
            day["date"] = pd.Timestamp(day["date"]).strftime("%Y-%m-%d")
    payload = {
        "meta": {
            "date": sec.get("as_of") or as_of.date().isoformat(),
            "unit": sec.get("unit"),
            "method": sec.get("method"),
            "disclaimer": sec.get("disclaimer"),
            "errors": errors,
        },
        "lineage": sec.get("lineage") or {},
        "stack": sec.get("stack") or [],
        "flow": sec.get("flow") or {"days": [], "total_yi": 0.0, "n_pos": 0},
        "index_total": sec.get("index_total") or {},
        "fund_retention": sec.get("fund_retention") or [],
    }
    return payload


def main() -> int:
    ap = argparse.ArgumentParser(description="构建宽基 ETF 份额结构 data/etf_structure.js")
    ap.add_argument("--date", default=None, help="目标日期 YYYYMMDD（默认宽表最新日）")
    args = ap.parse_args()
    payload = build(args.date)
    (DATA / "etf_structure.js").write_text(
        "window.ETF_STRUCTURE=" + json.dumps(payload, ensure_ascii=False) + ";\n",
        encoding="utf-8")
    (DATA / "etf_structure.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[etf_structure] {payload['meta']['date']} "
          f"stack={len(payload['stack'])} flow_days={len(payload['flow'].get('days') or [])} "
          f"funds={len(payload['fund_retention'])} -> {DATA / 'etf_structure.js'}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
