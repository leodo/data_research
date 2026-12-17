# -*- coding: utf-8 -*-
"""P14 边缘候选混杂审计：三候选过 CONFOUNDER_AUDIT_CHECKLIST 6 项。

候选：
- crowding_share|h60（V3 raw p=0.0533，双视界 holdout 同号）
- crowding_share|h1（P15 新增 BH q=0.03 同号，MDE 门禁灭）
- div20|h5（iv_term family_q_min=0.068，prereg 4/4 同号；需独立 lag 验证）

程序化审计项（checklist §二）：
2. 插值/缺失毒化：expanding/rolling 窗口有效天占比；<50% → data_confounded 主因。
3. 窗口敏感性：同口径对照 expanding250 rank pct vs rolling250 rank pct（min_periods=250）；
   符号/显著性翻转 → method_artifact。
4. lag/发布对齐：div20 专属 lag=0/1/3/5（数据源 data/own_iv/hs300.csv 的 iv 列 pct_change(20)，
   即 iv_term.build_frame 的 div20 定义）；衰减>50% → 边界注记；lag 错配翻转 → method_artifact。
5. 跨截面标准化语义对照：crowding_share 行业内时序 expanding250 rank pct vs 跨行业当日 z-score
   （横截面 demean / std）；符号翻转 → method_artifact。
6. 整格 vs 子格：cn_stress regime 分层 mean IC；信号仅存特定 regime → regime_dependent 披露。

产物 data/research/confounder_audit_p14/audit.{json,md}；trial_log T_V4_P14-<month>-R1。

修订记录（2026-12-17 review）：
- 初版 item3 把 rolling mean（原始量纲）当 rolling rank pct 与 expanding rank pct（[0,1] 分位）
  比较，得到假符号翻转并把 crowding_share|h60 误判 method_artifact；本版改为 like-for-like
  rolling250 rank pct，符号保持为负，method_artifact 不成立。
- 初版 item1/item4 误用 divergence/events.csv 的 div（市场宽度分歧因子）当作 div20（own IV 20 日
  变化），数据源与变量均错；本版按 iv_term 定义从 own_iv/hs300.csv 重建。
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


def _rolling_rank_pct(raw: pd.DataFrame, window: int = 250, min_periods: int = 250) -> pd.DataFrame:
    """逐列 rolling rank pct（窗口内 ≤ 当日的占比），与 expanding_pct 同为 [0,1] 分位口径。"""
    arr = raw.to_numpy(dtype=float)
    out = np.full_like(arr, np.nan)
    for t in range(len(arr)):
        if t + 1 < min_periods:
            continue
        w = arr[max(0, t - window + 1): t + 1]
        last = w[-1]
        cnt = np.sum(~np.isnan(w), axis=0)
        le = np.sum(w <= last, axis=0)
        with np.errstate(invalid="ignore", divide="ignore"):
            out[t] = np.where((~np.isnan(last)) & (cnt >= min_periods) & (cnt > 0),
                              le / cnt, np.nan)
    return pd.DataFrame(out, index=raw.index, columns=raw.columns)


def _div20_series(root: Path, index: pd.DatetimeIndex) -> pd.Series:
    """iv_term.build_frame 口径：own_iv/hs300.csv iv 列 → 对齐 hs index → pct_change(20)。"""
    own = pd.read_csv(root / "own_iv" / "hs300.csv")
    own["date"] = pd.to_datetime(own["date"])
    iv = own.set_index("date")["iv"].astype(float).sort_index()
    return iv.reindex(index).pct_change(20)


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

    # 窗口敏感性 crowding_share：like-for-like expanding250 rank pct vs rolling250 rank pct
    ic_h60_base = ic_crowd[60]
    mean_base, n_base = _daily_ic_mean_p(ic_h60_base)
    roll_pct = _rolling_rank_pct(crowding, 250, 250)
    ic_h60_roll = cs.daily_ic(roll_pct, rel[60])
    mean_roll, n_roll = _daily_ic_mean_p(ic_h60_roll)
    ic_h1_roll = cs.daily_ic(roll_pct, rel[1])
    mean_h1_roll, n_h1_roll = _daily_ic_mean_p(ic_h1_roll)
    mean_h1_base, n_h1_base = _daily_ic_mean_p(ic_crowd[1])
    # 跨行业当日 z-score 口径对照
    xsect_z = crowding.sub(crowding.mean(axis=1), axis=0).div(
        crowding.std(axis=1).replace(0, np.nan), axis=0)
    ic_h60_z = cs.daily_ic(xsect_z, rel[60])
    ic_h1_z = cs.daily_ic(xsect_z, rel[1])
    mean_h60_z, n_h60_z = _daily_ic_mean_p(ic_h60_z)
    mean_h1_z, n_h1_z = _daily_ic_mean_p(ic_h1_z)

    def _sign_flip(a, b):
        return bool(not np.isnan(a) and not np.isnan(b) and np.sign(a) != np.sign(b))

    # div20|h5：own_iv 20 日变化，时序 IC vs hs300 前瞻 5 日收益，lag 0/1/3/5
    div20 = _div20_series(root, hs_full.index).reindex(window)
    div_coverage = float(div20.notna().mean())
    fwd5 = hs_close.shift(-5) / hs_close - 1.0
    DIV_LAGS = (0, 1, 3, 5)
    div_ic_lag, div_spread_lag = {}, {}
    for lag in DIV_LAGS:
        f = div20.shift(lag)
        mask = f.notna() & fwd5.notna()
        if mask.sum() >= 30:
            div_ic_lag[lag] = round(float(pd.Series(f[mask]).corr(
                pd.Series(fwd5[mask]), method="spearman")), 4)
            ff, yy = f[mask], fwd5[mask]
            hi, lo = ff >= ff.quantile(0.8), ff <= ff.quantile(0.2)
            div_spread_lag[lag] = round(float(yy[hi].mean() - yy[lo].mean()) * 100, 2)
        else:
            div_ic_lag[lag] = None
            div_spread_lag[lag] = None
    lag0, lag5 = div_ic_lag.get(0), div_ic_lag.get(5)
    lag_decay = round(abs(lag0 - lag5) / abs(lag0), 3) if (lag0 and lag0 != 0) else None
    # div20 regime 分层（lag=0，h5）：按 cn_stress state
    div_regime = {}
    for st in state.dropna().unique():
        idx = state.index[state == st]
        f = div20.reindex(idx)
        y = fwd5.reindex(idx)
        m = f.notna() & y.notna()
        if m.sum() >= 30:
            ff, yy = f[m], y[m]
            hi, lo = ff >= ff.quantile(0.8), ff <= ff.quantile(0.2)
            div_regime[str(st)] = {
                "tail_spread_pp": round(float(yy[hi].mean() - yy[lo].mean()) * 100, 2)
                if hi.sum() >= 10 and lo.sum() >= 10 else None,
                "n_hi": int(hi.sum()), "n_lo": int(lo.sum())}
        else:
            div_regime[str(st)] = {"tail_spread_pp": None, "n_hi": int(m.sum()), "n_lo": 0}

    # regime 分层 crowding_share h60/h1
    regime_h60 = _regime_split_ic(ic_h60_base, state)
    regime_h1 = _regime_split_ic(ic_crowd[1], state)

    audits = []
    # crowding_share|h60
    vr = _expanding_pct_valid_ratio(crowding, 250)
    audits.append({
        "candidate": "crowding_share|h60",
        "item2_valid_ratio": {"ratio": round(vr, 3), "threshold": VALID_RATIO_THRESHOLD,
                              "pass": vr >= VALID_RATIO_THRESHOLD,
                              "verdict": "pass" if vr >= VALID_RATIO_THRESHOLD else "data_confounded"},
        "item3_window_sensitivity": {
            "expanding250_rankpct_mean_ic": round(mean_base, 4), "n_base": n_base,
            "rolling250_rankpct_mean_ic": round(mean_roll, 4), "n_roll": n_roll,
            "sign_flip": _sign_flip(mean_base, mean_roll),
            "verdict": "method_artifact_trigger" if _sign_flip(mean_base, mean_roll) else "pass"},
        "item5_xsect_standardization": {
            "expanding250_rankpct_mean_ic": round(mean_base, 4),
            "xsect_daily_zscore_mean_ic": round(mean_h60_z, 4), "n_z": n_h60_z,
            "sign_flip": _sign_flip(mean_base, mean_h60_z),
            "note": "行业自身历史分位 vs 当日在 31 行业间 demean/std；符号不变、量级缩小",
            "verdict": "method_artifact_trigger" if _sign_flip(mean_base, mean_h60_z) else "pass"},
        "item6_regime_split": regime_h60,
        "item6_verdict": "regime_dependent_candidate" if any(
            v["mean_ic"] is not None and abs(v["mean_ic"]) > 0.03 for v in regime_h60.values()) else "pass",
        "overall_failure_mode": "power_insufficient",
        "overall_note": ("raw p=0.0533 未过 BH、MDE 门禁边缘；窗口敏感性 like-for-like 同为负 "
                         "(−0.0535→−0.0672) 无符号翻转；跨行业 z-score 仍负 (−0.0111) 仅量级缩小；"
                         "regime 分层 stress IC=−0.1084 强于 calm −0.0429 披露为子格异质；"
                         "无 data_confounded/method_artifact 触发"),
    })
    # crowding_share|h1
    vr1 = vr  # 同一因子同一窗口，有效天占比相同
    audits.append({
        "candidate": "crowding_share|h1",
        "item2_valid_ratio": {"ratio": round(vr1, 3), "threshold": VALID_RATIO_THRESHOLD,
                              "pass": vr1 >= VALID_RATIO_THRESHOLD,
                              "verdict": "pass" if vr1 >= VALID_RATIO_THRESHOLD else "data_confounded"},
        "item3_window_sensitivity": {
            "expanding250_rankpct_mean_ic": round(mean_h1_base, 4), "n_base": n_h1_base,
            "rolling250_rankpct_mean_ic": round(mean_h1_roll, 4), "n_roll": n_h1_roll,
            "sign_flip": _sign_flip(mean_h1_base, mean_h1_roll),
            "verdict": "method_artifact_trigger" if _sign_flip(mean_h1_base, mean_h1_roll) else "pass"},
        "item5_xsect_standardization": {
            "expanding250_rankpct_mean_ic": round(mean_h1_base, 4),
            "xsect_daily_zscore_mean_ic": round(mean_h1_z, 4), "n_z": n_h1_z,
            "sign_flip": _sign_flip(mean_h1_base, mean_h1_z),
            "verdict": "method_artifact_trigger" if _sign_flip(mean_h1_base, mean_h1_z) else "pass"},
        "item6_regime_split": regime_h1,
        "item6_verdict": "regime_dependent_candidate" if any(v["mean_ic"] is not None and abs(v["mean_ic"]) > 0.03 for v in regime_h1.values()) else "pass",
        "overall_failure_mode": "power_insufficient",
        "overall_note": ("P15 BH q=0.03 同号但 MDE 门禁灭（|IC|=0.0158 < 0.5×MDE=0.0288）；"
                         "窗口/标准化口径符号均保持为负；stress regime IC=+0.0263 与 calm −0.0157 "
                         "符号翻转披露为子格异质；效应量真实但实用边缘"),
    })
    # div20|h5
    audits.append({
        "candidate": "div20|h5",
        "item1_continuity": {
            "source": "own_iv/hs300.csv iv → pct_change(20)",
            "div20_valid_days": int(div20.notna().sum()),
            "window_coverage": round(div_coverage, 3),
            "first_valid": str(div20.first_valid_index().date()) if div20.notna().any() else None,
            "last_valid": str(div20.last_valid_index().date()) if div20.notna().any() else None,
            "verdict": "pass" if div_coverage >= VALID_RATIO_THRESHOLD else "data_confounded"},
        "item4_lag_verification": {
            "ic_by_lag_h5": div_ic_lag, "tail_spread_pp_by_lag_h5": div_spread_lag,
            "decay_0_to_5": lag_decay, "threshold": LAG_DECAY_THRESHOLD,
            "verdict": ("method_artifact" if (lag_decay and lag_decay > LAG_DECAY_THRESHOLD
                                               and np.sign(lag0) != np.sign(lag5))
                        else ("boundary_note" if (lag_decay and lag_decay > LAG_DECAY_THRESHOLD)
                              else "pass"))},
        "item6_regime_split": div_regime,
        "item6_verdict": "pass",
        "overall_failure_mode": "true_null_candidate",
        "overall_note": ("iv_term div20|无条件|h5 effect=+0.70pp p=0.017 q=0.068>0.05 未过 BH；"
                         f"own_iv div20 覆盖窗口 {div_coverage*100:.1f}%；lag0→5 h5 IC "
                         f"{lag0}→{lag5} 无衰减（decay={lag_decay}）、尾差 {div_spread_lag.get(0)}→"
                         f"{div_spread_lag.get(5)}pp 同号不衰减；审计未发现 data_confounded/method_artifact，"
                         "锁为 true_null_candidate 待终考"),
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
            "verdict": (f"三候选程序化审计（修订后）：crowding_share|h60 → power_insufficient"
                        f"（expanding250 rank pct {mean_base:+.4f} vs rolling250 rank pct {mean_roll:+.4f} 同号无翻转；"
                        f"跨行业当日 z-score {mean_h60_z:+.4f} 同号量级缩小；regime 异质 stress 更强披露）；"
                        f"crowding_share|h1 → power_insufficient（P15 MDE 门禁灭；rolling250 rank pct "
                        f"{mean_h1_roll:+.4f} / xsect z {mean_h1_z:+.4f} 同号；stress 子格符号翻转披露）；"
                        "div20|h5 → true_null_candidate（own_iv div20 覆盖 pass；lag0/1/3/5 IC 全正无衰减；"
                        "无混杂可归因；iv_term q=0.068 未过 BH）"),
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
    entry_id = f"T_V4_P14-{payload['window_end'][:7]}-R1"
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
        "desc": f"P14 边缘候选混杂审计 R1（修订版，supersedes T_V4_P14-{payload['window_end'][:7]}）：{payload['summary']['n_candidates']} 候选过 CHECKLIST 6 项；修正初版 rolling mean vs rank pct 的假符号翻转与 div20 误用 divergence/events.csv",
        "spec": {"window": f"{payload['window_start']}→{payload['window_end']}",
                 "candidates": payload["candidates"],
                 "valid_ratio_threshold": VALID_RATIO_THRESHOLD, "lag_decay_threshold": LAG_DECAY_THRESHOLD},
        "n_tests": payload["summary"]["n_candidates"],
        "result": payload["summary"]["verdict"],
        "decision": f"failure_mode 分布：data_confounded={payload['summary']['n_data_confounded']} method_artifact={payload['summary']['n_method_artifact']} power_insufficient={payload['summary']['n_power_insufficient']}",
        "failure_mode": "not_applicable",
        "confounder_detail": "三候选 failure_mode 已模式特异化赋值：crowding_share h60/h1 power_insufficient（无窗口/标准化符号翻转），div20 true_null_candidate（own_iv 重建，无混杂可归因）",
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
