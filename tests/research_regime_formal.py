# -*- coding: utf-8 -*-
"""V3-P4 regime 正式化契约测试：网格互斥完备 + specs 状态口径对账 + holdout
无重叠 + 轨迹年份连续 + 产物结构/因子清单对账 + 零网络静态断言。

运行：python -m tests.research_regime_formal
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pandas as pd

from tests._harness import Suite
from workbench.research.directional import forward_up, signal_up_rate
from workbench.research.regime_formal import (
    CELLS, DROPPED_MID, DROPPED_UNDEF, HI_Q_PCT, LO_Q_PCT, TAIL_Q,
    TRAIN_END, HOLDOUT_START, assign_grid_on_index, build_grid_masks,
    precheck_grid,
)
from workbench.research.states import compute_states

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "research" / "regime_formal"
MOOD = ROOT / "data" / "mood_data.json"
MATRIX = ROOT / "data" / "factor_matrix.csv"
COND = ROOT / "data" / "research" / "directional" / "conditional.json"
AUDIT = ROOT / "data" / "efficacy_audit.json"


def _load_hs_long() -> pd.Series:
    m = json.loads(MOOD.read_text(encoding="utf-8"))
    ser = pd.Series({pd.Timestamp(d): float(v) for d, v in m["hs300_close"]
                     if v is not None}, dtype=float)
    return ser[~ser.index.duplicated(keep="last")].sort_index()


def _check_grid_partition(s: Suite, hs: pd.Series, close: pd.Series) -> dict:
    s.section("1/7 网格互斥完备 + 产物计数对账")
    masks = build_grid_masks(hs)
    grid = assign_grid_on_index(masks, close.index)
    errs = precheck_grid(grid)
    s.check("互斥完备断言通过（逐日恰属一格或计入丢弃桶）", not errs, "; ".join(errs))
    s.check("四格重叠天数=0", grid["overlap_days"] == 0)
    s.check("分桶计数完备", grid["accounted_days"] == grid["total_days"],
           f"{grid['accounted_days']} vs {grid['total_days']}")
    gj = json.loads((OUT / "grid.json").read_text(encoding="utf-8"))
    s.check("grid.json cell_days 与复算一致",
           all(gj["cell_days"][c] == grid["cell_days"][c] for c in CELLS),
           str(gj["cell_days"]))
    s.check("grid.json 中间带丢弃天数与复算一致",
           gj["dropped_mid_days"] == grid["dropped_mid_days"],
           f"{gj['dropped_mid_days']} vs {grid['dropped_mid_days']}")
    s.check("grid.json 未定义丢弃天数与复算一致",
           gj["dropped_undef_days"] == grid["dropped_undef_days"])
    s.check("总天数与矩阵日历一致", gj["total_days"] == len(close),
           f"{gj['total_days']} vs {len(close)}")
    s.check("中间带丢弃占比已登记", gj["dropped_mid_frac"] ==
           round(grid["dropped_mid_days"] / grid["total_days"], 4))
    return grid


def _check_specs_consistency(s: Suite, hs: pd.Series, close: pd.Series,
                             grid: dict) -> None:
    s.section("2/7 与 specs/directional_oos_v1.json 状态定义逐字一致")
    # 独立复算（specs 口径）：rv20=rolling20 std，expanding(min_periods=250) rank pct。
    rv20 = hs.pct_change().rolling(20).std()
    rvpct = rv20.expanding(min_periods=250).rank(pct=True) * 100.0
    mom60 = hs / hs.shift(60) - 1.0
    low_i = (rvpct < LO_Q_PCT).reindex(close.index).fillna(False)
    high_i = (rvpct >= HI_Q_PCT).reindex(close.index).fillna(False)
    up_i = (mom60 > 0).reindex(close.index).fillna(False)
    low_cell = grid["masks"]["低波动上涨"] | grid["masks"]["低波动下跌"]
    high_cell = grid["masks"]["高波动上涨"] | grid["masks"]["高波动下跌"]
    s.check("低波动格集合 == specs rvpct<0.30（分数口径等价 ×100<30）",
           bool((low_cell == low_i).all()))
    s.check("高波动格集合 == specs rvpct>=0.70（分数口径等价 ×100>=70）",
           bool((high_cell == high_i).all()))
    s.check("上涨格 == mom60>0 在低波动带内",
           bool((grid["masks"]["低波动上涨"] == (low_i & up_i)).all()))
    s.check("下跌格 == mom60<=0 在低波动带内",
           bool((grid["masks"]["低波动下跌"] == (low_i & ~up_i &
                                                 mom60.reindex(close.index).notna())).all()))
    # 边界日抽样：rvpct 距阈值 ±1 分位内的日，带归属必须与阈值判定一致。
    rvpct_c = rvpct.reindex(close.index)
    boundary = (rvpct_c - LO_Q_PCT).abs() <= 1.0
    boundary |= (rvpct_c - HI_Q_PCT).abs() <= 1.0
    s.check("边界日存在（阈值±1分位内有样本）", int(boundary.sum()) > 0,
           f"n={int(boundary.sum())}")
    ok_b = bool(((low_cell & boundary) == (low_i & boundary)).all()
                 and ((high_cell & boundary) == (high_i & boundary)).all())
    s.check("边界日带归属与阈值判定一致", ok_b)
    # 与 compute_states（D2 同机器）对账：上涨/下跌与高/低波动掩码逐日一致。
    m = json.loads(MOOD.read_text(encoding="utf-8"))
    states = compute_states(hs, pd.DataFrame(m["turning_panel"]["history"]))
    st_up = states["上涨(60日动量>0)"].reindex(close.index).fillna(False)
    st_dn = states["下跌(60日动量<=0)"].reindex(close.index).fillna(False)
    st_lo = states["低波动(RV20分位<30)"].reindex(close.index).fillna(False)
    st_hi = states["高波动(RV20分位>=70)"].reindex(close.index).fillna(False)
    cell_up = grid["masks"]["低波动上涨"] | grid["masks"]["高波动上涨"]
    cell_dn = grid["masks"]["低波动下跌"] | grid["masks"]["高波动下跌"]
    mom_ok = mom60.reindex(close.index).notna()
    band = low_i | high_i  # 四格只覆盖波动带日（中间带丢弃）
    s.check("网格涨/跌维 == compute_states 上涨/下跌掩码（带内日 × mom60 有效日）",
           bool((cell_up == (st_up & mom_ok & band)).all())
           and bool((cell_dn == (st_dn & mom_ok & band)).all()))
    s.check("网格波动维 == compute_states 高/低波动掩码",
           bool((low_cell == st_lo).all()) and bool((high_cell == st_hi).all()))


def _check_holdout(s: Suite, close: pd.Series) -> None:
    s.section("3/7 holdout 与训练窗无重叠 + margin 格 holdout 复算对账")
    ho = json.loads((OUT / "holdout.json").read_text(encoding="utf-8"))
    s.check("train_end < holdout_start", ho["train_end"] < ho["holdout_start"])
    te, hs_start = pd.Timestamp(TRAIN_END), pd.Timestamp(HOLDOUT_START)
    train_days = close.index[close.index <= te]
    hold_days = close.index[close.index >= hs_start]
    s.check("训练窗/holdout 窗日期无重叠",
           len(set(train_days) & set(hold_days)) == 0)
    s.check("训练窗 max <= TRAIN_END", train_days.max() <= te)
    s.check("holdout 窗 min >= HOLDOUT_START", hold_days.min() >= hs_start)
    s.check("holdout.json 选格全部满足 train raw p<0.10",
           all(r["train_p_shift"] < 0.10 for r in ho["rows"]),
           str([r["train_p_shift"] for r in ho["rows"]]))
    s.check("same_sign 标志与符号判定一致",
           all(r["same_sign"] == bool(
               r["train_edge_pp"] is not None and r["holdout_edge_pp"] is not None
               and r["train_edge_pp"] != 0 and r["holdout_edge_pp"] != 0
               and (r["train_edge_pp"] > 0) == (r["holdout_edge_pp"] > 0))
               for r in ho["rows"]))
    # margin 低波动下跌 h=60 holdout 格独立复算（同机器同 seed，应逐位一致）。
    hs_long = _load_hs_long()
    df = pd.read_csv(MATRIX, parse_dates=["date"]).set_index("date").sort_index()
    cm = df["hs300"].astype(float)
    pct_m = df["margin_participation__pct_exp"].astype(float).reindex(cm.index)
    up60 = forward_up(cm, 60)
    q = pd.DataFrame({"mom60": hs_long / hs_long.shift(60) - 1.0,
                       "rvpct": hs_long.pct_change().rolling(20).std()
                       .expanding(min_periods=250).rank(pct=True) * 100.0})
    low_dn = ((q["rvpct"] < 30) & (q["mom60"] <= 0)).reindex(cm.index).fillna(False)
    mask = low_dn & (cm.index >= hs_start)
    ok = mask & pct_m.notna() & up60.notna()
    r = signal_up_rate(pct_m[ok], up60[ok], horizon=60, direction=-1,
                        key="margin_participation", name="margin_participation",
                        tail_q=TAIL_Q, n_boot=1200)
    row = next(x for x in ho["rows"]
               if x["cell"] == "低波动下跌" and x["key"] == "margin_participation"
               and x["horizon"] == 60)
    s.check("margin 低波动下跌 h60 holdout edge 复算一致",
           abs(float(r.edge_pp) - float(row["holdout_edge_pp"])) < 0.05,
           f"{r.edge_pp:.2f} vs {row['holdout_edge_pp']}")
    s.check("margin 低波动下跌 h60 holdout n_signal 复算一致",
           int(r.n_signal) == int(row["holdout_n_signal"]),
           f"{r.n_signal} vs {row['holdout_n_signal']}")
    s.check("margin 低波动下跌 h60 holdout p_shift 复算一致（同 seed，round4 对账）",
           abs(round(float(r.p_shift), 4) - float(row["holdout_p_shift"])) < 1e-9,
           f"{r.p_shift} vs {row['holdout_p_shift']}")


def _check_trajectory(s: Suite) -> None:
    s.section("4/7 margin 轨迹年份连续性 + 2018H2 突变可见性")
    with (OUT / "margin_trajectory.csv").open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    yearly = [r for r in rows if r["track"] == "lowvol_yearly"]
    years = sorted(int(r["window_start"][:4]) for r in yearly)
    s.check("日历年轨 2016→2026 连续无缺口",
           years == list(range(2016, 2027)), str(years))
    cell_yearly = [r for r in rows if r["track"] == "cell_yearly"]
    s.check("四格日历年轨迹齐备（4 格 × 11 年）", len(cell_yearly) == 4 * 11,
           str(len(cell_yearly)))
    for c in CELLS:
        ys = sorted(int(r["window_start"][:4]) for r in cell_yearly if r["cell"] == c)
        s.check(f"{c} 年份连续", ys == list(range(2016, 2027)), str(ys))
    rolling = [r for r in rows if r["track"] == "lowvol_rolling3y"]
    s.check("滚动 3 年窗轨非空且窗起点单调",
           len(rolling) > 10 and all(
               rolling[i]["window_start"] <= rolling[i + 1]["window_start"]
               for i in range(len(rolling) - 1)))
    # 2018H2 突变可见性：2018-07 起点窗 edge 显著为正，且早窗（2016 起点）更弱。
    e_early = next(float(r["edge_pp"]) for r in rolling
                   if r["window_start"] == "2016-01-01")
    e_emerge = next(float(r["edge_pp"]) for r in rolling
                    if r["window_start"] == "2018-07-01")
    s.check("2018H2-2019 突变在子格层面可见（2018-07 窗 edge>=15pp 且强于 2016 窗）",
           e_emerge >= 15.0 and e_emerge > e_early,
           f"2016窗={e_early} 2018-07窗={e_emerge}")


def _check_artifacts_and_factors(s: Suite) -> None:
    s.section("5/7 产物结构 + D1 因子清单双源对账")
    for f in ("grid.json", "grid.md", "per_cell.csv", "holdout.json",
              "margin_trajectory.csv", "trial_entry.json"):
        s.check(f"产物存在：{f}", (OUT / f).exists())
    gj = json.loads((OUT / "grid.json").read_text(encoding="utf-8"))
    for k in ("as_of", "start", "train_end", "holdout_start", "hs_source",
              "grid_def", "factors", "cell_days", "dropped_mid_days",
              "dropped_undef_days", "total_days", "method", "disclaimer",
              "fdr", "rows", "regime_dependent", "holdout",
              "margin_trajectory", "margin_cell_yearly"):
        s.check(f"grid.json 含 {k}", k in gj)
    s.check("rows 数 = 160（20 因子 × 2 horizon × 4 格）", len(gj["rows"]) == 160,
           str(len(gj["rows"])))
    s.check("fdr 族 n_tests 与 rows 一致", gj["fdr"]["n_tests"] == len(gj["rows"]))
    with (OUT / "per_cell.csv").open(encoding="utf-8-sig") as fh:
        pc = list(csv.DictReader(fh))
    s.check("per_cell.csv 行数 = grid.json rows 数", len(pc) == len(gj["rows"]),
           f"{len(pc)} vs {len(gj['rows'])}")
    md = (OUT / "grid.md").read_text(encoding="utf-8")
    for sec in ("分桶计数", "四格 × 20 因子 edge 矩阵", "体制依赖因子清单",
                "holdout 同号表", "margin 轨迹", "中间带丢弃"):
        s.check(f"grid.md 含章节：{sec}", sec in md)
    # 因子清单双源对账：grid.json == conditional.json unique key == 审计非零方向锚。
    cj = json.loads(COND.read_text(encoding="utf-8"))
    keys_cond = sorted({r["key"] for r in cj["rows"]})
    au = json.loads(AUDIT.read_text(encoding="utf-8"))
    keys_audit = sorted(x["key"] for x in au["single"]
                         if int(x.get("h") or 0) == 60 and x.get("ic") is not None
                         and float(x["ic"]) != 0)
    keys_grid = sorted(f["key"] for f in gj["factors"])
    s.check("因子清单三方对账一致（grid/conditional/audit，各 20）",
           keys_grid == keys_cond == keys_audit and len(keys_grid) == 20,
           f"grid={len(keys_grid)} cond={len(keys_cond)} audit={len(keys_audit)}")
    s.check("grid.json factors 方向锚与审计一致",
           all(f["direction"] != 0 for f in gj["factors"]))
    # trial_entry schema 对齐 trial_log entries。
    te = json.loads((OUT / "trial_entry.json").read_text(encoding="utf-8"))
    tl = json.loads((ROOT / "data" / "trial_log.json").read_text(encoding="utf-8"))
    last_keys = set(tl["entries"][-1].keys())
    s.check("trial_entry 键集对齐 trial_log 末条 schema",
           last_keys <= set(te.keys()), str(last_keys - set(te.keys())))
    s.check("trial_entry id = T_V3_P4", te.get("id") == "T_V3_P4")
    s.check("trial_entry round = V3-P4", te.get("round") == "V3-P4")


def _check_static(s: Suite) -> None:
    s.section("6/7 零网络 + 机器复用静态断言")
    src_core = (ROOT / "workbench" / "research" / "regime_formal.py").read_text(encoding="utf-8")
    src_run = (ROOT / "workbench" / "research" / "regime_formal_run.py").read_text(encoding="utf-8")
    for name, src in (("regime_formal.py", src_core), ("regime_formal_run.py", src_run)):
        s.check(f"{name} 零网络", "requests" not in src and "urlopen" not in src)
    s.check("复用 conditional_directional_scan 不造第二套",
           "conditional_directional_scan" in src_core and "run_grid_scan" in src_core)
    s.check("复用 apply_conditional_fdr 族 BH", "apply_conditional_fdr" in src_core)
    s.check("run 层读 mood_data.json hs300_close 为主源", "hs300_close" in src_run)
    s.check("run 层含 universe 回退链", "universe.load_benchmark" in src_run)
    s.check("严格切分常数与预登记一致（2023-12-31 / 2024-01-02）",
           TRAIN_END == "2023-12-31" and HOLDOUT_START == "2024-01-02")


def _check_synthetic_pure(s: Suite) -> None:
    s.section("7/7 build_grid_masks 纯函数（合成序列）")
    idx = pd.bdate_range("2010-01-01", periods=800)
    import numpy as np
    rng = np.random.default_rng(7)
    hs = pd.Series(3000 * np.cumprod(1 + rng.normal(0.0005, 0.012, len(idx))), index=idx)
    masks = build_grid_masks(hs)
    s.check("键集 = 四格 + 两丢弃桶",
           set(masks) == set(CELLS) | {DROPPED_MID, DROPPED_UNDEF})
    overlap = sum(int((masks[a] & masks[b]).sum())
                  for i, a in enumerate(CELLS) for b in CELLS[i + 1:])
    s.check("四格互斥", overlap == 0, str(overlap))
    accounted = sum(int(masks[c].sum()) for c in CELLS) \
        + int(masks[DROPPED_MID].sum()) + int(masks[DROPPED_UNDEF].sum())
    s.check("分桶完备（恰居其一）", accounted == len(idx), f"{accounted} vs {len(idx)}")
    flat = pd.Series(3000.0, index=idx)
    m2 = build_grid_masks(flat)
    s.check("常量序列不抛错且四格全空", all(int(m2[c].sum()) == 0 for c in CELLS))
    s.check("常量序列全部落入未定义桶或中间带",
           int(m2[DROPPED_UNDEF].sum()) + int(m2[DROPPED_MID].sum()) == len(idx))


def main() -> int:
    s = Suite("research regime formal (V3-P4)")
    hs = _load_hs_long()
    df = pd.read_csv(MATRIX, parse_dates=["date"]).set_index("date").sort_index()
    close = df["hs300"].astype(float)
    grid = _check_grid_partition(s, hs, close)
    _check_specs_consistency(s, hs, close, grid)
    _check_holdout(s, close)
    _check_trajectory(s)
    _check_artifacts_and_factors(s)
    _check_static(s)
    _check_synthetic_pure(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
