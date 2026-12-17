# -*- coding: utf-8 -*-
"""P15 短视界定向扫描 h1/h3/h5：连续族最后未封死角。

假设（预登记）：A 股散户主导高换手，短视界（1/3/5 日）反转 IC 显著大于长视界；
crowding_share / dgz(margin_participation 代理) / qschsl 在 h1/h5 超 MDE。
V3 连续族几乎全测 h20/h60，短视界是空白带。

扫描清单（计划预登记）：2 边缘候选（crowding_share、div20）+ 左尾因子
（margin_participation、qschsl）(+ dgz 作左尾族市场时序对照) × h{1,3,5}。
review 修订 R1：初版遗漏 div20 与 margin_participation 两因子（div20 误以为已有实则未扫；
margin_participation 在 factor_matrix.csv 中可用但未入列）；本版按预登记清单补齐，
div20 按 iv_term 口径从 data/own_iv/hs300.csv iv 列 pct_change(20) 构建（发布滞后 lag=1）。
Track B 块 bootstrap 改为向量化秩相关（统计量不变，速度提升）。

方法：横截面管线复用 cross_section（load_industry_closes/load_hs300/compute_crowding/
expanding_pct/forward_relative/daily_ic/strict_split）；因子 pct_exp 对齐窗口日历；
块 bootstrap block=5（短视界适配，非 V3 的 20）、n_boot=1200；每因子 3-horizon 族系独立 BH；
严格切分 train(≤2023-12-31)/holdout(≥2024-01-02) 同号检验；
MDE 门禁：|mean_ic| > 0.5×mde_ic(n_eff(n_days,h)) 标记 MDE-passing。

产物 data/research/shorthorizon/panel_v4_h1h3h5.{json,md}；trial_log T_V4_P15-<month>。
零网络；只读 data/ 生产缓存。

用法：
    python -m workbench.research.shorthorizon_scan
    python -m workbench.research.shorthorizon_scan --force
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import cross_section as cs
from workbench.research.stats import bh_fdr, block_boot, mde_ic, n_eff, random_seed

OUT_DIR = Path(DATA) / "research" / "shorthorizon"
HORIZONS_SHORT = (1, 3, 5)
BOOT_BLOCK_SHORT = 5
BOOT_N = 1200
TRAIN_END = "2023-12-31"
HOLDOUT_START = "2024-01-02"
MDE_RATIO = 0.5


def _cell_boot_short(ic: pd.Series, factor: str, h: int, dates=None, tag: str = "mean") -> dict:
    """短视界块 bootstrap（block=5），镜像 cs.cell_bootstrap 结构但换 block。"""
    s = ic if dates is None else ic.reindex(dates)
    v = s.to_numpy(dtype=float)
    seed = random_seed("V4_P15", tag, factor, h)
    res = block_boot(v, v, statistic=lambda a, _y: float(np.mean(a)),
                      block=BOOT_BLOCK_SHORT, n_boot=BOOT_N, seed=seed)
    res["seed"] = seed
    return res


def _ts_spearman_boot(f: pd.Series, r: pd.Series, block: int = BOOT_BLOCK_SHORT,
                      n_boot: int = BOOT_N, tag: str = "") -> dict:
    """市场时序因子 vs 前瞻收益的配对移动块 bootstrap Spearman IC（向量化秩相关）。"""
    mask = f.notna() & r.notna()
    fv, rv = f[mask].to_numpy(float), r[mask].to_numpy(float)
    if len(fv) < 30:
        return {"ic": None, "p": None, "ci_lo": None, "ci_hi": None, "n": len(fv)}
    obs = float(pd.Series(fv).corr(pd.Series(rv), method="spearman"))
    seed = random_seed("V4_P15_ts", tag)
    n = len(fv)
    # Spearman = 秩的 Pearson；先转秩再对每次块重采样算 Pearson
    fr = pd.Series(fv).rank().to_numpy(float)
    rr = pd.Series(rv).rank().to_numpy(float)
    fr = fr - fr.mean()
    rr = rr - rr.mean()
    nb = max(int(np.ceil(n / block)), 1)
    rng = np.random.default_rng(seed)
    starts = rng.integers(0, max(n - block, 0) + 1, size=(n_boot, nb))
    idx = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(n_boot, -1)[:, :n]
    A = fr[idx]
    B = rr[idx]
    A = A - A.mean(axis=1, keepdims=True)
    B = B - B.mean(axis=1, keepdims=True)
    num = (A * B).sum(axis=1)
    den = np.sqrt((A * A).sum(axis=1) * (B * B).sum(axis=1))
    with np.errstate(invalid="ignore", divide="ignore"):
        boots = num / den
    boots = boots[np.isfinite(boots)]
    if len(boots) < 100:
        return {"ic": round(obs, 4), "p": None, "ci_lo": None, "ci_hi": None, "n": n, "seed": seed}
    arr = np.array(boots)
    lo, hi = float(np.percentile(arr, 2.5)), float(np.percentile(arr, 97.5))
    p_two = float(2 * min((arr <= 0).mean(), (arr >= 0).mean()))
    return {"ic": round(obs, 4), "p": round(min(p_two, 1.0), 4),
            "ci_lo": round(lo, 4), "ci_hi": round(hi, 4), "n": n, "seed": seed}


def build(root=DATA) -> dict:
    root = Path(root)
    ind_close_full = cs.load_industry_closes(root)
    if ind_close_full.empty:
        raise SystemExit("sw_industries 无可用行业指数")
    industries = sorted(ind_close_full.columns)
    hs_full = cs.load_hs300(root)
    hist = cs.load_hist(root)
    cal = pd.DatetimeIndex(hs_full.index)
    window = cal[cal >= pd.Timestamp(cs.WINDOW_START)]
    ind_close = ind_close_full.reindex(window)
    hs = hs_full.reindex(window)

    daily_full, _ = cs.load_stock_frame(root, "stock_daily", "amount")
    daily_codes = list(daily_full.columns)
    amount = daily_full.reindex(window)
    ind_mat_daily = cs.build_attribution(hist, window, daily_codes, industries)
    crowding, _ = cs.compute_crowding(amount, ind_mat_daily, window, industries)
    crowding_pct = cs.expanding_pct(crowding)

    fm = pd.read_csv(root / "factor_matrix.csv")
    fm["date"] = pd.to_datetime(fm["date"])
    fm = fm.set_index("date").reindex(window)

    train_dates, holdout_dates = cs.strict_split(window)
    cells = []

    # Track A：横截面行业级 crowding_share × h{1,3,5}，daily_ic + block=5 bootstrap + BH + MDE 门禁
    rel = {h: cs.forward_relative(ind_close, hs, h) for h in HORIZONS_SHORT}
    ic_by_h = {h: cs.daily_ic(crowding_pct, rel[h]) for h in HORIZONS_SHORT}
    ps_a, list_a = [], []
    for h in HORIZONS_SHORT:
        s = ic_by_h[h]
        b = _cell_boot_short(s, "crowding_share", h, tag="mean")
        n_days = int(np.isfinite(s.to_numpy()).sum())
        ne = n_eff(max(n_days, 1), h)
        mde = float(mde_ic(ne)) if ne > 0 else np.nan
        mean_ic = b.get("observed")
        mde_pass = bool(mean_ic is not None and not np.isnan(mde) and abs(mean_ic) > MDE_RATIO * mde)
        tb = _cell_boot_short(s, "crowding_share", h, dates=train_dates, tag="train")
        hb = _cell_boot_short(s, "crowding_share", h, dates=holdout_dates, tag="holdout")
        tm, hm = tb.get("observed"), hb.get("observed")
        list_a.append({
            "track": "A_xsect", "factor": "crowding_share", "h": h,
            "mean_ic": mean_ic, "p": b.get("p"), "ci_lo": b.get("lo"), "ci_hi": b.get("hi"),
            "n_days": n_days, "n_eff": round(ne, 1),
            "mde": round(mde, 4) if not np.isnan(mde) else None, "mde_pass": mde_pass,
            "train_mean_ic": tm, "train_p": tb.get("p"),
            "holdout_mean_ic": hm, "holdout_p": hb.get("p"),
            "holdout_same_sign": bool(tm is not None and hm is not None and tm != 0 and hm != 0
                                      and np.sign(tm) == np.sign(hm)),
            "seed": b["seed"],
        })
        ps_a.append(b.get("p") if b.get("p") is not None else 1.0)
    qs_a = bh_fdr(ps_a)
    for c, q in zip(list_a, qs_a):
        c["q"] = float(q)
        c["sig_q05"] = bool(q < 0.05)
    cells.extend(list_a)

    # Track B：市场时序因子（lag=1）× hs300 前瞻收益 h 日，配对块 bootstrap Spearman
    # 完整预登记清单：div20 + margin_participation + qschsl（左尾因子）+ dgz（对照）
    hs_close = hs if isinstance(hs, pd.Series) else (hs["hs300"] if "hs300" in hs.columns else hs.iloc[:, 0])
    ts_factors = {}
    # div20：iv_term 口径 own IV pct_change(20)，对齐面板窗口；lag=1 发布滞后
    own = pd.read_csv(root / "own_iv" / "hs300.csv")
    own["date"] = pd.to_datetime(own["date"])
    own_iv = own.set_index("date")["iv"].astype(float).sort_index()
    div20 = own_iv.reindex(window).pct_change(20)
    ts_factors["div20"] = div20.shift(1)
    for fname, col in [("margin_participation", "margin_participation__pct_exp"),
                       ("qschsl", "qschsl__pct_exp"),
                       ("dgz", "dgz__pct_exp")]:
        if col in fm.columns:
            ts_factors[fname] = fm[col].shift(1)  # lag=1 应用
    ts_cells = []
    for fname, fseries in ts_factors.items():
        ps_b, list_b = [], []
        for h in HORIZONS_SHORT:
            fwd = hs_close.pct_change(h).shift(-h)  # t→t+h 前瞻收益
            boot = _ts_spearman_boot(fseries, fwd, tag=f"{fname}_h{h}")
            tm_boot = _ts_spearman_boot(fseries[train_dates], fwd.reindex(train_dates).dropna(),
                                        tag=f"{fname}_h{h}_train")
            hm_boot = _ts_spearman_boot(fseries.reindex(holdout_dates), fwd.reindex(holdout_dates),
                                        tag=f"{fname}_h{h}_holdout")
            ic, ic_t, ic_h = boot.get("ic"), tm_boot.get("ic"), hm_boot.get("ic")
            same_sign = bool(ic is not None and ic_t is not None and ic_h is not None
                             and ic != 0 and ic_t != 0 and ic_h != 0
                             and np.sign(ic_t) == np.sign(ic_h))
            list_b.append({
                "track": "B_market_ts", "factor": fname, "h": h,
                "mean_ic": ic, "p": boot.get("p"), "ci_lo": boot.get("ci_lo"), "ci_hi": boot.get("ci_hi"),
                "n_days": boot.get("n"), "n_eff": None, "mde": None, "mde_pass": None,
                "train_mean_ic": ic_t, "train_p": tm_boot.get("p"),
                "holdout_mean_ic": ic_h, "holdout_p": hm_boot.get("p"),
                "holdout_same_sign": same_sign, "seed": boot.get("seed"),
            })
            ps_b.append(boot.get("p") if boot.get("p") is not None else 1.0)
        qs_b = bh_fdr(ps_b)
        for c, q in zip(list_b, qs_b):
            c["q"] = float(q)
            c["sig_q05"] = bool(q < 0.05)
        ts_cells.extend(list_b)
    cells.extend(ts_cells)

    track_a = [c for c in cells if c["track"] == "A_xsect"]
    track_b = [c for c in cells if c["track"] == "B_market_ts"]
    n_mde_pass = sum(1 for c in track_a if c["mde_pass"])
    n_sig_a = sum(1 for c in track_a if c["sig_q05"])
    n_sig_b = sum(1 for c in track_b if c["sig_q05"])
    n_same_sign = sum(1 for c in cells if c["holdout_same_sign"])
    summary = {
        "n_cells": len(cells), "n_track_a": len(track_a), "n_track_b": len(track_b),
        "n_mde_pass_a": n_mde_pass, "n_sig_q05_a": n_sig_a, "n_sig_q05_b": n_sig_b,
        "n_holdout_same_sign": n_same_sign,
        "any_mde_pass": n_mde_pass > 0,
        "any_sig": (n_sig_a + n_sig_b) > 0,
        "verdict": (f"短视界扫描 {len(cells)} 格：BH q<0.05 {n_sig_a + n_sig_b} 格"
                    f"（Track A {n_sig_a}/{len(track_a)}、Track B {n_sig_b}/{len(track_b)}），"
                    f"MDE 门禁 passing {n_mde_pass}/{len(track_a)}；"
                    + ("统计显著格存在但未过实用 MDE 阈值 → 仅边缘候选轨道，连续族抢救不成立"
                       if (n_sig_a + n_sig_b > 0 and n_mde_pass == 0) else
                       ("存在 MDE-passing 信号 → 连续族短视界未耗尽" if n_mde_pass > 0
                        else "短视界全灭于 BH/MDE 门禁 → 连续族全视界耗尽候选"))),
    }
    return {
        "experiment": "P15_shorthorizon_scan",
        "window_start": str(window.min()), "window_end": str(window.max()),
        "n_days": len(window), "horizons": list(HORIZONS_SHORT),
        "boot_block": BOOT_BLOCK_SHORT, "mde_ratio": MDE_RATIO,
        "track_a_factor": "crowding_share", "track_b_factors": list(ts_factors.keys()),
        "cells": cells, "summary": summary,
        "train_end": TRAIN_END, "holdout_start": HOLDOUT_START,
    }


def _md(payload: dict) -> str:
    lines = [f"# P15 短视界定向扫描 h{{1,3,5}}（窗口 {payload['window_start']}→{payload['window_end']}，{payload['n_days']} 日；block={payload['boot_block']}）", "",
             f"MDE 门禁比例：{payload['mde_ratio']}；Track A 横截面 crowding_share（daily_ic+BH）；Track B 市场时序 {', '.join(payload['track_b_factors'])} lag=1（配对块 bootstrap Spearman+BH）。", "",
             "## 逐格结果", "",
             "| Track | 因子 | h | mean IC | p | q | MDE | MDE-pass | train IC | holdout IC | 同号 |",
             "|---|---|---:|---:|---:|---:|---:|---|---:|---:|---|"]
    for c in payload["cells"]:
        mde_s = f"{c['mde']}" if c["mde"] is not None else "—"
        mp = ("✓" if c["mde_pass"] else "✗") if c["mde_pass"] is not None else "—"
        tic = f"{c['train_mean_ic']:+.4f}" if c["train_mean_ic"] is not None else "—"
        hic = f"{c['holdout_mean_ic']:+.4f}" if c["holdout_mean_ic"] is not None else "—"
        mic = f"{c['mean_ic']:+.4f}" if c["mean_ic"] is not None else "—"
        lines.append(f"| {c['track']} | {c['factor']} | {c['h']} | {mic} | {c['p']:.4f} | "
                     f"{c['q']:.4f} | {mde_s} | {mp} | {tic} | {hic} | "
                     f"{'是' if c['holdout_same_sign'] else '否'} |")
    s = payload["summary"]
    lines += ["", "## 汇总判定", "",
              f"- Track A MDE-passing：{s['n_mde_pass_a']}/{s['n_track_a']}；BH q<0.05：{s['n_sig_q05_a']}",
              f"- Track B BH q<0.05：{s['n_sig_q05_b']}/{s['n_track_b']}",
              f"- holdout 同号格数：{s['n_holdout_same_sign']}/{s['n_cells']}",
              f"- **结论**：{s['verdict']}", "",
              "*研究层产物，append-only；不构成投资建议。*"]
    return "\n".join(lines) + "\n"


def _append_trial(payload: dict, root=DATA) -> bool:
    trial_p = Path(root) / "trial_log.json"
    entry_id = f"T_V4_P15-{payload['window_end'][:7]}-R1"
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
        "desc": f"P15 短视界定向扫描 R1（修订版，supersedes T_V4_P15-{payload['window_end'][:7]}）：预登记清单补齐 div20/margin_participation；Track A 横截面 crowding_share + Track B 市场时序 {payload['track_b_factors']} lag=1，× 3 horizon = {payload['summary']['n_cells']} 格；block={payload['boot_block']}；MDE 门禁比例 {payload['mde_ratio']}",
        "spec": {"window": f"{payload['window_start']}→{payload['window_end']}",
                 "horizons": payload["horizons"],
                 "track_a_factor": payload["track_a_factor"], "track_b_factors": payload["track_b_factors"],
                 "boot_block": payload["boot_block"], "mde_ratio": payload["mde_ratio"]},
        "n_tests": payload["summary"]["n_cells"],
        "result": f"TrackA MDE-pass={payload['summary']['n_mde_pass_a']}/{payload['summary']['n_track_a']} sig_q05={payload['summary']['n_sig_q05_a']}; TrackB sig_q05={payload['summary']['n_sig_q05_b']}/{payload['summary']['n_track_b']}; same_sign={payload['summary']['n_holdout_same_sign']}; {payload['summary']['verdict']}",
        "decision": payload["summary"]["verdict"],
        "failure_mode": "power_insufficient" if not payload["summary"]["any_mde_pass"] else "not_applicable",
        "confounder_detail": "短视界扫描为连续族最后未封死角检验；MDE 门禁前置防 BH 零 treadmill",
    })
    core.atomic_write_text(trial_p, json.dumps(obj, ensure_ascii=False, indent=1))
    return True


def run(root=DATA, force: bool = False) -> dict:
    root = Path(root)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = build(root=root)
    month = payload["window_end"][:7]
    jf = OUT_DIR / "panel_v4_h1h3h5.json"
    mf = OUT_DIR / "panel_v4_h1h3h5.md"
    if jf.exists() and not force:
        return {"month": month, "written": False, "json": str(jf), "md": str(mf)}
    core.atomic_write_text(jf, json.dumps(payload, ensure_ascii=False, indent=1))
    core.atomic_write_text(mf, _md(payload))
    appended = _append_trial(payload, root=root)
    return {"month": month, "written": True, "json": str(jf), "md": str(mf),
            "trial_appended": appended, "summary": payload["summary"]}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="P15 短视界定向扫描 h1/h3/h5")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--data-dir", default=str(DATA))
    args = ap.parse_args(argv)
    out = run(root=args.data_dir, force=args.force)
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
