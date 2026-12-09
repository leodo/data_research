# -*- coding: utf-8 -*-
"""赔率（Odds）检验：高分位 vs 低分位的未来收益差。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §6.2。口径必须与 UI 的 ``odds_of`` 同构：

* 阈值默认 **70 / 30**（不是 80/20）；80/20、90/10 只作阈值敏感性；
* 主统计量 = ``mean(y | p>=hi) - mean(y | p<=lo)``，符号与预登记 sign 一致；
* 块 bootstrap 的块长 = horizon；零分布用块重采样（配对 x/y）；
* 控价 = 按价格位置分位分 10 层，层内加权，报告 ``price_controlled_pp`` 与保留率；
* 分半 = 子期同号数；判定只认预登记标准（verdict.py）。

本模块只算证据，不给最终 verdict；``finalize`` 负责 BH-FDR + 五态判定。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from workbench.research import power as P
from workbench.research import stats
from workbench.research import verdict as V

DEFAULT_SEGMENTS = (
    ("2016-2018", "2016-01-01", "2018-12-31"),
    ("2019-2021", "2019-01-01", "2021-12-31"),
    ("2022-2024", "2022-01-01", "2024-12-31"),
    ("2025-now", "2025-01-01", "2099-12-31"),
)


def _align(x, y, price=None, dates=None):
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    if price is not None:
        price = np.asarray(price, float)
        ok &= np.isfinite(price)
    if dates is not None:
        dates = np.asarray(dates)
        ok &= np.array([pd.notna(d) for d in dates])
    return (x[ok], y[ok],
            price[ok] if price is not None else None,
            dates[ok] if dates is not None else None)


def tail_stats(x, y, hi: float = 70.0, lo: float = 30.0) -> dict:
    """高分位 vs 低分位的基本统计；组内不足 5 个返回 nan 效应。"""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    mh, ml = x >= hi, x <= lo
    nh, nl = int(mh.sum()), int(ml.sum())
    balance = (min(nh, nl) / max(nh, nl)) if max(nh, nl) > 0 else 0.0
    if nh < 5 or nl < 5:
        return {"n_hi": nh, "n_lo": nl, "balance": round(balance, 3),
                "mean_hi": float("nan"),
                "mean_lo": float("nan"), "effect": float("nan"),
                "excess_hi": float("nan"), "win_hi": float("nan"),
                "win_lo": float("nan")}
    mhi, mlo = float(y[mh].mean()), float(y[ml].mean())
    return {
        "n_hi": nh, "n_lo": nl, "balance": round(balance, 3),
        "mean_hi": mhi, "mean_lo": mlo,
        "effect": mhi - mlo,
        "excess_hi": mhi - float(y.mean()),
        "win_hi": float((y[mh] > 0).mean()),
        "win_lo": float((y[ml] > 0).mean()),
    }


def monotonicity(x, y, edges=(0, 20, 40, 60, 80, 100.001)) -> float | None:
    """分位档均值与档序的 Spearman；正 = 分位越高收益越高。"""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    bins = np.digitize(x, list(edges[1:-1]))
    means, idx = [], []
    for b in sorted(set(bins.tolist())):
        sel = bins == b
        if sel.sum() >= 20:
            means.append(float(y[sel].mean()))
            idx.append(int(b))
    if len(means) < 3:
        return None
    rho = stats.spearman(idx, means, min_n=3)
    return round(float(rho), 3) if np.isfinite(rho) else None


def price_control(x, y, price, hi: float = 70.0, lo: float = 30.0,
                  strata: int = 10) -> dict:
    """价格位置调整后的 effect：10 档哑变量回归残差 + 尾部分组。

    为什么不直接"按价格分层再比高低分位"：当指标与价格高度共线时（RSI、宽度），
    某个价格层内几乎不会出现全局 >=70 / <=30 的观测，分层尾部是空的。
    这里改用饱和分层回归：y ~ 价格 10 档哑变量，取残差再比 x 的尾部；
    等价于"层内均值调整"，但对共线指标仍有定义。报告调整后 effect 与保留率。
    """
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    price = np.asarray(price, float)
    n = len(y)
    raw = tail_stats(x, y, hi, lo)["effect"]
    if n < 60:
        return {"effect_pp": None, "retention": None, "strata": []}
    bins = np.clip((price / (100.0 / strata)).astype(int), 0, strata - 1)
    counts = np.bincount(bins, minlength=strata)
    if counts.min() >= 20:
        design = np.eye(strata)[bins]
    else:
        design = np.column_stack([np.ones(n), price])
    beta, *_ = np.linalg.lstsq(design, y, rcond=None)
    resid = y - design @ beta
    t = tail_stats(x, resid, hi, lo)
    if not np.isfinite(t["effect"]):
        return {"effect_pp": None, "retention": None, "strata": []}
    adj_pp = t["effect"] * 100.0
    retention = (adj_pp / (raw * 100.0)) if np.isfinite(raw) and abs(raw) > 1e-12 else None
    rows = []
    for b in range(strata):
        sel = bins == b
        if sel.sum() < 20:
            continue
        tt = tail_stats(x[sel], y[sel], hi, lo)
        rows.append({"stratum": b, "n": int(sel.sum()),
                     "n_hi": tt["n_hi"], "n_lo": tt["n_lo"],
                     "effect_pp": round(tt["effect"] * 100.0, 2)
                     if np.isfinite(tt["effect"]) else None})
    return {"effect_pp": round(adj_pp, 2),
            "retention": round(float(retention), 3) if retention is not None else None,
            "strata": rows}


def subperiods(x, y, dates, segments=DEFAULT_SEGMENTS,
               hi: float = 70.0, lo: float = 30.0) -> list[dict]:
    """分段 effect；每段至少 5 个高/低分位观测，否则记 null。"""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    d = pd.to_datetime(pd.Series(dates), errors="coerce")
    out = []
    for label, a, b in segments:
        mask = (d >= pd.Timestamp(a)) & (d <= pd.Timestamp(b))
        sel = mask.to_numpy()
        t = tail_stats(x[sel], y[sel], hi, lo)
        eff = t["effect"] * 100.0 if np.isfinite(t["effect"]) else None
        out.append({"label": label, "n": int(sel.sum()),
                    "effect_pp": round(eff, 2) if eff is not None else None,
                    "sign": int(np.sign(eff)) if eff is not None else 0})
    return out


def shift_null(x, y, hi: float = 70.0, lo: float = 30.0,
               n_boot: int = 1000, seed: int = 0) -> dict:
    """循环平移 y 的零分布：保留 y 自相关，只打破 x↔y 对齐。

    作为块 bootstrap 的第二 p 值（诊断，不参与 verdict）；块数少时它通常更保守。
    """
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    obs = tail_stats(x, y, hi, lo)["effect"]
    n = len(y)
    if not np.isfinite(obs) or n < 60:
        return {"p": None, "ci": (None, None), "p_floor": 1.0 / (n_boot + 1.0)}
    rng = np.random.default_rng(int(seed))
    null = np.empty(n_boot, float)
    for b in range(n_boot):
        shift = int(rng.integers(1, n))
        null[b] = tail_stats(x, np.roll(y, shift), hi, lo)["effect"]
    null = null[np.isfinite(null)]
    if len(null) < 50:
        return {"p": None, "ci": (None, None), "p_floor": 1.0 / (n_boot + 1.0)}
    lo_v, hi_v = np.percentile(null * 100.0, [2.5, 97.5])
    p = 2.0 * min(float((null >= obs).mean()), float((null <= obs).mean()))
    return {"p": min(1.0, max(0.0, p)),
            "ci": (round(float(lo_v), 2), round(float(hi_v), 2)),
            "p_floor": 1.0 / (n_boot + 1.0)}


@dataclass
class OddsResult:
    key: str
    horizon: int
    sign: int
    n: int
    n_hi: int
    n_lo: int
    effect_pp: float
    ci_pp: tuple[float | None, float | None]
    p: float | None
    power: P.PowerResult
    sigma_pp: float
    min_effect_pp: float = 0.0
    balance: float = 0.0
    p_shift: float | None = None
    shift_ci_pp: tuple[float | None, float | None] = (None, None)
    shift_p_floor: float | None = None
    thresholds: tuple[float, float] = (70.0, 30.0)
    excess_hi_pp: float | None = None
    win_hi_pct: float | None = None
    win_lo_pct: float | None = None
    monotonic: float | None = None
    price_controlled_pp: float | None = None
    price_retention: float | None = None
    subperiod_rows: list[dict] = field(default_factory=list)
    subperiod_signs: list[int] = field(default_factory=list)
    threshold_sensitivity: list[dict] = field(default_factory=list)
    wf_pass: bool | None = None
    wf_detail: dict = field(default_factory=dict)
    placebo_ok: bool | None = None
    placebo_rate: float | None = None
    q: float | None = None
    status: str = ""
    reason: str = ""

    def as_dict(self) -> dict:
        def _f(v):
            try:
                x = float(v)
            except (TypeError, ValueError):
                x = float("nan")
            return x if np.isfinite(x) else None
        return {
            "key": self.key, "h": self.horizon, "sign": self.sign,
            "n": self.n, "n_hi": self.n_hi, "n_lo": self.n_lo,
            "effect_pp": _f(self.effect_pp),
            "ci_pp": [_f(self.ci_pp[0]), _f(self.ci_pp[1])],
            "p": _f(self.p), "q": _f(self.q), "sigma_pp": _f(self.sigma_pp),
            "p_shift": _f(self.p_shift),
            "shift_ci_pp": [_f(self.shift_ci_pp[0]), _f(self.shift_ci_pp[1])],
            "shift_p_floor": _f(self.shift_p_floor),
            "n_eff": _f(self.power.n_eff), "mde_group_pp": _f(self.power.mde_group_pp),
            "min_effect_pp": _f(self.min_effect_pp),
            "balance": _f(self.balance),
            "monotonic": _f(self.monotonic),
            "price_controlled_pp": _f(self.price_controlled_pp),
            "price_retention": _f(self.price_retention),
            "subperiods": self.subperiod_rows,
            "thresholds": list(self.thresholds),
            "threshold_sensitivity": self.threshold_sensitivity,
            "wf_pass": self.wf_pass, "wf": self.wf_detail,
            "placebo_ok": self.placebo_ok, "placebo_rate": _f(self.placebo_rate),
            "power_passed": self.power.passed, "power_reason": self.power.reason,
            "status": self.status, "reason": self.reason,
        }


def odds_test(x, y, *, key: str = "", sign: int = 1, horizon: int = 60,
              hi: float = 70.0, lo: float = 30.0, n_boot: int = 4000,
              seed: int | None = None, price=None, dates=None,
              segments=DEFAULT_SEGMENTS, min_blocks: int = 30,
              min_effect_pp: float = 2.0, min_balance: float = 0.5) -> OddsResult:
    """单格赔率检验；不做 FDR，需要 ``finalize`` 统一校正。"""
    x, y, price, dates = _align(x, y, price, dates)
    n = len(x)
    t = tail_stats(x, y, hi, lo)
    bal = float(t["balance"])
    sigma_pp = float(np.std(y, ddof=1) * 100.0) if n > 2 else float("nan")
    gate = P.gate(n, horizon, sigma_pp, min_blocks=min_blocks,
                  min_effect_pp=min_effect_pp)
    eff = t["effect"] * 100.0 if np.isfinite(t["effect"]) else float("nan")
    # 阈值敏感性（不参与判定）
    sens = []
    for h2, l2 in ((70, 30), (80, 20), (90, 10)):
        tt = tail_stats(x, y, h2, l2)
        sens.append({"hi": h2, "lo": l2, "n_hi": tt["n_hi"], "n_lo": tt["n_lo"],
                     "effect_pp": round(tt["effect"] * 100.0, 2)
                     if np.isfinite(tt["effect"]) else None})
    if not gate.passed or not np.isfinite(eff) or bal < min_balance:
        reason = gate.reason
        if bal < min_balance:
            reason = (f"尾部分组不平衡：n_hi={t['n_hi']}, n_lo={t['n_lo']}，"
                      f"balance={bal:.2f} < {min_balance}")
        return OddsResult(
            key=key, horizon=horizon, sign=sign, n=n, n_hi=t["n_hi"], n_lo=t["n_lo"],
            effect_pp=round(eff, 2) if np.isfinite(eff) else float("nan"),
            ci_pp=(None, None), p=None, power=gate, sigma_pp=round(sigma_pp, 2),
            min_effect_pp=min_effect_pp, balance=bal,
            thresholds=(hi, lo), threshold_sensitivity=sens,
            monotonic=monotonicity(x, y), status="insufficient", reason=reason)
    stat = lambda xa, ya: tail_stats(xa, ya, hi, lo)["effect"]  # noqa: E731
    boot = stats.block_boot(x, y, stat, block=horizon, n_boot=n_boot,
                            seed=seed or 0, null=0.0)
    ci = (boot["lo"] * 100.0, boot["hi"] * 100.0) if boot["lo"] is not None else (None, None)
    sp = shift_null(x, y, hi, lo, n_boot=min(1000, max(200, n_boot // 2)),
                    seed=(seed or 0) + 1)
    pc = price_control(x, y, price, hi, lo) if price is not None else \
        {"effect_pp": None, "retention": None}
    sub = subperiods(x, y, dates, segments, hi, lo) if dates is not None else []
    return OddsResult(
        key=key, horizon=horizon, sign=sign, n=n, n_hi=t["n_hi"], n_lo=t["n_lo"],
        effect_pp=round(eff, 2),
        ci_pp=(round(ci[0], 2) if ci[0] is not None else None,
               round(ci[1], 2) if ci[1] is not None else None),
        p=boot["p"], power=gate, sigma_pp=round(sigma_pp, 2),
        min_effect_pp=min_effect_pp, balance=bal,
        p_shift=sp["p"], shift_ci_pp=sp["ci"], shift_p_floor=sp["p_floor"],
        thresholds=(hi, lo),
        excess_hi_pp=round(t["excess_hi"] * 100.0, 2),
        win_hi_pct=round(t["win_hi"] * 100.0, 1),
        win_lo_pct=round(t["win_lo"] * 100.0, 1),
        monotonic=monotonicity(x, y),
        price_controlled_pp=pc["effect_pp"], price_retention=pc["retention"],
        subperiod_rows=sub, subperiod_signs=[r["sign"] for r in sub],
        threshold_sensitivity=sens,
    )


def finalize(results: list[OddsResult], *, criteria: V.Criteria | None = None,
             wf_pass: bool | None = None, placebo_ok: bool | None = None) -> dict:
    """族内 BH-FDR + 五态判定；gated 格子不进入 FDR。"""
    c = criteria or V.Criteria()
    tested = [r for r in results if r.p is not None]
    ps = np.array([r.p for r in tested], float) if tested else np.array([])
    qs = stats.bh_fdr(ps) if len(ps) else np.array([])
    for r, q in zip(tested, qs):
        r.q = round(float(q), 4)
        wf = wf_pass if wf_pass is not None else r.wf_pass
        pl = placebo_ok if placebo_ok is not None else r.placebo_ok
        v = V.decide(sign=r.sign, effect_pp=r.effect_pp, q=r.q, ci_pp=r.ci_pp,
                     power=r.power, subperiod_signs=r.subperiod_signs,
                     price_controlled_pp=r.price_controlled_pp,
                     wf_pass=wf, placebo_ok=pl, criteria=c,
                     min_effect_pp=r.min_effect_pp)
        r.status, r.reason = v.status, v.reason
    for r in results:
        if r.p is None:
            r.status, r.reason = "insufficient", r.reason or r.power.reason
    return {
        "n_cells": len(results), "n_tested": len(tested),
        "n_gated": len(results) - len(tested),
        "n_sig_fdr": int(sum(1 for r in results if r.q is not None and r.q < c.alpha)),
        "family_q_min": round(float(qs.min()), 4) if len(qs) else None,
    }
