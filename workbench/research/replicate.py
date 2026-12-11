# -*- coding: utf-8 -*-
"""W11/D8：跨指数复现——D2 条件存活格的目标从 hs300 换成其他指数。

问题：D2 的 12 个条件存活格（q_cond<0.05）是「市场-wide 现象」还是
「hs300 特异」？方向弧（D0–D7）全部以 hs300 为目标；本设计只换一个
变量——目标收益换成 zz500/zz1000/创业板指，因子（市场-wide 情绪/估值
分位轨）、状态（hs300 长历史 + turning_panel）、日历（factor_matrix）
全部不变，机器复用 :func:`conditional_directional_scan`（不造第二套）。

预登记（无二次挑选）：
* 复现族 = D2 conditional.json 里 q_cond<0.05 的全部格（程序化提取）
  × 3 个目标指数；
* 每格判据：同号（edge × hs300 参考 edge > 0）+ 族内 BH q<0.05 →
  「复现」；p<0.05 同号 → 「同号 raw 显著」；p<0.05 反号 → 「显著反转」；
* 解释守卫（不对称性，写入产物）：hs300/zz500/zz1000/创业板指高度相关
  （共同宏观驱动）——**复现成功是弱证据**（可能只是相关性的影子）；
  **显著反转才是 hs300 特异的强证据**；不复现（同号不显著）居中。

纪律：纯计算、不读网络；随机性由 explicit seed 派生（signal_up_rate
内部 random_seed(key, horizon, "shift")，与 D2 同口径）。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from workbench.research.conditional import conditional_directional_scan
from workbench.research.directional import DEFAULT_TAIL_Q
from workbench.research.stats import bh_fdr

REPLICATION_FAMILY = "cross_index_replication_d8"
ALPHA = 0.05

# 目标指数 → index_px 缓存文件（零网络，data/ 本地产物）。
TARGET_FILES = {
    "zz500": "sh000905.csv",    # 中证500
    "zz1000": "sh000852.csv",   # 中证1000
    "cyb": "sz399006.csv",      # 创业板指
}
TARGET_NAMES = {"zz500": "中证500", "zz1000": "中证1000", "cyb": "创业板指"}


def load_index_close(index_px_dir: Path | str, code: str) -> pd.Series:
    """读 data/index_px/{TARGET_FILES[code]}：date 索引收盘价（去重排序）。"""
    path = Path(index_px_dir) / TARGET_FILES[code]
    df = pd.read_csv(path)
    df["date"] = pd.to_datetime(df["date"])
    s = df.set_index("date")["close"].astype(float).sort_index()
    return s[~s.index.duplicated(keep="last")]


def survivor_cells(conditional_rows: list[dict], alpha: float = ALPHA
                   ) -> list[dict]:
    """D2 存活格（q_cond<alpha）→ 预登记复现族清单（程序化，无二次挑选）。"""
    cells = []
    for r in conditional_rows:
        q = r.get("q_cond")
        if q is None or float(q) >= alpha:
            continue
        cells.append({
            "state": r["state"], "key": r["key"],
            "name": r.get("name", r["key"]),
            "horizon": int(r["horizon"]), "direction": int(r["direction"]),
            "ref_edge_pp": r["edge_pp"], "ref_p_up": r["p_up"],
            "ref_q": q, "ref_verdict": r.get("verdict"),
        })
    return cells


def _verdict(p: float | None, q: float | None, edge: float | None,
             ref_edge: float | None, alpha: float) -> str:
    if p is None:
        return "样本不足"
    same = (edge or 0.0) * (ref_edge or 0.0) > 0.0
    if q is not None and q < alpha and same:
        return "复现"
    if p < alpha and same:
        return "同号raw显著"
    if p < alpha and not same:
        return "显著反转"
    return "不显著"


def replication_scan(pct_map: dict[str, pd.Series],
                     states: dict[str, pd.Series],
                     target_close: pd.Series,
                     calendar: pd.DatetimeIndex,
                     cells: list[dict], *,
                     names: dict[str, str] | None = None,
                     tail_q: float = DEFAULT_TAIL_Q,
                     n_boot: int = 1200) -> list[dict]:
    """目标切换扫描：复用 conditional_directional_scan，按预登记格提取行。

    ``target_close`` 重索引到 ``calendar``（hs300 日历）：状态日/因子日与
    D2 完全一致，唯一差异是目标收益（up）；目标日历尾部未覆盖处为 NaN，
    由 ``up.notna()`` 自然剔除。行的 ``target`` 字段由调用方填。
    """
    names = names or {}
    keys = sorted({c["key"] for c in cells})
    state_names = sorted({c["state"] for c in cells})
    horizons = tuple(sorted({int(c["horizon"]) for c in cells}))
    missing_k = [k for k in keys if k not in pct_map]
    missing_s = [s for s in state_names if s not in states]
    if missing_k or missing_s:
        raise ValueError(f"replication_scan: missing keys={missing_k} "
                         f"states={missing_s}")
    direction_map = {c["key"]: int(c["direction"]) for c in cells}
    target_ref = target_close.reindex(calendar)
    sub_pct = {k: pct_map[k] for k in keys}
    sub_states = {s: states[s] for s in state_names}
    scanned = conditional_directional_scan(
        sub_pct, target_ref, sub_states, direction_map=direction_map,
        names=names, horizons=horizons, tail_q=tail_q, n_boot=n_boot)
    cells_by = {(c["state"], c["key"], c["horizon"]): c for c in cells}
    rows: list[dict] = []
    for r in scanned:
        c = cells_by.get((r["state"], r["key"], int(r["horizon"])))
        if c is None:
            continue
        rows.append({
            "target": None,
            "state": r["state"], "key": r["key"], "name": r["name"],
            "horizon": int(r["horizon"]), "direction": r["direction"],
            "n_valid": r["n_valid"], "n_signal": r["n_signal"],
            "p_up": r["p_up"], "ci": [r["ci_lo"], r["ci_hi"]],
            "baseline": r["baseline"], "edge_pp": r["edge_pp"],
            "p_shift": r["p_shift"],
            "ref_edge_pp": c["ref_edge_pp"], "ref_p_up": c["ref_p_up"],
            "ref_q": c["ref_q"],
        })
    if len(rows) != len(cells):
        raise ValueError(f"replication_scan: {len(rows)} rows for "
                         f"{len(cells)} cells — scan/cell mismatch")
    return rows


def apply_replication_fdr(rows: list[dict], alpha: float = ALPHA) -> dict:
    """复现族 BH-FDR + 逐格 verdict + 逐目标汇总。

    写入 ``q``/``sig``/``verdict``；返回族统计与 per-target 计数。
    """
    for r in rows:
        r["q"] = None
        r["sig"] = False
    idx = [i for i, r in enumerate(rows) if r.get("p_shift") is not None]
    ps = [float(rows[i]["p_shift"]) for i in idx]
    qs = bh_fdr(ps) if ps else np.array([])
    for i, q in zip(idx, qs):
        rows[i]["q"] = round(float(q), 4)
        rows[i]["sig"] = bool(q < alpha)
    for r in rows:
        r["verdict"] = _verdict(r.get("p_shift"), r.get("q"),
                                r.get("edge_pp"), r.get("ref_edge_pp"),
                                alpha)
    per_target: dict[str, dict] = {}
    for r in rows:
        t = str(r.get("target"))
        d = per_target.setdefault(t, {"n": 0, "replicated": 0,
                                      "same_sign_raw": 0, "reversed_sig": 0,
                                      "not_sig": 0, "low_sample": 0})
        d["n"] += 1
        v = r["verdict"]
        if v == "复现":
            d["replicated"] += 1
        elif v == "同号raw显著":
            d["same_sign_raw"] += 1
        elif v == "显著反转":
            d["reversed_sig"] += 1
        elif v == "样本不足":
            d["low_sample"] += 1
        else:
            d["not_sig"] += 1
    return {
        "method": "BH-FDR",
        "family": REPLICATION_FAMILY,
        "family_desc": "D2 survivor cells x targets, p_shift non-None",
        "n_tests": len(ps),
        "alpha": alpha,
        "raw_sig": int(sum(1 for p in ps if p < alpha)),
        "fdr_sig": int(sum(1 for q in qs if q < alpha)),
        "q_min": (round(float(min(qs)), 4) if len(qs) else None),
        "per_target": per_target,
    }
