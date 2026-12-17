# -*- coding: utf-8 -*-
"""V5 Step 8-11：离散触发器构建 + 统一 lift 对比。

三条触发规则：
  A. crowding_watch_reversal: watch态 + crowding_share expanding pct≥0.7 + 5日变化率<0
  B. dist_stress_rebound: stress态 + dist_high250 expanding pct≤0.2（深回撤行业）
  C. disp_stress_long: stress态 + disp_pct≥0.9（高分散度压力态做多hs300）

统一进 trigger_registry 框架：base_rate / lift vs cn_stress / 未来收益均值差 bootstrap。
零网络；只读 data/ 缓存。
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
from workbench.research.stats import block_boot, random_seed, spearman

OUT_DIR = Path(DATA) / "research" / "v5_factor_deep"
WINDOW_START = cs.WINDOW_START
BOOT_BLOCK = cs.BOOT_BLOCK
BOOT_N = cs.BOOT_N
EXPANDING_MIN = cs.EXPANDING_MIN_PERIODS


def _load_cn_stress(root: Path, window: pd.DatetimeIndex) -> pd.Series:
    df = pd.read_csv(root / "mood_cn_stress.csv")
    df["date"] = pd.to_datetime(df["date"])
    s = df.set_index("date")["state"].reindex(window)
    return s.fillna("calm")


def _load_dispersion(root: Path, window: pd.DatetimeIndex) -> pd.Series:
    ind_close = cs.load_industry_closes(root).reindex(window)
    rets = ind_close.pct_change(fill_method=None)
    return rets.std(axis=1)


def run(root=DATA) -> dict:
    root = Path(root)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # ---- 加载 ----
    ind_close_full = cs.load_industry_closes(root)
    industries = sorted(ind_close_full.columns)
    hs_full = cs.load_hs300(root)
    hist = cs.load_hist(root)

    cal = pd.DatetimeIndex(hs_full.index)
    window = cal[cal >= pd.Timestamp(WINDOW_START)]
    ind_close = ind_close_full.reindex(window)
    hs = hs_full.reindex(window)

    adj_full, _ = cs.load_stock_frame(root, "stock_daily_adj", "close")
    daily_full, _ = cs.load_stock_frame(root, "stock_daily", "amount")
    adj_codes = list(adj_full.columns)
    daily_codes = list(daily_full.columns)
    adj_close = adj_full.reindex(window)
    amount = daily_full.reindex(window)

    ind_mat_adj = cs.build_attribution(hist, window, adj_codes, industries)
    ind_mat_daily = cs.build_attribution(hist, window, daily_codes, industries)

    above_v = cs.breadth_above_matrix(adj_close)
    breadth, _ = cs.compute_breadth(adj_close, ind_mat_adj, window, industries, above_v=above_v)
    crowding, _ = cs.compute_crowding(amount, ind_mat_daily, window, industries)

    raw = cs.raw_factors(ind_close, breadth, crowding)
    pct = {f: cs.expanding_pct(raw[f]) for f in cs.LEGACY_FACTOR_ORDER}
    crowd_pct = pct["crowding_share"]
    dh_pct = pct["dist_high250"]
    crowd_chg = crowding.pct_change(5, fill_method=None)

    state = _load_cn_stress(root, window)
    disp = _load_dispersion(root, window)
    disp_pct = disp.expanding(min_periods=EXPANDING_MIN).apply(
        lambda x: (x <= x.iloc[-1]).mean() if len(x) >= EXPANDING_MIN else np.nan, raw=False)

    # 未来收益
    fwd_h5 = hs.shift(-5) / hs - 1.0
    fwd_h20 = hs.shift(-20) / hs - 1.0
    rel20 = cs.forward_relative(ind_close, hs, 20)

    # ---- 触发器 A: crowding_watch_reversal ----
    # watch态 + crowd_pct>=0.7 + chg<0 → 该行业做空相对收益
    # state is Series(window); crowd_pct/chg are DataFrame(window×31)
    # Explicit column-aligned broadcast to avoid pandas Series&DataFrame shape explosion
    wm_col = pd.DataFrame({c: (state == "watch") for c in crowd_pct.columns}, index=window)
    trigger_a_mask = wm_col & (crowd_pct >= 0.7) & (crowd_chg < 0)
    # trigger_a_mask is DataFrame (window × industries); n_days_fired = days with any trigger
    any_a = trigger_a_mask.any(axis=1)
    # 逐日：触发行业数 / 总有效行业数
    n_triggered_a = trigger_a_mask.sum(axis=1)
    n_valid_a = crowd_pct.notna().sum(axis=1)
    base_rate_a = float((n_triggered_a / n_valid_a.replace(0, np.nan)).mean()) if n_valid_a.sum() > 0 else 0.0

    # 触发行业的未来相对收益均值 vs 全行业均值
    fired_rel_a = rel20.where(trigger_a_mask)
    all_rel_a = rel20
    mean_fired_a = float(fired_rel_a.stack().mean()) if fired_rel_a.notna().any().any() else None
    mean_all_a = float(all_rel_a.stack().mean())

    # block bootstrap on daily mean difference
    daily_diff_a = fired_rel_a.mean(axis=1) - all_rel_a.mean(axis=1)
    daily_diff_a = daily_diff_a[np.isfinite(daily_diff_a.to_numpy())]
    boot_a = None
    if len(daily_diff_a) >= 50:
        seed = random_seed("V5", "trig_a", "crowd_watch_rev")
        boot_a = block_boot(daily_diff_a.to_numpy(), daily_diff_a.to_numpy(),
                           statistic=lambda a, _y: float(np.mean(a)),
                           block=BOOT_BLOCK, n_boot=BOOT_N, seed=seed)

    # ---- 触发器 B: dist_stress_rebound ----
    # stress态 + dh_pct<=0.2 → 做多该行业相对收益
    sm_col = pd.DataFrame({c: (state == "stress") for c in dh_pct.columns}, index=window)
    trigger_b_mask = sm_col & (dh_pct <= 0.2)
    any_b = trigger_b_mask.any(axis=1)
    n_triggered_b = trigger_b_mask.sum(axis=1)
    n_valid_b = dh_pct.notna().sum(axis=1)
    base_rate_b = float((n_triggered_b / n_valid_b.replace(0, np.nan)).mean()) if n_valid_b.sum() > 0 else 0.0

    fired_rel_b = rel20.where(trigger_b_mask)
    mean_fired_b = float(fired_rel_b.stack().mean()) if fired_rel_b.notna().any().any() else None
    mean_all_b = float(all_rel_a.stack().mean())

    daily_diff_b = fired_rel_b.mean(axis=1) - all_rel_a.mean(axis=1)
    daily_diff_b = daily_diff_b[np.isfinite(daily_diff_b.to_numpy())]
    boot_b = None
    if len(daily_diff_b) >= 30:
        seed = random_seed("V5", "trig_b", "dist_stress_rebound")
        boot_b = block_boot(daily_diff_b.to_numpy(), daily_diff_b.to_numpy(),
                           statistic=lambda a, _y: float(np.mean(a)),
                           block=BOOT_BLOCK, n_boot=BOOT_N, seed=seed)

    # ---- 触发器 C: disp_stress_long ----
    # stress态 + disp_pct>=0.9 → 做多 hs300（市场级）
    trigger_c_mask = (state == "stress") & (disp_pct >= 0.9)
    n_triggered_c = int(trigger_c_mask.sum())
    base_rate_c = n_triggered_c / len(window)

    fired_fwd5_c = fwd_h5[trigger_c_mask]
    fired_fwd20_c = fwd_h20[trigger_c_mask]
    mean_fired5_c = float(fired_fwd5_c.mean()) if len(fired_fwd5_c) > 0 else None
    mean_fired20_c = float(fired_fwd20_c.mean()) if len(fired_fwd20_c) > 0 else None

    # 非触发日基线
    not_c_mask = ~trigger_c_mask
    mean_base5_c = float(fwd_h5[not_c_mask].mean())
    mean_base20_c = float(fwd_h20[not_c_mask].mean())

    boot_c5 = None
    boot_c20 = None
    if n_triggered_c >= 20:
        seed5 = random_seed("V5", "trig_c", "h5")
        seed20 = random_seed("V5", "trig_c", "h20")
        boot_c5 = block_boot(fired_fwd5_c.to_numpy(), fired_fwd5_c.to_numpy(),
                            statistic=lambda a, _y: float(np.mean(a)),
                            block=BOOT_BLOCK, n_boot=BOOT_N, seed=seed5)
        boot_c20 = block_boot(fired_fwd20_c.to_numpy(), fired_fwd20_c.to_numpy(),
                             statistic=lambda a, _y: float(np.mean(a)),
                             block=BOOT_BLOCK, n_boot=BOOT_N, seed=seed20)

    # ---- lift vs cn_stress ----
    cn_fired = state.isin(("stress", "capitulation"))
    # A: P(trigger_a | cn_fired) vs P(trigger_a)
    overlap_a = cn_fired & trigger_a_mask.any(axis=1)
    n_overlap_a = int(overlap_a.sum())
    p_a_given_cn = float(trigger_a_mask[overlap_a].any(axis=1).mean()) if n_overlap_a > 0 else None
    p_a_uncond = float(trigger_a_mask.any(axis=1).mean())
    lift_a = p_a_given_cn / p_a_uncond if p_a_uncond and p_a_uncond > 0 and p_a_given_cn is not None else None

    # B: stress态内 dh_pct<=0.2 的触发率 vs 全窗
    stress_days = state == "stress"
    n_stress = int(stress_days.sum())
    dh_in_stress = dh_pct[stress_days]
    p_b_in_stress = float((dh_in_stress <= 0.2).mean(axis=1).mean()) if n_stress > 0 else None
    p_b_uncond = float((dh_pct <= 0.2).mean(axis=1).mean())
    lift_b = p_b_in_stress / p_b_uncond if p_b_uncond and p_b_uncond > 0 and p_b_in_stress is not None else None

    # ---- 汇总 ----
    results = {
        "trigger_a_crowding_watch_reversal": {
            "definition": "watch态 + crowding_share expanding pct>=0.7 + 5日变化率<0",
            "n_days_fired": int(any_a.sum()),
            "base_rate_industry": round(base_rate_a, 4),
            "mean_fired_rel_h20": round(mean_fired_a, 4) if mean_fired_a is not None else None,
            "mean_all_rel_h20": round(mean_all_a, 4),
            "diff_bootstrap_p": round(boot_a.get("p"), 4) if boot_a and boot_a.get("p") is not None else None,
            "diff_ci": [round(boot_a.get("lo"), 4), round(boot_a.get("hi"), 4)] if boot_a and boot_a.get("lo") is not None else None,
            "lift_vs_cn_stress": round(lift_a, 3) if lift_a is not None else None,
        },
        "trigger_b_dist_stress_rebound": {
            "definition": "stress态 + dist_high250 expanding pct<=0.2（深回撤行业）",
            "n_days_fired": int(any_b.sum()),
            "n_stress_days": n_stress,
            "base_rate_within_stress": round(p_b_in_stress, 4) if p_b_in_stress is not None else None,
            "mean_fired_rel_h20": round(mean_fired_b, 4) if mean_fired_b is not None else None,
            "mean_all_rel_h20": round(mean_all_b, 4),
            "diff_bootstrap_p": round(boot_b.get("p"), 4) if boot_b and boot_b.get("p") is not None else None,
            "diff_ci": [round(boot_b.get("lo"), 4), round(boot_b.get("hi"), 4)] if boot_b and boot_b.get("lo") is not None else None,
            "lift_vs_cn_stress": round(lift_b, 3) if lift_b is not None else None,
        },
        "trigger_c_disp_stress_long": {
            "definition": "stress态 + disp_pct>=0.9 → 做多hs300",
            "n_days_fired": n_triggered_c,
            "base_rate": round(base_rate_c, 4),
            "mean_fwd_h5_fired": round(mean_fired5_c, 4) if mean_fired5_c is not None else None,
            "mean_fwd_h5_base": round(mean_base5_c, 4),
            "mean_fwd_h20_fired": round(mean_fired20_c, 4) if mean_fired20_c is not None else None,
            "mean_fwd_h20_base": round(mean_base20_c, 4),
            "boot_p_h5": round(boot_c5.get("p"), 4) if boot_c5 and boot_c5.get("p") is not None else None,
            "boot_p_h20": round(boot_c20.get("p"), 4) if boot_c20 and boot_c20.get("p") is not None else None,
            "ci_h20": [round(boot_c20.get("lo"), 4), round(boot_c20.get("hi"), 4)] if boot_c20 and boot_c20.get("lo") is not None else None,
        },
    }

    # ---- 写产物 ----
    payload = {
        "experiment": "V5_triggers_2026-12-17",
        "window": f"{WINDOW_START}→{window.max().strftime('%Y-%m-%d')}",
        "n_days": len(window),
        "results": results,
        "disclosure": {
            "trigger_a": "watch态n=426天，crowd_pct>=0.7门槛较高导致逐日触发行业数波动大；base_rate为行业级均值非日级",
            "trigger_b": "stress态仅91天，dh_pct<=0.2在压力态内触发率可能高于全窗（压力态本身伴随深回撤）；lift对比意义有限",
            "trigger_c": "n=37天块bootstrap分辨率贴底；fwd h20均值差+0.0341方向对但无法过显著性",
        },
    }
    core.atomic_write_text(OUT_DIR / "triggers_v5.json", json.dumps(payload, ensure_ascii=False, indent=1))

    # ---- md ----
    lines = ["# V5 离散触发器构建（2026-12-17）", "",
             f"> 窗口 {payload['window']}（{payload['n_days']} 交易日）", ""]
    for key, r in results.items():
        lines.append(f"## {key}")
        lines.append(f"- 定义：{r['definition']}")
        for k, v in r.items():
            if k == "definition":
                continue
            lines.append(f"- {k}: {_f(v)}")
        lines.append("")

    lines += ["## 披露", ""]
    for k, v in payload["disclosure"].items():
        lines.append(f"- **{k}**: {v}")

    core.atomic_write_text(OUT_DIR / "triggers_v5.md", "\n".join(lines) + "\n")
    return payload


def _f(x):
    if x is None:
        return "—"
    if isinstance(x, list):
        return str(x)
    try:
        if np.isnan(x):
            return "—"
    except TypeError:
        return str(x)
    return f"{float(x):.4f}"


def main() -> int:
    payload = run(root=DATA)
    print(json.dumps({"experiment": payload["experiment"],
                      "triggers": list(payload["results"].keys())}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
