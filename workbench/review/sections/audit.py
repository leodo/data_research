# -*- coding: utf-8 -*-
"""研究审计章节：把 data/odds_audit.json 的证据与五态判定搬上复盘页。

只读派生层：不跑检验、不写数据、缺产物时显式降级。
"""
from __future__ import annotations

from collections import Counter

from workbench.review import analytics as A

TITLE = "研究审计"
_ORDER = {"verified": 0, "weak": 1, "null": 2, "insufficient": 3, "n/a": 4}


def build(ctx) -> dict:
    audit = ctx.payload("odds_audit") or {}
    cards = ctx.payload("research_cards") or {}
    cmeta = cards.get("meta") or {}
    power = cards.get("by_key") or {}
    rows = []
    for r in audit.get("results") or []:
        key = r.get("key")
        spec = ctx.spec(key) if key else None
        pc = power.get(key) or {}
        rows.append({
            "key": key, "name": spec.name if spec else key,
            "group": spec.group if spec else "?",
            "h": r.get("h"), "sign": r.get("sign"),
            "effect_pp": A.fnum(r.get("effect_pp"), 2),
            "ci_pp": r.get("ci_pp") or [None, None],
            "p": A.fnum(r.get("p"), 4), "p_shift": A.fnum(r.get("p_shift"), 4),
            "q": A.fnum(r.get("q"), 4),
            "n_eff": A.fnum(r.get("n_eff"), 1),
            "mde_group_pp": A.fnum(r.get("mde_group_pp"), 2),
            "balance": A.fnum(r.get("balance"), 2),
            "wf_pass": r.get("wf_pass"), "placebo_ok": r.get("placebo_ok"),
            "status": r.get("status"), "reason": r.get("reason"),
            "power": pc.get("status"), "power_balance": A.fnum(pc.get("balance"), 2),
            "power_mde_pp": A.fnum(pc.get("mde_pp"), 2),
        })
    rows.sort(key=lambda x: (_ORDER.get(x["status"], 9), -(abs(x["effect_pp"] or 0))))
    counts = Counter(x["status"] for x in rows)
    meta = audit.get("meta") or {}
    return {
        "title": TITLE,
        "available": bool(rows),
        "meta": {
            "experiment": meta.get("experiment"), "as_of": meta.get("as_of"),
            "spec_sha1": meta.get("spec_sha1"), "n_cells": meta.get("n_cells"),
            "n_tested": meta.get("n_tested"), "n_gated": meta.get("n_gated"),
            "n_verified": meta.get("n_verified"),
            "transforms": meta.get("transforms") or ([meta.get("transform")]
                                                     if meta.get("transform") else []),
        },
        "rows": rows,
        "counts": {k: counts.get(k, 0) for k in
                   ("verified", "weak", "null", "insufficient", "n/a")},
        "research": {"available": bool(cards.get("available")),
                     "as_of": cmeta.get("as_of"),
                     "cards_sha1": cmeta.get("cards_sha1"),
                     "counts": cmeta.get("counts") or {},
                     "evidence": cmeta.get("evidence") or {}},
        "method": ("研究层只读 data/odds_audit.json：20 日主检验、70/30 尾部分组、"
                   "控价 + 分半 + walk-forward + placebo；五态判定不合成综合分。"),
        "disclaimer": "这是历史证据与判定，不是次日方向；0 verified 时不翻 catalog。",
    }
