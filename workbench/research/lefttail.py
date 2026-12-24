# -*- coding: utf-8 -*-
"""V3/P6：左尾不对称——P(fwd20≤−5%) vs P(fwd20≥+5%) 状态×因子条件对比。

动机（N4 审计）：topC AUC 0.73 vs botC 0.28——顶部易识别、底部难；对称 P(up)
检验可能系统性低估崩盘预测类信号。本模块把端点换成双尾事件率：

* fwd20 = close.shift(-20)/close − 1（hs300 未来 20 日收盘收益）；
* 左尾事件 fwd20 ≤ −5%（闭区间）、右尾事件 fwd20 ≥ +5%（闭区间），边界归属统一；
* 状态 = {高波动, 底部共振≥60, 低波动, 上涨}，与 directional_oos_v1/D2 同定义
  （states.compute_states 机器复用，不重造）；
* 因子 = 尾部端点 5 因子（rp/erp_attrib/dgz/margin_participation/qschsl），
  pct_exp 轨，方向锚 = efficacy_audit h=60 IC 符号（与 D1/D2 同源）；
* 每格信号尾档 = D2 favorable_tail 逻辑按事件方向对齐（tail_q=0.20，分位在
  状态∩有效子集内算）：左尾格取「崩盘侧」尾档，右尾格取「上涨侧」尾档；
* edge_state = P(事件|状态,尾档) − P(事件|状态)（D2 口径，不对称比主口径）；
  edge_full = P(事件|状态,尾档) − P(事件|全样本有效日)（全样本基础率对照）；
* 不对称比 asym = edge_state_left / edge_state_right（按状态×因子对；edge_right=0 → n/a）；
* p_shift = circular_shift_p（事件指示序列、statistic=mean、显式 seed）；
* 族系 = 4 状态 × 5 因子 × 2 尾 = 40 格 BH（q<0.05；p_shift None 不入族）。

预登记见 docs/research/V3_P6_lefttail.md §预登记（跑数前锁定）。
纪律：纯计算不读文件；随机性由显式 seed 派生（stats.random_seed）；
复用 stats/directional 原语，不造第二套口径。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from workbench.research.stats import bh_fdr, circular_shift_p, random_seed, wilson_ci

# ---- 预登记常数（docs/research/V3_P6_lefttail.md §预登记，改动必须新增 trial 条目）----
HORIZON = 20                 # fwd20：未来 20 个交易日
LEFT_THR = -0.05              # 左尾事件阈值：fwd20 ≤ −5%（闭区间）
RIGHT_THR = 0.05              # 右尾事件阈值：fwd20 ≥ +5%（闭区间）
TAIL_Q = 0.20                 # 尾档比例，与 D1/D2 一致
N_BOOT = 1200                 # circular_shift 重采样次数（≥400 预登记门槛）
ALPHA = 0.05
MIN_SIGNAL_P = 20             # p_shift 门槛：尾档事件数 ≥ 20（D2 同门槛）
MIN_VALID_P = 60              # p_shift 门槛：状态内有效标签日 ≥ 60
MIN_SIGNAL_FLAG = 30          # insufficient 标记门槛（D2 pass 规则同精神）

FAMILY_SIZE = 4 * 5 * 2       # 4 状态 × 5 因子 × 2 尾 = 40 格

# 预登记假设分组（对账用；dgz 未点名 → 无预登记方向，仅描述）。
PREREG_GROUPS: dict[str, list[str]] = {
    "情绪类（预期左尾强，asym>1）": ["qschsl", "margin_participation"],
    "估值类（预期右尾强，asym<1）": ["rp", "erp_attrib"],
}
PREREG_EXPECT: dict[str, str] = {"qschsl": "left", "margin_participation": "left",
                                 "rp": "right", "erp_attrib": "right"}


# ---------------------------------------------------------------- 基础端点
def forward_ret(close: pd.Series, h: int = HORIZON) -> pd.Series:
    """未来 h 日收盘收益：close.shift(-h)/close − 1；末 h 日为 NaN。"""
    return close.shift(-max(1, int(h))) / close - 1.0


def tail_event_masks(fwd: pd.Series, left_thr: float = LEFT_THR,
                     right_thr: float = RIGHT_THR) -> tuple[pd.Series, pd.Series]:
    """双尾事件掩码：左 = fwd ≤ left_thr（含等号）、右 = fwd ≥ right_thr（含等号）。

    边界归属统一为闭区间；两尾互斥（left_thr < right_thr 时无重叠带）；
    fwd 缺失日两掩码均 False。
    """
    left = (fwd <= left_thr) & fwd.notna()
    right = (fwd >= right_thr) & fwd.notna()
    return left.astype(bool), right.astype(bool)


def event_aligned_tail(pct: pd.Series, direction: int,
                       tail_q: float = TAIL_Q) -> tuple[pd.Series, pd.Series]:
    """按事件方向对齐的信号尾档（D2 favorable_tail 逻辑），返回 (up_tail, dn_tail)。

    上尾 = pct ≥ q(1−tail_q)（含等号）、下尾 = pct ≤ q(tail_q)（含等号），
    分位在传入子集内计算；pct 缺失日两掩码均 False。调用方按尾别选：
    direction>0（高→涨）：崩盘侧信号 = dn_tail，上涨侧信号 = up_tail；
    direction<0（高→跌）：崩盘侧信号 = up_tail，上涨侧信号 = dn_tail。
    """
    if direction == 0:
        empty = pd.Series(False, index=pct.index)
        return empty, empty
    thr_hi = float(pct.quantile(1.0 - tail_q))
    thr_lo = float(pct.quantile(tail_q))
    up_tail = (pct >= thr_hi) & pct.notna()
    dn_tail = (pct <= thr_lo) & pct.notna()
    return up_tail, dn_tail


# ---------------------------------------------------------------- 单格扫描
def _shift_p(event_vals: np.ndarray, sig_pos: np.ndarray, *, seed: int,
             n_boot: int) -> tuple[float | None, float | None]:
    if len(sig_pos) < MIN_SIGNAL_P or len(event_vals) < MIN_VALID_P:
        return None, None
    res = circular_shift_p(event_vals, sig_pos, n_boot=n_boot, seed=seed,
                           statistic=np.mean)
    p = res.get("p")
    return (None if p is None else float(p)), res.get("p_floor")


def lefttail_scan(pct_map: dict[str, pd.Series], close: pd.Series,
                  states: dict[str, pd.Series], *, direction_map: dict[str, int],
                  names: dict[str, str] | None = None,
                  horizon: int = HORIZON, tail_q: float = TAIL_Q,
                  n_boot: int = N_BOOT,
                  left_thr: float = LEFT_THR, right_thr: float = RIGHT_THR,
                  ) -> list[dict]:
    """状态 × 因子 × 尾 → 40 格行（list[dict]）。

    每行字段：state/key/name/tail(left|right)/direction/n_valid/n_signal/
    k_event/rate/ci_lo/ci_hi/base_state/base_full/edge_state_pp/edge_full_pp/
    p_shift/p_floor/insufficient。asym 与 q 由调用方补齐（apply_lefttail_fdr /
    attach_asymmetry）。
    """
    names = names or {}
    fwd = forward_ret(close, horizon)
    left, right = tail_event_masks(fwd, left_thr, right_thr)
    valid_all = fwd.notna()
    base_full_left = float(left[valid_all].mean()) if valid_all.any() else float("nan")
    base_full_right = float(right[valid_all].mean()) if valid_all.any() else float("nan")
    rows: list[dict] = []
    for sname, mask_raw in states.items():
        mask = mask_raw.reindex(close.index).fillna(False).astype(bool)
        for key in sorted(pct_map):
            direction = int(direction_map.get(key, 0))
            if direction == 0:
                continue
            pct = pct_map[key].reindex(close.index)
            ok = mask & pct.notna() & fwd.notna()
            n_valid = int(ok.sum())
            if n_valid == 0:
                continue
            pct_v = pct[ok]
            left_v, right_v = left[ok], right[ok]
            base_left = float(left_v.mean())
            base_right = float(right_v.mean())
            up_tail, dn_tail = event_aligned_tail(pct_v, direction, tail_q)
            for tail, ev, base, base_full in (
                    ("left", left_v, base_left, base_full_left),
                    ("right", right_v, base_right, base_full_right)):
                # 崩盘侧信号：direction>0 → 下尾；direction<0 → 上尾。
                # 上涨侧信号：direction>0 → 上尾；direction<0 → 下尾。
                if tail == "left":
                    sig = dn_tail if direction > 0 else up_tail
                else:
                    sig = up_tail if direction > 0 else dn_tail
                n_signal = int(sig.sum())
                k_event = int(ev[sig].sum()) if n_signal else 0
                rate = (k_event / n_signal) if n_signal else float("nan")
                ci_lo, ci_hi = wilson_ci(k_event, n_signal) if n_signal else (None, None)
                edge_state = (rate - base) * 100.0 if n_signal else float("nan")
                edge_full = (rate - base_full) * 100.0 if n_signal else float("nan")
                seed = random_seed("V3_P6", key, sname, tail, "shift")
                p_shift, p_floor = _shift_p(ev.to_numpy(float),
                                            np.flatnonzero(sig.to_numpy()),
                                            seed=seed, n_boot=n_boot)
                rows.append({
                    "state": sname, "key": key, "name": names.get(key, key),
                    "tail": tail, "direction": direction, "horizon": horizon,
                    "n_valid": n_valid, "n_signal": n_signal, "k_event": k_event,
                    "rate": (round(rate, 4) if n_signal else None),
                    "ci_lo": (round(ci_lo, 4) if ci_lo is not None else None),
                    "ci_hi": (round(ci_hi, 4) if ci_hi is not None else None),
                    "base_state": round(base, 4), "base_full": round(base_full, 4),
                    "edge_state_pp": (round(edge_state, 2) if n_signal else None),
                    "edge_full_pp": (round(edge_full, 2) if n_signal else None),
                    "p_shift": (round(p_shift, 4) if p_shift is not None else None),
                    "p_floor": p_floor,
                    "insufficient": bool(n_signal < MIN_SIGNAL_FLAG),
                })
    return rows


# ---------------------------------------------------------------- 不对称比与 FDR
def attach_asymmetry(rows: list[dict]) -> dict[tuple[str, str], float | None]:
    """按（状态×因子）对计算不对称比 asym = edge_state_left / edge_state_right。

    edge_right = 0（或 None）→ None（标 n/a，不除零）。返回 {(state,key): asym|None}，
    同时把值回写进对应两尾行（asym 字段）。
    """
    pair: dict[tuple[str, str], dict[str, dict]] = {}
    for r in rows:
        pair.setdefault((r["state"], r["key"]), {})[r["tail"]] = r
    asym_map: dict[tuple[str, str], float | None] = {}
    for (sname, key), by_tail in pair.items():
        rl, rr = by_tail.get("left"), by_tail.get("right")
        asym: float | None = None
        if rl and rr and rl.get("edge_state_pp") is not None \
                and rr.get("edge_state_pp") is not None \
                and rr["edge_state_pp"] != 0.0:
            asym = float(rl["edge_state_pp"]) / float(rr["edge_state_pp"])
        asym_map[(sname, key)] = asym
        for r in (rl, rr):
            if r is not None:
                r["asym"] = (round(asym, 3) if asym is not None else None)
    return asym_map


def apply_lefttail_fdr(rows: list[dict], alpha: float = ALPHA) -> dict:
    """40 格族 BH-FDR：p_shift 非 None 的格入族；写 q/sig_fdr。返回族统计。"""
    for r in rows:
        r["q"] = None
        r["sig_fdr"] = False
    idx = [i for i, r in enumerate(rows) if r.get("p_shift") is not None]
    ps = [float(rows[i]["p_shift"]) for i in idx]
    qs = bh_fdr(ps) if ps else np.array([])
    for i, q in zip(idx, qs):
        rows[i]["q"] = round(float(q), 4)
        rows[i]["sig_fdr"] = bool(q < alpha)
    return {
        "method": "BH-FDR",
        "family": "V3_P6_lefttail_asym",
        "family_desc": "4 states x 5 factors x 2 tails, cells with non-None p_shift",
        "n_tests": len(ps),
        "n_cells": len(rows),
        "n_low_sample": len(rows) - len(ps),
        "alpha": alpha,
        "raw_sig": int(sum(1 for p in ps if p < alpha)),
        "fdr_sig": int(sum(1 for q in qs if q < alpha)),
        "q_min": (round(float(min(qs)), 4) if len(qs) else None),
    }


# ---------------------------------------------------------------- 预登记假设对账
def hypothesis_reconciliation(rows: list[dict],
                              prereg_expect: dict[str, str] | None = None,
                              ) -> dict[str, dict]:
    """预登记假设对账：逐因子比较 edge_state_left vs edge_state_right（跨状态）。

    预登记方向：left = 预期左尾强（asym>1）；right = 预期右尾强（asym<1）；
    无预登记方向（如 dgz）→ verdict="无预登记方向（描述性）"。
    因子级 verdict：多数状态（两尾 edge 均有定义且 asym 有定义）方向一致 →
    「成立」；全反 → 「不成立」；无可用状态 → 「不可判定」。
    """
    prereg_expect = prereg_expect or PREREG_EXPECT
    pair: dict[tuple[str, str], dict[str, dict]] = {}
    for r in rows:
        pair.setdefault((r["state"], r["key"]), {})[r["tail"]] = r
    by_key: dict[str, list[tuple[str, dict]]] = {}
    for (sname, key), by_tail in pair.items():
        by_key.setdefault(key, []).append((sname, by_tail))
    out: dict[str, dict] = {}
    for key, items in sorted(by_key.items()):
        per_state: list[dict] = []
        n_left_strong = n_right_strong = n_na = 0
        for sname, by_tail in sorted(items):
            rl, rr = by_tail.get("left"), by_tail.get("right")
            el = rl.get("edge_state_pp") if rl else None
            er = rr.get("edge_state_pp") if rr else None
            asym = (el / er) if (el is not None and er not in (None, 0.0)) else None
            entry = {"state": sname, "edge_left_pp": el, "edge_right_pp": er,
                     "asym": (round(asym, 3) if asym is not None else None)}
            if asym is None:
                n_na += 1
                entry["direction"] = "n/a"
            elif el > er:
                n_left_strong += 1
                entry["direction"] = "left_strong"
            else:
                n_right_strong += 1
                entry["direction"] = "right_strong"
            per_state.append(entry)
        expect = prereg_expect.get(key)
        defined = n_left_strong + n_right_strong
        if expect is None:
            verdict = "无预登记方向（描述性）"
        elif defined == 0:
            verdict = "不可判定（无 asym 有定义的状态）"
        elif expect == "left":
            verdict = "成立" if n_left_strong > n_right_strong else (
                "不成立" if n_right_strong > n_left_strong else "持平")
        else:  # expect == "right"
            verdict = "成立" if n_right_strong > n_left_strong else (
                "不成立" if n_left_strong > n_right_strong else "持平")
        out[key] = {"expect": expect, "verdict": verdict,
                    "n_left_strong": n_left_strong, "n_right_strong": n_right_strong,
                    "n_na": n_na, "per_state": per_state}
    return out
