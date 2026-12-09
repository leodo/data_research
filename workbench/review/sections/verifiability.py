# -*- coding: utf-8 -*-
"""可验证性总览：71 条序列的 n_eff / MDE / 尾部平衡 / 赔率五态 / IC。

只读 `data/research_cards.json`（daily 构建发布），不跑检验、不写数据；
缺产物时显式降级。与情绪卡片/日报/审计表同一份 aliases/by_key。
"""
from __future__ import annotations

from workbench.review import analytics as A

TITLE = "可验证性总览"
_ORDER = {"testable": 0, "unbalanced": 1, "low_power": 2, "no_data": 3}


def build(ctx) -> dict:
    cards = ctx.payload("research_cards") or {}
    if not cards.get("available"):
        return {"title": TITLE, "available": False, "rows": [],
                "counts": {}, "meta": {},
                "method": "研究校验产物不可用；本页不显示任何结论。"}
    meta = cards.get("meta") or {}
    rows = []
    for key, it in (cards.get("by_key") or {}).items():
        odds = (it.get("odds") or {}).get("cells") or {}
        oc = odds.get("20") or (next(iter(odds.values())) if odds else {})
        ic = (it.get("ic") or {}).get("cells") or {}
        ic20 = ic.get("20") or (next(iter(ic.values())) if ic else {})
        rows.append({
            "key": key, "name": it.get("name") or key, "group": it.get("group") or "",
            "scope": it.get("scope") or "none", "status": it.get("status") or "no_data",
            "n": it.get("n"), "balance": A.fnum(it.get("balance"), 2),
            "n_eff": A.fnum(it.get("n_eff"), 1), "mde_pp": A.fnum(it.get("mde_pp"), 2),
            "odds_state": oc.get("state"), "odds_h": oc.get("h"),
            "effect_pp": A.fnum(oc.get("effect_pp"), 2), "q": A.fnum(oc.get("q"), 3),
            "ic": A.fnum(ic20.get("ic"), 3), "ic_q": A.fnum(ic20.get("q"), 3),
            "as_of": (it.get("odds") or {}).get("as_of") or meta.get("as_of"),
        })
    rows.sort(key=lambda r: (_ORDER.get(r["status"], 9), r["mde_pp"] if r["mde_pp"] is not None else 9e9,
                             r["key"]))
    counts = {k: sum(1 for r in rows if r["status"] == k)
              for k in ("testable", "unbalanced", "low_power", "no_data")}
    return {
        "title": TITLE,
        "available": True,
        "meta": {"as_of": meta.get("as_of"), "n_keys": meta.get("n_keys"),
                 "n_odds": meta.get("n_odds"), "n_ic": meta.get("n_ic"),
                 "stale_days": meta.get("stale_days")},
        "counts": counts,
        "rows": rows,
        "method": ("只读 research_cards：status=20 日赔率检验的可检验性；odds=20 日五态；"
                   "ic=20 日 IC。testable 只表示可做检验，不代表已验证。"),
        "disclaimer": ("可检验性不等于有效性；0 verified 时不翻 catalog。"
                       "unbalanced/low_power 是「不可测」，不是反向信号。"),
    }
