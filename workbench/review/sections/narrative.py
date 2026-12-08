# -*- coding: utf-8 -*-
"""叙事复盘章节：把 narrative 引擎的输出接进 review_data.json。

只读已落盘序列（经 narrative.load_all 在 ctx.as_of 处截断），零网络、零新序列。
前端渲染见 web/review.js 的 rvNarrative()。
"""
from __future__ import annotations

from workbench.review import narrative as N

TITLE = "叙事复盘"


def build(ctx) -> dict:
    try:
        rep = N.build_report(as_of=ctx.as_of)
    except Exception as exc:  # noqa: BLE001 - 失败要显式降级，由编排层记录
        ctx.note_error("narrative", exc)
        return {"market": "", "lead": [], "summary": "", "cards": [],
                "n_cards": 0, "degraded": f"{type(exc).__name__}: {exc}"}

    cards = [N.card_to_dict(c) for c in rep["cards"]]
    return {
        "title": TITLE,
        "market": rep["market"],
        "lead": rep["patterns"][:3],
        "summary": rep["summary"],
        "cards": cards,
        "n_cards": len(cards),
        "table": [{"name": c["name"], "now": c["now"], "pct": c["pct"],
                   "band": c["band"], "short": c["short"]} for c in cards],
        "as_of": rep["as_of"],
    }
