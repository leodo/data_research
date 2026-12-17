# -*- coding: utf-8 -*-
"""V5 因子有效性深化研究：dist_high250 状态分层 + crowding_share 状态条件扫描。

窗口：2016-01-11 → 2026-12-16（与 P2/P2b/P2c 同口径）。
数据：R4 修复后 sw_industries（7日系统缺口已线性插值）。
状态：mood_cn_stress.csv state 列（calm/watch/stress/capitulation）。

实验矩阵：
  A. dist_high250|h20/h60 按 cn_stress 4 状态分层 mean IC + bootstrap p
  B. crowding_share|h20/h60 按 cn_stress 4 状态分层 mean IC + bootstrap p
  C. crowding_share 变化率分层：share 高位（expanding pct ≥0.7）且 share 5日变化<0 vs ≥0
  D. dist_high250 × crowding_share 交互：高拥挤+深回撤 vs 高拥挤+浅回撤 vs 低拥挤
  E. 行业子集：强周期行业（煤炭/钢铁/有色/基础化工）vs 防御行业（食品饮料/医药/公用事业）

零网络；只读 data/ 缓存。产物 data/research/v5_factor_deep/panel_v5.json + md。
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
WINDOW_START = cs.WINDOW_START  # 2016-01-11
BOOT_BLOCK = cs.BOOT_BLOCK      # 20
BOOT_N = cs.BOOT_N              # 1200

# cn_stress 状态映射
STATE_ORDER = ("calm", "watch", "stress", "capitulation")
STRONG_CYCLIC = ("801950", "801040", "801050", "801030")  # 煤炭/钢铁/有色/基础化工
DEFENSIVE = ("801120", "801150", "801160")                # 食品饮料/医药生物/公用事业


def _load_cn_stress(root: Path, window: pd.DatetimeIndex) -> pd.Series:
    df = pd.read_csv(root / "mood_cn_stress.csv")
    df["date"] = pd.to_datetime(df["date"])
    s = df.set_index("date")["state"].reindex(window)
    return s.fillna("calm")


def _state_ic_table(ic: pd.Series, state: pd.Series, factor: str, h: int) -> list[dict]:
    rows = []
    for st in STATE_ORDER:
        mask = state == st
        sub = ic[mask]
        n = int(np.isfinite(sub.to_numpy()).sum())
        mean_ic = float(sub.mean()) if n > 0 else None
        # block bootstrap on state subset
        if n >= 50:
            seed = random_seed("V5", "state_ic", factor, h, st)
            bb = block_boot(sub.to_numpy(), sub.to_numpy(),
                           statistic=lambda a, _y: float(np.mean(a)),
                           block=BOOT_BLOCK, n_boot=BOOT_N, seed=seed)
            p = bb.get("p")
            lo, hi = bb.get("lo"), bb.get("hi")
        else:
            p, lo, hi = None, None, None
        rows.append({
            "state": st, "n_days": n, "mean_ic": round(mean_ic, 4) if mean_ic is not None else None,
            "boot_p": round(p, 4) if p is not None else None,
            "ci_lo": round(lo, 4) if lo is not None else None,
            "ci_hi": round(hi, 4) if hi is not None else None,
        })
    # state diff bootstrap: stress+capitulation vs calm
    high_mask = state.isin(("stress", "capitulation"))
    low_mask = state == "calm"
    hi_sub = ic[high_mask]
    lo_sub = ic[low_mask]
    n_hi = int(np.isfinite(hi_sub.to_numpy()).sum())
    n_lo = int(np.isfinite(lo_sub.to_numpy()).sum())
    diff_p = None
    obs_diff = None
    if n_hi >= 30 and n_lo >= 30:
        seed = random_seed("V5", "state_diff", factor, h)
        r = cs.state_diff_boot(hi_sub, lo_sub, factor, h)
        diff_p = r.get("p")
        obs_diff = r.get("observed")
    return rows, {"n_high": n_hi, "n_low": n_lo, "obs_diff": round(obs_diff, 4) if obs_diff is not None else None,
                   "diff_p": round(diff_p, 4) if diff_p is not None else None}


def _crowding_share_change(crowding: pd.DataFrame, window: pd.DatetimeIndex) -> pd.DataFrame:
    """crowding_share 5日变化率 = share / share.shift(5) - 1."""
    return crowding / crowding.shift(5) - 1.0


def _interaction_dist_crowding(dh_pct: pd.DataFrame, crowd_pct: pd.DataFrame,
                                 window: pd.DatetimeIndex) -> pd.DataFrame:
    """dist_high250 expanding pct × crowding_share expanding pct 交互矩阵。
    
    分组逻辑（逐日横截面）：
      high_crowd_deep_draw: crowd_pct ≥ 0.7 AND dh_pct ≤ 0.3
      high_crowd_shallow:   crowd_pct ≥ 0.7 AND dh_pct > 0.3
      low_crowd:            crowd_pct < 0.7
    返回每日每行业的交互组标签（0=low, 1=high_shallow, 2=high_deep）。
    """
    out = pd.DataFrame(index=window, columns=dh_pct.columns, dtype=float)
    for d in window:
        cp = crowd_pct.loc[d].to_numpy(dtype=float)
        dp = dh_pct.loc[d].to_numpy(dtype=float)
        grp = np.full(len(cp), np.nan)
        ok = np.isfinite(cp) & np.isfinite(dp)
        grp[ok & (cp >= 0.7) & (dp <= 0.3)] = 2.0
        grp[ok & (cp >= 0.7) & (dp > 0.3)] = 1.0
        grp[ok & (cp < 0.7)] = 0.0
        out.loc[d] = grp
    return out


def _group_forward_return(rel: pd.DataFrame, grp: pd.DataFrame) -> pd.DataFrame:
    """按交互组计算组内平均未来相对收益（逐日）。"""
    out = pd.DataFrame(index=rel.index, columns=grp.columns, dtype=float)
    for d in rel.index:
        g = grp.loc[d].to_numpy(dtype=float)
        r = rel.loc[d].to_numpy(dtype=float) if d in rel.index else np.full(len(grp.columns), np.nan)
        for gi in range(3):
            mask = (g == gi) & np.isfinite(r)
            out.loc[d, gi] = float(r[mask].mean()) if mask.any() else np.nan
    return out


def run(root=DATA) -> dict:
    root = Path(root)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # ---- 加载（与 P2c 完全同口径）----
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

    # ---- 因子原始值 + expanding 分位 ----
    raw = cs.raw_factors(ind_close, breadth, crowding)
    pct = {f: cs.expanding_pct(raw[f]) for f in cs.LEGACY_FACTOR_ORDER}

    # ---- cn_stress 状态 ----
    state = _load_cn_stress(root, window)

    # ---- 相对收益 ----
    rel = {h: cs.forward_relative(ind_close, hs, h) for h in cs.HORIZONS}

    # ---- 逐日 IC ----
    ic = {}
    for f in ("dist_high250", "crowding_share"):
        for h in cs.HORIZONS:
            ic[(f, h)] = cs.daily_ic(pct[f], rel[h])

    results = {}

    # ---- A/B: 状态分层 IC ----
    for f in ("dist_high250", "crowding_share"):
        for h in cs.HORIZONS:
            rows, diff = _state_ic_table(ic[(f, h)], state, f, h)
            results[f"{f}|h{h}_state"] = {"per_state": rows, "high_vs_low": diff}

    # ---- C: crowding_share 变化率分层 ----
    crowd_chg = _crowding_share_change(crowding, window)
    crowd_pct = pct["crowding_share"]
    # 高位且变化<0 vs 高位且变化>=0
    high_mask = crowd_pct >= 0.7
    chg_mask = crowd_chg < 0
    for h in cs.HORIZONS:
        # high_mask & chg_mask is a DataFrame (window × industries); need day-level mask
        # Use mean across industries per day for the mask, then filter IC series
        day_high_down = (high_mask & chg_mask).mean(axis=1) >= 0.5
        day_high_up = (high_mask & ~chg_mask).mean(axis=1) >= 0.5
        sub_high_down = ic[("crowding_share", h)][day_high_down]
        sub_high_up = ic[("crowding_share", h)][day_high_up]
        n1 = int(np.isfinite(sub_high_down.to_numpy()).sum())
        n2 = int(np.isfinite(sub_high_up.to_numpy()).sum())
        m1 = float(sub_high_down.mean()) if n1 > 0 else None
        m2 = float(sub_high_up.mean()) if n2 > 0 else None
        results[f"crowding_share|h{h}_chg"] = {
            "high_down": {"n": n1, "mean_ic": round(m1, 4) if m1 is not None else None},
            "high_up": {"n": n2, "mean_ic": round(m2, 4) if m2 is not None else None},
        }

    # ---- D: dist_high250 × crowding_share 交互 ----
    dh_pct = pct["dist_high250"]
    grp = _interaction_dist_crowding(dh_pct, crowd_pct, window)
    grp_rel = _group_forward_return(rel[20], grp)
    # 逐日组间 Spearman：group label vs forward return
    grp_ic_20 = []
    for d in window:
        g = grp.loc[d].to_numpy(dtype=float)
        r = rel[20].loc[d].to_numpy(dtype=float) if d in rel[20].index else np.full(len(grp.columns), np.nan)
        ok = np.isfinite(g) & np.isfinite(r)
        if ok.sum() >= 10:
            rho = spearman(g, r, min_n=10)
            grp_ic_20.append(rho)
        else:
            grp_ic_20.append(np.nan)
    grp_ic_s = pd.Series(grp_ic_20, index=window)
    grp_boot = block_boot(grp_ic_s.to_numpy(), grp_ic_s.to_numpy(),
                          statistic=lambda a, _y: float(np.mean(a)),
                          block=BOOT_BLOCK, n_boot=BOOT_N,
                          seed=random_seed("V5", "interaction", "dist_x_crowd", 20))
    results["interaction_dist_x_crowd_h20"] = {
        "mean_grp_ic": round(float(grp_ic_s.mean()), 4) if np.isfinite(grp_ic_s.to_numpy()).any() else None,
        "boot_p": round(grp_boot.get("p"), 4) if grp_boot.get("p") is not None else None,
        "ci_lo": round(grp_boot.get("lo"), 4) if grp_boot.get("lo") is not None else None,
        "ci_hi": round(grp_boot.get("hi"), 4) if grp_boot.get("hi") is not None else None,
        "n_days": int(np.isfinite(grp_ic_s.to_numpy()).sum()),
    }

    # ---- E: 行业子集 ----
    cyclic_close = ind_close[list(STRONG_CYCLIC)]
    def_close = ind_close[list(DEFENSIVE)]
    for label, sub_close in (("cyclic", cyclic_close), ("defensive", def_close)):
        sub_pct = cs.expanding_pct(sub_close / sub_close.rolling(250).max() - 1.0)
        sub_rel = cs.forward_relative(sub_close, hs, 20)
        sub_ic = cs.daily_ic(sub_pct, sub_rel, min_n=3)
        n = int(np.isfinite(sub_ic.to_numpy()).sum())
        m = float(sub_ic.mean()) if n > 0 else None
        results[f"dist_high250|h20_{label}"] = {"n_days": n, "mean_ic": round(m, 4) if m is not None else None}

    # ---- 写产物 ----
    payload = {
        "experiment": "V5_factor_deep_2026-12-17",
        "window": f"{WINDOW_START}→{window.max().strftime('%Y-%m-%d')}",
        "n_days": len(window),
        "n_industries": len(industries),
        "state_source": "mood_cn_stress.csv state column",
        "state_counts": {st: int((state == st).sum()) for st in STATE_ORDER},
        "results": results,
        "note": "R4 修复后 sw_industries 7日系统缺口已线性插值；dist_high250 rolling250 毒化已消除。"
                "状态分层样本量：stress+capitulation 仅 96 天，bootstrap 功率极低，仅做描述性披露。",
    }
    core.atomic_write_text(OUT_DIR / "panel_v5.json", json.dumps(payload, ensure_ascii=False, indent=1))

    # ---- md ----
    lines = [
        "# V5 因子有效性深化（2026-12-17）", "",
        f"> 窗口 {payload['window']}（{payload['n_days']} 交易日），{payload['n_industries']} 行业。",
        f"> 状态分布：{payload['state_counts']}", "",
        "## dist_high250 状态分层", "",
        "| 状态 | n_days | mean IC | boot p | CI95 |",
        "|---|---|---|---|---|",
    ]
    for h in (20, 60):
        key = f"dist_high250|h{h}_state"
        lines.append(f"\n### h={h}\n")
        lines.append("| 状态 | n_days | mean IC | boot p | CI95 |")
        lines.append("|---|---|---|---|---|")
        for r in results[key]["per_state"]:
            lines.append(f"| {r['state']} | {r['n_days']} | {_f(r['mean_ic'])} | {_f(r['boot_p'])} | [{_f(r['ci_lo'])}, {_f(r['ci_hi'])}] |")
        hd = results[key]["high_vs_low"]
        lines.append(f"\nstress+capitulation vs calm：obs diff={_f(hd['obs_diff'])}，p={_f(hd['diff_p'])}（n_high={hd['n_high']}，n_low={hd['n_low']}）")

    lines += ["", "## crowding_share 状态分层", ""]
    for h in (20, 60):
        key = f"crowding_share|h{h}_state"
        lines.append(f"\n### h={h}\n")
        lines.append("| 状态 | n_days | mean IC | boot p | CI95 |")
        lines.append("|---|---|---|---|---|")
        for r in results[key]["per_state"]:
            lines.append(f"| {r['state']} | {r['n_days']} | {_f(r['mean_ic'])} | {_f(r['boot_p'])} | [{_f(r['ci_lo'])}, {_f(r['ci_hi'])}] |")
        hd = results[key]["high_vs_low"]
        lines.append(f"\nstress+capitulation vs calm：obs diff={_f(hd['obs_diff'])}，p={_f(hd['diff_p'])}（n_high={hd['n_high']}，n_low={hd['n_low']}）")

    lines += ["", "## crowding_share 变化率分层（高位 expanding pct≥0.7）", ""]
    for h in (20, 60):
        key = f"crowding_share|h{h}_chg"
        r = results[key]
        lines.append(f"- h={h}：高位+5日变化<0：n={r['high_down']['n']}，mean IC={_f(r['high_down']['mean_ic'])}；"
                     f"高位+变化≥0：n={r['high_up']['n']}，mean IC={_f(r['high_up']['mean_ic'])}")

    lines += ["", "## dist_high250 × crowding_share 交互（h20）", ""]
    ir = results["interaction_dist_x_crowd_h20"]
    lines.append(f"- 组标签 vs 未来相对收益逐日 Spearman：mean={_f(ir['mean_grp_ic'])}，p={_f(ir['boot_p'])}，n_days={ir['n_days']}")
    lines.append(f"- CI95=[{_f(ir['ci_lo'])}, {_f(ir['ci_hi'])}]")

    lines += ["", "## 行业子集 dist_high250|h20", ""]
    for label in ("cyclic", "defensive"):
        r = results[f"dist_high250|h20_{label}"]
        lines.append(f"- {label}：n={r['n_days']}，mean IC={_f(r['mean_ic'])}")

    lines += ["", "## 披露", "", payload["note"], ""]
    core.atomic_write_text(OUT_DIR / "panel_v5.md", "\n".join(lines) + "\n")

    return payload


def _f(x):
    if x is None:
        return "—"
    try:
        if np.isnan(x):
            return "—"
    except TypeError:
        return str(x)
    return f"{float(x):.4f}"


def main() -> int:
    payload = run(root=DATA)
    print(json.dumps({"experiment": payload["experiment"],
                      "n_days": payload["n_days"],
                      "state_counts": payload["state_counts"],
                      "results_keys": list(payload["results"].keys())}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
