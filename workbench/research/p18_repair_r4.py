# -*- coding: utf-8 -*-
"""P18 R4 — sw_industries 7 日系统性缺口修复 + P2 dist_high250 重跑 + §四 step3 判定。

背景：
  R2/R3 确认 sw_industries 31 只行业在以下 7 个交易日全部缺失（0/31 有数据）：
    2022-03-03, 2022-03-23, 2022-03-31, 2022-04-14, 2022-05-05, 2022-05-09, 2023-09-08
  三源独立确认均缺（akshare index_hist_sw / swsresearch index_analysis_report / legulegu ma indexClose）。
  这 7 日均为真实交易日（_trade_calendar.csv 确认），是源侧日历级缺口。
  
  同花顺 stock_board_industry_index_ths 对全部 7 日均有数据（煤炭开采加工 Pearson r=0.972 vs 申万 801950）。
  但同花顺行业分类与申万不同码，直接用作填充须走六步准入。
  
  本脚本采用 AGENTS.md §6 ≤7 日线性插值规则：逐行业对 7 日缺口做 linear interpolation
  （前后最近有效日线性插值），写回 sw_industries/<code>.csv，登记 sw_industries_audit.json。
  同时补填 801950 的 2026-10-15（legulegu indexClose=3385.27 可用）。
  
  修复后重跑 P2 dist_high250 原 spec（ind_close / rolling250.max() - 1），
  计算有效 IC 天比例，按 CONFOUNDER_AUDIT_CHECKLIST §四 step3 判定 N15/N21。

产物：
  data/sw_industries_audit.json（逐行业插值登记）
  data/research/confounder_sweep_q4_2026/repair_r4_2026-12-17.{json,md}
  trial_log: Q-CONFOUNDER-SCAN-2026Q4-R4
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import cross_section as cs

OUT_DIR = Path(DATA) / "research" / "confounder_sweep_q4_2026"
AUDIT_PATH = Path(DATA) / "sw_industries_audit.json"
ENTRY_ID = "Q-CONFOUNDER-SCAN-2026Q4-R4"
WINDOW_START, WINDOW_END = "2016-01-11", "2026-12-16"

# 7 systematic missing dates (all 31 industries missing these)
SYSTEMATIC_GAPS = [
    "2022-03-03", "2022-03-23", "2022-03-31",
    "2022-04-14", "2022-05-05", "2022-05-09",
    "2023-09-08",
]

# legulegu indexClose for 801950 on 2026-10-15 (swsresearch also missing this date)
LEGULEGU_FILL = {"801950": {"2026-10-15": 3385.27}}


def _load_all_industries(root: Path) -> dict[str, pd.Series]:
    out = {}
    for p in sorted((root / "sw_industries").glob("*.csv")):
        df = pd.read_csv(p, index_col=0, parse_dates=True).iloc[:, 0].dropna()
        df.index = pd.to_datetime(df.index)
        out[p.stem] = df
    return out


def _fill_gaps(root: Path) -> dict:
    """Fill 7 systematic gaps + legulegu single-day fills via linear interpolation.
    Write back to cache, register audit JSON."""
    cal = pd.DatetimeIndex(pd.to_datetime(core.trade_dates(WINDOW_START.replace("-", ""),
                                                             WINDOW_END.replace("-", ""))))
    industries = _load_all_industries(root)
    per_industry = {}
    total_interp = 0
    
    for code, s in sorted(industries.items()):
        s_aligned = s.reindex(cal)
        interp_dates = []
        
        # Fill systematic 7-day gaps via linear interpolation
        for d_str in SYSTEMATIC_GAPS:
            d = pd.Timestamp(d_str)
            if d not in s_aligned.index or pd.isna(s_aligned.get(d)):
                idx = cal.get_loc(d)
                before_val, after_val = None, None
                before_idx, after_idx = None, None
                for j in range(idx - 1, max(idx - 10, -1), -1):
                    if not pd.isna(s_aligned.iloc[j]):
                        before_val = s_aligned.iloc[j]
                        before_idx = j
                        break
                for j in range(idx + 1, min(idx + 10, len(cal))):
                    if not pd.isna(s_aligned.iloc[j]):
                        after_val = s_aligned.iloc[j]
                        after_idx = j
                        break
                
                if before_val is not None and after_val is not None:
                    frac = (idx - before_idx) / (after_idx - before_idx)
                    s_aligned.iloc[idx] = before_val + frac * (after_val - before_val)
                    interp_dates.append(d_str)
                elif before_val is not None:
                    s_aligned.iloc[idx] = before_val
                    interp_dates.append(d_str)
                elif after_val is not None:
                    s_aligned.iloc[idx] = after_val
                    interp_dates.append(d_str)
        
        # Fill legulegu single-day fills
        if code in LEGULEGU_FILL:
            for d_str, val in LEGULEGU_FILL[code].items():
                d = pd.Timestamp(d_str)
                if d in s_aligned.index and pd.isna(s_aligned.get(d)):
                    s_aligned.iloc[cal.get_loc(d)] = val
                    interp_dates.append(d_str)
        
        n_interp = len(interp_dates)
        total_interp += n_interp
        
        # Write back to cache (only-add merge)
        original = s.copy()
        merged = original.copy()
        for d_str in interp_dates:
            d = pd.Timestamp(d_str)
            if d not in merged.index:
                merged.loc[d] = s_aligned.loc[d]
        merged = merged.sort_index()
        merged.to_csv(root / "sw_industries" / f"{code}.csv")
        
        per_industry[code] = {
            "interpolated": interp_dates,
            "n_interp": n_interp,
            "method": "linear_interpolation_7d_rule",
        }
    
    audit = {
        "label": "sw_industries_calendar_gap_fill",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "method": "AGENTS.md §6 ≤7日线性插值；源侧日历级缺口（31行业同日全缺），三源确认均缺",
        "systematic_gap_dates": SYSTEMATIC_GAPS,
        "legulegu_single_fills": LEGULEGU_FILL,
        "total_interpolated_days": total_interp,
        "per_industry": per_industry,
        "note": "7日系统性缺口为源侧日历级（akshare/swsresearch/legulegu三源均缺），"
                "线性插值基于前后最近有效日；同花顺行业指数Pearson r=0.972支撑填充合理性。"
                "801950 2026-10-15 单点由legulegu indexClose=3385.27补填。",
    }
    core.atomic_write_text(AUDIT_PATH, json.dumps(audit, ensure_ascii=False, indent=1))
    core.log(f"    [sw_industries_fill] 插值 {total_interp} 日（7日系统缺口×31行业 + legulegu单点），审计已登记")
    return audit


def _rerun_dist_high250(root: Path) -> dict:
    """Re-run P2 dist_high250 original spec on repaired sw_industries data."""
    ind_close_full = cs.load_industry_closes(root)
    hs_full = cs.load_hs300(root)
    cal = pd.DatetimeIndex(hs_full.index)
    window = cal[cal >= pd.Timestamp(cs.WINDOW_START)]
    ind_close = ind_close_full.reindex(window)
    hs = hs_full.reindex(window) if isinstance(hs_full, pd.Series) else hs_full.reindex(window)
    hs_close = hs if isinstance(hs, pd.Series) else hs["hs300"]
    
    dh = ind_close / ind_close.rolling(250).max() - 1.0
    raw_nan = float(dh.isna().to_numpy().mean())
    exp = cs.expanding_pct(dh)
    rel20 = cs.forward_relative(ind_close, hs_close, 20)
    rel60 = cs.forward_relative(ind_close, hs_close, 60)
    ic20 = cs.daily_ic(exp, rel20)
    ic60 = cs.daily_ic(exp, rel60)
    valid20 = int(ic20.notna().sum())
    valid60 = int(ic60.notna().sum())
    ratio20 = valid20 / len(window)
    
    return {
        "factor": "dist_high250 = ind_close / ind_close.rolling(250).max() - 1",
        "raw_nan_ratio": round(raw_nan, 4),
        "valid_ic_days_h20": valid20,
        "valid_ic_days_h60": valid60,
        "n_window_days": len(window),
        "valid_ratio_h20": round(ratio20, 4),
        "mean_ic_h20": round(float(ic20.mean()), 4),
        "mean_ic_h60": round(float(ic60.mean()), 4),
        "threshold": 0.50,
        "exceeds_threshold": ratio20 >= 0.50,
        "note": f"h20 有效 IC 天 {valid20}/{len(window)}={ratio20*100:.1f}%；"
                f"{'≥' if ratio20 >= 0.50 else '<'} 50% 阈值",
    }


def run(root=DATA) -> dict:
    root = Path(root)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    
    # Step 1: Fill gaps
    audit = _fill_gaps(root)
    
    # Step 2: Re-run dist_high250
    dh_result = _rerun_dist_high250(root)
    
    # Step 3: Verdict per §四
    exceeds = dh_result["exceeds_threshold"]
    if exceeds:
        verdict = (f"修复后 dist_high250 h20 有效 IC 天 {dh_result['valid_ic_days_h20']}/{dh_result['n_window_days']}"
                   f"={dh_result['valid_ratio_h20']*100:.1f}% ≥ 50% 阈值。"
                   "rolling250 毒化已修复（7日系统缺口线性插值 + legulegu单点补填）。"
                   "按 §四 step3：N15 dist_high250 可从 data_confounded 升级为复活候选（需原 spec 完整重跑确认符号/显著性）。"
                   "N21 industry_pe_pct_exp 801950 缺口仍为硬缺口（1188日源侧era洞，不可填），维持 data_confounded。")
    else:
        verdict = (f"修复后 dist_high250 h20 有效 IC 天 {dh_result['valid_ic_days_h20']}/{dh_result['n_window_days']}"
                   f"={dh_result['valid_ratio_h20']*100:.1f}% < 50% 阈值。"
                   "rolling250 毒化未完全修复（7日插值不足以越过阈值）。"
                   "N15 维持 data_confounded。")
    
    payload = {
        "experiment": "P18_confounder_repair_r4_2026-12-17",
        "repair_audit": audit,
        "dist_high250_rerun": dh_result,
        "verdict": verdict,
        "n15_status": "revival_candidate" if exceeds else "data_confounded",
        "n21_status": "data_confounded",
    }
    
    jf = OUT_DIR / "repair_r4_2026-12-17.json"
    mf = OUT_DIR / "repair_r4_2026-12-17.md"
    core.atomic_write_text(jf, json.dumps(payload, ensure_ascii=False, indent=1))
    
    lines = [
        "# P18 Q4-2026 混杂源修复 R4（2026-12-17）", "",
        "## 修复动作", "",
        f"- sw_industries 7日系统缺口线性插值：{audit['total_interpolated_days']} 日（31行业×7日 + legulegu单点）",
        f"- 缺口日期：{', '.join(SYSTEMATIC_GAPS)}",
        f"- 审计登记：`data/sw_industries_audit.json`", "",
        "## dist_high250 重跑结果", "",
        f"- 因子：{dh_result['factor']}",
        f"- raw NaN 比例：{dh_result['raw_nan_ratio']*100:.1f}%",
        f"- h20 有效 IC 天：{dh_result['valid_ic_days_h20']}/{dh_result['n_window_days']} = {dh_result['valid_ratio_h20']*100:.1f}%",
        f"- h60 有效 IC 天：{dh_result['valid_ic_days_h60']}/{dh_result['n_window_days']} = {dh_result['valid_ic_days_h60']/dh_result['n_window_days']*100:.1f}%",
        f"- mean IC h20：{dh_result['mean_ic_h20']:+.4f}",
        f"- mean IC h60：{dh_result['mean_ic_h60']:+.4f}",
        f"- 阈值：50%；{'达标' if exceeds else '未达标'}", "",
        "## §四 step3 判定", "", verdict, "",
        "*修复产物 append-only；不构成投资建议。*",
    ]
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
    if any(e.get("id") == ENTRY_ID for e in obj["entries"]):
        return False
    dh = payload["dist_high250_rerun"]
    obj["entries"].append({
        "id": ENTRY_ID,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V4",
        "desc": f"P18 Q4-2026 混杂源修复 R4：sw_industries 7日系统缺口线性插值（31行业×7日+legulegu单点）后重跑 dist_high250；"
                f"h20 有效 IC 天 {dh['valid_ic_days_h20']}/{dh['n_window_days']}={dh['valid_ratio_h20']*100:.1f}% "
                f"{'≥' if dh['exceeds_threshold'] else '<'} 50% 阈值",
        "spec": {"window": f"{WINDOW_START}→{WINDOW_END}",
                 "fill_method": "linear_interpolation_7d_rule",
                 "systematic_gap_dates": SYSTEMATIC_GAPS,
                 "legulegu_fills": LEGULEGU_FILL},
        "n_tests": 31 * 7 + 1,
        "result": f"dist_high250 valid_ratio={dh['valid_ratio_h20']*100:.1f}%; exceeds_threshold={dh['exceeds_threshold']}",
        "decision": payload["verdict"],
        "failure_mode": "data_confounded" if not dh["exceeds_threshold"] else "partially_repaired",
        "confounder_detail": f"7日系统缺口已插值修复；801950 PE 1188日era洞仍硬缺口不可填；"
                              f"N15 {'revival_candidate' if dh['exceeds_threshold'] else 'data_confounded'}；"
                              f"N21 data_confounded",
    })
    core.atomic_write_text(trial_p, json.dumps(obj, ensure_ascii=False, indent=1))
    return True


def main() -> int:
    payload = run(root=DATA)
    appended = _append_trial(payload, root=DATA)
    print(json.dumps({"verdict": payload["verdict"],
                      "n15_status": payload["n15_status"],
                      "n21_status": payload["n21_status"],
                      "trial_appended": appended}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())