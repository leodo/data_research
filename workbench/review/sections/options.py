# -*- coding: utf-8 -*-
"""期权 PCR：做分歧与结构，不做数值卡。"""
from __future__ import annotations

from workbench.review import analytics as A

TITLE = "期权 PCR 结构"

PCR_KEYS = ("pcr", "pcr_hs300", "pcr_zz1000")


def _row(ctx, key):
    s = ctx.get(key)
    if s.empty:
        return {"key": key, "value": None, "pct": None, "date": None}
    p, p_prev = A.pct_at(s)
    return {"key": key, "name": ctx.spec(key).name,
            "value": A.fnum(s.iloc[-1], 3), "pct": A.fnum(p, 1),
            "delta_pct": A.fnum(p - p_prev, 1) if p_prev is not None else None,
            "date": s.index[-1].date().isoformat(), "band": A.pct_band(p)}


def build(ctx) -> dict:
    rows = [_row(ctx, k) for k in PCR_KEYS]
    pcts = [r["pct"] for r in rows if r["pct"] is not None]
    spread = A.fnum(max(pcts) - min(pcts), 1) if len(pcts) >= 2 else None

    eod = ctx.raw.get("_eod_pcr") or []
    eod_days = sorted({x["date"] for x in eod if x.get("date")})
    latest_eod = [x for x in eod if x["date"] == (eod_days[-1] if eod_days else "")]
    volume_vs_oi = []
    for x in latest_eod:
        if x["volume_pcr"] is None or x["oi_pcr"] is None:
            continue
        volume_vs_oi.append({
            "underlying": x["underlying"],
            "volume_pcr": x["volume_pcr"], "oi_pcr": x["oi_pcr"],
            "gap": A.fnum(x["volume_pcr"] - x["oi_pcr"], 3),
            # 只描述流量/存量的结构差，不给「悲观/乐观」：成交 PCR 的方向
            # 项目内没有单独审计，套美股教科书或套持仓 PCR 的顺周期结论都不成立。
            "text": "当日认沽成交相对持仓更活跃（流量 > 存量）" if x["volume_pcr"] > x["oi_pcr"]
                    else "当日认沽成交相对持仓更清淡（流量 < 存量）",
        })

    pcr_pct = next((r["pct"] for r in rows if r["key"] == "pcr"), None)
    iv = ctx.get("iv_hs300")
    iv_pct = A.pct_at(iv)[0] if not iv.empty else None
    quadrant = None
    if pcr_pct is not None and iv_pct is not None:
        quadrant = {
            "pcr_pct": A.fnum(pcr_pct, 1), "iv_pct": A.fnum(iv_pct, 1),
            "text": ("低 PCR（顺周期口径：底部区域）+ 低隐波：悲观未被保险定价"
                     if pcr_pct <= 30 and iv_pct <= 35
                     else ("高 PCR（顺周期口径：位置偏热）+ 高隐波：热度与保险同涨"
                           if pcr_pct >= 70 and iv_pct >= 65 else "常规区间")),
            "note": "象限只描述结构性共现，不含方向预测；"
                    "赔率方向仅 ETF 综合 PCR 有项目内审计依据（见两轴证据表）",
        }
    return {
        "title": TITLE, "rows": rows, "pct_spread": spread,
        "volume_vs_oi": volume_vs_oi, "eod_days": eod_days,
        "quadrant": quadrant,
        "method": "三条同源 PCR 只比各自 PIT 分位；成交 PCR / 持仓 PCR 从逐合约 EOD 聚合"
                  "（volume 按 cp 汇总 / oi 按 cp 汇总，仅 CFFEX 三个股指期权标的）。"
                  "A 股持仓 PCR 为顺周期：低位对应底部区域且其后收益更好，"
                  "与美股反向解读相反（web/mood.js pcr 事实卡）。",
        "disclaimer": (f"逐合约 EOD 只有 {len(eod_days)} 个交易日"
                       f"（{(eod_days[0] if eod_days else '尚无归档')} 起），"
                       "成交 PCR 随归档逐日累积，样本不足只展示不解读；"
                       "不同标的池绝对数值不可直接比较。"
                       "IO / MO 的赔率方向未单独审计，只作分位结构观察。"),
    }
