# -*- coding: utf-8 -*-
"""事件研究：极值首次进入 -> 未来 K 日收益/命中率。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §6.3。与 ``_conditional_probe.py`` 的口径对齐：

* 事件 = PIT 分位**首次**进入 <=lo 或 >=hi（NaN 视为非极值）；
* 20 日去重（相邻事件至少隔 gap 个观测），避免一段行情占满样本；
* 零分布 = 循环平移 values，保留收益自相关，只打破事件↔收益对齐；
* 命中率用 Wilson 区间；事件数 < 8 显式判 insufficient。

本模块只算证据；q/verdict 由调用方按族系统一校正。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from workbench.research import stats


def first_entries(pct, lo: float = 10.0, hi: float = 90.0):
    """返回 (低分位首次进入下标, 高分位首次进入下标)。"""
    v = np.asarray(pct, float)
    low = np.isfinite(v) & (v <= lo)
    high = np.isfinite(v) & (v >= hi)

    def _first(flag):
        prev = np.r_[False, flag[:-1]]
        return np.flatnonzero(flag & ~prev)

    return _first(low), _first(high)


def dedup(idx, gap: int = 20, n: int | None = None):
    """相邻事件至少隔 gap 个观测；可选截断到 n。"""
    out = []
    for i in np.asarray(idx, int):
        if not len(out) or i - out[-1] >= gap:
            out.append(int(i))
    return [i for i in out if n is None or i < n]


@dataclass
class EventResult:
    key: str
    tail: str
    horizon: int
    n_events: int
    n_raw: int
    mean_pct: float | None
    base_pct: float | None
    excess_pp: float | None
    win_pct: float | None
    base_win_pct: float | None
    wilson: tuple[float | None, float | None]
    p: float | None
    p_floor: float
    null_ci_pct: tuple[float | None, float | None]
    q: float | None = None
    status: str = ""
    reason: str = ""

    def as_dict(self) -> dict:
        return {
            "key": self.key, "tail": self.tail, "h": self.horizon,
            "n_events": self.n_events, "n_raw": self.n_raw,
            "mean_pct": self.mean_pct, "base_pct": self.base_pct,
            "excess_pp": self.excess_pp, "win_pct": self.win_pct,
            "base_win_pct": self.base_win_pct, "wilson": list(self.wilson),
            "p": self.p, "q": self.q, "p_floor": self.p_floor,
            "null_ci_pct": list(self.null_ci_pct),
            "status": self.status, "reason": self.reason,
        }


def event_study(pct, values, *, key: str = "", tail: str = "high",
                horizon: int = 60, lo: float = 10.0, hi: float = 90.0,
                gap: int = 20, n_boot: int = 4000, seed: int = 0,
                min_events: int = 8) -> EventResult:
    """极值首次进入事件 -> values 的均值/命中率 vs 基准。"""
    v = np.asarray(values, float)
    low_i, high_i = first_entries(pct, lo=lo, hi=hi)
    raw = high_i if tail == "high" else low_i
    n_valid = int(np.flatnonzero(np.isfinite(v))[-1]) + 1 if np.isfinite(v).any() else 0
    ev = dedup(raw, gap=gap, n=n_valid)
    if len(ev) < min_events or n_valid < 200:
        return EventResult(
            key=key, tail=tail, horizon=horizon, n_events=len(ev), n_raw=len(raw),
            mean_pct=None, base_pct=None, excess_pp=None, win_pct=None,
            base_win_pct=None, wilson=(None, None), p=None,
            p_floor=1.0 / (n_boot + 1.0), null_ci_pct=(None, None),
            status="insufficient", reason=f"事件数 {len(ev)} < {min_events}")
    vv = v[ev]
    vv = vv[np.isfinite(vv)]
    if len(vv) < min_events:
        return EventResult(
            key=key, tail=tail, horizon=horizon, n_events=len(vv), n_raw=len(raw),
            mean_pct=None, base_pct=None, excess_pp=None, win_pct=None,
            base_win_pct=None, wilson=(None, None), p=None,
            p_floor=1.0 / (n_boot + 1.0), null_ci_pct=(None, None),
            status="insufficient", reason="有效事件值不足")
    base = float(np.nanmean(v[:n_valid]))
    mean = float(np.mean(vv))
    win = float((vv > 0).mean())
    base_win = float((v[:n_valid] > 0).mean())
    wl, wh = stats.wilson_ci(int((vv > 0).sum()), len(vv))
    c = stats.circular_shift_p(v, ev, n_boot=n_boot, seed=seed)
    return EventResult(
        key=key, tail=tail, horizon=horizon, n_events=len(vv), n_raw=len(raw),
        mean_pct=round(mean * 100.0, 2), base_pct=round(base * 100.0, 2),
        excess_pp=round((mean - base) * 100.0, 2),
        win_pct=round(win * 100.0, 1), base_win_pct=round(base_win * 100.0, 1),
        wilson=(round(wl * 100.0, 1) if wl is not None else None,
                round(wh * 100.0, 1) if wh is not None else None),
        p=c["p"], p_floor=c["p_floor"],
        null_ci_pct=(round(c["null_ci"][0] * 100.0, 2) if c["null_ci"][0] is not None else None,
                     round(c["null_ci"][1] * 100.0, 2) if c["null_ci"][1] is not None else None),
    )


def finalize(results: list[EventResult], *, alpha: float = 0.05) -> dict:
    """族内 BH-FDR；只对 status=ok 且有 p 的格子。"""
    tested = [r for r in results if r.p is not None]
    ps = np.array([r.p for r in tested], float) if tested else np.array([])
    qs = stats.bh_fdr(ps) if len(ps) else np.array([])
    for r, q in zip(tested, qs):
        r.q = round(float(q), 4)
    return {"n_cells": len(results), "n_tested": len(tested),
            "n_gated": len(results) - len(tested),
            "n_sig_fdr": int(sum(1 for r in results if r.q is not None and r.q < alpha)),
            "family_q_min": round(float(qs.min()), 4) if len(qs) else None}
