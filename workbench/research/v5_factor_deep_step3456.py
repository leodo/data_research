# -*- coding: utf-8 -*-
"""V5 Step 3-6：因子冗余矩阵 + 行业轮动 + dispersion 候选化 + 左尾预登记。

零网络；只读 data/ 缓存。产物 data/research/v5_factor_deep/panel_v5_step3456.json。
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

# 因子清单（与 P2c 同口径）
FACTOR_NAMES = ("mom60", "mom250", "dist_high250", "rv20",
                "breadth_ma200", "crowding_share", "breadth_divergence",
                "industry_pe_pct_exp")


def _load_cn_stress(root: Path, window: pd.DatetimeIndex) -> pd.Series:
    df = pd.read_csv(root / "mood_cn_stress.csv")
    df["date"] = pd.to_datetime(df["date"])
    s = df.set_index("date")["state"].reindex(window)
    return s.fillna("calm")


def _load_dispersion(root: Path, window: pd.DatetimeIndex) -> pd.Series:
    ind_close = cs.load_industry_closes(root)
    ind_close = ind_close.reindex(window)
    rets = ind_close.pct_change(fill_method=None)
    disp = rets.std(axis=1)
    return disp


def _load_iv_inversion(root: Path, window: pd.DatetimeIndex) -> pd.Series:
    """从 option_chain eod cache 构建 iv_inversion slope_pp 序列。"""
    import gzip
    eod_dir = root / "option_chain" / "cache" / "eod"
    hs = pd.read_csv(root / "mood_hs300.csv")
    hs["date"] = pd.to_datetime(hs["date"])
    hs_map = dict(zip(hs["date"].dt.strftime("%Y-%m-%d"), hs["hs300"]))
    slope_pp = pd.Series(index=window, dtype=float)
    if not eod_dir.exists():
        return slope_pp
    for p in sorted(eod_dir.glob("*.json.gz")):
        stem = p.stem.split(".")[0]
        d = pd.Timestamp(stem)
        if d not in window:
            continue
        try:
            obj = json.loads(gzip.decompress(p.read_bytes()))
            rows = obj.get("rows") or []
            rows_300 = [r for r in rows if str(r.get("underlying")) == "000300"]
            S = hs_map.get(stem)
            if S is None or len(rows_300) < 3:
                continue
            # slope_pp = (近月平值IV - 远月平值IV) / 平值IV * 100
            # 简化：用最近到期日+最远到期日的平值档位 IV 均值差
            by_expiry = {}
            for r in rows_300:
                exp = str(r.get("expire_date", ""))
                strike = float(r.get("strike", 0))
                iv_raw = r.get("iv")
                if iv_raw is None:
                    continue
                iv = float(iv_raw)
                if iv > 0 and strike > 0:
                    by_expiry.setdefault(exp, []).append((strike, iv))
            if len(by_expiry) < 2:
                continue
            exps = sorted(by_expiry.keys())
            near_exp, far_exp = exps[0], exps[-1]
            near_ivs = [iv for s, iv in by_expiry[near_exp] if abs(s - S) / S < 0.05]
            far_ivs = [iv for s, iv in by_expiry[far_exp] if abs(s - S) / S < 0.05]
            if near_ivs and far_ivs:
                near_mean = np.mean(near_ivs)
                far_mean = np.mean(far_ivs)
                slope_pp.loc[d] = (near_mean - far_mean) / near_mean * 100.0 if near_mean > 0 else np.nan
        except (OSError, ValueError, json.JSONDecodeError, KeyError) as e:
            print(f"[v5_step3456] {d} 曲面斜率跳过: {type(e).__name__}")
            continue
    return slope_pp


def _partial_ic(ic_a: pd.Series, ic_b: pd.Series, dates: pd.DatetimeIndex) -> tuple[float | None, int]:
    """控制 ic_b 后 ic_a 的残余 IC：逐日横截面 Spearman(a_resid, rel) 不可行（无 rel），
    改为逐日双有限日上 ic_a 对 ic_b 残差化后的 Pearson。"""
    pair = pd.concat([ic_a.rename("a"), ic_b.rename("b")], axis=1).dropna()
    if len(pair) < 30:
        return None, len(pair)
    # 回归残差
    b = pair["b"].to_numpy()
    a = pair["a"].to_numpy()
    # 简单线性残差
    coef = np.cov(a, b)[0, 1] / np.var(b) if np.var(b) > 0 else 0.0
    resid = a - coef * b
    r = float(np.corrcoef(resid, b)[0, 1])
    return r, len(pair)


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
    mkt_breadth, _ = cs.compute_market_breadth(above_v, window)
    crowding, _ = cs.compute_crowding(amount, ind_mat_daily, window, industries)

    # ---- 因子原始值 + expanding 分位 ----
    raw = cs.raw_factors(ind_close, breadth, crowding)
    pct = {f: cs.expanding_pct(raw[f]) for f in cs.LEGACY_FACTOR_ORDER}
    mkt_breadth_pct = cs.expanding_pct(mkt_breadth.to_frame("mkt"))["mkt"]
    div_raw = cs.divergence_raw(pct["breadth_ma200"], mkt_breadth_pct)
    pct["breadth_divergence"] = cs.expanding_pct(div_raw)

    pe_wide = cs.load_industry_pe_wide(root)
    if not pe_wide.empty:
        pe_wide = pe_wide.reindex(columns=industries)
        pct["industry_pe_pct_exp"] = cs.pe_factor_pct(pe_wide, window, lag=cs.PE_PUB_LAG)

    # ---- 市场级时序因子 ----
    disp = _load_dispersion(root, window)
    disp_pct = disp.expanding(min_periods=EXPANDING_MIN).apply(
        lambda x: (x <= x.iloc[-1]).mean() if len(x) >= EXPANDING_MIN else np.nan, raw=False)
    iv_slope = _load_iv_inversion(root, window)
    cn_stress = _load_cn_stress(root, window)

    # ---- 相对收益 + 逐日 IC ----
    rel = {h: cs.forward_relative(ind_close, hs, h) for h in (5, 20, 60)}
    ic = {}
    for f in FACTOR_NAMES:
        for h in (20, 60):
            ic[(f, h)] = cs.daily_ic(pct[f], rel[h])

    results = {}

    # ======== Step 3: 因子冗余矩阵 ========
    # 3a: 逐日 IC 序列两两 Pearson r（同日双有限日）
    ic_corr = []
    names = list(FACTOR_NAMES)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            for h in (20, 60):
                r, n = _partial_ic(ic[(a, h)], ic[(b, h)], window)
                ic_corr.append({"a": a, "b": b, "h": h, "pearson_r": round(r, 3) if r is not None else None, "n_days": n})

    # 3b: 横截面 Spearman 均值（因子分位矩阵两两）
    xsec_corr = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            vals = []
            for d in window:
                xx = pct[a].loc[d].to_numpy(dtype=float)
                yy = pct[b].loc[d].to_numpy(dtype=float)
                ok = np.isfinite(xx) & np.isfinite(yy)
                if ok.sum() < 20:
                    continue
                r = spearman(xx, yy, min_n=20)
                if np.isfinite(r):
                    vals.append(r)
            xsec_corr.append({"a": a, "b": b, "xsec_spearman_mean": round(float(np.mean(vals)), 3) if vals else None, "n_days": len(vals)})

    # 3c: 时序因子 vs cn_stress level 相关
    stress_num = cn_stress.map({"calm": 0, "watch": 1, "stress": 2, "capitulation": 3}).astype(float)
    time_series_corr = []
    for name, series in [("disp_pct", disp_pct), ("iv_slope", iv_slope)]:
        pair = pd.concat([series.rename("a"), stress_num.rename("b")], axis=1).dropna()
        if len(pair) >= 30:
            r = float(np.corrcoef(pair["a"], pair["b"])[0, 1])
            time_series_corr.append({"factor": name, "vs_cn_stress_pearson": round(r, 3), "n_days": len(pair)})

    # 3d: 残余 IC（控制 cn_stress 后）：逐日 IC vs stress_num 残差化
    residual_ic = []
    for f in names:
        for h in (20, 60):
            pair = pd.concat([ic[(f, h)].rename("ic"), stress_num.rename("s")], axis=1).dropna()
            if len(pair) < 30:
                residual_ic.append({"factor": f, "h": h, "residual_ic": None, "n_days": len(pair)})
                continue
            s = pair["s"].to_numpy()
            icv = pair["ic"].to_numpy()
            coef = np.cov(icv, s)[0, 1] / np.var(s) if np.var(s) > 0 else 0.0
            resid = icv - coef * s
            m = float(np.mean(resid))
            residual_ic.append({"factor": f, "h": h, "residual_ic": round(m, 4), "n_days": len(pair),
                               "raw_ic_mean": round(float(icv.mean()), 4)})

    results["step3_redundancy"] = {
        "ic_pair_corr": ic_corr,
        "xsec_spearman": xsec_corr,
        "time_series_vs_cn_stress": time_series_corr,
        "residual_ic_after_cn_stress": residual_ic,
    }

    # ======== Step 4: 行业轮动 ========
    # 相对动量：过去 h_lookback 日行业收益 − hs300 收益，预测未来 h_fwd 日相对收益
    rot_rows = []
    for lookback in (20, 60, 120):
        mom_rel = (ind_close / ind_close.shift(lookback) - 1.0).sub(
            hs / hs.shift(lookback) - 1.0, axis=0)
        for h_fwd in (5, 20, 60):
            fwd_rel = rel[h_fwd]
            # 逐日横截面 Spearman
            ic_series = []
            for d in window:
                x = mom_rel.loc[d].to_numpy(dtype=float)
                y = fwd_rel.loc[d].to_numpy(dtype=float) if d in fwd_rel.index else np.full(len(industries), np.nan)
                ok = np.isfinite(x) & np.isfinite(y)
                if ok.sum() >= 20:
                    r = spearman(x, y, min_n=20)
                    ic_series.append(r)
                else:
                    ic_series.append(np.nan)
            ic_s = pd.Series(ic_series, index=window)
            n = int(np.isfinite(ic_s.to_numpy()).sum())
            m = float(ic_s.mean()) if n > 0 else None
            if n >= 50:
                seed = random_seed("V5", "rotation", lookback, h_fwd)
                bb = block_boot(ic_s.to_numpy(), ic_s.to_numpy(),
                               statistic=lambda a, _y: float(np.mean(a)),
                               block=BOOT_BLOCK, n_boot=BOOT_N, seed=seed)
                p = bb.get("p")
                lo, hi = bb.get("lo"), bb.get("hi")
            else:
                p, lo, hi = None, None, None
            rot_rows.append({"lookback": lookback, "h_fwd": h_fwd, "n_days": n,
                            "mean_ic": round(m, 4) if m is not None else None,
                            "boot_p": round(p, 4) if p is not None else None,
                            "ci_lo": round(lo, 4) if lo is not None else None,
                            "ci_hi": round(hi, 4) if hi is not None else None})

    # 反转检验：过去 h_fwd 日收益预测未来同窗反转（负相关）
    rev_rows = []
    for h in (5, 20, 60):
        past_ret = ind_close / ind_close.shift(h) - 1.0
        fwd_ret = ind_close.shift(-h) / ind_close - 1.0
        ic_series = []
        for d in window:
            x = past_ret.loc[d].to_numpy(dtype=float)
            y = fwd_ret.loc[d].to_numpy(dtype=float) if d in fwd_ret.index else np.full(len(industries), np.nan)
            ok = np.isfinite(x) & np.isfinite(y)
            if ok.sum() >= 20:
                r = spearman(x, y, min_n=20)
                ic_series.append(r)
            else:
                ic_series.append(np.nan)
        ic_s = pd.Series(ic_series, index=window)
        n = int(np.isfinite(ic_s.to_numpy()).sum())
        m = float(ic_s.mean()) if n > 0 else None
        if n >= 50:
            seed = random_seed("V5", "reversal", h)
            bb = block_boot(ic_s.to_numpy(), ic_s.to_numpy(),
                           statistic=lambda a, _y: float(np.mean(a)),
                           block=BOOT_BLOCK, n_boot=BOOT_N, seed=seed)
            p = bb.get("p")
        else:
            p = None
        rev_rows.append({"h": h, "n_days": n, "mean_ic": round(m, 4) if m is not None else None,
                        "boot_p": round(p, 4) if p is not None else None})

    results["step4_rotation"] = {"relative_momentum": rot_rows, "reversal": rev_rows}

    # ======== Step 5: industry_ret_dispersion 候选化 ========
    # 5a: dispersion 变化预测：disp_pct 高位（≥0.9）且 5日变化<0 vs ≥0 → 未来 h 日 hs300 收益
    disp_chg = disp.pct_change(5, fill_method=None)
    high_disp = disp_pct >= 0.9
    declining = disp_chg < 0
    fwd_h5 = hs.shift(-5) / hs - 1.0
    fwd_h20 = hs.shift(-20) / hs - 1.0

    # 分组 mean forward return
    for label, mask in [("high_declining", high_disp & declining),
                         ("high_rising", high_disp & ~declining),
                         ("low", ~high_disp)]:
        sub5 = fwd_h5[mask]
        sub20 = fwd_h20[mask]
        n5 = int(np.isfinite(sub5.to_numpy()).sum())
        n20 = int(np.isfinite(sub20.to_numpy()).sum())
        m5 = float(sub5.mean()) if n5 > 0 else None
        m20 = float(sub20.mean()) if n20 > 0 else None
        results.setdefault("step5_dispersion", {})[label] = {
            "n_days": max(n5, n20),
            "fwd_h5_mean": round(m5, 4) if m5 is not None else None,
            "fwd_h20_mean": round(m20, 4) if m20 is not None else None,
        }

    # 5b: dispersion vs cn_stress 交互：高 dispersion + stress vs 高 dispersion + calm
    stress_mask = cn_stress.isin(("stress", "capitulation"))
    for label, mask in [("high_disp_stress", high_disp & stress_mask),
                         ("high_disp_calm", high_disp & ~stress_mask)]:
        sub5 = fwd_h5[mask]
        sub20 = fwd_h20[mask]
        n5 = int(np.isfinite(sub5.to_numpy()).sum())
        n20 = int(np.isfinite(sub20.to_numpy()).sum())
        m5 = float(sub5.mean()) if n5 > 0 else None
        m20 = float(sub20.mean()) if n20 > 0 else None
        results["step5_dispersion"][label] = {
            "n_days": max(n5, n20),
            "fwd_h5_mean": round(m5, 4) if m5 is not None else None,
            "fwd_h20_mean": round(m20, 4) if m20 is not None else None,
        }

    # 5c: dispersion 逐行业方向：高 dispersion 日各行业的未来 20 日相对收益均值
    disp_ind_rows = []
    high_days = window[high_disp]
    if len(high_days) >= 30:
        for ind in industries:
            sub = rel[20].loc[high_days, ind]
            m = float(sub.mean()) if np.isfinite(sub.to_numpy()).any() else None
            disp_ind_rows.append({"industry": ind, "n_days": int(np.isfinite(sub.to_numpy()).sum()),
                                  "mean_rel_fwd_h20": round(m, 4) if m is not None else None})
        disp_ind_rows.sort(key=lambda x: x["mean_rel_fwd_h20"] if x["mean_rel_fwd_h20"] is not None else 0)
    results["step5_dispersion"]["per_industry_high_disp"] = disp_ind_rows

    # ======== Step 6: 左尾预登记 ========
    # 定义触发：rv20 expanding pct ≥ 0.70 AND margin balance_ratio expanding pct ≥ 0.90
    margin = pd.read_csv(root / "mood_margin.csv")
    margin["date"] = pd.to_datetime(margin["date"])
    margin_pct = margin.set_index("date")["balance_ratio"].reindex(window)
    margin_pct = margin_pct.expanding(min_periods=EXPANDING_MIN).apply(
        lambda x: (x <= x.iloc[-1]).mean() if len(x) >= EXPANDING_MIN else np.nan, raw=False)
    rv20 = hs.rolling(20).std()
    rv20_pct = rv20.expanding(min_periods=EXPANDING_MIN).apply(
        lambda x: (x <= x.iloc[-1]).mean() if len(x) >= EXPANDING_MIN else np.nan, raw=False)
    lt_fired = (rv20_pct >= 0.70) & (margin_pct >= 0.90)
    n_lt = int(lt_fired.sum())
    # 状态日计数规则：stress + capitulation 累计
    n_stress_days = int(stress_mask.sum())
    results["step6_lefttail_prereg"] = {
        "trigger_def": "rv20 expanding pct>=0.70 AND margin balance_ratio expanding pct>=0.90",
        "n_fired": n_lt,
        "n_stress_capitulation_days": n_stress_days,
        "target_n_state": 500,
        "power_status": "insufficient" if n_lt < 500 else "sufficient",
        "test_protocol": "n_state>=500 后：触发日 vs 非触发日未来 h5/h20 hs300 收益均值差 block bootstrap（block=20, n_boot=1200）；raw p<0.05 且同号维持→候选卡；q>0.10→true_null_candidate",
        "lag_rule": "T日触发→T+1开盘执行（左尾触发多为盘中/收盘前确认，T+1执行无显著滑点）",
        "state_count_rule": "cn_stress state ∈ {stress, capitulation} 累计天数；当前仅 96 天，目标 500",
    }

    # ---- 写产物 ----
    payload = {
        "experiment": "V5_factor_deep_step3456_2026-12-17",
        "window": f"{WINDOW_START}→{window.max().strftime('%Y-%m-%d')}",
        "n_days": len(window),
        "results": results,
    }
    core.atomic_write_text(OUT_DIR / "panel_v5_step3456.json", json.dumps(payload, ensure_ascii=False, indent=1))

    # ---- md ----
    lines = ["# V5 因子深化 Step 3-6（2026-12-17）", ""]

    lines += ["## Step 3: 因子冗余矩阵", "",
              "### 残余 IC（控制 cn_stress 后）", "",
              "| 因子 | h | raw IC mean | residual IC | n_days |",
              "|---|---|---|---|---|"]
    for r in results["step3_redundancy"]["residual_ic_after_cn_stress"]:
        lines.append(f"| {r['factor']} | {r['h']} | {_f(r['raw_ic_mean'])} | {_f(r['residual_ic'])} | {r['n_days']} |")

    lines += ["", "### 时序因子 vs cn_stress", ""]
    for r in results["step3_redundancy"]["time_series_vs_cn_stress"]:
        lines.append(f"- {r['factor']} vs cn_stress Pearson r={_f(r['vs_cn_stress_pearson'])}（n={r['n_days']}）")

    lines += ["", "## Step 4: 行业轮动", "",
              "### 相对动量（过去 lookback 日行业超额收益 → 未来 h_fwd 日相对收益）", "",
              "| lookback | h_fwd | n_days | mean IC | boot p | CI95 |",
              "|---|---|---|---|---|---|"]
    for r in results["step4_rotation"]["relative_momentum"]:
        lines.append(f"| {r['lookback']} | {r['h_fwd']} | {r['n_days']} | {_f(r['mean_ic'])} | {_f(r['boot_p'])} | [{_f(r['ci_lo'])}, {_f(r['ci_hi'])}] |")

    lines += ["", "### 反转检验（过去 h 日收益 → 未来同窗收益）", "",
              "| h | n_days | mean IC | boot p |",
              "|---|---|---|---|"]
    for r in results["step4_rotation"]["reversal"]:
        lines.append(f"| {r['h']} | {r['n_days']} | {_f(r['mean_ic'])} | {_f(r['boot_p'])} |")

    lines += ["", "## Step 5: industry_ret_dispersion 候选化", "",
              "### 分组未来收益", "",
              "| 组 | n_days | fwd h5 mean | fwd h20 mean |",
              "|---|---|---|---|"]
    for k in ("high_declining", "high_rising", "low", "high_disp_stress", "high_disp_calm"):
        r = results["step5_dispersion"].get(k, {})
        lines.append(f"| {k} | {r.get('n_days', '—')} | {_f(r.get('fwd_h5_mean'))} | {_f(r.get('fwd_h20_mean'))} |")

    lines += ["", "### 高 dispersion 日各行业未来 h20 相对收益（top/bottom 5）", ""]
    ind_rows = results["step5_dispersion"].get("per_industry_high_disp", [])
    if ind_rows:
        lines.append("| 行业 | n_days | mean rel fwd h20 |")
        lines.append("|---|---|---|")
        for r in ind_rows[:5]:
            lines.append(f"| {r['industry']} | {r['n_days']} | {_f(r['mean_rel_fwd_h20'])} |")
        lines.append("| ... | ... | ... |")
        for r in ind_rows[-5:]:
            lines.append(f"| {r['industry']} | {r['n_days']} | {_f(r['mean_rel_fwd_h20'])} |")

    lines += ["", "## Step 6: 左尾预登记", ""]
    lt = results["step6_lefttail_prereg"]
    lines.append(f"- 触发定义：{lt['trigger_def']}")
    lines.append(f"- 当前触发天数：{lt['n_fired']}；stress+capitulation 天数：{lt['n_stress_capitulation_days']}；目标：{lt['target_n_state']}")
    lines.append(f"- 功率状态：{lt['power_status']}")
    lines.append(f"- 检验协议：{lt['test_protocol']}")
    lines.append(f"- 执行滞后：{lt['lag_rule']}")
    lines.append(f"- 状态计数规则：{lt['state_count_rule']}")

    core.atomic_write_text(OUT_DIR / "panel_v5_step3456.md", "\n".join(lines) + "\n")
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
    print(json.dumps({"experiment": payload["experiment"], "n_days": payload["n_days"],
                      "results_keys": list(payload["results"].keys())}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
