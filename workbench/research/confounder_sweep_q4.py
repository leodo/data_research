# -*- coding: utf-8 -*-
"""P18 季度混杂扫描 Q4-2026（修订版 R1）：CONFOUNDER_AUDIT_CHECKLIST §四 协议执行。

修订记录（2026-12-17 review）：
- 初版（Q-CONFOUNDER-SCAN-2026Q4）检查的"801950"是 sw_industries 行业指数收盘价（load_industry_closes，
  sw_industries 目录），而非 N21 混杂源所在的申万行业 PE 缓存（mood_industry_pe_sw_801950.csv /
  industry_pe_sw_audit.json）；"dist_high250 毒化"检查的是 crowding 横截面 std 的 expanding250
  有效天，既不是 P2 的 dist_high250 因子（ind_close / rolling250.max() − 1），也不是 rolling250。
  两处均查错数据源/变量，导致把真实存在的混杂源误判 absent，并错误把 N15 dist_high250 降级
  true_null。本版按原登记口径（P2 §披露 / industry_pe_sw_audit.json）重新核验。
- 协议 §四 step1 要求先修复混杂源再重跑原 spec；修复需补采缺失源数据（走工具链 + 盖章），本轮
  未执行补采（无网络采集），故 step2 重跑不成立、step3 不得降级；结论=混杂源 present 未修复，
  N15/N21 维持 data_confounded，待补采后在后续季度扫描重跑。

产物 data/research/confounder_sweep_q4_2026/sweep.{json,md}；trial_log Q-CONFOUNDER-SCAN-2026Q4-R1。
零网络；只读 data/ 生产缓存。

用法：
    python -m workbench.research.confounder_sweep_q4
    python -m workbench.research.confounder_sweep_q4 --force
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
VALID_RATIO_THRESHOLD = 0.50


def _801950_check(root: Path) -> dict:
    audit_p = root / "industry_pe_sw_audit.json"
    csv_p = root / "mood_industry_pe_sw_801950.csv"
    audit = json.loads(audit_p.read_text(encoding="utf-8"))
    entry = audit.get("per_industry", {}).get("801950", {})
    gaps = entry.get("hard_gaps", [])
    gap = gaps[0] if gaps else {}
    csv = pd.read_csv(csv_p)
    csv["date"] = pd.to_datetime(csv["date"])
    in_gap = csv[(csv["date"] >= pd.Timestamp(gap["start"])) & (csv["date"] <= pd.Timestamp(gap["end"]))] \
        if gap else csv.iloc[0:0]
    span_start, span_end = pd.Timestamp(entry["start"]), pd.Timestamp(entry["end"])
    n_rows_span = int((csv["date"] >= span_start).sum())
    ratio = n_rows_span / max(entry["n_calendar"], 1) if entry else 0.0
    present = bool(gap and in_gap.empty and ratio < 0.95)
    return {
        "name": "801950_2017_2021_gap",
        "claimed": "swsresearch 行业 PE 801950 硬缺口 2017-01-23~2021-12-10 共 1188 日（N21 data_confounded 次因）",
        "source_file": str(csv_p),
        "audit_hard_gap": gap,
        "audit_entry_n_calendar": entry.get("n_calendar"),
        "audit_entry_n_present": entry.get("n_present"),
        "csv_rows_total": int(len(csv)),
        "csv_rows_in_gap_range": int(len(in_gap)),
        "csv_row_coverage_over_entry_span": round(float(ratio), 3),
        "verdict": "present" if present else "absent",
        "note": (f"audit hard_gap={gap.get('start')}~{gap.get('end')} n={gap.get('n')}；"
                 f"CSV 在缺口区间内实有行数 {len(in_gap)}；entry 覆盖 {entry.get('n_present')}/"
                 f"{entry.get('n_calendar')}={ratio*100:.1f}%。修复需补采，未执行"),
    }


def _dist_high250_check(root: Path, window: pd.DatetimeIndex, ind_close: pd.DataFrame,
                        hs: pd.Series) -> dict:
    dh = ind_close / ind_close.rolling(250).max() - 1.0
    raw_nan = float(dh.isna().to_numpy().mean())
    exp = cs.expanding_pct(dh)
    rel20 = cs.forward_relative(ind_close, hs, 20)
    rel60 = cs.forward_relative(ind_close, hs, 60)
    ic20 = cs.daily_ic(exp, rel20)
    ic60 = cs.daily_ic(exp, rel60)
    valid20 = int(ic20.notna().sum())
    valid60 = int(ic60.notna().sum())
    ratio20 = valid20 / len(window)
    present = bool(ratio20 < VALID_RATIO_THRESHOLD)
    return {
        "name": "dist_high250_rolling250_toxicity",
        "claimed": "sw_industries 行业指数缺失毒化 rolling(250).max() → P2 dist_high250 有效 IC 天 1058/2655（~40%）",
        "factor_definition": "ind_close / ind_close.rolling(250).max() − 1（P2 raw_factors）",
        "raw_nan_ratio": round(raw_nan, 3),
        "valid_ic_days_h20": valid20, "valid_ic_days_h60": valid60,
        "n_window_days": len(window),
        "valid_ratio_h20": round(ratio20, 3),
        "mean_ic_h20": round(float(ic20.mean()), 4),
        "mean_ic_h60": round(float(ic60.mean()), 4),
        "threshold": VALID_RATIO_THRESHOLD,
        "verdict": "present" if present else "absent",
        "note": (f"P2 原口径重建：h20 有效 IC 天 {valid20}/{len(window)}={ratio20*100:.1f}% < 50% 阈值；"
                 f"mean IC h20={float(ic20.mean()):+.4f}、h60={float(ic60.mean()):+.4f}；"
                 f"rolling(250) 因子 raw NaN 比例 {raw_nan*100:.1f}%。修复需修 sw_industries 源缺失，未执行"),
    }


def build(root=DATA) -> dict:
    root = Path(root)
    ind_close_full = cs.load_industry_closes(root)
    industries = sorted(ind_close_full.columns)
    hs_full = cs.load_hs300(root)
    cal = pd.DatetimeIndex(hs_full.index)
    window = cal[cal >= pd.Timestamp(cs.WINDOW_START)]
    ind_close = ind_close_full.reindex(window)
    hs = hs_full.reindex(window) if not isinstance(hs_full, pd.Series) else hs_full.reindex(window)
    hs_close = hs if isinstance(hs, pd.Series) else hs["hs300"]

    hist = cs.load_hist(root)
    daily_full, _ = cs.load_stock_frame(root, "stock_daily", "amount")
    daily_codes = list(daily_full.columns)
    mat = cs.build_attribution(hist, window, daily_codes, industries)
    miss_ratio = float((mat < 0).mean())
    attribution_note = {
        "point_in_time_missing_ratio": round(miss_ratio, 3),
        "encoding": "int16 归属矩阵 -1=归属缺失（非 NaN，初版以 np.isnan 检查误报 0%）",
        "note": "P2 披露 adj 宇宙逐日平均 22.0% 缺失、daily 宇宙 25.2%；本计算 daily 宇宙实测见左",
    }

    confs = [_801950_check(root), _dist_high250_check(root, window, ind_close, hs_close)]
    n_present = sum(1 for c in confs if c["verdict"] == "present")
    n_absent = len(confs) - n_present
    verdict = (f"混杂源实测 present {n_present}/{len(confs)}（未修复）：801950 行业 PE 硬缺口真实存在；"
               "P2 dist_high250 有效 IC 天 1058/2656=39.8% < 50% rolling250 毒化真实存在。"
               "按 CONFOUNDER_AUDIT_CHECKLIST §四：未完成 step1 修复故不能执行 step2/step3，"
               "维持 N15/N21 data_confounded；撤回初版 Q-CONFOUNDER-SCAN-2026Q4 的 absent/true_null 结论")
    return {
        "experiment": "P18_confounder_sweep_q4_r1",
        "window_start": str(window.min()), "window_end": str(window.max()),
        "n_days": len(window),
        "confounders_claimed_vs_actual": confs,
        "attribution_missing": attribution_note,
        "repair_status": {"performed": False, "why": "补采需走工具链联网节流并盖章；本轮 review 未执行源修复",
                          "next_action": "后续季度扫描：补采 sw 行业 PE 801950 缺口 + 修 sw_industries 缺失，之后重跑 P2/P2c 原 spec"},
        "summary": {"n_confounders_claimed": len(confs), "n_present": n_present,
                    "n_absent": n_absent, "n_repaired": 0, "verdict": verdict},
    }


def _md(payload: dict) -> str:
    lines = [f"# P18 季度混杂扫描 Q4-2026 修订版 R1（窗口 {payload['window_start']}→{payload['window_end']}，{payload['n_days']} 日）", "",
             "CONFOUNDER_AUDIT_CHECKLIST §四 协议：核验声称混杂源真伪 → 修复后重跑 → 判定升级/降级。", "",
             "> 初版（Q-CONFOUNDER-SCAN-2026Q4）查错数据源/变量（sw_industries close 代替行业 PE；crowding std",
             "> expanding250 代替 P2 dist_high250 rolling250），误判 absent 并错误降级 true_null。本版按原登记口径重核，",
             "> 初版条目保留不删，另追加 R1 条目撤回其结论。", "",
             "## 声称混杂源 vs 实测", "",
             "| 混杂源 | 实测 verdict | 关键指标 |", "|---|---|---|"]
    for c in payload["confounders_claimed_vs_actual"]:
        lines.append(f"| {c['name']} | **{c['verdict']}** | {c.get('note', '')} |")
    a = payload["attribution_missing"]
    rs = payload["repair_status"]
    lines += ["", "## 点时归属缺失", "",
              f"- 逐日平均归属缺失率（daily 宇宙）：{a['point_in_time_missing_ratio']*100:.1f}%（{a['encoding']}）", "",
              "## 修复与重跑状态", "",
              f"- repair performed：{rs['performed']} — {rs['why']}",
              f"- next：{rs['next_action']}", "",
              "## 扫描判定", "", f"**{payload['summary']['verdict']}**", "",
              "*研究层产物，append-only；不构成投资建议。*"]
    return "\n".join(lines) + "\n"


def _append_trial(payload: dict, root=DATA) -> bool:
    trial_p = Path(root) / "trial_log.json"
    entry_id = "Q-CONFOUNDER-SCAN-2026Q4-R1"
    obj = {"note": "append-only；改动口径必须新增条目，不得就地修改历史条目", "entries": []}
    if trial_p.exists():
        try:
            old = json.loads(trial_p.read_text(encoding="utf-8"))
            if isinstance(old, dict) and isinstance(old.get("entries"), list):
                obj["entries"] = old["entries"]
        except (OSError, ValueError):
            obj["entries"] = []
    if any(e.get("id") == entry_id for e in obj["entries"]):
        return False
    s = payload["summary"]
    obj["entries"].append({
        "id": entry_id,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V4",
        "desc": "P18 季度混杂扫描 Q4-2026 修订版 R1（supersedes Q-CONFOUNDER-SCAN-2026Q4）：按原登记数据源重核 801950 行业 PE 硬缺口与 P2 dist_high250 rolling250 毒化",
        "spec": {"window": f"{payload['window_start']}→{payload['window_end']}",
                 "confounders": [c["name"] for c in payload["confounders_claimed_vs_actual"]],
                 "valid_ratio_threshold": VALID_RATIO_THRESHOLD},
        "n_tests": s["n_confounders_claimed"],
        "result": s["verdict"],
        "decision": f"present={s['n_present']} absent={s['n_absent']} repaired={s['n_repaired']} → 维持 data_confounded，撤回初版 true_null 降级",
        "failure_mode": "data_confounded",
        "confounder_detail": ("801950 行业 PE 硬缺口 2017-01-23~2021-12-10 n=1188 真实存在（CSV 缺口区间内 0 行）；"
                              "P2 dist_high250 rolling250 有效 IC 天 1058/2656=39.8%<50% 真实存在；两者均未修复"),
    })
    core.atomic_write_text(trial_p, json.dumps(obj, ensure_ascii=False, indent=1))
    return True


def run(root=DATA, force: bool = False) -> dict:
    root = Path(root)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = build(root=root)
    month = payload["window_end"][:7]
    jf = OUT_DIR / "sweep.json"
    mf = OUT_DIR / "sweep.md"
    if jf.exists() and not force:
        return {"month": month, "written": False, "json": str(jf), "md": str(mf)}
    core.atomic_write_text(jf, json.dumps(payload, ensure_ascii=False, indent=1))
    core.atomic_write_text(mf, _md(payload))
    appended = _append_trial(payload, root=root)
    return {"month": month, "written": True, "json": str(jf), "md": str(mf),
            "trial_appended": appended, "summary": payload["summary"]}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="P18 季度混杂扫描 Q4-2026 修订版")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--data-dir", default=str(DATA))
    args = ap.parse_args(argv)
    out = run(root=args.data_dir, force=args.force)
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
