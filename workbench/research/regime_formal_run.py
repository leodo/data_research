# -*- coding: utf-8 -*-
"""V3-P4 跑批：rv20×mom60 四格 × D1 20 因子尾部 edge + 族 BH + 严格切分 holdout
+ 体制依赖清单 + margin 轨迹（B2 方法）。

运行：
    python -m workbench.research.regime_formal_run          # 全量扫描 + 落盘
    python -m workbench.research.regime_formal_run --dry-run

输入（零网络、只读本地 data/）：
* data/factor_matrix.csv：{key}__pct_exp 生产口径轨 + hs300 收盘列；
* data/efficacy_audit.json：方向锚（h=60 IC 符号）与因子中文名；
* data/mood_data.json：hs300_close 长历史（网格 warmup；缺失时 universe 回退链）；
* data/research/directional/conditional.json：D1 因子清单程序化对账源。

口径预登记见 docs/research/V3_P4_regime_formal.md §预登记。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

from workbench.paths import DATA
from workbench.research import universe
from workbench.research.conditional import apply_conditional_fdr
from workbench.research.directional_run import AUDIT, MATRIX, _load_directions, _load_matrix
from workbench.research.regime_formal import (
    CELLS, DROPPED_MID, DROPPED_UNDEF, HORIZONS, HOLDOUT_START, LO_Q_PCT,
    HI_Q_PCT, N_BOOT, RANGE_PP, TAIL_Q, TRAIN_END, TRAJ_KEY, TRAJ_HORIZON,
    assign_grid_on_index, build_grid_masks, cell_yearly_trajectory,
    margin_trajectory, precheck_grid, regime_dependent_cells, run_grid_scan,
    run_holdout_split,
)

OUT_DIR = DATA / "research" / "regime_formal"
COND_JSON = DATA / "research" / "directional" / "conditional.json"
SPEC_JSON = Path("specs") / "directional_oos_v1.json"

METHOD = (
    "网格 = rv20（hs300 日收益 rolling20 std，expanding(min_periods=250) rank pct ×100，"
    "与 specs/directional_oos_v1.json 逐字一致）两带（低波动 <30 / 高波动 >=70，"
    "中间带丢弃计数，M2 口径）× mom60 符号（>0 涨 / <=0 跌）= 4 格。"
    "因子 = D1 同集 20 个（conditional.json unique key 程序化提取，与审计 h=60 方向锚对账）。"
    "逐格复用 conditional_directional_scan（tail_q=0.20，h∈{20,60}，n_boot=1200，"
    "up_full 全量 close 上算再按格掩码过滤，D2 同口径）；族系 = 20×2×4=160 格 BH-FDR。"
    "严格切分：<=2023-12-31 训练窗 raw p_shift<0.10 选格 → >=2024-01-02 holdout 同号检验。"
    "体制依赖判据：逐（因子,horizon）四格 edge 极差 >=15pp 且符号翻转。"
)
DISCLAIMER = (
    "2024+ holdout 已被 D4 走查看过（设计层污染），严格切分结论降级为「候选」非「确证」；"
    "干净终考只能等 2026-12-16 后新数据。高波动两格天数少（见分桶计数），尾档样本薄，"
    "p_shift=None 格不进族分母——160 格 BH 后低存活率是设计允许，未验证 ≠ 反向。"
    "中间带（30<=rvpct<70）被丢弃，本检验不覆盖中间带表现。"
)


def _load_hs300_long() -> tuple[pd.Series, str]:
    """mood_data.json hs300_close 优先；空/不可读时 universe.load_benchmark 回退链。"""
    p = Path(DATA) / "mood_data.json"
    try:
        m = json.loads(p.read_text(encoding="utf-8"))
        raw = m.get("hs300_close") or []
        ser = pd.Series({pd.Timestamp(d): float(v) for d, v in raw if v is not None},
                        dtype=float)
        ser = ser[~ser.index.duplicated(keep="last")].sort_index()
        if len(ser):
            return ser, "mood_data.json:hs300_close"
    except (OSError, ValueError, TypeError):
        pass
    s = universe.load_benchmark("hs300")
    if s.empty:
        raise SystemExit("hs300 收盘两源皆空，无法构建网格；不静默降级")
    return s.sort_index(), "universe.load_benchmark(hs300)"


def _load_d1_factor_registry() -> dict[str, dict]:
    """D1 因子清单程序化提取 + 双源对账（conditional.json unique key ↔ 审计方向锚）。"""
    cj = json.loads(COND_JSON.read_text(encoding="utf-8"))
    keys_cond = sorted({r["key"] for r in cj.get("rows", [])})
    direction, names = _load_directions(AUDIT)
    keys_audit = sorted(k for k, d in direction.items() if d != 0)
    if keys_cond != keys_audit:
        raise SystemExit(f"D1 因子清单对账失败：conditional={keys_cond} audit={keys_audit}")
    if int(cj.get("n_factors") or 0) != len(keys_cond):
        raise SystemExit(f"conditional.json n_factors={cj.get('n_factors')} 与 unique key 数不符")
    return {k: {"key": k, "name": names.get(k, k), "direction": int(direction[k])}
            for k in keys_cond}


def run(*, dry_run: bool = False) -> dict:
    direction, names = _load_directions(AUDIT)
    pct_all, close = _load_matrix(MATRIX)
    pct = {k: v for k, v in pct_all.items() if direction.get(k)}
    registry = _load_d1_factor_registry()
    if sorted(pct) != sorted(registry):
        raise SystemExit("factor_matrix 过滤后的因子集与 D1 登记清单不一致")
    hs, hs_source = _load_hs300_long()
    masks = build_grid_masks(hs)
    grid = assign_grid_on_index(masks, close.index)
    errs = precheck_grid(grid)
    if errs:
        raise SystemExit("网格互斥完备断言失败：" + "; ".join(errs))

    rows = run_grid_scan(pct, close, grid, direction, names)
    fdr = apply_conditional_fdr(rows, alpha=0.05)
    for r in rows:
        r["raw_p_lt_010"] = bool(r.get("p_shift") is not None
                                 and float(r["p_shift"]) < 0.10)
    hold = run_holdout_split(pct, close, grid, direction, names)
    dep = regime_dependent_cells(rows)

    # margin 轨迹：PRIMARY 格（低波动）滚动 3 年窗 + 日历年；四格日历年对照。
    low_mask = grid["masks"]["低波动上涨"] | grid["masks"]["低波动下跌"]
    traj = margin_trajectory(close, pct[TRAJ_KEY], low_mask,
                             int(direction[TRAJ_KEY]), TRAJ_KEY, now=None)
    cell_traj = cell_yearly_trajectory(close, pct[TRAJ_KEY], grid,
                                       int(direction[TRAJ_KEY]), TRAJ_KEY)

    payload = {
        "_schema": 1,
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "train_end": TRAIN_END, "holdout_start": HOLDOUT_START,
        "hs_source": hs_source,
        "hs_range": [str(hs.index.min().date()), str(hs.index.max().date())],
        "grid_def": {
            "rv_window": 20, "expanding_min_periods": 250,
            "lo_q_pct": LO_Q_PCT, "hi_q_pct": HI_Q_PCT,
            "mom_window": 60, "cells": list(CELLS),
            "dropped_buckets": [DROPPED_MID, DROPPED_UNDEF],
            "spec_ref": "specs/directional_oos_v1.json extra.cell_definitions",
        },
        "factors": [registry[k] for k in sorted(registry)],
        "n_factors": len(registry),
        "horizons": list(HORIZONS), "tail_q": TAIL_Q, "n_boot": N_BOOT,
        "cell_days": grid["cell_days"],
        "dropped_mid_days": grid["dropped_mid_days"],
        "dropped_undef_days": grid["dropped_undef_days"],
        "total_days": grid["total_days"],
        "dropped_mid_frac": round(grid["dropped_mid_days"] / grid["total_days"], 4),
        "method": METHOD, "disclaimer": DISCLAIMER,
        "fdr": fdr, "rows": rows,
        "regime_dependent": dep,
        "range_threshold_pp": RANGE_PP,
        "holdout": {k: v for k, v in hold.items()
                    if k not in ("train_rows", "holdout_rows")},
        "holdout_rows_full": hold["holdout_rows"],
        "margin_trajectory": traj,
        "margin_cell_yearly": cell_traj,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "grid.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1, default=str),
            encoding="utf-8")
        _write_grid_md(payload)
        _write_per_cell_csv(payload)
        (OUT_DIR / "holdout.json").write_text(
            json.dumps(payload["holdout"], ensure_ascii=False, indent=1, default=str),
            encoding="utf-8")
        _write_margin_csv(payload)
        _write_trial_entry(payload)
    return payload


def _edge_mark(r: dict | None) -> str:
    if r is None:
        return "—"
    e = r.get("edge_pp")
    if e is None:
        return "NA"
    mark = ""
    if r.get("raw_p_lt_010"):
        mark += "*"
    if r.get("sig_fdr_cond"):
        mark += "†"
    return f"{e:+.1f}{mark}"


def _write_grid_md(p: dict) -> None:
    rows = p["rows"]
    by = {(r["state"], r["key"], int(r["horizon"])): r for r in rows}
    names = {f["key"]: f["name"] for f in p["factors"]}
    lines = [
        f"# V3-P4 regime 正式化：rv20×mom60 四格条件尾部 edge（as_of {p['as_of']}）",
        "",
        f"> 网格：rv20 expanding(250) 分位两带（低波动 <{p['grid_def']['lo_q_pct']:.0f} / "
        f"高波动 >= {p['grid_def']['hi_q_pct']:.0f}，中间带丢弃）× mom60 符号。"
        f"因子 = D1 同集 {p['n_factors']} 个（生产口径 pct_exp）。"
        f"样本 {p['start']} → {p['as_of']}（{p['total_days']} 天）。",
        f"> 机器：conditional_directional_scan（tail_q={p['tail_q']}，h={p['horizons']}，"
        f"n_boot={p['n_boot']}）；族系 {p['n_factors']}×2×4=160 格 BH-FDR"
        f"（n={p['fdr']['n_tests']}，raw_sig={p['fdr']['raw_sig']}，"
        f"fdr_sig={p['fdr']['fdr_sig']}，q_min={p['fdr']['q_min']}，"
        f"样本不足={p['fdr']['n_low_sample']}）。",
        "",
        "## 分桶计数（互斥完备）",
        "",
        "| 桶 | 天数 | 占比 |",
        "|---|---:|---:|",
    ]
    tot = p["total_days"]
    for c in CELLS:
        lines.append(f"| {c} | {p['cell_days'][c]} | {p['cell_days'][c]/tot:.1%} |")
    lines.append(f"| {DROPPED_MID} | {p['dropped_mid_days']} | {p['dropped_mid_frac']:.1%} |")
    lines.append(f"| {DROPPED_UNDEF} | {p['dropped_undef_days']} | "
                 f"{p['dropped_undef_days']/tot:.1%} |")
    lines += ["", "## 四格 × 20 因子 edge 矩阵", "",
              "> 单元格 = edge_pp；`*` = 格内 raw p_shift<0.10，`†` = 族 BH q<0.05。", ""]
    for h in p["horizons"]:
        lines += [f"### h={h}", ""]
        lines.append("| 因子 | " + " | ".join(CELLS) + " |")
        lines.append("|---|---:|---:|---:|---:|")
        for f in p["factors"]:
            k = f["key"]
            cells = [_edge_mark(by.get((c, k, h))) for c in CELLS]
            lines.append(f"| {k}（{names[k]}） | " + " | ".join(cells) + " |")
        lines.append("")
    lines += ["## 体制依赖因子清单（四格 edge 极差 >= "
              f"{p['range_threshold_pp']}pp 且符号翻转）", ""]
    if p["regime_dependent"]:
        lines += ["| 因子 | h | 极差(pp) | " + " | ".join(CELLS) + " | 翻转证据 |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|---|"]
        for d in sorted(p["regime_dependent"], key=lambda x: -x["range_pp"]):
            ev = "正:" + ",".join(d["positive_cells"]) + " / 负:" + ",".join(d["negative_cells"])
            lines.append(f"| {d['key']} | {d['horizon']} | {d['range_pp']} | "
                         + " | ".join(f"{d['cells'].get(c, '—')}" for c in CELLS)
                         + f" | {ev} |")
    else:
        lines.append("（无格满足极差+翻转双门槛）")
    lines += ["", f"## holdout 同号表（训练窗 <= {p['train_end']} raw p<0.10 选格 → "
              f">= {p['holdout_start']}）", ""]
    ho = p["holdout"]
    lines += [f"选格 {ho['n_selected']} / 同号 **{ho['n_same_sign']}** / "
              f"holdout 侧 raw p<{0.05} 显著 {ho['n_holdout_sig_raw']}。", "",
              "| 格 | 因子 | h | train edge | train p | holdout edge | holdout p | "
              "holdout n | 同号 | holdout显著 |",
              "|---|---|---:|---:|---:|---:|---:|---:|---|---|"]
    for s in ho["rows"]:
        lines.append(f"| {s['cell']} | {s['key']} | {s['horizon']} "
                     f"| {s['train_edge_pp']} | {s['train_p_shift']} "
                     f"| {s['holdout_edge_pp']} | {s['holdout_p_shift']} "
                     f"| {s['holdout_n_signal']} | {'是' if s['same_sign'] else '否'} "
                     f"| {'是' if s['holdout_sig_raw'] else '否'} |")
    if not ho["rows"]:
        lines.append("| — | — | — | — | — | — | — | — | — | — |")
    lines += ["", "## margin 轨迹（PRIMARY：低波动格 × margin_participation，h=60，"
              "direction=-1，B2 方法）", "", "### 滚动 3 年窗（步长 6 月）", "",
              "| 窗起点 | 窗终点 | edge_pp | n | p_shift |",
              "|---|---|---:|---:|---:|"]
    for w in p["margin_trajectory"]["rolling3y"]:
        e = "—" if w["edge_pp"] is None else f"{w['edge_pp']:+.1f}"
        ps = "—" if w["p_shift"] is None else f"{w['p_shift']:.3f}"
        lines.append(f"| {w['window_start']} | {w['window_end']} | {e} | "
                     f"{w['n']} | {ps} |")
    lines += ["", "### 日历年轨（低波动格）", "", "| 年 | edge_pp | n |",
              "|---|---:|---:|"]
    for w in p["margin_trajectory"]["yearly"]:
        e = "—" if w["edge_pp"] is None else f"{w['edge_pp']:+.1f}"
        lines.append(f"| {w['window_start'][:4]} | {e} | {w['n']} |")
    lines += ["", "### 四格日历年对照（子格层面检验 2018H2-2019 突变可见性）", "",
              "| 年 | " + " | ".join(CELLS) + " |", "|---|---:|---:|---:|---:|"]
    years = sorted({w["window_start"][:4] for w in p["margin_cell_yearly"]})
    cy = {(w["cell"], w["window_start"][:4]): w for w in p["margin_cell_yearly"]}
    for y in years:
        vals = []
        for c in CELLS:
            w = cy.get((c, y))
            vals.append("—" if not w or w["edge_pp"] is None else f"{w['edge_pp']:+.1f}")
        lines.append(f"| {y} | " + " | ".join(vals) + " |")
    lines += ["", p["method"], "", p["disclaimer"], ""]
    (OUT_DIR / "grid.md").write_text("\n".join(lines), encoding="utf-8")


def _write_per_cell_csv(p: dict) -> None:
    cols = ["cell", "key", "name", "direction", "horizon", "n_state_days",
            "n_valid", "n_signal", "p_up", "baseline", "edge_pp", "p_shift",
            "q_cond", "sig_fdr_cond", "verdict", "raw_p_lt_010"]
    with (OUT_DIR / "per_cell.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in sorted(p["rows"], key=lambda x: (CELLS.index(x["state"]),
                                                  x["key"], int(x["horizon"]))):
            r2 = dict(r)
            r2["cell"] = r["state"]
            w.writerow({c: r2.get(c) for c in cols})


def _write_margin_csv(p: dict) -> None:
    cols = ["track", "window_start", "window_end", "cell", "edge_pp", "n",
            "p_shift", "insufficient"]
    with (OUT_DIR / "margin_trajectory.csv").open("w", newline="",
                                                 encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for track, rows in (("lowvol_rolling3y", p["margin_trajectory"]["rolling3y"]),
                             ("lowvol_yearly", p["margin_trajectory"]["yearly"]),
                             ("cell_yearly", p["margin_cell_yearly"])):
            for r in rows:
                w.writerow({**r, "track": track})


def _write_trial_entry(p: dict) -> None:
    spec_sha1 = ""
    if SPEC_JSON.exists():
        spec_sha1 = hashlib.sha1(SPEC_JSON.read_bytes()).hexdigest()[:12]
    ho = p["holdout"]
    dep_n = len(p["regime_dependent"])
    entry = {
        "id": "T_V3_P4",
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V3-P4",
        "desc": (f"regime 正式化：rv20 分位两带×mom60 符号四格 × D1 20 因子尾部 edge"
                 f"（160 格 BH）+ 严格切分 holdout + 体制依赖清单 + margin 轨迹（B2）"),
        "spec_sha1": spec_sha1,
        "spec": {
            "grid": "rv20 expanding(250) 分位 <30/>=70 两带（中间带丢弃）× mom60 符号",
            "factors": p["n_factors"], "horizons": p["horizons"],
            "tail_q": TAIL_Q, "n_boot": N_BOOT,
            "family": "20x2x4=160 格 BH-FDR",
            "split": f"train<={TRAIN_END} raw p<0.10 选格 → holdout>={HOLDOUT_START} 同号",
            "regime_dep_rule": f"四格 edge 极差>={RANGE_PP}pp 且符号翻转",
        },
        "n_tests": p["fdr"]["n_tests"],
        "result": (f"160 格 BH：raw_sig={p['fdr']['raw_sig']} fdr_sig={p['fdr']['fdr_sig']} "
                   f"q_min={p['fdr']['q_min']} 样本不足={p['fdr']['n_low_sample']}；"
                   f"中间带丢弃 {p['dropped_mid_days']} 天（{p['dropped_mid_frac']:.1%}）；"
                   f"体制依赖 {dep_n} 条；holdout 选格 {ho['n_selected']} 同号 "
                   f"{ho['n_same_sign']}"),
        "decision": ("体制依赖清单与 margin 轨迹为核心产出；PRIMARY 格稳定性结论见 "
                     "docs/research/V3_P4_regime_formal.md；stop_rule 语义修正建议随附"),
    }
    (OUT_DIR / "trial_entry.json").write_text(
        json.dumps(entry, ensure_ascii=False, indent=1), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="V3-P4 regime 正式化网格扫描")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    p = run(dry_run=a.dry_run)
    f = p["fdr"]
    print(f"[regime_formal] as_of={p['as_of']} hs_source={p['hs_source']} "
          f"cell_days={p['cell_days']} mid_dropped={p['dropped_mid_days']} "
          f"({p['dropped_mid_frac']:.1%}) undef={p['dropped_undef_days']}")
    print(f"[regime_formal] 160 格 BH：n={f['n_tests']} raw_sig={f['raw_sig']} "
          f"fdr_sig={f['fdr_sig']} q_min={f['q_min']} low_sample={f['n_low_sample']}")
    print(f"[regime_formal] 体制依赖 {len(p['regime_dependent'])} 条；"
          f"holdout 选格 {p['holdout']['n_selected']} 同号 {p['holdout']['n_same_sign']}")
    for d in p["regime_dependent"][:10]:
        print(f"  DEP {d['key']} h={d['horizon']} range={d['range_pp']}pp "
              f"cells={d['cells']}")
    if not a.dry_run:
        print(f"[regime_formal] written -> {OUT_DIR}/"
              "{grid.json,grid.md,per_cell.csv,holdout.json,margin_trajectory.csv,trial_entry.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())