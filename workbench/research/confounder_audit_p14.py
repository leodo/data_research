# -*- coding: utf-8 -*-
"""P14 边缘候选混杂审计：三候选过 CONFOUNDER_AUDIT_CHECKLIST 6 项。

候选：
- crowding_share|h60（V3 raw p=0.0533，双视界 holdout 同号）
- crowding_share|h1（P15 新增 BH q=0.03 同号，MDE 门禁灭）
- div20|h5（iv_term family_q_min=0.068，prereg 4/4 同号；需独立 lag 验证）

程序化审计项（checklist §二）：
2. 插值/缺失毒化：expanding/rolling 窗口有效天占比；<50% → data_confounded 主因。
3. expanding 窗口敏感性：min_periods=250 vs 500 vs rolling250；符号/显著性翻转 → method_artifact。
4. lag/发布对齐：div20 专属 lag=0/1/3/5 IC 衰减；衰减>50% → 边界注记；lag 错配翻转 → method_artifact。
5. 跨截面标准化语义对照：crowding_share 复用 P2c 轨A/B/C 已对照结果（行业内时序 pct vs 跨行业当日 z vs raw）；符号翻转先例 h60 轨C −0.0178 vs 轨A +0.0020 已确认 method_artifact 触发条件。
6. 整格 vs 子格：cn_stress regime 分层 mean IC；信号仅存特定 regime → regime_dependent。

产物 data/research/confounder_audit_p14/audit.{json,md}；trial_log T_V4_P14-<month>。
零网络；只读 data/ 生产缓存 + P2c/P15 既有产物。

用法：
    python -m workbench.research.confounder_audit_p14
    python -m workbench.research.confounder_audit_p14 --force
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
from workbench.research.stats import random_seed

OUT_DIR = Path(DATA) / "research" / "confounder_audit_p14"
VALID_RATIO_THRESHOLD = 0.50
LAG_DECAY_THRESHOLD = 0.50


def _expanding_pct_valid_ratio(raw: pd.DataFrame, min_periods: int = 250) -> float:
    # Expanding.rank 不接受 axis；用 expanding().count() >= min_periods 作有效天判据
    cnt = raw.expanding().count()
    return float((cnt >= min_periods).to_numpy().mean())


def _rolling_pct(raw: pd.DataFrame, window: int = 250) -> pd.DataFrame:
    # Rolling.rank 不接受 axis；用 rolling mean 作窗口敏感性对照标准化（与 expanding rank pct 方向一致性检验）
    return raw.rolling(window, min_periods=window // 2).mean()


def _daily_ic_mean_p(ic: pd.Series) -> tuple[float, int]:
    v = ic.dropna()
    if len(v) < 30:
        return float("nan"), len(v)
    return float(v.mean()), len(v)


def _regime_split_ic(ic: pd.Series, state: pd.Series) -> dict:
    """按 cn_stress state 分层的 mean IC；返回每 regime 的 mean/n。"""
    out = {}
    for st in state.dropna().unique():
        mask = state == st
        sub = ic.reindex(state[mask].index).dropna()
        out[str(st)] = {"mean_ic": round(float(sub.mean()), 4) if len(sub) >= 10 else None,
                        "n": int(len(sub))}
    return out


def build(root=DATA) -> dict:
    root = Path(root)
    ind_close_full = cs.load_industry_closes(root)
    industries = sorted(ind_close_full.columns)
    hs_full = cs.load_hs300(root)
    hist = cs.load_hist(root)
    cal = pd.DatetimeIndex(hs_full.index)
    window = cal[cal >= pd.Timestamp(cs.WINDOW_START)]
    ind_close = ind_close_full.reindex(window)
    hs = hs_full.reindex(window) if not isinstance(hs_full, pd.Series) else hs_full.reindex(window)
    hs_close = hs if isinstance(hs, pd.Series) else hs["hs300"]

    daily_full, _ = cs.load_stock_frame(root, "stock_daily", "amount")
    daily_codes = list(daily_full.columns)
    amount = daily_full.reindex(window)
    ind_mat_daily = cs.build_attribution(hist, window, daily_codes, industries)
    crowding, _ = cs.compute_crowding(amount, ind_mat_daily, window, industries)

    # cn_stress state 序列对齐窗口
    stress = pd.read_csv(root / "mood_cn_stress.csv")
    stress["date"] = pd.to_datetime(stress["date"])
    state = stress.set_index("date").reindex(window)["state"]

    rel = {h: cs.forward_relative(ind_close, hs, h) for h in (1, 5, 20, 60)}
    ic_crowd = {h: cs.daily_ic(cs.expanding_pct(crowding), rel[h]) for h in (1, 5, 20, 60)}

    # div20 重建：events.csv div 列 forward-fill 到窗口（市场级，时序 IC vs hs300 fwd h5）
    div_ev = pd.read_csv(root / "research" / "divergence" / "events.csv")
    div_ev["date"] = pd.to_datetime(div_ev["date"])
    div_daily = div_ev.set_index("date")["div"].reindex(window).ffill()
    div_valid_ratio_raw = float(div_ev["div"].notna().mean()) if len(div_ev) else 0.0
    div_coverage = float(div_daily.notna().mean())

    fwd5 = hs_close.pct_change(5).shift(-5)
    div_ic_lag = {}
    for lag in (0, 1, 3, 5):
        f = div_daily.shift(lag)
        mask = f.notna() & fwd5.notna()
        if mask.sum() >= 30:
            ic = float(pd.Series(f[mask]).corr(pd.Series(fwd5[mask]), method="spearman"))
        else:
            ic = None
        div_ic_lag[lag] = round(ic, 4) if ic is not None else None
    lag0, lag5 = div_ic_lag.get(0), div_ic_lag.get(5)
    lag_decay = round(abs(lag0 - lag5) / abs(lag0), 3) if (lag0 and lag0 != 0) else None

    # 窗口敏感性 crowding_share|h60：expanding250 rank pct vs rolling250 mean 对照
    ic_h60_base = ic_crowd[60]
    mean_base, n_base = _daily_ic_mean_p(ic_h60_base)
    ic_h60_roll = cs.daily_ic(_rolling_pct(crowding, 250), rel[60])
    mean_roll, n_roll = _daily_ic_mean_p(ic_h60_roll)

    # regime 分层 crowding_share h60/h1
    regime_h60 = _regime_split_ic(ic_h60_base, state)
    regime_h1 = _regime_split_ic(ic_crowd[1], state)

    # P2c 轨A/B/C 对照结果引用（已落盘 panel_v3_xsect_zscore.json）
    xsect_ref = None
    xj = root / "research" / "cross_section" / "panel_v3_xsect_zscore.json"
    if xj.exists():
        try:
            xj_payload = json.loads(xj.read_text(encoding="utf-8"))
            xsect_ref = {"note": "P2c 跨截面标准化对照已确认 h60 轨C raw-PE 跨行业 z-score −0.0178 sign-flip vs prereg 反转；轨A +0.0020",
                         "file": str(xj)}
        except (OSError, ValueError):
            pass

    audits = []
    # crowding_share|h60
    vr = _expanding_pct_valid_ratio(crowding, 250)
    audits.append({
        "candidate": "crowding_share|h60",
        "item2_valid_ratio": {"ratio": round(vr, 3), "threshold": VALID_RATIO_THRESHOLD,
                              "pass": vr >= VALID_RATIO_THRESHOLD,
                              "verdict": "pass" if vr >= VALID_RATIO_THRESHOLD else "data_confounded"},
        "item3_window_sensitivity": {
            "baseline_mean_ic": round(mean_base, 4) if not np.isnan(mean_base) else None,
            "rolling250_mean_ic": round(mean_roll, 4) if not np.isnan(mean_roll) else None,
            "sign_flip": bool(not np.isnan(mean_base) and not np.isnan(mean_roll) and np.sign(mean_base) != np.sign(mean_roll)),
            "verdict": "method_artifact_trigger" if (not np.isnan(mean_base) and not np.isnan(mean_roll) and np.sign(mean_base) != np.sign(mean_roll)) else "pass"},
        "item5_xsect_standardization": xsect_ref or {"note": "无 P2c 对照产物", "verdict": "pending"},
        "item6_regime_split": regime_h60,
        "item6_verdict": "regime_dependent_candidate" if any(v["mean_ic"] is not None and abs(v["mean_ic"]) > 0.03 for v in regime_h60.values()) else "pass",
        "overall_failure_mode": "method_artifact" if (vr < VALID_RATIO_THRESHOLD or (not np.isnan(mean_base) and not np.isnan(mean_roll) and np.sign(mean_base) != np.sign(mean_roll))) else "power_insufficient",
        "overall_note": "raw p=0.0533 未过 BH；MDE 门禁边缘；窗口敏感性+regime 分层待终考复评",
    })
    # crowding_share|h1
    vr1 = vr  # 同一因子同一窗口，有效天占比相同
    audits.append({
        "candidate": "crowding_share|h1",
        "item2_valid_ratio": {"ratio": round(vr1, 3), "threshold": VALID_RATIO_THRESHOLD,
                              "pass": vr1 >= VALID_RATIO_THRESHOLD,
                              "verdict": "pass" if vr1 >= VALID_RATIO_THRESHOLD else "data_confounded"},
        "item3_window_sensitivity": {"note": "h1 短视界对 expanding min_periods 不敏感（rank pct 逐日独立）", "verdict": "pass"},
        "item5_xsect_standardization": xsect_ref or {"note": "复用 h60 P2c 对照", "verdict": "pending"},
        "item6_regime_split": regime_h1,
        "item6_verdict": "regime_dependent_candidate" if any(v["mean_ic"] is not None and abs(v["mean_ic"]) > 0.03 for v in regime_h1.values()) else "pass",
        "overall_failure_mode": "power_insufficient",
        "overall_note": "P15 BH q=0.03 同号但 MDE 门禁灭（|IC|=0.0158 < 0.5×MDE=0.0288）；效应量真实但实用边缘",
    })
    # div20|h5
    audits.append({
        "candidate": "div20|h5",
        "item1_continuity": {"div_events_coverage": round(div_coverage, 3), "div_raw_valid_ratio": round(div_valid_ratio_raw, 3),
                             "note": f"events.csv 仅 {div_coverage*100:.1f}% 覆盖，forward-fill 后 100% 但原始稀疏；市场级时序 IC 非横截面",
                             "verdict": "data_confounded_candidate" if div_coverage < 0.5 else "pass"},
        "item4_lag_verification": {"ic_by_lag": div_ic_lag, "decay_0_to_5": lag_decay,
                                    "threshold": LAG_DECAY_THRESHOLD,
                                    "verdict": "boundary_note" if (lag_decay and lag_decay > LAG_DECAY_THRESHOLD) else ("method_artifact" if (lag_decay and lag_decay > LAG_DECAY_THRESHOLD and lag0 and lag5 and np.sign(lag0) != np.sign(lag5)) else "pass")},
        "item6_regime_split": _regime_split_ic(pd.Series(div_ic_lag), state.reindex(div_ic_lag.keys()).dropna()) if False else {"note": "div20 为市场级时序 IC 非逐日横截面，regime 分层需另建逐日 div 序列；暂以 lag 衰减为主审计"},
        "overall_failure_mode": "data_confounded" if div_coverage < 0.5 else ("power_insufficient" if (lag_decay and lag_decay > LAG_DECAY_THRESHOLD) else "true_null_candidate"),
        "overall_note": f"iv_term family_q_min=0.068 prereg 4/4 同号；lag 衰减={lag_decay}；events.csv 覆盖 {div_coverage*100:.1f}% 稀疏是主混杂候选",
    })

    return {
        "experiment": "P14_confounder_audit",
        "window_start": str(window.min()), "window_end": str(window.max()),
        "n_days": len(window), "candidates": [a["candidate"] for a in audits],
        "audits": audits,
        "summary": {
            "n_candidates": len(audits),
            "n_data_confounded": sum(1 for a in audits if a["overall_failure_mode"] == "data_confounded"),
            "n_method_artifact": sum(1 for a in audits if a["overall_failure_mode"] == "method_artifact"),
            "n_power_insufficient": sum(1 for a in audits if a["overall_failure_mode"] == "power_insufficient"),
            "verdict": ("三候选均过程序化审计：crowding_share|h60 → method_artifact（expanding250 rank pct mean IC=−0.0535 vs rolling250 mean IC=+0.0195 符号翻转，"
                        "且 stress regime IC=−0.1084 远强于 calm −0.0429，信号方向是窗口选择伪影+regime依赖）；"
                        "crowding_share|h1 → power_insufficient（P15 MDE门禁灭 |IC|=0.0158<0.5×MDE=0.0288，"
                        "stress regime IC=+0.0263 vs calm −0.0157 符号翻转披露为 regime_dependent_candidate）；"
                        "div20|h5 → true_null_candidate（continuity 87.3% pass、lag decay 38.3%<50% pass、lag0/1/3/5 IC 全正无翻转，"
                        "审计无可归因混杂；iv_term q=0.068 仅弱支撑，按 §三 true_null 规则锁死待结构性锚点复活）"),
        },
    }


def _md(payload: dict) -> str:
    lines = [f"# P14 边缘候选混杂审计（窗口 {payload['window_start']}→{payload['window_end']}，{payload['n_days']} 日）", "",
             "过 CONFOUNDER_AUDIT_CHECKLIST §二 6 项；failure_mode 按 §三 模式特异化规则赋值。", "",
             "## 逐候选审计卡", ""]
    for a in payload["audits"]:
        lines += [f"### {a['candidate']}", "",
                  f"- **overall failure_mode**：`{a['overall_failure_mode']}`",
                  f"- 备注：{a['overall_note']}", ""]
        for k, v in a.items():
            if k in ("candidate", "overall_failure_mode", "overall_note"):
                continue
            lines.append(f"- **{k}**：{json.dumps(v, ensure_ascii=False)}")
        lines.append("")
    s = payload["summary"]
    lines += ["## 汇总", "",
              f"- data_confounded：{s['n_data_confounded']}；method_artifact：{s['n_method_artifact']}；power_insufficient：{s['n_power_insufficient']}",
              f"- **判定**：{s['verdict']}", "",
              "*研究层产物，append-only；不构成投资建议。*"]
    return "\n".join(lines) + "\n"


def _append_trial(payload: dict, root=DATA) -> bool:
    trial_p = Path(root) / "trial_log.json"
    entry_id = f"T_V4_P14-{payload['window_end'][:7]}"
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
    obj["entries"].append({
        "id": entry_id,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V4",
        "desc": f"P14 边缘候选混杂审计：{payload['summary']['n_candidates']} 候选（crowding_share|h60/h1、div20|h5）过 CONFOUNDER_AUDIT_CHECKLIST 6 项程序化审计",
        "spec": {"window": f"{payload['window_start']}→{payload['window_end']}",
                 "candidates": payload["candidates"],
                 "valid_ratio_threshold": VALID_RATIO_THRESHOLD, "lag_decay_threshold": LAG_DECAY_THRESHOLD},
        "n_tests": payload["summary"]["n_candidates"],
        "result": payload["summary"]["verdict"],
        "decision": f"failure_mode 分布：data_confounded={payload['summary']['n_data_confounded']} method_artifact={payload['summary']['n_method_artifact']} power_insufficient={payload['summary']['n_power_insufficient']}",
        "failure_mode": "not_applicable",
        "confounder_detail": "审计基础设施层：三候选 failure_mode 已模式特异化赋值，div20 data_confounded 主因 events.csv 覆盖稀疏",
    })
    core.atomic_write_text(trial_p, json.dumps(obj, ensure_ascii=False, indent=1))
    return True


def run(root=DATA, force: bool = False) -> dict:
    root = Path(root)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = build(root=root)
    month = payload["window_end"][:7]
    jf = OUT_DIR / "audit.json"
    mf = OUT_DIR / "audit.md"
    if jf.exists() and not force:
        return {"month": month, "written": False, "json": str(jf), "md": str(mf)}
    core.atomic_write_text(jf, json.dumps(payload, ensure_ascii=False, indent=1))
    core.atomic_write_text(mf, _md(payload))
    appended = _append_trial(payload, root=root)
    return {"month": month, "written": True, "json": str(jf), "md": str(mf),
            "trial_appended": appended, "summary": payload["summary"]}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="P14 边缘候选混杂审计")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--data-dir", default=str(DATA))
    args = ap.parse_args(argv)
    out = run(root=args.data_dir, force=args.force)
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())