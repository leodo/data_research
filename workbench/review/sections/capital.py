# -*- coding: utf-8 -*-
"""资金与杠杆：做归因，不做余额展示。"""
from __future__ import annotations

from workbench.review import analytics as A

TITLE = "资金与杠杆归因"

FLOW_KEYS = ("margin_bal", "etf_ratio", "fund_position", "holder_net12")


def _last(ctx, key):
    s = ctx.get(key)
    return A.last(s)[0] if not s.empty else None


def _pct(ctx, key):
    s = ctx.get(key)
    if s.empty:
        return None
    p, _ = A.pct_at(s)
    return A.fnum(p, 1)


def build(ctx) -> dict:
    idx20 = _last(ctx, "idx_chg20")
    mnt20 = _last(ctx, "mnt_chg20")
    turnover = ctx.get("turnover_rate")
    turn20 = A.fnum(float(turnover.iloc[-1] - turnover.iloc[-21]), 3) if len(turnover) > 21 else None

    signs = [x for x in (idx20, mnt20, turn20) if x is not None]
    if len(signs) < 3:
        verdict = "数据不足"
    elif all(x > 0 for x in signs) or all(x < 0 for x in signs):
        verdict = "价–量–杠杆同向（同步/状态特征）"
    elif idx20 is not None and mnt20 is not None and idx20 * mnt20 < 0:
        verdict = "指数与两融反向：杠杆端未跟随价格"
    else:
        verdict = "三者分歧：不宜写成『资金看多/看空』"

    part = _pct(ctx, "part_rate")
    deleverage = bool(part is not None and part >= 70 and mnt20 is not None and mnt20 < 0)
    who = "高位换手去杠杆（参与率高但余额增速为负）" if deleverage else \
          ("参与率偏低、杠杆未拥挤" if part is not None and part <= 30 else "常规状态")

    safety = {
        "maintenance_ratio": _last(ctx, "maintenance_ratio"),
        "safety_gap": _last(ctx, "safety_gap"),
        "maintenance_pct": _pct(ctx, "maintenance_ratio"),
        "note": "安全垫距离是风险敞口分析，不是涨跌预测",
    }

    lineage = {x["key"]: x for x in ctx.lineage}
    flows = []
    for k in FLOW_KEYS:
        x = lineage.get(k) or {}
        flows.append({"key": k, "name": x.get("name", k), "as_of": x.get("as_of"),
                     "lag_days": x.get("lag_days"), "fresh": x.get("fresh", False),
                     "value": _last(ctx, k), "pct": _pct(ctx, k)})
    distinct = sorted({f["as_of"] for f in flows if f["as_of"]})

    return {
        "title": TITLE,
        "three_way": {"idx_chg20": A.fnum(idx20, 2), "margin_chg20": A.fnum(mnt20, 2),
                      "turnover_chg20": turn20, "verdict": verdict},
        "who_levers": {"part_rate_pct": part, "margin_chg20": A.fnum(mnt20, 2),
                       "label": who, "deleverage": deleverage},
        "safety": safety, "flows": flows,
        "as_of_distinct": distinct,
        "method": "20 日方向一致性（指数/两融为 % 变化、换手率为百分点差，量纲不同只看符号）"
                  " + 参与率/余额增速判别 + 安全垫距离；"
                  "四方增量资金口径分别为 T+1、周频测算、T+1、公告日，绝不混做当日归因。",
        "disclaimer": "已定稿结论：两融是同步/状态指标、不是择时；基金仓位是净值回归测算值，"
                      "机构间可差 1–3pp；增减持金额按公告日归档且为估算。",
    }
