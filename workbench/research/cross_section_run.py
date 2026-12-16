# -*- coding: utf-8 -*-
"""V3 P2 横截面行业面板跑批：写 data/research/cross_section/ 全部产物。

口径锁定见 docs/research/V3_P2_cross_section.md §预登记。零网络、同 seed 同结果。
运行：python -m workbench.research.cross_section_run
"""
from __future__ import annotations

import json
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
    pct = {f: cs.expanding_pct(raw[f]) for f in cs.FACTOR_ORDER}

    # ---- 相对收益 + 逐日 IC ----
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
    ic_daily.to_csv(OUT_DIR / "ic_daily.csv", index=False)

    # ---- 主族 bootstrap + BH ----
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
    for f in cs.FACTOR_ORDER:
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


def main() -> int:
    panel = run()
    cells = panel["cells"]
    print("== V3_P2 横截面行业面板 ==")
    print(f"窗口 {panel['meta']['window_start']}→{panel['meta']['window_end']} "
          f"({panel['meta']['n_days_window']} 日 × {panel['meta']['n_industries']} 行业)")
    n_sig = sum(1 for c in cells if c["sig_q05"])
    n_conf = sum(1 for c in cells if c["confirmed_candidate"])
    print(f"主族 BH q<0.05：{n_sig}/12；严格切分同号候选：{n_conf}/12")
    for c in sorted(cells, key=lambda c: c["p"]):
        print(f"  {c['factor']:<15} h={c['h']:<3} meanIC={_fmt(c['mean_ic'])} "
              f"p={_fmt(c['p'])} q={_fmt(c['q'])} train_p={_fmt(c['train_p'])} "
              f"holdout_meanIC={_fmt(c['holdout_mean_ic'])} 同号={'Y' if c['holdout_same_sign'] else 'N'}")
    print(f"产物：{OUT_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())