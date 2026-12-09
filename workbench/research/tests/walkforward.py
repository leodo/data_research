# -*- coding: utf-8 -*-
"""Walk-forward：滚动样本外窗口的赔率符号/幅度稳定性。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §6.5。赔率检验没有拟合参数，所以这里不是
"重新训练模型"，而是：从每个起点看后续 N 年的尾部分组效应是否仍与预登记同号、
幅度是否达到 min_effect 的一半。最后一折必须通过，且 ≥2/3 的折同号。

纪律：折内仍用同一套 70/30 阈值；不按 OOS 结果回头挑阈值。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from workbench.research import stats
from workbench.research.tests.odds import tail_stats


def rolling_origins(dates, *, start: str = "2019-01-01", months: int = 6,
                    test_years: int = 2) -> list[pd.Timestamp]:
    """默认 2019-01 起每 6 个月一个起点，最后一个起点留出 test_years 窗口。"""
    d = pd.to_datetime(pd.Series(dates), errors="coerce").dropna()
    if d.empty:
        return []
    last = d.max() - pd.DateOffset(years=test_years)
    first = pd.Timestamp(start)
    if last < first:
        return []
    return list(pd.date_range(first, last, freq=f"{months}MS"))


def walkforward_odds(x, y, dates, *, sign: int = 1, horizon: int = 60,
                     origins=None, test_years: int = 2,
                     min_effect_pp: float = 2.0, min_blocks: int = 6,
                     hi: float = 70.0, lo: float = 30.0) -> dict:
    """逐折算尾部分组效应；返回 folds / sign_rate / last / wf_pass。"""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    d = pd.to_datetime(pd.Series(dates), errors="coerce")
    ok = np.isfinite(x) & np.isfinite(y) & d.notna().to_numpy()
    x, y, d = x[ok], y[ok], d[ok]
    if origins is None:
        origins = rolling_origins(d, test_years=test_years)
    folds = []
    for o in origins:
        end = o + pd.DateOffset(years=test_years)
        sel = ((d >= o) & (d < end)).to_numpy()
        t = tail_stats(x[sel], y[sel], hi, lo)
        eff = t["effect"] * 100.0 if np.isfinite(t["effect"]) else None
        ne = stats.n_eff(int(sel.sum()), horizon)
        passed = bool(eff is not None and eff * sign > 0
                      and abs(eff) >= min_effect_pp * 0.5 and ne >= min_blocks)
        folds.append({
            "origin": o.date().isoformat(),
            "end": (end - pd.Timedelta(days=1)).date().isoformat(),
            "n": int(sel.sum()), "n_hi": t["n_hi"], "n_lo": t["n_lo"],
            "effect_pp": round(eff, 2) if eff is not None else None,
            "sign": int(np.sign(eff)) if eff is not None else 0,
            "n_eff": round(ne, 1), "pass": passed,
        })
    valid = [f for f in folds if f["effect_pp"] is not None]
    if not valid:
        return {"n_folds": 0, "sign_rate": None, "last": None,
                "wf_pass": False, "folds": folds}
    sign_rate = round(float(np.mean([f["sign"] == sign for f in valid])), 3)
    last = folds[-1]
    wf_pass = bool(len(valid) >= 2 and sign_rate >= 2 / 3 and last["pass"])
    return {"n_folds": len(valid), "sign_rate": sign_rate, "last": last,
            "wf_pass": wf_pass, "folds": folds}
