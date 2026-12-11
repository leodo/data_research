# -*- coding: utf-8 -*-
"""W10/D7：状态条件联立共振（D2×D6 混合）。

动机（三个先行结果交汇）：
* D6：无条件全因子联立被漂移与估计噪声淹没（0/24 FDR），且等权共振计数
  优于拟合权重（h=60 顶尾档 +7.6pp vs -22.5pp）；
* D2：状态条件化有效（样本内 12/320 存活，估值簇最强）；
* D4：最稳健核心 = 高波动/底部共振状态内的估值因子，但最后一折转负。

D7 = 状态条件 × 受限因子集 × 等权共振（预登记，无阈值挑选、无再拟合）：
* 状态（预登记，D4 稳健）：高波动(RV20分位>=70)、底部共振>=60；
* 核心因子（预登记，D2/D4 稳健核心）：rp(+1)、erp_attrib(+1)、dgz(-1)；
  方向锚 = efficacy_audit h=60 IC 符号（样本内选向，披露）；
* 高共振格（预登记）：k>=2（多数共振）；k = 处于有利侧的核心因子数
  （NaN 记不利，与 :func:`workbench.research.joint.resonance_count` 同口径）；
* 端点：P(up | 状态 & k>=2) vs P(up | 状态) 基线，edge = 增量偏离；
  循环平移 p 在状态日内做（抗自相关，与 D2 条件格同纪律）；
* 折间一致性（回应 D4 最后一折转负）：D4 口径 purged walk-forward 折
  （test_size=250、oos_frac=0.4、embargo=5、min_train=250、step=250），
  逐折 edge + 同号折数 + 最后一折。

纪律：纯计算、不读文件；随机性由显式 seed 控制；族 BH-FDR
（directional_hybrid_d7，α=0.05）。状态/因子锚本身是 D2/D4 的样本内选择
——D7 是选定族内的 confirmatory 检验，真正判定待未来新 OOS 样本。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from workbench.factor_utils import spearman
from workbench.research import cv as CV
from workbench.research.directional import forward_up
from workbench.research.joint import resonance_count
from workbench.research.stats import (
    bh_fdr,
    circular_shift_p,
    random_seed,
    wilson_ci,
)

# 预登记锚（run 脚本以审计 h=60 IC 符号覆盖方向，键集不变）。
DEFAULT_CORE_KEYS: tuple[str, ...] = ("rp", "erp_attrib", "dgz")
DEFAULT_CORE_DIRECTION: dict[str, int] = {"rp": 1, "erp_attrib": 1, "dgz": -1}
ROBUST_STATES: tuple[str, ...] = ("高波动(RV20分位>=70)", "底部共振>=60")
HYBRID_HORIZONS: tuple[int, ...] = (20, 60)
# 预登记高共振规则：多数共振（核心因子 ≥2/3 处于有利侧）。无阈值可调。
K_MIN: int = 2
HYBRID_FAMILY = "directional_hybrid_d7"
# 格有效性门槛（与 D1/D2/D6 同精神）：信号格 ≥20、状态日 ≥60。
MIN_CELL_N = 20
MIN_VALID_N = 60
# 折内格门槛：折内状态日 × k>=2 子集太小则该折不计一致性。
MIN_FOLD_CELL_N = 10
# D4 口径折参数（cv_run 同款）。
FOLD_EMBARGO = 5
FOLD_MIN_TRAIN = 250
FOLD_TEST_SIZE = 250
FOLD_OOS_FRAC = 0.4


def state_resonance_scan(
    factor_pct: dict[str, pd.Series],
    close: pd.Series,
    states: dict[str, pd.Series],
    *,
    direction_map: dict[str, int],
    horizons: tuple[int, ...] = HYBRID_HORIZONS,
    state_names: tuple[str, ...] = ROBUST_STATES,
    n_boot: int = 1200,
    seed: int = 0,
) -> list[dict]:
    """状态 × horizon → 等权共振（k>=2）条件格 + 趋势 + 折间一致性行。

    每行含 ``cell``（k>=2 格：n/p_up/Wilson CI/edge/循环平移 p）、``trend``
    （状态内 Spearman(k,up) + 循环平移 p）、``k_table``（描述性 P(up|k)）、
    ``folds``（D4 口径逐折 edge）与 ``fold_consistency``（同号折数/最后一折）。
    ``p_shift`` 为 None 表示样本不足（不进 FDR 族）。
    """
    k_series = resonance_count(factor_pct, direction_map)
    k_all = k_series.reindex(close.index).to_numpy(float)
    core_dirs = {k: int(d) for k, d in direction_map.items() if int(d) != 0}
    rows: list[dict] = []
    for sname in state_names:
        if sname not in states:
            raise KeyError(f"state not found: {sname}")
        mask = states[sname].reindex(close.index).fillna(False).astype(bool)
        mask_v = mask.to_numpy()
        for h in horizons:
            up = forward_up(close, h)
            ok_v = mask_v & up.notna().to_numpy()
            pos = np.flatnonzero(ok_v)
            k_v = k_all[pos]
            up_v = up.to_numpy(float)[pos]
            n_state = int(len(pos))
            row: dict = {
                "state": sname, "horizon": int(h),
                "n_core": len(core_dirs), "k_min": K_MIN,
                "n_state_days": n_state,
                "baseline": (round(float(up_v.mean()), 4)
                             if n_state else None),
                "k_table": [], "cell": None, "trend": None,
                "folds": [], "fold_consistency": None,
            }
            if n_state < MIN_VALID_N:
                row["verdict"] = "样本不足"
                rows.append(row)
                continue
            k_int = k_v.astype(int)
            for j in sorted(set(k_int.tolist())):
                m = k_int == j
                row["k_table"].append({"k": int(j), "n": int(m.sum()),
                                       "p_up": round(float(up_v[m].mean()), 4)})
            # --- k>=2 预登记格 ---
            cell_mask = k_v >= K_MIN
            n_sig = int(cell_mask.sum())
            cell: dict | None = None
            if n_sig >= MIN_CELL_N:
                k_up = int(up_v[cell_mask].sum())
                p_up = k_up / n_sig
                base = float(up_v.mean())
                ci_lo, ci_hi = wilson_ci(k_up, n_sig)
                s_cell = random_seed("hybrid_cell", sname, h, "shift", seed)
                res = circular_shift_p(up_v, np.flatnonzero(cell_mask),
                                       n_boot=n_boot, seed=s_cell,
                                       statistic=np.mean)
                cell = {
                    "rule": f"k>={K_MIN}", "n_signal": n_sig,
                    "p_up": round(p_up, 4),
                    "ci": [round(ci_lo, 4), round(ci_hi, 4)],
                    "baseline": round(base, 4),
                    "edge_pp": round((p_up - base) * 100.0, 2),
                    "p_shift": (None if res.get("p") is None
                                else round(float(res["p"]), 4)),
                }
            row["cell"] = cell
            # --- 状态内趋势（描述性 + 族内检验）---
            rho = spearman(k_v, up_v)
            s_trend = random_seed("hybrid_trend", sname, h, "shift", seed)
            tr = circular_shift_p(k_v, np.arange(n_state), n_boot=n_boot,
                                  seed=s_trend,
                                  statistic=lambda x: spearman(x, up_v,
                                                               min_n=30))
            row["trend"] = {
                "spearman": None if rho != rho else round(float(rho), 4),
                "p_shift": (None if tr.get("p") is None
                            else round(float(tr["p"]), 4)),
            }
            # --- 折间一致性（D4 口径 purged walk-forward）---
            splits = CV.purged_splits(
                len(close), h, embargo=FOLD_EMBARGO, min_train=FOLD_MIN_TRAIN,
                test_size=FOLD_TEST_SIZE, step=FOLD_TEST_SIZE,
                oos_frac=FOLD_OOS_FRAC)
            up_all = up.to_numpy(float)
            for tr_pos, te_pos in splits:
                ok_te = ok_v[te_pos]
                n_st = int(ok_te.sum())
                entry = {
                    "test_start": str(close.index[te_pos[0]].date()),
                    "test_end": str(close.index[te_pos[-1]].date()),
                    "n_state": n_st, "n_cell": 0,
                    "baseline_fold": None, "p_up": None, "edge_pp": None,
                }
                if n_st >= MIN_FOLD_CELL_N:
                    up_te = up_all[te_pos][ok_te]
                    k_te = k_all[te_pos][ok_te]
                    cell_te = k_te >= K_MIN
                    n_ct = int(cell_te.sum())
                    entry["n_cell"] = n_ct
                    if n_ct >= MIN_FOLD_CELL_N:
                        base_f = float(up_te.mean())
                        p_f = float(up_te[cell_te].mean())
                        entry["baseline_fold"] = round(base_f, 4)
                        entry["p_up"] = round(p_f, 4)
                        entry["edge_pp"] = round((p_f - base_f) * 100.0, 2)
                row["folds"].append(entry)
            valid = [f for f in row["folds"]
                     if f["edge_pp"] is not None]
            same = sum(1 for f in valid if f["edge_pp"] > 0)
            zero = sum(1 for f in valid if f["edge_pp"] == 0.0)
            row["fold_consistency"] = {
                "n_folds": len(row["folds"]),
                "n_folds_with_cell": len(valid),
                "same_sign": same,
                "all_positive": bool(valid) and same == len(valid),
                # edge=0 的折 = 格≈状态（k>=2 覆盖几乎全部状态日）——
                # 端点退化的标志，解读同号折数时必须先看这个数。
                "n_zero_edge": zero,
                "last_test_end": (row["folds"][-1]["test_end"]
                                  if row["folds"] else None),
                "last_edge_pp": (valid[-1]["edge_pp"] if valid else None),
            }
            row["verdict"] = None  # apply_hybrid_fdr 填写
            rows.append(row)
    return rows


def apply_hybrid_fdr(rows: list[dict], alpha: float = 0.05) -> dict:
    """D7 族 BH-FDR：全部 p_shift 非 None 的格（状态 × horizon × {cell,trend}）。

    写入 ``q_cell``/``sig_cell``/``q_trend``/``sig_trend``/``verdict``；
    返回族统计。
    """
    idx_cell: list[tuple[int, str, str]] = []
    for i, r in enumerate(rows):
        r["q_cell"] = None
        r["sig_cell"] = False
        r["q_trend"] = None
        r["sig_trend"] = False
        if r.get("cell") and r["cell"].get("p_shift") is not None:
            idx_cell.append((i, "cell", "p_shift"))
        if r.get("trend") and r["trend"].get("p_shift") is not None:
            idx_cell.append((i, "trend", "p_shift"))
    ps = [float(rows[i][sub][field]) for i, sub, field in idx_cell]
    qs = bh_fdr(ps) if ps else np.array([])
    for (i, sub, _field), q in zip(idx_cell, qs):
        rows[i]["q_" + sub] = round(float(q), 4)
        rows[i]["sig_" + sub] = bool(q < alpha)
    for r in rows:
        c = r.get("cell") or {}
        if c.get("p_shift") is None:
            r["verdict"] = "样本不足"
        elif r["sig_cell"]:
            r["verdict"] = ("状态条件显著" if (c.get("edge_pp") or 0.0) > 0
                            else "显著但反向")
        else:
            r["verdict"] = "不显著"
    return {
        "method": "BH-FDR",
        "family": HYBRID_FAMILY,
        "family_desc": ("state x horizon x {k>=2 cell, trend}, "
                        "p_shift non-None"),
        "n_tests": len(ps),
        "alpha": alpha,
        "raw_sig": int(sum(1 for p in ps if p < alpha)),
        "fdr_sig": int(sum(1 for q in qs if q < alpha)),
        "q_min": (round(float(min(qs)), 4) if len(qs) else None),
    }
