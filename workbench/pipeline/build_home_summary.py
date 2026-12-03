# -*- coding: utf-8 -*-
"""首页摘要：只读四个页面产物，生成 <2KB 的 home_summary.js，避免首页拉 9MB 数据。"""
from __future__ import annotations

import json
from datetime import date as _date, datetime as _datetime

from workbench.core import DATA, log, write_json_js

# headline 质量门禁：低覆盖率或明显停更的指数不参与「最悲观指数」评选，
# 避免把降级/坏数据当成市场结论（2026-12-02 中证2000 5.93 事件）。
MIN_FG_COVERAGE = 0.80
MAX_FG_LAG_DAYS = 5


def _day(s):
    try:
        return _datetime.strptime(str(s)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _load(name: str) -> dict:
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except Exception as e:
        log(f"[home] 读取 {name} 失败：{type(e).__name__}")
        return {}


def build_summary() -> dict:
    idx = _load("index_data.json")
    mood = _load("mood_data.json")
    cb = _load("cb_data.json")
    fut = _load("futures_data.json")

    indices = idx.get("indices") or {}
    all_days = [d for d in (_day(v.get("date")) for v in indices.values()) if d]
    latest_day = max(all_days) if all_days else None
    worst = None
    bad_val = 0
    excluded = []
    for k, v in indices.items():
        cov = (v.get("latest_coverage") or {}).get("effective_weight")
        day = _day(v.get("date"))
        if cov is not None and float(cov) < MIN_FG_COVERAGE:
            excluded.append({"key": k, "reason": "low_coverage", "effective_weight": cov})
            continue
        if latest_day and day and (latest_day - day).days > MAX_FG_LAG_DAYS:
            excluded.append({"key": k, "reason": "stale", "date": v.get("date")})
            continue
        try:
            val = float(v.get("value"))
        except (TypeError, ValueError):
            bad_val += 1
            continue
        if worst is None or val < worst[1]:
            worst = (k, val)
    if bad_val:
        log(f"[home] {bad_val} 个指数缺少数值，已跳过")
    if excluded:
        log(f"[home] {len(excluded)} 个指数未通过 headline 质量门禁：{excluded}")
    fg_meta = idx.get("meta") or {}
    fg = {
        "n": len(indices),
        "unavailable": len(idx.get("unavailable") or []),
        "worst_name": (fg_meta.get(worst[0], {}) or {}).get("name") if worst else None,
        "worst_value": round(worst[1], 1) if worst else None,
        "worst_date": (indices.get(worst[0]) or {}).get("date") if worst else None,
        "excluded": excluded,
        "date": max((v.get("date") for v in indices.values() if v.get("date")), default=None),
    }
    comp = mood.get("composite") or {}
    mood_s = {
        "score": comp.get("score"),
        "n_panels": len(mood.get("panels") or {}),
        "date": mood.get("data_date"),
    }
    fs = fut.get("summary") or {}
    futures = {k: fs.get(k) for k in ("total_net", "total_net_chg", "citic_net")}
    futures["date"] = (fut.get("meta") or {}).get("data_date")
    cm = cb.get("market") or {}
    co = cm.get("own") or {}
    jsl = cm.get("jsl") or {}
    cb_s = {"count": co.get("count"), "mid_premium": jsl.get("mid_premium"),
            "dblow": jsl.get("dblow"), "date": (cb.get("meta") or {}).get("date")}
    dates = [x.get("date") for x in (fg, mood_s, futures, cb_s) if x.get("date")]
    return {"as_of": max(dates) if dates else None,
            "fg": fg, "mood": mood_s, "futures": futures, "cb": cb_s}


def main() -> int:
    obj = build_summary()
    n, m = write_json_js("home_summary", obj, "HOME_SUMMARY")
    log(f"[home] {obj.get('as_of')} 摘要 {n}B -> data/home_summary.json/.js")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
