# -*- coding: utf-8 -*-
"""V3 P2 横截面行业面板跑批：写 data/research/cross_section/ 全部产物。

口径锁定见 docs/research/V3_P2_cross_section.md §预登记。零网络、同 seed 同结果。
运行：python -m workbench.research.cross_section_run          # P2 原 12 格（旧产物，不动）
      python -m workbench.research.cross_section_run --v2    # P2b 14 格（只写 panel_v2.*/ic_daily_p2b.csv/trial_entry_p2b.json）
"""
from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from workbench.paths import DATA
from workbench.research import cross_section as cs
from workbench.research.stats import bh_fdr, mde_ic, n_eff, random_seed, spearman

OUT_DIR = Path(DATA) / "research" / "cross_section"


def _fmt(x, nd=4):
    if x is None:
        return "—"
    try:
        if np.isnan(x):
            return "—"
    except TypeError:
        return str(x)
    return f"{float(x):.{nd}f}"


def run() -> dict:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # ---- 加载 ----
    ind_close_full = cs.load_industry_closes(DATA)
    if ind_close_full.empty:
        raise RuntimeError("sw_industries 无可用行业指数")
    industries = sorted(ind_close_full.columns)
    hs_full = cs.load_hs300(DATA)
    hist = cs.load_hist(DATA)

    cal = pd.DatetimeIndex(hs_full.index)
    window = cal[cal >= pd.Timestamp(cs.WINDOW_START)]
    ind_close = ind_close_full.reindex(window)
    hs = hs_full.reindex(window)

    adj_full, adj_missing = cs.load_stock_frame(DATA, "stock_daily_adj", "close")
    daily_full, daily_missing = cs.load_stock_frame(DATA, "stock_daily", "amount")
    adj_codes = list(adj_full.columns)
    daily_codes = list(daily_full.columns)
    adj_close = adj_full.reindex(window)
    amount = daily_full.reindex(window)

    # ---- 点时归属（adj / daily 两宇宙各自对齐列序）----
    ind_mat_adj = cs.build_attribution(hist, window, adj_codes, industries)
    ind_mat_daily = cs.build_attribution(hist, window, daily_codes, industries)
    cov_adj = cs.attribution_coverage(ind_mat_adj, industries)
    cov_daily = cs.attribution_coverage(ind_mat_daily, industries)
    hist_codes = set(hist["hist"].keys())
    adj_no_hist = sum(1 for c in adj_codes if c not in hist_codes)

    # ---- breadth / crowding ----
    breadth, breadth_stats = cs.compute_breadth(adj_close, ind_mat_adj, window, industries)
    crowding, crowding_stats = cs.compute_crowding(amount, ind_mat_daily, window, industries)

    # ---- 因子原始值 + expanding 分位 ----
    raw = cs.raw_factors(ind_close, breadth, crowding)
    pct = {f: cs.expanding_pct(raw[f]) for f in cs.LEGACY_FACTOR_ORDER}

    # ---- 相对收益 + 逐日 IC ----
    rel = {h: cs.forward_relative(ind_close, hs, h) for h in cs.HORIZONS}
    ic = {(f, h): cs.daily_ic(pct[f], rel[h]) for f in cs.LEGACY_FACTOR_ORDER for h in cs.HORIZONS}

    ic_rows = []
    for (f, h), s in ic.items():
        pf, rh = pct[f], rel[h]
        for d, v in s.items():
            x = pf.loc[d].to_numpy(dtype=float)
            y = rh.loc[d].to_numpy(dtype=float) if d in rh.index \
                else np.full(len(pf.columns), np.nan)
            ok = np.isfinite(x) & np.isfinite(y)
            ic_rows.append({"date": d.strftime("%Y-%m-%d"), "factor": f, "h": h,
                            "ic": None if not np.isfinite(v) else round(float(v), 6),
                            "n_ind": int(ok.sum())})
    ic_daily = pd.DataFrame(ic_rows)
    ic_daily.to_csv(OUT_DIR / "ic_daily.csv", index=False)

    # ---- 主族 bootstrap + BH ----
    cells = []
    for f in cs.LEGACY_FACTOR_ORDER:
        for h in cs.HORIZONS:
            s = ic[(f, h)]
            b = cs.cell_bootstrap(s, f, h, tag="mean")
            n_days = int(np.isfinite(s.to_numpy()).sum())
            ne = n_eff(max(n_days, 1), h)
            cells.append({
                "factor": f, "h": h,
                "mean_ic": b.get("observed"), "ci_lo": b.get("lo"), "ci_hi": b.get("hi"),
                "se": b.get("se"), "p": b.get("p"), "p_floor": b.get("p_floor"),
                "n_days": n_days, "n_eff": round(ne, 1), "mde": round(float(mde_ic(ne)), 4),
                "seed": b["seed"],
            })
    ps = [c["p"] if c["p"] is not None else 1.0 for c in cells]
    qs = bh_fdr(ps)
    for c, q in zip(cells, qs):
        c["q"] = float(q)
        c["sig_q05"] = bool(q < 0.05)

    # ---- 严格切分 ----
    train_dates, holdout_dates = cs.strict_split(window)
    for c in cells:
        f, h = c["factor"], c["h"]
        s = ic[(f, h)]
        tb = cs.cell_bootstrap(s, f, h, dates=train_dates, tag="train")
        hb = cs.cell_bootstrap(s, f, h, dates=holdout_dates, tag="holdout")
        c["train_mean_ic"] = tb.get("observed")
        c["train_p"] = tb.get("p")
        c["train_sel"] = bool(tb.get("p") is not None and tb["p"] < 0.10)
        c["holdout_mean_ic"] = hb.get("observed")
        c["holdout_p"] = hb.get("p")
        c["holdout_n_days"] = int(np.isfinite(s.reindex(holdout_dates).to_numpy()).sum())
        tm, hm = c["train_mean_ic"], c["holdout_mean_ic"]
        c["holdout_same_sign"] = bool(tm is not None and hm is not None
                                      and tm != 0 and hm != 0
                                      and np.sign(tm) == np.sign(hm))
        c["confirmed_candidate"] = bool(c["train_sel"] and c["holdout_same_sign"])

    holdout_json = {
        "train_end": cs.TRAIN_END, "holdout_start": cs.HOLDOUT_START,
        "train_n_days": len(train_dates), "holdout_n_days": len(holdout_dates),
        "select_rule": "train raw p<0.10",
        "selected": [c["factor"] + "|h" + str(c["h"]) for c in cells if c["train_sel"]],
        "cells": cells,
    }
    (OUT_DIR / "holdout.json").write_text(
        json.dumps(holdout_json, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---- 状态条件补充轨（底部共振>=60，复用 states.compute_states）----
    from workbench.research.states import compute_states
    mood = json.loads((Path(DATA) / "mood_data.json").read_text(encoding="utf-8"))
    turn = pd.DataFrame(mood["turning_panel"]["history"])
    states = compute_states(hs_full, turn)
    bottom = states["底部共振>=60"].reindex(window).fillna(False)
    n_state_days = int(bottom.sum())
    state_rows = []
    for f in cs.LEGACY_FACTOR_ORDER:
        for h in cs.HORIZONS:
            s = ic[(f, h)]
            r = cs.state_diff_boot(s[bottom], s[~bottom], f, h)
            state_rows.append({"factor": f, "h": h, **r,
                               "mean_ic_state": float(s[bottom].mean()) if np.isfinite(s[bottom].to_numpy()).any() else None,
                               "mean_ic_rest": float(s[~bottom].mean()) if np.isfinite(s[~bottom].to_numpy()).any() else None})
    (OUT_DIR / "states_conditional.json").write_text(
        json.dumps({"state": "底部共振>=60", "state_def": "workbench.research.states.compute_states（与 D2 同口径）",
                    "n_state_days_window": n_state_days, "cells": state_rows},
                   ensure_ascii=False, indent=1), encoding="utf-8")

    # ---- 探索层：31 行业 × 6 因子 × 2h，时序 Spearman + block bootstrap ----
    explor = []
    for i, ind in enumerate(industries):
        for f in cs.LEGACY_FACTOR_ORDER:
            x = pct[f][ind]
            for h in cs.HORIZONS:
                y = rel[h][ind]
                ok = np.isfinite(x.to_numpy()) & np.isfinite(y.to_numpy())
                obs = spearman(x.to_numpy(), y.to_numpy(), min_n=250) if ok.sum() >= 250 else None
                seed = random_seed("V3_P2", "ind", ind, f, h)
                bb = None
                try:
                    from workbench.research.stats import block_boot
                    bb = block_boot(x.to_numpy(), y.to_numpy(),
                                     statistic=lambda a, b: spearman(a, b, min_n=50),
                                     block=cs.BOOT_BLOCK, n_boot=cs.EXPLOR_BOOT_N, seed=seed)
                except Exception:  # noqa: BLE001
                    bb = None
                explor.append({"industry": ind, "factor": f, "h": h,
                               "rho": obs, "n_pairs": int(ok.sum()),
                               "p": bb.get("p") if bb else None,
                               "p_floor": bb.get("p_floor") if bb else None,
                               "ci_lo": bb.get("lo") if bb else None,
                               "ci_hi": bb.get("hi") if bb else None})
    explor_valid = [e for e in explor if e["p"] is not None]
    explor_valid.sort(key=lambda e: e["p"])
    top10 = explor_valid[:10]

    # ---- 覆盖率披露 ----
    ind_window_cov = {c: round(float(ind_close[c].notna().mean()), 4) for c in industries}
    first_pct_valid = {}
    for f in cs.LEGACY_FACTOR_ORDER:
        first_pct_valid[f] = {c: (pct[f][c].first_valid_index().strftime("%Y-%m-%d")
                                  if pct[f][c].first_valid_index() is not None else None)
                              for c in industries}
    ind_missing_by_year = ind_close.isna().groupby(window.year).mean().mean(axis=1).round(4)
    coverage = {
        "adj_universe_n": len(adj_codes),
        "adj_read_failed": adj_missing,
        "daily_universe_n": len(daily_codes),
        "daily_read_failed": daily_missing,
        "adj_codes_without_hist": adj_no_hist,
        "attribution_adj": cov_adj,
        "attribution_daily": cov_daily,
        "industry_index_window_coverage": ind_window_cov,
        "industry_close_missing_by_year": {str(k): float(v) for k, v in ind_missing_by_year.items()},
        "breadth": breadth_stats,
        "crowding": crowding_stats,
        "factor_first_valid_pct_date": first_pct_valid,
        "caliber_note": "行业收益用申万官方指数（市值/复权口径），breadth 用成分股后复权价等权占比——两者口径不同源，仅横截面排序可比；801960/801970/801980 起点 2021-07-30，expanding(250) 分位约 2022-08 后才就绪。",
        "rolling_poisoning_note": ("sw_industries 散布缺失日（逐年均值见 industry_close_missing_by_year：2016-2021 约 1%/年·行业、"
                                    "2022 约 2.5%、2026 约 3%）会毒化其后 250 交易日的 rolling(250).max()（默认 min_periods=250 要求满窗非 NaN）"
                                    "→ dist_high250 有效 IC 天仅 1058/2655（2022-2024 中位数仅 0-1 个行业有效），rv20 受 rolling20 轻度压低；"
                                    "mom60/mom250 为点式回看不受内点 NaN 影响。口径按预登记 rolling(250).max() 锁定，未事后放宽 min_periods。"),
    }

    # ---- panel.json ----
    meta = {
        "trial_id": "T_V3_P2",
        "as_of": datetime.now().isoformat(timespec="seconds") + "+08:00",
        "window_start": cs.WINDOW_START,
        "window_end": window.max().strftime("%Y-%m-%d"),
        "n_days_window": len(window),
        "n_industries": len(industries),
        "benchmark": "universe.load_benchmark('hs300')（mood_confirm.csv，回退 mood_data.json hs300_close）",
        "family": "6 因子 × h{20,60} = 12 格，BH q<0.05",
        "boot": f"block={cs.BOOT_BLOCK}, n_boot={cs.BOOT_N}, statistic=mean IC, seed=random_seed('V3_P2',tag,factor,h)",
        "min_daily_industries": cs.MIN_DAILY_INDUSTRIES,
        "min_constituents_breadth": cs.MIN_CONSTITUENTS_BREADTH,
        "expanding_min_periods": cs.EXPANDING_MIN_PERIODS,
        "spec_doc": "docs/research/V3_P2_cross_section.md §预登记",
    }
    panel = {"meta": meta, "cells": cells, "exploration_top10": top10,
             "states_conditional": state_rows, "coverage": coverage}
    (OUT_DIR / "panel.json").write_text(
        json.dumps(panel, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---- panel.md ----
    md = []
    md.append("# V3 P2 横截面行业面板结果（T_V3_P2）\n")
    md.append(f"> 口径锁定：[V3_P2_cross_section.md](../../../docs/research/V3_P2_cross_section.md) §预登记；跑数 as_of {meta['as_of']}。")
    md.append(f"> 窗口 {meta['window_start']}→{meta['window_end']}（{meta['n_days_window']} 交易日），{meta['n_industries']} 个申万一级行业指数；目标=行业未来 h 日收益−hs300 未来 h 日收益。\n")
    md.append("## 主族 12 格（逐日横截面 Spearman → 块 bootstrap block=20/n_boot=1200 → BH）\n")
    md.append("| 因子 | h | mean IC | CI95 | p | q | q<0.05 | n_days | n_eff | MDE |")
    md.append("|---|---|---|---|---|---|---|---|---|---|")
    for c in cells:
        md.append(f"| {c['factor']} | {c['h']} | {_fmt(c['mean_ic'])} | "
                  f"[{_fmt(c['ci_lo'])}, {_fmt(c['ci_hi'])}] | {_fmt(c['p'])} | {_fmt(c['q'])} | "
                  f"{'✅' if c['sig_q05'] else ''} | {c['n_days']} | {c['n_eff']} | {_fmt(c['mde'])} |")
    md.append("\n## 严格切分（train ≤2023-12-31 选格 raw p<0.10；holdout 2024-01-02+ 同号）\n")
    md.append("| 因子 | h | train mean IC | train p | 选格 | holdout mean IC | holdout p | 同号 | 可确证候选 |")
    md.append("|---|---|---|---|---|---|---|---|---|")
    for c in cells:
        md.append(f"| {c['factor']} | {c['h']} | {_fmt(c['train_mean_ic'])} | {_fmt(c['train_p'])} | "
                  f"{'✅' if c['train_sel'] else ''} | {_fmt(c['holdout_mean_ic'])} | {_fmt(c['holdout_p'])} | "
                  f"{'✅' if c['holdout_same_sign'] else ''} | {'✅' if c['confirmed_candidate'] else ''} |")
    md.append(f"\n选格数：{len(holdout_json['selected'])}；同号且入选（候选卡）："
              f"{sum(1 for c in cells if c['confirmed_candidate'])}。holdout 侧 2024+ 已被 D4/Tier2 看过（设计层污染），候选≠确证。\n")
    md.append("## 状态条件补充轨（底部共振>=60 状态日 vs 其余；raw p 不做 FDR）\n")
    md.append(f"状态日（窗内）：{n_state_days} 天。\n")
    md.append("| 因子 | h | IC(状态日) | IC(其余日) | 差值 | 差值 bootstrap p | n_state |")
    md.append("|---|---|---|---|---|---|---|")
    for r in state_rows:
        md.append(f"| {r['factor']} | {r['h']} | {_fmt(r['mean_ic_state'])} | {_fmt(r['mean_ic_rest'])} | "
                  f"{_fmt(r['observed'])} | {_fmt(r['p'])} | {r['n_state']} |")
    md.append("\n## 逐行业探索层 top10（raw p，不进主族、不做族 BH；p_floor=1/401≈0.0025，p=0 即低于分辨率下限）\n")
    md.append("| 行业 | 因子 | h | rho | p | p_floor | n_pairs |")
    md.append("|---|---|---|---|---|---|---|")
    for e in top10:
        md.append(f"| {e['industry']} | {e['factor']} | {e['h']} | {_fmt(e['rho'])} | "
                  f"{_fmt(e['p'])} | {_fmt(e['p_floor'])} | {e['n_pairs']} |")
    md.append(f"\n探索层共 {len(explor)} 格（31×6×2），raw p<0.05 共 {sum(1 for e in explor_valid if e['p'] < 0.05)} 格——仅事后注目，复活条件见 backlog 纪律。\n")
    md.append("## 覆盖率披露\n")
    md.append(f"- 点时归属（adj 宇宙 {len(adj_codes)} 只）：窗内逐日平均缺失率 {_fmt(cov_adj['mean_missing_ratio'])}，最大缺失率 {_fmt(cov_adj['max_missing_ratio'])}；daily 宇宙 {len(daily_codes)} 只平均缺失率 {_fmt(cov_daily['mean_missing_ratio'])}。归属缺失股票当日剔除。")
    md.append(f"- adj 读取失败文件 {adj_missing}，daily 读取失败文件 {daily_missing}；adj 宇宙中无 hist 记录股票 {adj_no_hist} 只。")
    md.append(f"- breadth 行业-日有效成分数<{cs.MIN_CONSTITUENTS_BREADTH} 计数：{breadth_stats['ind_days_below_min']}（有效行业-日 {breadth_stats['ind_days_valid']}）；行业指数窗内日历覆盖见 panel.json coverage.industry_index_window_coverage（801960/801970/801980 起点 2021-07-30）。")
    md.append(f"- crowding 全市场成交额缺失日：{crowding_stats['market_amount_missing_days']}/{crowding_stats['n_days']}。")
    md.append(f"- 行业指数逐日缺失率（年均值）：{ {k: v for k, v in coverage['industry_close_missing_by_year'].items()} }。")
    md.append(f"- **rolling 毒化披露**：{coverage['rolling_poisoning_note']}")
    md.append(f"- 口径说明：{coverage['caliber_note']}")
    md.append(f"- 逐因子 expanding(250) 分位首个就绪日期见 panel.json coverage.factor_first_valid_pct_date。")
    (OUT_DIR / "panel.md").write_text("\n".join(md), encoding="utf-8")

    # ---- trial_entry.json（schema 对齐 data/trial_log.json 现有条目；lead 合并）----
    n_sig = sum(1 for c in cells if c["sig_q05"])
    n_conf = sum(1 for c in cells if c["confirmed_candidate"])
    best = min(cells, key=lambda c: c["p"] if c["p"] is not None else 1.0)
    decision = ("主族 BH q<0.05 存活 %d/12，严格切分同号候选 %d/12；最强格 %s|h=%d（mean IC=%s，p=%s，q=%s）。"
                % (n_sig, n_conf, best["factor"], best["h"], _fmt(best["mean_ic"]), _fmt(best["p"]), _fmt(best["q"])))
    trial = {
        "id": "T_V3_P2",
        "ts": datetime.now().isoformat(timespec="seconds") + "+08:00",
        "round": "V3",
        "desc": "P2 横截面行业面板：6 因子（mom60/mom250/dist_high250/rv20/breadth_ma200/crowding_share，expanding250 PIT 分位）× h{20,60} 对行业相对收益（−hs300）逐日横截面 Spearman，块 bootstrap+BH，严格切分 ≤2023/2024+，状态条件补充轨（底部共振>=60）。",
        "spec_sha1": None,
        "spec": {
            "doc": "docs/research/V3_P2_cross_section.md §预登记",
            "family": "6 因子 × 2 horizon = 12 格 BH q<0.05",
            "boot": "block=20, n_boot=1200, statistic=mean daily IC, seed=random_seed",
            "split": "train ≤2023-12-31 raw p<0.10 选格；holdout 2024-01-02+ 同号",
            "states": "底部共振>=60（states.compute_states，D2 同口径），状态日 vs 其余均值差 bootstrap raw p",
            "exploration": "31 行业×6 因子×2h 时序 Spearman，仅报 top10 raw p 不进主族",
        },
        "n_tests": 12,
        "result": decision + f" 探索层 top10 raw p 见 panel.md；覆盖率披露见 panel.json coverage。",
        "decision": decision,
    }
    (OUT_DIR / "trial_entry.json").write_text(
        json.dumps(trial, ensure_ascii=False, indent=1), encoding="utf-8")

    return panel


# ---------------------------------------------------------------- P2b 辅助
def _ic_pair_corr(a: pd.Series, b: pd.Series) -> tuple[float | None, int]:
    """两逐日 IC 序列同日双有限日上的 Pearson r（共线性披露用）。"""
    pair = pd.concat([a.rename("a"), b.rename("b")], axis=1).dropna()
    if len(pair) < 30:
        return None, len(pair)
    return float(np.corrcoef(pair["a"], pair["b"])[0, 1]), len(pair)


def _mean_day_xsec_spearman(x: pd.DataFrame, y: pd.DataFrame,
                            min_n: int = cs.MIN_DAILY_INDUSTRIES) -> tuple[float | None, int]:
    """两因子分位矩阵的逐日横截面 Spearman 均值（≥min_n 有效对的日子才计）。"""
    vals = []
    for d in x.index:
        xx = x.loc[d].to_numpy(dtype=float)
        yy = y.loc[d].to_numpy(dtype=float)
        ok = np.isfinite(xx) & np.isfinite(yy)
        if ok.sum() < min_n:
            continue
        r = spearman(xx, yy, min_n=min_n)
        if np.isfinite(r):
            vals.append(r)
    return (float(np.mean(vals)) if vals else None), len(vals)


def _collinear_grade(r: float | None) -> str:
    """§P2b 预登记判级：|r|≥0.7 共线 / 0.5–0.7 中度 / 其余低。"""
    if r is None:
        return "无级（天数不足）"
    a = abs(r)
    if a >= 0.7:
        return "共线"
    if a >= 0.5:
        return "中度共线"
    return "低"


def run_v2() -> dict:
    """P2b：7 因子 × h{20,60} = 14 格。只写新产物 panel_v2.{json,md}、ic_daily_p2b.csv、
    trial_entry_p2b.json；不触碰 P2 原产物。旧 12 格运行时守卫：与 panel.json 逐格相等，否则 raise。
    口径全部同 §预登记/§P2b：同数据、同 seed、同计算路径；breadth_divergence 复用 breadth 分位链，
    above_v 逐股矩阵只算一次（行业/市场口径共享）。
    """
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # ---- 加载（与 run() 完全同口径）----
    ind_close_full = cs.load_industry_closes(DATA)
    if ind_close_full.empty:
        raise RuntimeError("sw_industries 无可用行业指数")
    industries = sorted(ind_close_full.columns)
    hs_full = cs.load_hs300(DATA)
    hist = cs.load_hist(DATA)

    cal = pd.DatetimeIndex(hs_full.index)
    window = cal[cal >= pd.Timestamp(cs.WINDOW_START)]
    ind_close = ind_close_full.reindex(window)
    hs = hs_full.reindex(window)

    adj_full, adj_missing = cs.load_stock_frame(DATA, "stock_daily_adj", "close")
    daily_full, daily_missing = cs.load_stock_frame(DATA, "stock_daily", "amount")
    adj_codes = list(adj_full.columns)
    daily_codes = list(daily_full.columns)
    adj_close = adj_full.reindex(window)
    amount = daily_full.reindex(window)

    ind_mat_adj = cs.build_attribution(hist, window, adj_codes, industries)
    ind_mat_daily = cs.build_attribution(hist, window, daily_codes, industries)
    cov_adj = cs.attribution_coverage(ind_mat_adj, industries)
    cov_daily = cs.attribution_coverage(ind_mat_daily, industries)
    hist_codes = set(hist["hist"].keys())
    adj_no_hist = sum(1 for c in adj_codes if c not in hist_codes)

    # ---- breadth：above_v 只算一次，行业/市场口径共享（§P2b 复用纪律）----
    above_v = cs.breadth_above_matrix(adj_close)
    breadth, breadth_stats = cs.compute_breadth(adj_close, ind_mat_adj, window, industries,
                                                above_v=above_v)
    mkt_breadth, mkt_breadth_stats = cs.compute_market_breadth(above_v, window)
    crowding, crowding_stats = cs.compute_crowding(amount, ind_mat_daily, window, industries)

    # ---- 因子原始值 + expanding 分位（7 因子；divergence 复用 breadth_ma200 分位链）----
    raw = cs.raw_factors(ind_close, breadth, crowding)
    pct = {f: cs.expanding_pct(raw[f]) for f in cs.LEGACY_FACTOR_ORDER}
    mkt_breadth_pct = cs.expanding_pct(mkt_breadth.to_frame("mkt"))["mkt"]
    div_raw = cs.divergence_raw(pct["breadth_ma200"], mkt_breadth_pct)
    pct["breadth_divergence"] = cs.expanding_pct(div_raw)

    # ---- 相对收益 + 逐日 IC（7×2=14）----
    rel = {h: cs.forward_relative(ind_close, hs, h) for h in cs.HORIZONS}
    ic = {(f, h): cs.daily_ic(pct[f], rel[h]) for f in cs.FACTOR_ORDER for h in cs.HORIZONS}

    ic_rows = []
    for (f, h), s in ic.items():
        pf, rh = pct[f], rel[h]
        for d, v in s.items():
            x = pf.loc[d].to_numpy(dtype=float)
            y = rh.loc[d].to_numpy(dtype=float) if d in rh.index \
                else np.full(len(pf.columns), np.nan)
            ok = np.isfinite(x) & np.isfinite(y)
            ic_rows.append({"date": d.strftime("%Y-%m-%d"), "factor": f, "h": h,
                            "ic": None if not np.isfinite(v) else round(float(v), 6),
                            "n_ind": int(ok.sum())})
    ic_daily = pd.DataFrame(ic_rows)
    ic_daily.to_csv(OUT_DIR / "ic_daily_p2b.csv", index=False)

    # ---- 主族 14 格 bootstrap + BH ----
    cells = []
    for f in cs.FACTOR_ORDER:
        for h in cs.HORIZONS:
            s = ic[(f, h)]
            b = cs.cell_bootstrap(s, f, h, tag="mean")
            n_days = int(np.isfinite(s.to_numpy()).sum())
            ne = n_eff(max(n_days, 1), h)
            cells.append({
                "factor": f, "h": h,
                "mean_ic": b.get("observed"), "ci_lo": b.get("lo"), "ci_hi": b.get("hi"),
                "se": b.get("se"), "p": b.get("p"), "p_floor": b.get("p_floor"),
                "n_days": n_days, "n_eff": round(ne, 1), "mde": round(float(mde_ic(ne)), 4),
                "seed": b["seed"],
            })
    ps = [c["p"] if c["p"] is not None else 1.0 for c in cells]
    qs = bh_fdr(ps)
    for c, q in zip(cells, qs):
        c["q"] = float(q)
        c["sig_q05"] = bool(q < 0.05)

    # ---- 旧 12 格 q 对照列（BH 族 12→14 机械漂移披露，不计扰动）----
    old_cells = {}
    old_panel_path = OUT_DIR / "panel.json"
    if old_panel_path.exists():
        old_panel = json.loads(old_panel_path.read_text(encoding="utf-8"))
        old_cells = {(c["factor"], c["h"]): c for c in old_panel["cells"]}
    for c in cells:
        oc = old_cells.get((c["factor"], c["h"]))
        c["old_q"] = oc.get("q") if oc else None
        c["old_sig_q05"] = oc.get("sig_q05") if oc else None

    # ---- 严格切分（14 格，口径同 P2）----
    train_dates, holdout_dates = cs.strict_split(window)
    for c in cells:
        f, h = c["factor"], c["h"]
        s = ic[(f, h)]
        tb = cs.cell_bootstrap(s, f, h, dates=train_dates, tag="train")
        hb = cs.cell_bootstrap(s, f, h, dates=holdout_dates, tag="holdout")
        c["train_mean_ic"] = tb.get("observed")
        c["train_p"] = tb.get("p")
        c["train_sel"] = bool(tb.get("p") is not None and tb["p"] < 0.10)
        c["holdout_mean_ic"] = hb.get("observed")
        c["holdout_p"] = hb.get("p")
        c["holdout_n_days"] = int(np.isfinite(s.reindex(holdout_dates).to_numpy()).sum())
        tm, hm = c["train_mean_ic"], c["holdout_mean_ic"]
        c["holdout_same_sign"] = bool(tm is not None and hm is not None
                                      and tm != 0 and hm != 0
                                      and np.sign(tm) == np.sign(hm))
        c["confirmed_candidate"] = bool(c["train_sel"] and c["holdout_same_sign"])

    # ---- 旧 12 格运行时守卫：严格切分字段填充后与 P2 panel.json 逐格相等 ----
    guard_fields = ("mean_ic", "p", "ci_lo", "ci_hi", "seed", "n_days",
                    "train_mean_ic", "train_p", "holdout_mean_ic", "holdout_p")
    guard_checked = 0
    guard_mismatch = []
    for c in cells:
        oc = old_cells.get((c["factor"], c["h"]))
        if oc is None:
            continue
        guard_checked += 1
        for k in guard_fields:
            if c.get(k) != oc.get(k):
                guard_mismatch.append({"factor": c["factor"], "h": c["h"], "field": k,
                                       "v2": c.get(k), "p2": oc.get(k)})
    if guard_mismatch:
        raise RuntimeError(f"P2b 旧 12 格被扰动：{guard_mismatch[:5]}")

    split = {
        "train_end": cs.TRAIN_END, "holdout_start": cs.HOLDOUT_START,
        "train_n_days": len(train_dates), "holdout_n_days": len(holdout_dates),
        "select_rule": "train raw p<0.10",
        "selected": [c["factor"] + "|h" + str(c["h"]) for c in cells if c["train_sel"]],
        "no_overlap": bool(train_dates.max() < holdout_dates.min()),
    }

    # ---- breadth_divergence 方向假设对账（§P2b 预登记预期：IC 负；不论对错记录）----
    div_cells = [c for c in cells if c["factor"] == "breadth_divergence"]
    dir_rows = []
    for c in div_cells:
        tm = c["mean_ic"]
        dir_rows.append({
            "h": c["h"], "mean_ic": tm, "expected_sign": -1,
            "sign_match": bool(tm is not None and tm != 0 and np.sign(tm) == -1),
            "p": c["p"], "q14": c["q"],
            "train_mean_ic": c["train_mean_ic"], "train_p": c["train_p"],
            "holdout_mean_ic": c["holdout_mean_ic"], "holdout_p": c["holdout_p"],
            "holdout_same_sign": c["holdout_same_sign"],
        })
    n_match = sum(1 for r in dir_rows if r["sign_match"])
    direction_verdict = (
        "预登记预期为负（行业独热→相对收益反转）："
        + "，".join(f"h={r['h']} mean IC={_fmt(r['mean_ic'])} "
                     f"{'✅符合' if r['sign_match'] else '❌不符'}"
                     for r in dir_rows)
        + f"；{n_match}/{len(dir_rows)} horizon 符合预期。跑完不论对错记录，不改口径。"
    )

    # ---- 共线性披露：breadth_divergence vs crowding_share 候选 ----
    collin = []
    for h in cs.HORIZONS:
        r_ic, n_pair = _ic_pair_corr(ic[("breadth_divergence", h)],
                                     ic[("crowding_share", h)])
        r_xsec, n_xsec = _mean_day_xsec_spearman(pct["breadth_divergence"],
                                                 pct["crowding_share"])
        collin.append({"h": h, "ic_pearson_r": r_ic, "ic_pair_days": n_pair,
                       "xsec_spearman_mean": r_xsec, "xsec_days": n_xsec,
                       "grade": _collinear_grade(r_ic)})

    # ---- 状态条件补充轨（14 格，口径同 P2）----
    from workbench.research.states import compute_states
    mood = json.loads((Path(DATA) / "mood_data.json").read_text(encoding="utf-8"))
    turn = pd.DataFrame(mood["turning_panel"]["history"])
    states = compute_states(hs_full, turn)
    bottom = states["底部共振>=60"].reindex(window).fillna(False)
    n_state_days = int(bottom.sum())
    state_rows = []
    for f in cs.FACTOR_ORDER:
        for h in cs.HORIZONS:
            s = ic[(f, h)]
            r = cs.state_diff_boot(s[bottom], s[~bottom], f, h)
            state_rows.append({"factor": f, "h": h, **r,
                               "mean_ic_state": float(s[bottom].mean()) if np.isfinite(s[bottom].to_numpy()).any() else None,
                               "mean_ic_rest": float(s[~bottom].mean()) if np.isfinite(s[~bottom].to_numpy()).any() else None})

    # ---- 探索层 31×7×2=434 格（口径同 P2）----
    explor = []
    for i, ind in enumerate(industries):
        for f in cs.FACTOR_ORDER:
            x = pct[f][ind]
            for h in cs.HORIZONS:
                y = rel[h][ind]
                ok = np.isfinite(x.to_numpy()) & np.isfinite(y.to_numpy())
                obs = spearman(x.to_numpy(), y.to_numpy(), min_n=250) if ok.sum() >= 250 else None
                seed = random_seed("V3_P2", "ind", ind, f, h)
                bb = None
                try:
                    from workbench.research.stats import block_boot
                    bb = block_boot(x.to_numpy(), y.to_numpy(),
                                     statistic=lambda a, b: spearman(a, b, min_n=50),
                                     block=cs.BOOT_BLOCK, n_boot=cs.EXPLOR_BOOT_N, seed=seed)
                except Exception:  # noqa: BLE001
                    bb = None
                explor.append({"industry": ind, "factor": f, "h": h,
                               "rho": obs, "n_pairs": int(ok.sum()),
                               "p": bb.get("p") if bb else None,
                               "p_floor": bb.get("p_floor") if bb else None,
                               "ci_lo": bb.get("lo") if bb else None,
                               "ci_hi": bb.get("hi") if bb else None})
    explor_valid = [e for e in explor if e["p"] is not None]
    explor_valid.sort(key=lambda e: e["p"])
    top10 = explor_valid[:10]

    # ---- 覆盖率披露 ----
    ind_window_cov = {c: round(float(ind_close[c].notna().mean()), 4) for c in industries}
    first_pct_valid = {}
    for f in cs.FACTOR_ORDER:
        first_pct_valid[f] = {c: (pct[f][c].first_valid_index().strftime("%Y-%m-%d")
                                  if pct[f][c].first_valid_index() is not None else None)
                              for c in industries}
    ind_missing_by_year = ind_close.isna().groupby(window.year).mean().mean(axis=1).round(4)
    div_nan_days = int(div_raw.isna().all(axis=1).sum())
    coverage = {
        "adj_universe_n": len(adj_codes),
        "adj_read_failed": adj_missing,
        "daily_universe_n": len(daily_codes),
        "daily_read_failed": daily_missing,
        "adj_codes_without_hist": adj_no_hist,
        "attribution_adj": cov_adj,
        "attribution_daily": cov_daily,
        "industry_index_window_coverage": ind_window_cov,
        "industry_close_missing_by_year": {str(k): float(v) for k, v in ind_missing_by_year.items()},
        "breadth": breadth_stats,
        "market_breadth": mkt_breadth_stats,
        "crowding": crowding_stats,
        "factor_first_valid_pct_date": first_pct_valid,
        "divergence_all_industry_nan_days": div_nan_days,
        "caliber_note": ("行业收益用申万官方指数（市值/复权口径），breadth 用成分股后复权价等权占比——两者口径不同源，仅横截面排序可比；"
                          "市场 breadth 口径=全 A 成分等权（不做行业归属过滤）；801960/801970/801980 起点 2021-07-30。"),
        "rolling_poisoning_note": ("同 P2 披露：sw_industries 散布缺失日毒化其后 250 交易日 rolling(250).max() → dist_high250/rv20 有效天压低；"
                                    "breadth_divergence 依赖 breadth_ma200 分位链，仅受行业-日成分<10 NaN 与市场 breadth NaN 日影响（见 divergence_all_industry_nan_days）。"),
    }

    # ---- panel_v2.json ----
    n_sig = sum(1 for c in cells if c["sig_q05"])
    n_conf = sum(1 for c in cells if c["confirmed_candidate"])
    meta = {
        "trial_id": "T_V3_P2B",
        "as_of": datetime.now().isoformat(timespec="seconds") + "+08:00",
        "spec_lock_ts": "2026-12-16T14:53:24+08:00",
        "window_start": cs.WINDOW_START,
        "window_end": window.max().strftime("%Y-%m-%d"),
        "n_days_window": len(window),
        "n_industries": len(industries),
        "benchmark": "universe.load_benchmark('hs300')（mood_confirm.csv，回退 mood_data.json hs300_close）",
        "family": "7 因子 × h{20,60} = 14 格，BH q<0.05（P2 6 因子×2=12 格 + breadth_divergence×2，预登记单因子扩展）",
        "boot": f"block={cs.BOOT_BLOCK}, n_boot={cs.BOOT_N}, statistic=mean IC, seed=random_seed('V3_P2',tag,factor,h)",
        "min_daily_industries": cs.MIN_DAILY_INDUSTRIES,
        "min_constituents_breadth": cs.MIN_CONSTITUENTS_BREADTH,
        "expanding_min_periods": cs.EXPANDING_MIN_PERIODS,
        "spec_doc": "docs/research/V3_P2_cross_section.md §P2b 预登记",
        "legacy_guard": {"checked_cells": guard_checked, "mismatches": len(guard_mismatch),
                          "detail": guard_mismatch},
        "split": split,
        "direction_hypothesis": "行业独热（divergence 分位高）→ 未来相对收益反转 → 预期 IC 负",
    }
    panel = {"meta": meta, "cells": cells, "exploration_top10": top10,
             "states_conditional": state_rows, "coverage": coverage,
             "direction_reconciliation": {"rows": dir_rows, "verdict": direction_verdict},
             "collinearity_vs_crowding_share": collin}
    (OUT_DIR / "panel_v2.json").write_text(
        json.dumps(panel, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---- panel_v2.md ----
    md = []
    md.append("# V3 P2b 横截面行业面板因子池扩展结果（T_V3_P2B）\n")
    md.append(f"> 口径锁定：[V3_P2_cross_section.md](../../../docs/research/V3_P2_cross_section.md) §P2b 预登记（锁定 {meta['spec_lock_ts']}）；跑数 as_of {meta['as_of']}。")
    md.append(f"> 窗口 {meta['window_start']}→{meta['window_end']}（{meta['n_days_window']} 交易日），{meta['n_industries']} 个申万一级行业指数；目标=行业未来 h 日收益−hs300 未来 h 日收益（同 P2）。\n")
    md.append("## 主族 14 格（逐日横截面 Spearman → 块 bootstrap block=20/n_boot=1200 → BH；breadth_divergence ★单列）\n")
    md.append("| 因子 | h | mean IC | CI95 | p | q(14格) | q<0.05 | n_days | n_eff | MDE | 旧12格 q | 旧12格 q<0.05 |")
    md.append("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for c in cells:
        is_div = c["factor"] == "breadth_divergence"
        name = f"**★ {c['factor']}**" if is_div else c["factor"]
        md.append(f"| {name} | {c['h']} | {_fmt(c['mean_ic'])} | "
                  f"[{_fmt(c['ci_lo'])}, {_fmt(c['ci_hi'])}] | {_fmt(c['p'])} | {_fmt(c['q'])} | "
                  f"{'✅' if c['sig_q05'] else ''} | {c['n_days']} | {c['n_eff']} | {_fmt(c['mde'])} | "
                  f"{_fmt(c['old_q'])} | {'—' if c['old_q'] is None else ('✅' if c['old_sig_q05'] else '')} |")
    md.append(f"\n旧 12 格不扰动验证：运行时守卫逐格相等（mean_ic/p/CI95/seed/n_days/train/holdout 十字段）检查 {guard_checked} 格、mismatch {len(guard_mismatch)}。"
              f"BH q 漂移披露：族 12→14，q 为族级统计量机械漂移（见对照列），不计为扰动。\n")
    md.append("## 严格切分（train ≤2023-12-31 选格 raw p<0.10；holdout 2024-01-02+ 同号）\n")
    md.append("| 因子 | h | train mean IC | train p | 选格 | holdout mean IC | holdout p | 同号 | 可确证候选 |")
    md.append("|---|---|---|---|---|---|---|---|---|")
    for c in cells:
        star = "★ " if c["factor"] == "breadth_divergence" else ""
        md.append(f"| {star}{c['factor']} | {c['h']} | {_fmt(c['train_mean_ic'])} | {_fmt(c['train_p'])} | "
                  f"{'✅' if c['train_sel'] else ''} | {_fmt(c['holdout_mean_ic'])} | {_fmt(c['holdout_p'])} | "
                  f"{'✅' if c['holdout_same_sign'] else ''} | {'✅' if c['confirmed_candidate'] else ''} |")
    md.append(f"\n选格数：{len(split['selected'])}（{', '.join(split['selected']) or '无'}）；同号且入选候选：{n_conf}。"
              f"切分无重叠检查 train.max < holdout.min = {split['no_overlap']}。holdout 侧 2024+ 已被 D4/Tier2 看过（设计层污染），候选≠确证。\n")
    md.append("## breadth_divergence 方向假设对账（§P2b 预登记：行业独热→相对收益反转→预期 IC 负）\n")
    md.append("| h | mean IC | 预期符号 | 符合 | raw p | q(14格) | train mean IC | train p | holdout mean IC | holdout 同号 |")
    md.append("|---|---|---|---|---|---|---|---|---|---|")
    for r in dir_rows:
        md.append(f"| {r['h']} | {_fmt(r['mean_ic'])} | 负 | {'✅' if r['sign_match'] else '❌'} | {_fmt(r['p'])} | {_fmt(r['q14'])} | "
                  f"{_fmt(r['train_mean_ic'])} | {_fmt(r['train_p'])} | {_fmt(r['holdout_mean_ic'])} | {'✅' if r['holdout_same_sign'] else ''} |")
    md.append(f"\n对账结论：{direction_verdict}\n")
    md.append("## 共线性披露（breadth_divergence vs crowding_share 候选）\n")
    md.append("| h | IC 序列 Pearson r | 配对天数 | 因子分位逐日横截面 Spearman 均值 | 截面天数 | 判级 |")
    md.append("|---|---|---|---|---|---|")
    for r in collin:
        md.append(f"| {r['h']} | {_fmt(r['ic_pearson_r'])} | {r['ic_pair_days']} | {_fmt(r['xsec_spearman_mean'])} | {r['xsec_days']} | {r['grade']} |")
    md.append("\n判级规则（预登记）：|r|≥0.7 共线 / 0.5–0.7 中度共线 / <0.5 低；共线时 breadth_divergence 不得与 crowding_share 作为独立证据叠加。\n")
    md.append("## 状态条件补充轨（底部共振>=60 状态日 vs 其余；raw p 不做 FDR）\n")
    md.append(f"状态日（窗内）：{n_state_days} 天。\n")
    md.append("| 因子 | h | IC(状态日) | IC(其余日) | 差值 | 差值 bootstrap p | n_state |")
    md.append("|---|---|---|---|---|---|---|")
    for r in state_rows:
        star = "★ " if r["factor"] == "breadth_divergence" else ""
        md.append(f"| {star}{r['factor']} | {r['h']} | {_fmt(r['mean_ic_state'])} | {_fmt(r['mean_ic_rest'])} | "
                  f"{_fmt(r['observed'])} | {_fmt(r['p'])} | {r['n_state']} |")
    md.append("\n## 逐行业探索层 top10（434 格 = 31×7×2，raw p 不进主族、不做族 BH；p_floor=1/401≈0.0025）\n")
    md.append("| 行业 | 因子 | h | rho | p | p_floor | n_pairs |")
    md.append("|---|---|---|---|---|---|---|")
    for e in top10:
        md.append(f"| {e['industry']} | {e['factor']} | {e['h']} | {_fmt(e['rho'])} | "
                  f"{_fmt(e['p'])} | {_fmt(e['p_floor'])} | {e['n_pairs']} |")
    md.append(f"\n探索层共 {len(explor)} 格，raw p<0.05 共 {sum(1 for e in explor_valid if e['p'] < 0.05)} 格"
              f"（BH 期望约 {round(0.05 * len(explor_valid))} 格）——仅事后注目，复活条件见 backlog 纪律。\n")
    md.append("## 覆盖率披露\n")
    md.append(f"- 市场 breadth 口径（全 A 等权）：有效天数 {mkt_breadth_stats['n_days_valid']}/{mkt_breadth_stats['n_days']}，平均有效成分 {mkt_breadth_stats['mean_n_stocks_valid']}。")
    md.append(f"- breadth_divergence：全 31 行业 NaN 天数 {div_nan_days}；逐行业 expanding(250) 分位首个就绪日期见 panel_v2.json coverage.factor_first_valid_pct_date.breadth_divergence。")
    md.append(f"- 点时归属（adj 宇宙 {len(adj_codes)} 只）：窗内逐日平均缺失率 {_fmt(cov_adj['mean_missing_ratio'])}，最大 {_fmt(cov_adj['max_missing_ratio'])}；daily 宇宙 {len(daily_codes)} 只平均 {_fmt(cov_daily['mean_missing_ratio'])}。adj 宇宙无 hist 记录股票 {adj_no_hist} 只；读取失败 adj/daily = {adj_missing}/{daily_missing}。")
    md.append(f"- breadth 行业-日有效成分数<{cs.MIN_CONSTITUENTS_BREADTH} 计数：{breadth_stats['ind_days_below_min']}（有效行业-日 {breadth_stats['ind_days_valid']}）；crowding 全市场成交额缺失日：{crowding_stats['market_amount_missing_days']}/{crowding_stats['n_days']}。")
    md.append(f"- **rolling 毒化披露**：{coverage['rolling_poisoning_note']}")
    md.append(f"- 口径说明：{coverage['caliber_note']}")
    (OUT_DIR / "panel_v2.md").write_text("\n".join(md), encoding="utf-8")

    # ---- trial_entry_p2b.json（独立条目，不覆盖 P2 trial_entry.json；lead 合并 trial_log.json）----
    best = min(cells, key=lambda c: c["p"] if c["p"] is not None else 1.0)
    div_txt = "；".join(
        f"h={r['h']}: mean IC={_fmt(r['mean_ic'])}, p={_fmt(r['p'])}, q14={_fmt(r['q14'])}, "
        f"train p={_fmt(r['train_p'])}, holdout 同号={'Y' if r['holdout_same_sign'] else 'N'}"
        for r in dir_rows)
    collin_txt = "；".join(f"h={r['h']} r={_fmt(r['ic_pearson_r'])}（{r['grade']}）" for r in collin)
    decision = (f"P2b 主族 14 格 BH q<0.05 存活 {n_sig}/14，严格切分同号候选 {n_conf}/14；"
                f"breadth_divergence — {div_txt}；方向假设对账：{direction_verdict} "
                f"与 crowding_share 共线性：{collin_txt}；最强格 {best['factor']}|h={best['h']}"
                f"（p={_fmt(best['p'])}, q={_fmt(best['q'])}）。旧 12 格不扰动验证：{guard_checked}/12 逐格相等。")
    trial = {
        "id": "T_V3_P2B",
        "ts": datetime.now().isoformat(timespec="seconds") + "+08:00",
        "round": "V3",
        "desc": ("P2b 因子池扩展：P2 主族 6 因子×2h=12 格 + breadth_divergence（行业 breadth_ma200 expanding250 分位 − 全 A 市场 breadth_ma200 expanding250 分位，"
                  "差值再 expanding250 分位）→ 7×2=14 格 BH q<0.05；口径同 P2 §预登记，仅预登记单因子扩展；市场口径=全 A 成分等权。"),
        "spec_sha1": None,
        "spec": {
            "doc": "docs/research/V3_P2_cross_section.md §P2b 预登记",
            "family": "7 因子 × 2 horizon = 14 格 BH q<0.05",
            "boot": "block=20, n_boot=1200, statistic=mean daily IC, seed=random_seed",
            "split": "train ≤2023-12-31 raw p<0.10 选格；holdout 2024-01-02+ 同号",
            "direction": "行业独热（分位高）→ 相对收益反转 → 预期 IC 负（跑数前锁定，跑完不论对错对账）",
            "collinearity": "breadth_divergence vs crowding_share 逐日 IC Pearson r 披露（|r|≥0.7 共线）",
            "legacy_guard": "旧 12 格与 P2 panel.json 逐格相等（mean_ic/p/CI/seed/n_days/train/holdout）",
        },
        "n_tests": 14,
        "result": decision + " 探索层 top10 与状态轨见 panel_v2.md。",
        "decision": decision,
    }
    (OUT_DIR / "trial_entry_p2b.json").write_text(
        json.dumps(trial, ensure_ascii=False, indent=1), encoding="utf-8")

    return panel


# ---------------------------------------------------------------- P2c 辅助
P2C_SPEC_LOCK_TS = "2026-12-16T16:59:23+08:00"   # §P2c 预登记锁定时刻（与 docs 同步）


def _market_pair_boot(x: pd.Series, y: pd.Series, h: int) -> dict:
    """市场对照因子时序配对块 bootstrap：观测 rho=spearman(x,y,min_n=250)；
    移动块（block=20）重采样配对序列重算 rho，双侧 null=0；seed 显式派生。"""
    seed = random_seed("V3_P2", "mktpe", "sw_a", h)
    ok = x.notna() & y.notna()
    xs, ys = x[ok].to_numpy(dtype=float), y[ok].to_numpy(dtype=float)
    n = len(xs)
    if n < 250:
        return {"n_pairs": int(n), "rho": None, "p": None, "lo": None, "hi": None,
                "seed": seed}
    rho = float(spearman(xs, ys, min_n=250))
    rng = np.random.default_rng(seed)
    block = cs.BOOT_BLOCK
    n_blocks = int(math.ceil(n / block))
    idx = np.arange(n)
    vals = []
    for _ in range(cs.BOOT_N):
        starts = rng.integers(0, n, size=n_blocks)
        take = np.concatenate([idx[s:s + block] for s in starts])[:n]
        vals.append(float(spearman(xs[take], ys[take], min_n=250)))
    vals = np.asarray(vals, dtype=float)
    lo, hi = np.percentile(vals, [2.5, 97.5])
    p = 2.0 * min(float((vals <= 0).mean()), float((vals >= 0).mean()))
    return {"n_pairs": int(n), "rho": rho, "p": min(1.0, max(0.0, p)),
            "lo": float(lo), "hi": float(hi), "seed": seed}


def run_v3() -> dict:
    """P2c：8 因子 × h{20,60} = 16 格 BH q<0.05。只写 panel_v3.*/ic_daily_v3.csv/
    trial_entry_p2c.json；不触碰 P2/P2b 产物。旧 14 格运行时守卫：与 panel_v2.json
    十字段逐格相等，否则 raise。industry_pe_pct_exp = 申万官方行业 PE expanding(250)
    分位 + shift(1) 发布对齐（T+1 早晨发布实测口径）；market_pe_pct_exp = 申万 A 指
    PE 分位市场对照列（时序口径，不进 BH）。口径全部同 §P2c 预登记。
    """
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # ---- 加载（与 run_v2 完全同口径）----
    ind_close_full = cs.load_industry_closes(DATA)
    if ind_close_full.empty:
        raise RuntimeError("sw_industries 无可用行业指数")
    industries = sorted(ind_close_full.columns)
    hs_full = cs.load_hs300(DATA)
    hist = cs.load_hist(DATA)

    cal = pd.DatetimeIndex(hs_full.index)
    window = cal[cal >= pd.Timestamp(cs.WINDOW_START)]
    ind_close = ind_close_full.reindex(window)
    hs = hs_full.reindex(window)

    adj_full, adj_missing = cs.load_stock_frame(DATA, "stock_daily_adj", "close")
    daily_full, daily_missing = cs.load_stock_frame(DATA, "stock_daily", "amount")
    adj_codes = list(adj_full.columns)
    daily_codes = list(daily_full.columns)
    adj_close = adj_full.reindex(window)
    amount = daily_full.reindex(window)

    ind_mat_adj = cs.build_attribution(hist, window, adj_codes, industries)
    ind_mat_daily = cs.build_attribution(hist, window, daily_codes, industries)
    cov_adj = cs.attribution_coverage(ind_mat_adj, industries)
    cov_daily = cs.attribution_coverage(ind_mat_daily, industries)
    hist_codes = set(hist["hist"].keys())
    adj_no_hist = sum(1 for c in adj_codes if c not in hist_codes)

    # ---- breadth / crowding（above_v 只算一次，行业/市场口径共享）----
    above_v = cs.breadth_above_matrix(adj_close)
    breadth, breadth_stats = cs.compute_breadth(adj_close, ind_mat_adj, window, industries,
                                                above_v=above_v)
    mkt_breadth, mkt_breadth_stats = cs.compute_market_breadth(above_v, window)
    crowding, crowding_stats = cs.compute_crowding(amount, ind_mat_daily, window, industries)

    # ---- 因子原始值 + expanding 分位（8 因子；divergence 复用 breadth 分位链）----
    raw = cs.raw_factors(ind_close, breadth, crowding)
    pct = {f: cs.expanding_pct(raw[f]) for f in cs.LEGACY_FACTOR_ORDER}
    mkt_breadth_pct = cs.expanding_pct(mkt_breadth.to_frame("mkt"))["mkt"]
    div_raw = cs.divergence_raw(pct["breadth_ma200"], mkt_breadth_pct)
    pct["breadth_divergence"] = cs.expanding_pct(div_raw)

    # ---- P2c industry_pe_pct_exp（申万官方 pe，T+1 发布对齐 shift(1)）----
    pe_wide = cs.load_industry_pe_wide(DATA)
    if pe_wide.empty:
        raise RuntimeError("mood_industry_pe_sw_* 缓存缺失：先跑 workbench.pipeline.build_industry_pe")
    pe_wide = pe_wide.reindex(columns=industries)
    pct[cs.P2C_FACTOR] = cs.pe_factor_pct(pe_wide, window, lag=cs.PE_PUB_LAG)
    market_pe = cs.load_market_pe_a(DATA)
    market_pct = cs.market_pe_factor_pct(market_pe, window, lag=cs.PE_PUB_LAG)

    # ---- 相对收益 + 逐日 IC（8×2=16）----
    rel = {h: cs.forward_relative(ind_close, hs, h) for h in cs.HORIZONS}
    ic = {(f, h): cs.daily_ic(pct[f], rel[h]) for f in cs.FACTOR_ORDER_V3 for h in cs.HORIZONS}

    ic_rows = []
    for (f, h), s in ic.items():
        pf, rh = pct[f], rel[h]
        for d, v in s.items():
            x = pf.loc[d].to_numpy(dtype=float)
            y = rh.loc[d].to_numpy(dtype=float) if d in rh.index \
                else np.full(len(pf.columns), np.nan)
            ok = np.isfinite(x) & np.isfinite(y)
            ic_rows.append({"date": d.strftime("%Y-%m-%d"), "factor": f, "h": h,
                            "ic": None if not np.isfinite(v) else round(float(v), 6),
                            "n_ind": int(ok.sum())})
    ic_daily = pd.DataFrame(ic_rows)
    ic_daily.to_csv(OUT_DIR / "ic_daily_v3.csv", index=False)

    # ---- 主族 16 格 bootstrap + BH ----
    cells = []
    for f in cs.FACTOR_ORDER_V3:
        for h in cs.HORIZONS:
            s = ic[(f, h)]
            b = cs.cell_bootstrap(s, f, h, tag="mean")
            n_days = int(np.isfinite(s.to_numpy()).sum())
            ne = n_eff(max(n_days, 1), h)
            cells.append({
                "factor": f, "h": h,
                "mean_ic": b.get("observed"), "ci_lo": b.get("lo"), "ci_hi": b.get("hi"),
                "se": b.get("se"), "p": b.get("p"), "p_floor": b.get("p_floor"),
                "n_days": n_days, "n_eff": round(ne, 1), "mde": round(float(mde_ic(ne)), 4),
                "seed": b["seed"],
            })
    ps = [c["p"] if c["p"] is not None else 1.0 for c in cells]
    qs = bh_fdr(ps)
    for c, q in zip(cells, qs):
        c["q"] = float(q)
        c["sig_q05"] = bool(q < 0.05)

    # ---- 旧 14 格对照列（panel_v2 q14 机械漂移披露）+ 运行时守卫 ----
    p2_path = OUT_DIR / "panel_v2.json"
    if not p2_path.exists():
        raise RuntimeError("panel_v2.json 缺失：P2b 旧产物必须先存在")
    p2_panel = json.loads(p2_path.read_text(encoding="utf-8"))
    old_cells = {(c["factor"], c["h"]): c for c in p2_panel["cells"]}
    for c in cells:
        oc = old_cells.get((c["factor"], c["h"]))
        c["old_q"] = oc.get("q") if oc else None
        c["old_sig_q05"] = oc.get("sig_q05") if oc else None
        c["old_mean_ic"] = oc.get("mean_ic") if oc else None
        c["old_p"] = oc.get("p") if oc else None

    # ---- 严格切分（16 格，口径同 P2/P2b）----
    train_dates, holdout_dates = cs.strict_split(window)
    for c in cells:
        f, h = c["factor"], c["h"]
        s = ic[(f, h)]
        tb = cs.cell_bootstrap(s, f, h, dates=train_dates, tag="train")
        hb = cs.cell_bootstrap(s, f, h, dates=holdout_dates, tag="holdout")
        c["train_mean_ic"] = tb.get("observed")
        c["train_p"] = tb.get("p")
        c["train_sel"] = bool(tb.get("p") is not None and tb["p"] < 0.10)
        c["holdout_mean_ic"] = hb.get("observed")
        c["holdout_p"] = hb.get("p")
        c["holdout_n_days"] = int(np.isfinite(s.reindex(holdout_dates).to_numpy()).sum())
        tm, hm = c["train_mean_ic"], c["holdout_mean_ic"]
        c["holdout_same_sign"] = bool(tm is not None and hm is not None
                                      and tm != 0 and hm != 0
                                      and np.sign(tm) == np.sign(hm))
        c["confirmed_candidate"] = bool(c["train_sel"] and c["holdout_same_sign"])

    # ---- 旧 14 格运行时守卫（十字段逐格对账；必须在 train/holdout 计算之后，
    #      否则 train_* 字段尚未写入即对比恒为 None——2026-12-16 首跑暴露的顺序缺陷）----
    guard_fields = ("mean_ic", "p", "ci_lo", "ci_hi", "seed", "n_days",
                    "train_mean_ic", "train_p", "holdout_mean_ic", "holdout_p")
    guard_checked = 0
    guard_mismatch = []
    for c in cells:
        oc = old_cells.get((c["factor"], c["h"]))
        if oc is None:
            continue
        guard_checked += 1
        for k in guard_fields:
            if c.get(k) != oc.get(k):
                guard_mismatch.append({"factor": c["factor"], "h": c["h"], "field": k,
                                       "v3": c.get(k), "v2": oc.get(k)})
    if guard_mismatch:
        raise RuntimeError(f"P2c 旧 14 格被扰动（panel_v2.json 漂移）：{guard_mismatch[:5]}")

    split = {
        "train_end": cs.TRAIN_END, "holdout_start": cs.HOLDOUT_START,
        "train_n_days": len(train_dates), "holdout_n_days": len(holdout_dates),
        "select_rule": "train raw p<0.10",
        "selected": [c["factor"] + "|h" + str(c["h"]) for c in cells if c["train_sel"]],
        "no_overlap": bool(train_dates.max() < holdout_dates.min()),
    }

    # ---- industry_pe_pct_exp 方向假设对账（§P2c 预登记预期：IC 负=反转；不论对错记录）----
    pe_cells = [c for c in cells if c["factor"] == cs.P2C_FACTOR]
    dir_rows = []
    for c in pe_cells:
        tm = c["mean_ic"]
        dir_rows.append({
            "h": c["h"], "mean_ic": tm, "expected_sign": -1,
            "sign_match": bool(tm is not None and tm != 0 and np.sign(tm) == -1),
            "p": c["p"], "q16": c["q"],
            "train_mean_ic": c["train_mean_ic"], "train_p": c["train_p"],
            "holdout_mean_ic": c["holdout_mean_ic"], "holdout_p": c["holdout_p"],
            "holdout_same_sign": c["holdout_same_sign"],
        })
    n_match = sum(1 for r in dir_rows if r["sign_match"])
    direction_verdict = (
        "预登记预期为负（行业 PE 分位高→未来相对收益反转，估值均值回归）："
        + "，".join(f"h={r['h']} mean IC={_fmt(r['mean_ic'])} "
                     f"{'✅符合' if r['sign_match'] else '❌不符'}"
                     for r in dir_rows)
        + f"；{n_match}/{len(dir_rows)} horizon 符合预期。跑完不论对错记录，不改口径。"
    )

    # ---- 共线性披露：industry_pe_pct_exp vs breadth_divergence / crowding_share ----
    collin = []
    for peer in ("breadth_divergence", "crowding_share"):
        for h in cs.HORIZONS:
            r_ic, n_pair = _ic_pair_corr(ic[(cs.P2C_FACTOR, h)], ic[(peer, h)])
            r_xsec, n_xsec = _mean_day_xsec_spearman(pct[cs.P2C_FACTOR], pct[peer])
            collin.append({"peer": peer, "h": h, "ic_pearson_r": r_ic,
                           "ic_pair_days": n_pair, "xsec_spearman_mean": r_xsec,
                           "xsec_days": n_xsec, "grade": _collinear_grade(r_ic)})

    # ---- 市场对照列（申万 A 指 pe 分位，时序口径，不进 BH）----
    market_contrast = []
    for h in cs.HORIZONS:
        hs_fwd = hs.shift(-h) / hs - 1.0
        mb = _market_pair_boot(market_pct, hs_fwd, h)
        market_contrast.append({"factor": cs.MARKET_PE_FACTOR, "h": h, **mb})

    # ---- 状态条件补充轨（16 格，口径同 P2/P2b）----
    from workbench.research.states import compute_states
    mood = json.loads((Path(DATA) / "mood_data.json").read_text(encoding="utf-8"))
    turn = pd.DataFrame(mood["turning_panel"]["history"])
    states = compute_states(hs_full, turn)
    bottom = states["底部共振>=60"].reindex(window).fillna(False)
    n_state_days = int(bottom.sum())
    state_rows = []
    for f in cs.FACTOR_ORDER_V3:
        for h in cs.HORIZONS:
            s = ic[(f, h)]
            r = cs.state_diff_boot(s[bottom], s[~bottom], f, h)
            state_rows.append({"factor": f, "h": h, **r,
                               "mean_ic_state": float(s[bottom].mean()) if np.isfinite(s[bottom].to_numpy()).any() else None,
                               "mean_ic_rest": float(s[~bottom].mean()) if np.isfinite(s[~bottom].to_numpy()).any() else None})

    # ---- 探索层 31×8×2=496 格（口径同 P2/P2b）----
    explor = []
    for ind in industries:
        for f in cs.FACTOR_ORDER_V3:
            x = pct[f][ind]
            for h in cs.HORIZONS:
                y = rel[h][ind]
                ok = np.isfinite(x.to_numpy()) & np.isfinite(y.to_numpy())
                obs = spearman(x.to_numpy(), y.to_numpy(), min_n=250) if ok.sum() >= 250 else None
                seed = random_seed("V3_P2", "ind", ind, f, h)
                bb = None
                try:
                    from workbench.research.stats import block_boot
                    bb = block_boot(x.to_numpy(), y.to_numpy(),
                                     statistic=lambda a, b: spearman(a, b, min_n=50),
                                     block=cs.BOOT_BLOCK, n_boot=cs.EXPLOR_BOOT_N, seed=seed)
                except Exception:  # noqa: BLE001
                    bb = None
                explor.append({"industry": ind, "factor": f, "h": h,
                               "rho": obs, "n_pairs": int(ok.sum()),
                               "p": bb.get("p") if bb else None,
                               "p_floor": bb.get("p_floor") if bb else None,
                               "ci_lo": bb.get("lo") if bb else None,
                               "ci_hi": bb.get("hi") if bb else None})
    explor_valid = [e for e in explor if e["p"] is not None]
    explor_valid.sort(key=lambda e: e["p"])
    top10 = explor_valid[:10]

    # ---- 覆盖率披露（run_v2 同构 + P2c 增量）----
    ind_window_cov = {c: round(float(ind_close[c].notna().mean()), 4) for c in industries}
    first_pct_valid = {}
    for f in cs.FACTOR_ORDER_V3:
        first_pct_valid[f] = {c: (pct[f][c].first_valid_index().strftime("%Y-%m-%d")
                                  if pct[f][c].first_valid_index() is not None else None)
                              for c in industries}
    pe_win = pe_wide.reindex(window)
    pe_stack = pe_win.stack()
    pe_pos_rate = float((pe_stack > 0).mean()) if len(pe_stack) else None
    pe_win_cov = float(pe_win.notna().mean().mean())
    audit_path = Path(DATA) / "industry_pe_sw_audit.json"
    audit_summary = None
    if audit_path.exists():
        aud = json.loads(audit_path.read_text(encoding="utf-8"))
        audit_summary = {
            "interpolated_total_days": aud.get("interpolated_total_days"),
            "hard_gaps_recent": aud.get("hard_gaps"),
            "hard_gaps_full_history_industries": aud.get("hard_gaps_full_history_industries"),
            "note": aud.get("note"),
        }
    coverage = {
        "adj_universe_n": len(adj_codes),
        "adj_read_failed": adj_missing,
        "daily_universe_n": len(daily_codes),
        "daily_read_failed": daily_missing,
        "adj_codes_without_hist": adj_no_hist,
        "attribution_adj": cov_adj,
        "attribution_daily": cov_daily,
        "industry_index_window_coverage": ind_window_cov,
        "breadth": breadth_stats,
        "market_breadth": mkt_breadth_stats,
        "crowding": crowding_stats,
        "factor_first_valid_pct_date": first_pct_valid,
        "divergence_all_industry_nan_days": int(div_raw.isna().all(axis=1).sum()),
        "pe_positive_rate_window": round(pe_pos_rate, 4) if pe_pos_rate is not None else None,
        "pe_window_coverage_mean": round(pe_win_cov, 4),
        "pe_audit_summary": audit_summary,
        "market_pe_coverage": round(float(market_pct.notna().mean()), 4) if len(market_pct) else None,
        "caliber_note": ("行业收益用申万官方指数（市值/复权口径），行业 PE 用申万官方 index_analysis pe"
                          "（静态/TTM 口径未经乐咕双口径核验：801010@2026-12-15 SW=88.12 vs 乐咕静态 29.79/TTM 33.99，"
                          "偏差披露为静态口径亏损年爆炸风险；分位因子对水平不敏感、对行业内历史排序敏感）；"
                          "市场对照=申万 A 指（全市场市值加权）pe 分位，非全 A 等权；"
                          "T+1 早晨发布口径 lag=1 → shift(1) 发布对齐（保守一天，无前视风险）。"),
    }

    # ---- panel_v3.json ----
    n_sig = sum(1 for c in cells if c["sig_q05"])
    n_conf = sum(1 for c in cells if c["confirmed_candidate"])
    meta = {
        "trial_id": "T_V3_P2C",
        "as_of": datetime.now().isoformat(timespec="seconds") + "+08:00",
        "spec_lock_ts": P2C_SPEC_LOCK_TS,
        "window_start": cs.WINDOW_START,
        "window_end": window.max().strftime("%Y-%m-%d"),
        "n_days_window": len(window),
        "n_industries": len(industries),
        "benchmark": "universe.load_benchmark('hs300')（mood_confirm.csv，回退 mood_data.json hs300_close）",
        "family": "8 因子 × h{20,60} = 16 格，BH q<0.05（P2b 7 因子×2=14 格 + industry_pe_pct_exp×2，预登记单因子扩展）",
        "boot": f"block={cs.BOOT_BLOCK}, n_boot={cs.BOOT_N}, statistic=mean IC, seed=random_seed('V3_P2',tag,factor,h)",
        "min_daily_industries": cs.MIN_DAILY_INDUSTRIES,
        "min_constituents_breadth": cs.MIN_CONSTITUENTS_BREADTH,
        "expanding_min_periods": cs.EXPANDING_MIN_PERIODS,
        "pe_pub_lag": cs.PE_PUB_LAG,
        "pe_source": "swsresearch index_analysis_report 一级行业 pe（T+1 早晨发布收盘口径）",
        "spec_doc": "docs/research/V3_P2_cross_section.md §P2c 预登记",
        "legacy_guard": {"baseline": "panel_v2.json", "checked_cells": guard_checked,
                          "mismatches": len(guard_mismatch), "detail": guard_mismatch,
                          "guard_fields": list(guard_fields)},
        "split": split,
        "direction_hypothesis": "行业 PE 分位高 → 未来相对收益反转（估值均值回归）→ 预期 IC 负",
    }
    panel = {"meta": meta, "cells": cells, "exploration_top10": top10,
             "states_conditional": state_rows, "coverage": coverage,
             "direction_reconciliation": {"rows": dir_rows, "verdict": direction_verdict},
             "collinearity_vs_pe": collin,
             "market_contrast": {"factor": cs.MARKET_PE_FACTOR, "in_bh_family": False,
                                 "rows": market_contrast}}
    (OUT_DIR / "panel_v3.json").write_text(
        json.dumps(panel, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---- panel_v3.md ----
    md = []
    md.append("# V3 P2c 横截面行业面板：行业估值分位因子入主族（T_V3_P2C）\n")
    md.append(f"> 口径锁定：[V3_P2_cross_section.md](../../../docs/research/V3_P2_cross_section.md) §P2c 预登记（锁定 {meta['spec_lock_ts']}）；跑数 as_of {meta['as_of']}。")
    md.append(f"> 窗口 {meta['window_start']}→{meta['window_end']}（{meta['n_days_window']} 交易日），{meta['n_industries']} 个申万一级行业指数；目标=行业未来 h 日收益−hs300 未来 h 日收益（同 P2/P2b）。\n")
    md.append("## 主族 16 格（逐日横截面 Spearman → 块 bootstrap block=20/n_boot=1200 → BH；industry_pe_pct_exp ★单列；old_q=panel_v2 14 格口径对照）\n")
    md.append("| 因子 | h | mean IC | CI95 | p | q(16格) | q<0.05 | n_days | n_eff | MDE | old_q(14格) | old_meanIC | old_p |")
    md.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for c in cells:
        is_pe = c["factor"] == cs.P2C_FACTOR
        name = f"**★ {c['factor']}**" if is_pe else c["factor"]
        md.append(f"| {name} | {c['h']} | {_fmt(c['mean_ic'])} | "
                  f"[{_fmt(c['ci_lo'])}, {_fmt(c['ci_hi'])}] | {_fmt(c['p'])} | {_fmt(c['q'])} | "
                  f"{'✅' if c['sig_q05'] else ''} | {c['n_days']} | {c['n_eff']} | {_fmt(c['mde'])} | "
                  f"{_fmt(c['old_q'])} | {_fmt(c['old_mean_ic'])} | {_fmt(c['old_p'])} |")
    md.append(f"\n旧 14 格不扰动验证：运行时守卫对照 panel_v2.json 十字段检查 {guard_checked} 格、mismatch {len(guard_mismatch)}。"
              f"BH q 漂移披露：族 14→16，q 为族级统计量机械漂移（见 old_q 对照列），不计为扰动。\n")
    md.append("## 严格切分（train ≤2023-12-31 选格 raw p<0.10；holdout 2024-01-02+ 同号）\n")
    md.append("| 因子 | h | train mean IC | train p | 选格 | holdout mean IC | holdout p | 同号 | 可确证候选 |")
    md.append("|---|---|---|---|---|---|---|---|---|")
    for c in cells:
        star = "★ " if c["factor"] == cs.P2C_FACTOR else ""
        md.append(f"| {star}{c['factor']} | {c['h']} | {_fmt(c['train_mean_ic'])} | {_fmt(c['train_p'])} | "
                  f"{'✅' if c['train_sel'] else ''} | {_fmt(c['holdout_mean_ic'])} | {_fmt(c['holdout_p'])} | "
                  f"{'✅' if c['holdout_same_sign'] else ''} | {'✅' if c['confirmed_candidate'] else ''} |")
    md.append(f"\n选格数：{len(split['selected'])}（{', '.join(split['selected']) or '无'}）；同号且入选候选：{n_conf}。"
              f"切分无重叠检查 train.max < holdout.min = {split['no_overlap']}。holdout 侧 2024+ 已被 D4/Tier2 看过（设计层污染），候选≠确证。\n")
    md.append("## industry_pe_pct_exp 方向假设对账（§P2c 预登记：行业 PE 分位高→相对收益反转→预期 IC 负）\n")
    md.append("| h | mean IC | 预期符号 | 符合 | raw p | q(16格) | train mean IC | train p | holdout mean IC | holdout 同号 |")
    md.append("|---|---|---|---|---|---|---|---|---|---|")
    for r in dir_rows:
        md.append(f"| {r['h']} | {_fmt(r['mean_ic'])} | 负 | {'✅' if r['sign_match'] else '❌'} | {_fmt(r['p'])} | {_fmt(r['q16'])} | "
                  f"{_fmt(r['train_mean_ic'])} | {_fmt(r['train_p'])} | {_fmt(r['holdout_mean_ic'])} | {'✅' if r['holdout_same_sign'] else ''} |")
    md.append(f"\n对账结论：{direction_verdict}\n")
    md.append("## 共线性披露（industry_pe_pct_exp vs breadth_divergence / crowding_share 逐日横截面 IC 相关性）\n")
    md.append("| peer | h | IC 序列 Pearson r | 配对天数 | 因子分位逐日横截面 Spearman 均值 | 截面天数 | 判级 |")
    md.append("|---|---|---|---|---|---|---|")
    for r in collin:
        md.append(f"| {r['peer']} | {r['h']} | {_fmt(r['ic_pearson_r'])} | {r['ic_pair_days']} | "
                  f"{_fmt(r['xsec_spearman_mean'])} | {r['xsec_days']} | {r['grade']} |")
    md.append("\n判级规则（同 §P2b 预登记）：|r|≥0.7 共线 / 0.5–0.7 中度共线 / <0.5 低；共线时不得作为独立证据叠加。\n")
    md.append("## 市场对照列（申万 A 指 pe expanding(250) 分位，时序口径 vs hs300 未来 h 日收益，不进 BH）\n")
    md.append("| factor | h | n_pairs | rho | p_raw | CI95 | seed |")
    md.append("|---|---|---|---|---|---|---|")
    for r in market_contrast:
        md.append(f"| {r['factor']} | {r['h']} | {r['n_pairs']} | {_fmt(r['rho'])} | {_fmt(r['p'])} | "
                  f"[{_fmt(r['lo'])}, {_fmt(r['hi'])}] | {r['seed']} |")
    md.append("\n市场对照口径=申万 A 指（全市场市值加权）pe，非全 A 等权；shift(1) 发布对齐同行业层。仅对照披露，不参与主族 BH 与选格。\n")
    md.append("## 状态条件补充轨（底部共振>=60 状态日 vs 其余；raw p 不做 FDR）\n")
    md.append(f"状态日（窗内）：{n_state_days} 天。\n")
    md.append("| 因子 | h | IC(状态日) | IC(其余日) | 差值 | 差值 bootstrap p | n_state |")
    md.append("|---|---|---|---|---|---|---|")
    for r in state_rows:
        star = "★ " if r["factor"] == cs.P2C_FACTOR else ""
        md.append(f"| {star}{r['factor']} | {r['h']} | {_fmt(r['mean_ic_state'])} | {_fmt(r['mean_ic_rest'])} | "
                  f"{_fmt(r['observed'])} | {_fmt(r['p'])} | {r['n_state']} |")
    md.append(f"\n## 逐行业探索层 top10（496 格 = 31×8×2，raw p 不进主族、不做族 BH；p_floor=1/401≈0.0025）\n")
    md.append("| 行业 | 因子 | h | rho | p | p_floor | n_pairs |")
    md.append("|---|---|---|---|---|---|---|")
    for e in top10:
        md.append(f"| {e['industry']} | {e['factor']} | {e['h']} | {_fmt(e['rho'])} | "
                  f"{_fmt(e['p'])} | {_fmt(e['p_floor'])} | {e['n_pairs']} |")
    md.append(f"\n探索层共 {len(explor)} 格，raw p<0.05 共 {sum(1 for e in explor_valid if e['p'] < 0.05)} 格"
              f"（BH 期望约 {round(0.05 * len(explor_valid))} 格）——仅事后注目，复活条件见 backlog 纪律。\n")
    md.append("## 覆盖率披露（P2c 增量）\n")
    md.append(f"- 行业 PE（申万官方 index_analysis pe）窗内正值率 **{_fmt(coverage['pe_positive_rate_window'])}**（负值=亏损期静态口径噪声，分位排序不受影响）；窗内覆盖率均值 {_fmt(coverage['pe_window_coverage_mean'])}；申万 A 指覆盖 {_fmt(coverage['market_pe_coverage'])}。")
    if audit_summary:
        md.append(f"- PE 连续性审计（industry_pe_sw_audit.json）：短缺口插值 {audit_summary['interpolated_total_days']} 日；全史硬缺口行业 {audit_summary['hard_gaps_full_history_industries'] or '无'}；最近窗口硬缺口 {len(audit_summary['hard_gaps_recent'] or [])} 个。")
    md.append(f"- industry_pe_pct_exp 逐行业 expanding(250) 分位首个就绪日期见 panel_v3.json coverage.factor_first_valid_pct_date.industry_pe_pct_exp（801960/801970/801980 起点 2021-07-30 → 分位晚就绪，与 P2 同披露；2016 早年仅 28 行业有 SW pe → 早窗横截面行业数 <31）。")
    md.append(f"- 点时归属/ breadth/crowding 覆盖率与 P2b 同口径（见 panel_v2.json coverage）；旧 14 格守卫 mismatches={len(guard_mismatch)}。")
    md.append(f"- 口径说明：{coverage['caliber_note']}")
    (OUT_DIR / "panel_v3.md").write_text("\n".join(md), encoding="utf-8")

    # ---- trial_entry_p2c.json（独立条目，不覆盖 P2/P2b；lead 合并 trial_log.json）----
    best = min(cells, key=lambda c: c["p"] if c["p"] is not None else 1.0)
    pe_txt = "；".join(
        f"h={r['h']}: mean IC={_fmt(r['mean_ic'])}, p={_fmt(r['p'])}, q16={_fmt(r['q16'])}, "
        f"train p={_fmt(r['train_p'])}, holdout 同号={'Y' if r['holdout_same_sign'] else 'N'}"
        for r in dir_rows)
    collin_txt = "；".join(f"{r['peer']}|h={r['h']} r={_fmt(r['ic_pearson_r'])}（{r['grade']}）"
                           for r in collin)
    decision = (f"P2c 主族 16 格 BH q<0.05 存活 {n_sig}/16，严格切分同号候选 {n_conf}/16；"
                f"industry_pe_pct_exp — {pe_txt}；方向假设对账：{direction_verdict} "
                f"共线性：{collin_txt}；最强格 {best['factor']}|h={best['h']}"
                f"（p={_fmt(best['p'])}, q={_fmt(best['q'])}）。旧 14 格不扰动验证：{guard_checked}/14 逐格相等。")
    trial = {
        "id": "T_V3_P2C",
        "ts": datetime.now().isoformat(timespec="seconds") + "+08:00",
        "round": "V3",
        "desc": ("P2c 因子池扩展：P2b 主族 7 因子×2h=14 格 + industry_pe_pct_exp（申万官方一级行业指数 pe "
                  "expanding250 分位，T+1 早晨发布口径 shift(1) 发布对齐）→ 8×2=16 格 BH q<0.05；"
                  "市场对照=申万 A 指 pe 分位时序口径（不进 BH）；口径同 §P2c 预登记，仅预登记单因子扩展。"),
        "spec_sha1": None,
        "spec": {
            "doc": "docs/research/V3_P2_cross_section.md §P2c 预登记",
            "family": "8 因子 × 2 horizon = 16 格 BH q<0.05",
            "boot": "block=20, n_boot=1200, statistic=mean daily IC, seed=random_seed",
            "split": "train ≤2023-12-31 raw p<0.10 选格；holdout 2024-01-02+ 同号",
            "direction": "行业 PE 分位高 → 相对收益反转 → 预期 IC 负（跑数前锁定，跑完不论对错对账）",
            "collinearity": "industry_pe_pct_exp vs breadth_divergence/crowding_share 逐日 IC Pearson r 披露（|r|≥0.7 共线）",
            "legacy_guard": "旧 14 格与 panel_v2.json 逐格相等（mean_ic/p/CI/seed/n_days/train/holdout）",
        },
        "n_tests": 16,
        "result": decision + " 探索层 top10 与市场对照见 panel_v3.md。",
        "decision": decision,
    }
    (OUT_DIR / "trial_entry_p2c.json").write_text(
        json.dumps(trial, ensure_ascii=False, indent=1), encoding="utf-8")

    return panel


def main() -> int:
    import argparse
    import sys
    try:  # Windows 控制台默认 GBK；对账文案含 ✅/❌，统一替换避免打印崩溃
        sys.stdout.reconfigure(errors="replace")
    except Exception:  # noqa: BLE001
        pass
    ap = argparse.ArgumentParser(description="V3 P2/P2b/P2c 横截面行业面板跑批")
    ap.add_argument("--v2", action="store_true",
                    help="跑 P2b 14 格（7 因子），只写 panel_v2.*/ic_daily_p2b.csv/trial_entry_p2b.json")
    ap.add_argument("--v3", action="store_true",
                    help="跑 P2c 16 格（8 因子），只写 panel_v3.*/ic_daily_v3.csv/trial_entry_p2c.json")
    args = ap.parse_args()
    if args.v3:
        panel = run_v3()
    elif args.v2:
        panel = run_v2()
    else:
        panel = run()
    cells = panel["cells"]
    n_cells = len(cells)
    tag = "P2c" if args.v3 else ("P2b" if args.v2 else "P2")
    print(f"== V3_{tag} 横截面行业面板 ==")
    print(f"窗口 {panel['meta']['window_start']}→{panel['meta']['window_end']} "
          f"({panel['meta']['n_days_window']} 日 × {panel['meta']['n_industries']} 行业)")
    n_sig = sum(1 for c in cells if c["sig_q05"])
    n_conf = sum(1 for c in cells if c["confirmed_candidate"])
    print(f"主族 BH q<0.05：{n_sig}/{n_cells}；严格切分同号候选：{n_conf}/{n_cells}")
    for c in sorted(cells, key=lambda c: c["p"]):
        print(f"  {c['factor']:<19} h={c['h']:<3} meanIC={_fmt(c['mean_ic'])} "
              f"p={_fmt(c['p'])} q={_fmt(c['q'])} train_p={_fmt(c['train_p'])} "
              f"holdout_meanIC={_fmt(c['holdout_mean_ic'])} 同号={'Y' if c['holdout_same_sign'] else 'N'}")
    if args.v3:
        lg = panel["meta"]["legacy_guard"]
        print(f"旧 14 格守卫：checked={lg['checked_cells']} mismatch={lg['mismatches']}")
        print(f"方向假设对账：{panel['direction_reconciliation']['verdict']}")
        for r in panel["collinearity_vs_pe"]:
            print(f"共线性 {r['peer']} h={r['h']}: IC Pearson r={_fmt(r['ic_pearson_r'])}（{r['grade']}），"
                  f"截面 spearman 均值={_fmt(r['xsec_spearman_mean'])}")
        for r in panel["market_contrast"]["rows"]:
            print(f"市场对照 h={r['h']}: rho={_fmt(r['rho'])} p={_fmt(r['p'])} n_pairs={r['n_pairs']}")
    if args.v2:
        lg = panel["meta"]["legacy_guard"]
        print(f"旧 12 格守卫：checked={lg['checked_cells']} mismatch={lg['mismatches']}")
        print(f"方向假设对账：{panel['direction_reconciliation']['verdict']}")
        for r in panel["collinearity_vs_crowding_share"]:
            print(f"共线性 h={r['h']}: IC Pearson r={_fmt(r['ic_pearson_r'])}（{r['grade']}），"
                  f"截面 spearman 均值={_fmt(r['xsec_spearman_mean'])}")
    print(f"产物：{OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
