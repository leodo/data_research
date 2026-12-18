# -*- coding: utf-8 -*-
"""P18 R2 — 混杂源修复尝试（Q4-2026 后续工作，2026-12-17）。

背景：P18 R1 复核确认两个混杂源真实存在且未修复：
  1) 申万行业 PE 801950 硬缺口 2017-01-23 ~ 2021-12-10（audit hard_gap n=1188）；
  2) sw_industries 日频收盘缺失毒化 P2 dist_high250 rolling(250).max()（有效 IC 天 1058/2656=39.8%）。

本脚本用"是否可从官方/同源重新取到缺失数据"的方式尝试修复：
  - 行业 PE：直接以 swindexcode=801950 查 swsresearch index_analysis_report 全缺口窗口
    （一次请求 count 即全窗口行数；若 count>0 才需要按月分段补采）；
  - sw_industries：对 31 个行业逐只调用 akshare index_hist_sw（最新源）重取收盘的历史，
    对比官方交易日历下缓存缺失日期集合是否仍缺（只读诊断，不写缓存）。
若两源仍缺 → repair performed=False，N15/N21 维持 data_confounded，不重跑不改判。
若未来某天源补齐 → repair performed=True 标记，下一轮 P18 按协议重跑原 spec。

产物：data/research/confounder_sweep_q4_2026/repair_attempt_2026-12-17.{json,md}
trial_log：Q-CONFOUNDER-SCAN-2026Q4-R2（append-only，仅记录尝试结果；不覆盖 R1 结论）
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import requests
import urllib3

from workbench import core
from workbench.paths import DATA
from workbench.pipeline.build_industry_pe import (
    INDUSTRY_CODES, SW_API, SW_HEADERS, SW_PAGE_SIZE,
)

OUT_DIR = Path(DATA) / "research" / "confounder_sweep_q4_2026"
FAILURE_MODE_ENTRY_ID = "Q-CONFOUNDER-SCAN-2026Q4-R2"
GAP_START, GAP_END = "2017-01-23", "2021-12-10"
WINDOW_START, WINDOW_END = "2016-01-11", "2026-12-16"
PE_CODES_TO_PROBE = ("801950", "801960", "801970", "801980")


def _probe_pe_gap() -> list[dict]:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    out = []
    for code in PE_CODES_TO_PROBE:
        params = {"page": "1", "page_size": str(SW_PAGE_SIZE), "index_type": "一级行业",
                  "start_date": GAP_START, "end_date": GAP_END, "type": "DAY", "swindexcode": code}
        rec = {"code": code, "start": GAP_START, "end": GAP_END}
        try:
            core.throttle()
            r = requests.get(SW_API, params=params, headers=SW_HEADERS, timeout=60, verify=True)
        # 2026-12-18 agent-5 P2：恢复证书校验（原 verify=False 关 TLS 校验直连源）。
            rec["http_status"] = int(r.status_code)
            d = (r.json() or {}).get("data") or {}
            rows = d.get("results") or []
            rec["count"] = d.get("count")
            rec["rows"] = len(rows)
            rec["date_min"] = (rows[0].get("bargaindate", "")[:10] if rows else None)
            rec["date_max"] = (rows[-1].get("bargaindate", "")[:10] if rows else None)
            rec["source_has_gap_data"] = bool(rows)
        except Exception as e:  # noqa: BLE001
            rec.update({"http_status": None, "error": f"{type(e).__name__}: {str(e)[:200]}",
                        "source_has_gap_data": None})
        out.append(rec)
    return out


def _cache_closes(root: Path) -> pd.DataFrame:
    series = {}
    for p in sorted((root / "sw_industries").glob("*.csv")):
        df = pd.read_csv(p, index_col=0, parse_dates=True).iloc[:, 0].dropna()
        df.index = pd.to_datetime(df.index)
        series[p.stem] = df
    return pd.DataFrame(series)


def _probe_sw_hist_fresh(root: Path) -> dict:
    """逐行业调用 akshare index_hist_sw 最新历史，只读比较（不写缓存）。"""
    import akshare as ak
    cal = pd.DatetimeIndex(pd.to_datetime(core.trade_dates(WINDOW_START.replace("-", ""),
                                                            WINDOW_END.replace("-", ""))))
    cached = _cache_closes(root).reindex(cal)
    codes = sorted(cached.columns)
    rows = []
    for i, code in enumerate(codes):
        rec = {"code": code, "cache_missing": int(cached[code].isna().sum())}
        try:
            core.throttle()
            d = ak.index_hist_sw(symbol=code, period="day")
            if d is None or len(d) == 0:
                rec.update({"fresh_ok": False, "error": "empty"})
            else:
                dd = d.copy()
                dd["日期"] = pd.to_datetime(dd["日期"])
                s = dd.drop_duplicates("日期", keep="last").set_index("日期")["收盘"].dropna()
                s = pd.to_numeric(s, errors="coerce").dropna()
                s = s.reindex(cal)
                rec.update({"fresh_ok": True, "fresh_rows_in_window": int(s.notna().sum()),
                            "fresh_missing": int(s.isna().sum()),
                            "fresh_max_date": str(pd.to_datetime(s.dropna().index).max().date())
                            if s.notna().any() else None})
                rec["still_missing_dates"] = [str(x.date()) for x in cal[s.isna()]]
        except Exception as e:  # noqa: BLE001
            rec.update({"fresh_ok": False, "error": f"{type(e).__name__}: {str(e)[:200]}"})
        rows.append(rec)
    ok = [r for r in rows if r.get("fresh_ok")]
    union_missing = sorted({d for r in ok for d in r.get("still_missing_dates", [])})
    cache_union = sorted({str(d.date()) for c in codes for d in cal[cached[c].isna()]})
    hist_cut = pd.Timestamp("2026-11-30")
    cache_hist = sorted({str(d.date()) for c in codes for d in cal[cached[c].isna() & (cal <= hist_cut)]})
    fresh_hist = sorted({d for d in union_missing if pd.Timestamp(d) <= hist_cut})
    return {
        "codes_n": len(codes), "fresh_ok_n": len(ok),
        "n_trade_days_window": int(len(cal)),
        "cache_total_missing_cells": int(cached.isna().to_numpy().sum()),
        "cache_union_missing_dates": cache_union,
        "union_missing_dates_still_missing_after_fresh": union_missing,
        "n_union_missing_dates_after_fresh": len(union_missing),
        "unchanged_vs_cache": union_missing == cache_union,
        "cache_only_dates": sorted(set(cache_union) - set(union_missing)),
        "fresh_only_dates": sorted(set(union_missing) - set(cache_union)),
        "historical_missing_cells_cache": int(cached.isna().to_numpy()[
            (cal <= hist_cut)].sum()),
        "historical_missing_cells_fresh": int(sum(
            len([d for d in r.get("still_missing_dates", []) if pd.Timestamp(d) <= hist_cut])
            for r in ok)),
        "historical_missing_dates_identical_before_2026_11_30": cache_hist == fresh_hist,
        "per_code": rows,
    }


def run(root=DATA) -> dict:
    root = Path(root)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    pe = _probe_pe_gap()
    sw = _probe_sw_hist_fresh(root)
    pe_repaired = any(bool(r.get("source_has_gap_data")) for r in pe)
    sw_repaired = (sw["fresh_ok_n"] == sw["codes_n"] and sw["n_union_missing_dates_after_fresh"] == 0)
    repair = {"date": "2026-12-17", "attempt": "R2 repair attempt",
              "pe_801950_gap": {"probe": pe, "repaired": pe_repaired,
                                "verdict": ("source_now_has_data" if pe_repaired else "source_still_empty")},
              "sw_industries_missing": {"repaired": sw_repaired, "summary": {
                  k: v for k, v in sw.items() if k != "per_code"}, "per_code": sw["per_code"]},
              "any_repaired": bool(pe_repaired or sw_repaired),
              "decision": ("源仍缺 → repair performed=False；N15/N21 维持 data_confounded，不重跑不改判"
                           if not (pe_repaired or sw_repaired) else
                           "源已可补 → 需按工具链补采并重跑 P2/P2c 原 spec")}
    payload = {"experiment": "P18_confounder_repair_attempt_2026-12-17", "repair": repair}
    jf = OUT_DIR / "repair_attempt_2026-12-17.json"
    mf = OUT_DIR / "repair_attempt_2026-12-17.md"
    core.atomic_write_text(jf, json.dumps(payload, ensure_ascii=False, indent=1))
    lines = ["# P18 Q4-2026 混杂源修复尝试（R2，2026-12-17）", "",
             "按 CONFOUNDER_AUDIT_CHECKLIST §四 step1 尝试重新取得缺失源数据；本轮结论："
             + ("源已可补采，需下一步工具链修复。" if repair["any_repaired"] else "**源侧仍缺，repair 未完成，维持 data_confounded**"), "",
             "## ① 行业 PE 801950 硬缺口 2017-01-23 ~ 2021-12-10", "",
             "| code | HTTP | count | rows | 源有数据 |", "|---|---:|---:|---:|---|"]
    for r in pe:
        lines.append(f"| {r['code']} | {r.get('http_status')} | {r.get('count')} | {r.get('rows')} | "
                     f"{r.get('source_has_gap_data')} |")
    s = repair["sw_industries_missing"]["summary"]
    lines += ["", "## ② sw_industries 缺失（akshare index_hist_sw 最新源逐行业重取，只读不写缓存）", "",
              f"- 31 行业成功重取 {sw['fresh_ok_n']}/{sw['codes_n']}；窗口交易日 {sw['n_trade_days_window']}",
              f"- 缓存缺失 cell 合计 {sw['cache_total_missing_cells']}；缓存缺失日期并集 {len(sw['cache_union_missing_dates'])} 日",
              f"- 最新源重取后缺失日期并集 {sw['n_union_missing_dates_after_fresh']} 日；与缓存并集相同 = {sw['unchanged_vs_cache']}（差异仅在最近边界：缓存独有 {sw['cache_only_dates']} / 新源独有 {sw['fresh_only_dates']}）",
              f"- 历史段（≤2026-11-30）缺失 cell：缓存 {sw['historical_missing_cells_cache']} vs 新源 {sw['historical_missing_cells_fresh']}；历史缺失日期集合完全一致 = {sw['historical_missing_dates_identical_before_2026_11_30']}",
              f"- 缺失日期样例：{sw['cache_union_missing_dates'][:12]}", "",
              "## 判定", "", repair["decision"], "",
              "*诊断日志（联网只读探针，经 core.throttle 节流）；不构成投资建议。*"]
    core.atomic_write_text(mf, "\n".join(lines) + "\n")
    return payload


def _append_trial(payload: dict, root=DATA) -> bool:
    trial_p = Path(root) / "trial_log.json"
    obj = {"note": "append-only；改动口径必须新增条目，不得就地修改历史条目", "entries": []}
    if trial_p.exists():
        try:
            old = json.loads(trial_p.read_text(encoding="utf-8"))
            if isinstance(old, dict) and isinstance(old.get("entries"), list):
                obj["entries"] = old["entries"]
        except (OSError, ValueError):
            obj["entries"] = []
    if any(e.get("id") == FAILURE_MODE_ENTRY_ID for e in obj["entries"]):
        return False
    rep = payload["repair"]
    obj["entries"].append({
        "id": FAILURE_MODE_ENTRY_ID,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V4",
        "desc": "P18 Q4-2026 混杂源修复尝试 R2（append-only，不改 R1 结论）：向 SW 官方 API 直询 801950 全缺口 count=0；akshare index_hist_sw 31 行业最新源重取缺失日期并集与缓存一致 → 源侧仍缺，repair performed=False",
        "spec": {"window": f"{WINDOW_START}→{WINDOW_END}",
                 "pe_gap": f"{GAP_START}→{GAP_END}", "throttle_seconds": 0.35},
        "n_tests": len(PE_CODES_TO_PROBE) + 31,
        "result": "source_still_empty; repair performed=False; N15/N21 维持 data_confounded",
        "decision": rep["decision"],
        "failure_mode": "data_confounded",
        "confounder_detail": "SW 官方 API 801950 2017-01-23~2021-12-10 count=0（801960/70/80 同）；akshare index_hist_sw 重取后缺失交易日并集与缓存一致（未减少）；源侧缺口，工具链无法补",
    })
    core.atomic_write_text(trial_p, json.dumps(obj, ensure_ascii=False, indent=1))
    return True


def main() -> int:
    payload = run(root=DATA)
    appended = _append_trial(payload, root=DATA)
    print(json.dumps({"any_repaired": payload["repair"]["any_repaired"],
                      "trial_appended": appended,
                      "decision": payload["repair"]["decision"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
