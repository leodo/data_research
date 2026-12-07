# -*- coding: utf-8 -*-
"""波动率结构：保险贵不贵、贵在近月还是尾部、股跌时 IV 升不升。"""
from __future__ import annotations

import pandas as pd

from workbench.review import analytics as A

TITLE = "波动率结构"


def _row(ctx, key):
    s = ctx.get(key)
    if s.empty:
        return {"key": key, "name": (ctx.spec(key).name if ctx.spec(key) else key),
                "value": None, "pct": None, "date": None}
    p, _ = A.pct_at(s)
    return {"key": key, "name": ctx.spec(key).name, "value": A.fnum(s.iloc[-1], 2),
            "pct": A.fnum(p, 1), "date": s.index[-1].date().isoformat(),
            "band": A.pct_band(p), "z": A.robust_z(s)}


def build(ctx) -> dict:
    keys = ("vrp", "rv20", "qvix", "iv_hs300", "iv_zz1000", "iv_zz500", "iv_50",
            "iv_kcb", "downside_share")
    rows = [_row(ctx, k) for k in keys]

    iv, hs = ctx.get("iv_hs300"), ctx.get("hs300")
    spot_vol = None
    if len(iv) > 65 and len(hs) > 65:
        d_iv = iv.diff()
        r_hs = hs.pct_change() * 100
        aligned = pd.concat([d_iv, r_hs], axis=1).dropna()
        if len(aligned) > 65:
            c60 = float(aligned.iloc[-60:].corr().iloc[0, 1])
            c_prev = float(aligned.iloc[-120:-60].corr().iloc[0, 1]) if len(aligned) > 120 else None
            spot_vol = {
                "corr60": A.fnum(c60, 3), "corr_prev60": A.fnum(c_prev, 3),
                "flip": bool(A.finite(c60) and A.finite(c_prev) and c60 * c_prev < 0),
                "text": ("样本不足或序列退化，相关不可解读" if not A.finite(c60) else
                         "股跌 IV 升（常见避险关系）" if c60 < -0.2 else
                         ("股涨 IV 升 / 关系反常" if c60 > 0.2 else "股跌与隐波关系不显著")),
            }

    vrp = next(r for r in rows if r["key"] == "vrp")
    iv300 = next(r for r in rows if r["key"] == "iv_hs300")
    rv = next(r for r in rows if r["key"] == "rv20")
    quadrant = None
    if vrp["value"] is not None and rv["value"] is not None:
        rich = vrp["value"] > 0
        quadrant = {
            "state": "保险相对已实现波动偏贵" if rich else "保险相对已实现波动偏便宜",
            "vrp": vrp["value"], "iv": iv300["value"], "rv": rv["value"],
            "note": "价差是可观测结构量，不等于预测，也不等于卖波动策略收益",
        }
    iv_pcts = [r["pct"] for r in rows if r["key"].startswith("iv_") and r["pct"] is not None]
    return {
        "title": TITLE, "rows": rows, "spot_vol": spot_vol, "quadrant": quadrant,
        "iv_pct_spread": A.fnum(max(iv_pcts) - min(iv_pcts), 1) if len(iv_pcts) >= 2 else None,
        "method": "VRP=隐波−已实现（沿用 mood_confirm.csv 既有列）；spot-vol 用 60 日 ΔIV 与指数收益相关；"
                  "各标的 IV 分位差看风格分化。"
                  "本卡 z 是**水平**的 250 日稳健 z，与「今日异常」用 Δ 的 z 口径不同，勿混读。",
        "disclaimer": "IV 期限结构 / 25Δ skew 需逐合约曲面，cache/eod 历史不足，列为 v1；"
                      "科创50 IV 缺官方值时用 RV20 代理，分位不可与其他标的直接比。",
    }
