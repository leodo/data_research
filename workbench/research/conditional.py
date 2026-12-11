# -*- coding: utf-8 -*-
"""W9/D2：状态 × 指标 → P(上涨) 条件方向性扫描 + 联合 FDR。

把 D1 的单因子方向性端点条件化到 8 个市场状态（:mod:`workbench.research.states`）：

* 对每个状态掩码，把 (pct, up_full) 子集化到状态日，调 ``directional.signal_up_rate``；
* 其 baseline 自然成为 **P(上涨 | 状态)**，edge = 状态内有利尾档的**增量**偏离；
* ``up_full`` 在完整 close 上算（前瞻收益对齐正确），再按掩码过滤——不是把 close
  子集化后再 shift（那样 shift(-h) 会跳到下一个状态日而非下一个交易日）；
* 族内 BH-FDR（q_cond）+ 与单因子主检验的联合 BH-FDR（q_joint），与
  ``audit_efficacy`` 的 conditional_fdr / joint_fdr 同一口径，便于逐格对照。

纪律：纯计算，不读文件；随机性由显式 seed 控制；复用 directional/stats 原语。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from workbench.research.directional import (
    DEFAULT_TAIL_Q,
    forward_up,
    row_to_dict,
    signal_up_rate,
)
from workbench.research.stats import bh_fdr

# 条件格 verdict 的「有意义效应」阈值（百分点）：与 D5 promotion 的 min_effect 同精神，
# 此处仅用于给存活格贴「效应大/小」标签，不做 promotion 判定。
COND_MIN_EFFECT_PP = 5.0


def conditional_directional_scan(
    factor_pct: dict[str, pd.Series],
    close: pd.Series,
    states: dict[str, pd.Series],
    *,
    direction_map: dict[str, int],
    names: dict[str, str] | None = None,
    horizons: tuple[int, ...] = (20, 60),
    tail_q: float = DEFAULT_TAIL_Q,
    n_boot: int = 1200,
) -> list[dict]:
    """状态 × 因子 × horizon → P(上涨 | 状态, 有利尾档) 行（list[dict]）。

    每行 = ``directional.row_to_dict`` 字段 + ``state`` / ``n_state_days``。
    ``p_shift`` 为 None 表示该格样本不足（状态日 × 尾档太小），不进 FDR 族。
    """
    names = names or {}
    up_full = {h: forward_up(close, h) for h in horizons}
    rows: list[dict] = []
    for sname, mask in states.items():
        mask = mask.reindex(close.index).fillna(False).astype(bool)
        n_state = int(mask.sum())
        for key, pct in factor_pct.items():
            direction = int(direction_map.get(key, 0))
            if direction == 0:
                continue
            pct_c = pct.reindex(close.index)
            for h in horizons:
                up = up_full[h]
                ok = mask & pct_c.notna() & up.notna()
                r = signal_up_rate(pct_c[ok], up[ok], horizon=h, direction=direction,
                                   key=key, name=names.get(key, key),
                                   tail_q=tail_q, n_boot=n_boot)
                d = row_to_dict(r)
                d["state"] = sname
                d["n_state_days"] = n_state
                rows.append(d)
    return rows


def _verdict(r: dict) -> str:
    if r.get("p_shift") is None:
        return "样本不足"
    if not r.get("sig_fdr_cond"):
        return "不显著"
    edge = float(r.get("edge_pp") or 0.0)
    if edge > 0 and abs(edge) >= COND_MIN_EFFECT_PP:
        return "条件显著"
    if edge > 0:
        return "显著但效应小"
    return "显著但反向"


def apply_conditional_fdr(rows: list[dict], alpha: float = 0.05) -> dict:
    """条件族 BH-FDR：全部 p_shift 非 None 的（状态 × 因子 × horizon）格。

    写入 ``q_cond`` / ``sig_fdr_cond`` / ``verdict``；返回族统计。
    """
    for r in rows:
        r["q_cond"] = None
        r["sig_fdr_cond"] = False
    idx = [i for i, r in enumerate(rows) if r.get("p_shift") is not None]
    ps = [float(rows[i]["p_shift"]) for i in idx]
    qs = bh_fdr(ps) if ps else np.array([])
    for i, q in zip(idx, qs):
        rows[i]["q_cond"] = round(float(q), 4)
        rows[i]["sig_fdr_cond"] = bool(q < alpha)
    for r in rows:
        r["verdict"] = _verdict(r)
    return {
        "method": "BH-FDR",
        "family": "conditional",
        "family_desc": "all state x factor x horizon, cells with non-None p_shift",
        "n_tests": len(ps),
        "n_low_sample": len(rows) - len(ps),
        "alpha": alpha,
        "raw_sig": int(sum(1 for p in ps if p < alpha)),
        "fdr_sig": int(sum(1 for q in qs if q < alpha)),
        "q_min": (round(float(min(qs)), 4) if len(qs) else None),
    }


def apply_joint_fdr(rows: list[dict], single_ps: list[float],
                    alpha: float = 0.05) -> dict:
    """联合 BH-FDR：单因子主检验 + 条件格同一族系（最严格口径，对齐 audit_efficacy）。

    给 ``rows`` 写入 ``q_joint`` / ``sig_fdr_joint``；``single_ps`` 为 D1 单因子扫描的
    p_shift 列表（不含 None）。返回族统计。
    """
    idx = [i for i, r in enumerate(rows) if r.get("p_shift") is not None]
    pc = [float(rows[i]["p_shift"]) for i in idx]
    pj = np.array([float(p) for p in single_ps] + pc)
    qj = bh_fdr(pj) if len(pj) else np.array([])
    for i, q in zip(idx, qj[len(single_ps):]):
        rows[i]["q_joint"] = round(float(q), 4)
        rows[i]["sig_fdr_joint"] = bool(q < alpha)
    for r in rows:
        r.setdefault("q_joint", None)
        r.setdefault("sig_fdr_joint", False)
    return {
        "method": "BH-FDR",
        "family": "joint(single+conditional)",
        "n_single": len(single_ps),
        "n_cond": len(pc),
        "n_tests": int(len(pj)),
        "alpha": alpha,
        "fdr_sig_cond": int(sum(1 for q in qj[len(single_ps):] if q < alpha)),
        "q_min": (round(float(qj.min()), 4) if len(qj) else None),
    }
