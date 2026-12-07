# -*- coding: utf-8 -*-
"""宽广度结构：票的广度、钱的广度、累积线、拥挤度，回答「是不是普涨」。"""
from __future__ import annotations

from workbench.review import analytics as A

TITLE = "宽广度结构"


def _row(ctx, key):
    s = ctx.get(key)
    if s.empty:
        return {"key": key, "value": None, "pct": None, "date": None}
    p, _ = A.pct_at(s)
    spec = ctx.spec(key)
    return {"key": key, "name": spec.name if spec else key,
            "value": A.fnum(s.iloc[-1], 2), "unit": spec.unit if spec else "",
            "pct": A.fnum(p, 1), "date": s.index[-1].date().isoformat(),
            "change20": A.fnum(s.iloc[-1] - s.iloc[-21], 2) if len(s) > 21 else None}


def build(ctx) -> dict:
    keys = ("adv_share", "up_vol_share", "adv_amt_ratio", "net_pct", "mcc_osc",
            "ad_line", "nh_nl", "pct_above_ma200", "top5_ratio", "effective_n")
    rows = [_row(ctx, k) for k in keys]
    by = {r["key"]: r for r in rows}

    adv, money = by["adv_share"]["value"], by["up_vol_share"]["value"]
    gap = (money - adv) if (adv is not None and money is not None) else None
    if gap is None:
        verdict = "数据不足"
    elif gap > 5:
        verdict = "钱比票更集中在上涨股：大市值/强势股吸走成交额"
    elif gap < -5:
        verdict = "票涨得比钱广：上涨家数多但成交额没跟上，普涨偏轻"
    else:
        verdict = "票的广度与钱的广度基本一致"

    hs = ctx.get("hs300")
    ad = ctx.get("ad_line")
    split = None
    if len(hs) > 21 and len(ad) > 21:
        h20 = float(hs.iloc[-1] / hs.iloc[-21] - 1) * 100
        a20 = float(ad.iloc[-1] - ad.iloc[-21])
        split = {"hs300_chg20": A.fnum(h20, 2), "ad_line_chg20": A.fnum(a20, 1),
                 "diverge": (h20 > 0 and a20 < 0) or (h20 < 0 and a20 > 0),
                 "text": "指数与腾落线分岔：少数权重股撑指数" if (h20 > 0 and a20 < 0)
                         else ("多数个股先止跌、指数仍弱" if (h20 < 0 and a20 > 0) else "同向")}

    osc, net = by["mcc_osc"]["value"], by["net_pct"]["value"]
    fast_slow = {"osc": osc, "net": net,
                 "normal_divergence": bool(osc is not None and net is not None and
                                           ((osc > 0 > net) or (osc < 0 < net)))}
    return {
        "title": TITLE, "rows": rows,
        "ticket_vs_money": {"adv_share": adv, "up_vol_share": money,
                           "gap": A.fnum(gap, 2), "verdict": verdict},
        "ad_line_split": split, "fast_slow": fast_slow,
        "concentration": {"top5_ratio": by["top5_ratio"]["value"],
                          "effective_n": by["effective_n"]["value"],
                          "top5_pct": by["top5_ratio"]["pct"]},
        "method": "票的广度=每票一票；钱的广度=上涨股成交额占比；ADL 只看斜率与指数分岔。"
                  "股票池为当前在市 A 股，存在幸存者偏差，故不做历史个股榜单。",
        "disclaimer": "宽度只在状态内可用（N10），这里只做结构解释，不给次日方向。",
    }
