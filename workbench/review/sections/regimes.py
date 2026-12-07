# -*- coding: utf-8 -*-
"""状态转移而非状态读数：体制变化是过程，不是事件。"""
from __future__ import annotations

import pandas as pd

from workbench.review import analytics as A

TITLE = "状态转移"

BREADTH_BANDS = ((30, "偏弱"), (70, "偏强"))


def _breadth_state(v):
    if v is None:
        return None
    if v < BREADTH_BANDS[0][0]:
        return "偏弱"
    if v >= BREADTH_BANDS[1][0]:
        return "偏强"
    return "中性"


def build(ctx) -> dict:
    states = ctx.raw.get("_stress_states")
    stress = A.transition_counts(states) if isinstance(states, pd.Series) else \
        {"states": [], "matrix": {}, "n": 0}

    bs = ctx.get("breadth_score")
    breadth = None
    if len(bs) > 30:
        bread_states = pd.Series([_breadth_state(float(x)) for x in bs], index=bs.index)
        breadth = A.transition_counts(bread_states)
        breadth["method"] = "宽度综合分是 0–100 分（非分位），按 30/70 绝对阈值分档；" \
                            "阈值不随样本期重标定，只作粗略状态化"

    cur = stress.get("current")
    nxt = (stress.get("matrix") or {}).get(cur, {}).get("p") if cur else None
    return {
        "title": TITLE,
        "stress": stress, "breadth": breadth,
        "next_from_current": nxt,
        "method": "逐日状态一阶转移计数 + 平均停留天数 + 当前状态已持续天数；"
                  "状态来自 cn_stress 的 calm/watch/stress/capitulation。",
        "disclaimer": "转移频率是历史描述，不是次日预测；cn_stress Phase0 明确"
                      "「压力状态，不是抄底信号」，fast≥7 对局部底的领先在 2015–2020 / "
                      "2021–2026 分样本不稳（30% vs 75%）。",
    }
