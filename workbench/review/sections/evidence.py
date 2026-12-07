# -*- coding: utf-8 -*-
"""两轴证据表：状态轴 + 赔率轴分开列，保留分歧，不做加权综合分。

v1 把「状态」和「赔率」压进一个 direction，导致破净率/ERP 这类同属
「便宜」的信号在同一张表里一个偏多一个偏空。v2 拆成两轴：

* 状态轴对**所有**序列给同期描述（偏热 / 偏冷 / 中性 / 无方向）；
* 赔率轴只对 catalog 里带项目内审计依据的 5 条给结论，其余显式标「未验证」。

「状态偏冷 + 赔率偏有利」不是矛盾，恰恰是复盘最该记录的结构：它同时
说明当下悲观、以及历史上同类位置的赔率，而不是把两者加权成一个分数。
"""
from __future__ import annotations

from collections import Counter

from workbench.review import analytics as A

TITLE = "两轴证据表"

GROUPS = ("宽度", "拥挤", "波动率", "期权", "杠杆", "资金", "压力", "宏观", "价格", "顶底")

_HOT, _COLD, _NEU = "状态偏热", "状态偏冷", "状态中性"
_FAV, _BAD = "赔率偏有利", "赔率偏差"


def _reading(name, p, stance, odds) -> str:
    bits = [f"{name} {A.fnum(p, 0)} 分位（{A.pct_band(p)}）"]
    if stance in (_HOT, _COLD):
        bits.append(stance)
    if odds == "未验证":
        bits.append("赔率方向未验证")
    elif odds in (_FAV, _BAD):
        bits.append(odds)
    return "，".join(bits)


def build(ctx) -> dict:
    rows, by_group = [], {}
    for spec in ctx.specs:
        s = ctx.get(spec.key)
        if s.empty:
            continue
        p, p_prev = A.pct_at(s)
        stance, odds = A.stance_of(spec, p), A.odds_of(spec, p)
        row = {
            "key": spec.key, "name": spec.name, "group": spec.group,
            "value": A.fnum(s.iloc[-1], 4), "unit": spec.unit,
            "date": s.index[-1].date().isoformat(),
            "pct": A.fnum(p, 1), "delta_pct": A.fnum(p - p_prev, 1) if p_prev is not None else None,
            "band": A.pct_band(p),
            "stance": stance, "odds": odds, "evidence": spec.evidence or None,
            "reading": _reading(spec.name, p, stance, odds) if p is not None else "样本不足",
            "change": A.delta(s), "note": spec.note,
        }
        rows.append(row)
        by_group.setdefault(spec.group, []).append(row)

    stance_counts = Counter(r["stance"] for r in rows)
    odds_counts = Counter(r["odds"] for r in rows)
    group_summary = []
    for g in GROUPS:
        items = by_group.get(g) or []
        if not items:
            continue
        c = Counter(x["stance"] for x in items)
        extreme = sorted(items, key=lambda x: -abs((x["pct"] or 50) - 50))[:3]
        group_summary.append({
            "group": g, "n": len(items),
            "hot": c.get(_HOT, 0), "cold": c.get(_COLD, 0), "neutral": c.get(_NEU, 0),
            "lean": _HOT if c.get(_HOT, 0) > c.get(_COLD, 0) else
                    (_COLD if c.get(_COLD, 0) > c.get(_HOT, 0) else "分歧/中性"),
            "extreme": [{"name": x["name"], "pct": x["pct"], "stance": x["stance"]}
                        for x in extreme],
        })

    verified = [{"key": r["key"], "name": r["name"], "pct": r["pct"],
                 "stance": r["stance"], "odds": r["odds"],
                 "evidence": r["evidence"], "date": r["date"]}
                for r in rows if r["evidence"]]
    conflicts = [r for r in verified
                 if (r["stance"] == _COLD and r["odds"] == _FAV)
                 or (r["stance"] == _HOT and r["odds"] == _BAD)]

    return {
        "title": TITLE,
        "rows": rows, "groups": group_summary, "verified": verified,
        "conflicts": [{"name": r["name"], "pct": r["pct"], "stance": r["stance"],
                       "odds": r["odds"], "text":
                       "当下偏冷但历史同位置赔率偏有利：悲观与赔率是两件事，不是矛盾"
                       if r["stance"] == _COLD else
                       "当下偏热但历史同位置赔率偏差：热度与赔率反向，勿当顺势信号"}
                      for r in conflicts],
        "stance_counts": {_HOT: stance_counts.get(_HOT, 0), _COLD: stance_counts.get(_COLD, 0),
                          _NEU: stance_counts.get(_NEU, 0),
                          "无方向": stance_counts.get("无方向", 0)},
        "odds_counts": {_FAV: odds_counts.get(_FAV, 0), _BAD: odds_counts.get(_BAD, 0),
                        "未验证": odds_counts.get("未验证", 0),
                        "赔率中性": odds_counts.get("赔率中性", 0)},
        "divergent_groups": [g["group"] for g in group_summary if g["lean"] == "分歧/中性"],
        "method": "状态轴：所有序列按 PIT 分位 + catalog.stance 给同期冷热描述；"
                  "赔率轴：只有带项目内审计依据的序列给结论，其余显式标「未验证」。"
                  "刻意不合成综合分——加权会把分歧抹平，而分歧才是复盘的信息。",
        "disclaimer": "状态是同期描述、赔率是历史同位置的结构特征，都不是次日预测；"
                      "详见 research/negative_results_backlog.md 的 N1/N3/N4/N7。",
    }
