# -*- coding: utf-8 -*-
"""结构解读：几个独立市场今天讲的是不是同一个故事。

四个纯派生子块，全部复用 analytics 原语，不调用其它章节（插件互不依赖）：

1. 状态 × 赔率四象限：只在有项目内审计依据的序列上给赔率结论；
2. 跨市场共识矩阵：先按 catalog.stance 把各序列归一化成「状态偏热程度分位」，
   再在同一故事内部比分歧，避免把反向指标和顺周期指标直接混比；
3. 便宜度股债归因：ERP 的便宜是股端还是债端、破净率与底部共振是否同步；
4. 历史同分位坐标：当前分位带在历史上出现过几次、最近几次是哪几天。

全部是历史定位与结构描述，不给未来涨跌分布、不做加权综合分。
"""
from __future__ import annotations

from workbench.review import analytics as A
from workbench.review.catalog import STORY_GROUPS

TITLE = "结构解读"

# 需要给历史坐标的代表序列：有赔率依据的 5 条 + 两条状态锚。
ANCHOR_KEYS = ("below_net_ratio", "erp", "bottom_score", "top_score", "pcr",
               "stress_level", "breadth_score")


def _pct(ctx, key):
    s = ctx.get(key)
    if s.empty:
        return None
    p, p_prev = A.pct_at(s)
    if p is None:
        return None
    spec = ctx.spec(key)
    return {"key": key, "name": spec.name if spec else key,
            "value": A.fnum(s.iloc[-1], 4), "pct": A.fnum(p, 1),
            "delta_pct": A.fnum(p - p_prev, 1) if p_prev is not None else None,
            "band": A.pct_band(p), "date": s.index[-1].date().isoformat(),
            "stance": A.stance_of(spec, p), "odds": A.odds_of(spec, p),
            "evidence": (spec.evidence if spec else "") or None,
            "analogues": A.history_analogues(s, p)}


# ---------------------------------------------------------------- 1. 两轴四象限
_QUADRANTS = (
    ("状态偏冷", "赔率偏有利", "悲观与赔率并存", "当下偏冷、历史同位置赔率偏有利；赔率不是时点"),
    ("状态偏热", "赔率偏差", "热度与赔率反向", "当下偏热、历史同位置赔率偏差；勿把热度当顺势依据"),
    ("状态偏冷", "赔率偏差", "偏冷且赔率偏差", "两条轴同向偏弱，属最需要标注分歧的情形"),
    ("状态偏热", "赔率偏有利", "偏热但赔率偏有利", "两条轴冲突，需回到证据列逐条核对依据"),
)


def _quadrants(ctx) -> list[dict]:
    out = []
    for hot, odds, label, text in _QUADRANTS:
        items = []
        for spec in ctx.specs:
            if not spec.odds:
                continue
            row = _pct(ctx, spec.key)
            if row and row["stance"] == hot and row["odds"] == odds:
                items.append({"name": row["name"], "pct": row["pct"]})
        out.append({"label": label, "text": text, "n": len(items), "items": items})
    return out


# ---------------------------------------------------------------- 2. 跨市场共识
def _consensus(ctx) -> list[dict]:
    rows = []
    for name, question, groups, keys in STORY_GROUPS:
        items = []
        for k in keys:
            row = _pct(ctx, k)
            if not row:
                continue
            spec = ctx.spec(k)
            # 归一化：stance=+1 时高分位即偏热；stance=-1 时高分位其实是偏冷。
            hot = row["pct"] if spec.stance > 0 else (100.0 - row["pct"] if spec.stance < 0 else None)
            items.append({"key": k, "name": row["name"], "pct": row["pct"],
                          "hot_pct": A.fnum(hot, 1), "stance": row["stance"],
                          "date": row["date"], "normalized": spec.stance != 0})
        usable = [x for x in items if x["hot_pct"] is not None]
        if len(usable) < 2:
            rows.append({"group": name, "question": question, "groups": list(groups),
                         "items": items, "n": len(items), "spread": None,
                         "verdict": "可用序列不足", "n_hot": 0, "n_cold": 0})
            continue
        vals = [x["hot_pct"] for x in usable]
        n_hot = sum(1 for v in vals if v >= 70)
        n_cold = sum(1 for v in vals if v <= 30)
        spread = A.fnum(max(vals) - min(vals), 1)
        if n_hot == len(usable):
            verdict = "组内一致偏热"
        elif n_cold == len(usable):
            verdict = "组内一致偏冷"
        elif n_hot and n_cold:
            verdict = "组内明显分岔（同一故事出现两种讲法）"
        else:
            verdict = "组内分散 / 中性"
        rows.append({"group": name, "question": question, "groups": list(groups),
                     "items": items, "n": len(items), "spread": spread, "verdict": verdict,
                     "n_hot": n_hot, "n_cold": n_cold})
    return rows


# ---------------------------------------------------------------- 3. 便宜度归因
def _valuation(ctx) -> dict:
    erp, bn, bot = _pct(ctx, "erp"), _pct(ctx, "below_net_ratio"), _pct(ctx, "bottom_score")
    bond = _pct(ctx, "bond_share")
    if not erp or not bn or not bot:
        return {"available": False, "text": "估值三序列不齐，本卡降级"}
    high = [x["name"] for x in (erp, bn, bot) if x["pct"] >= 70]
    low = [x["name"] for x in (erp, bn, bot) if x["pct"] <= 30]
    if len(high) == 3:
        sync = ("ERP、破净率、底部共振度同处高分位：估值层面三条证据同向"
                "（底部共振度为综合分、含前两条，独立性有重叠）")
    elif len(low) == 3:
        sync = "三条估值证据同处低分位：估值层面并不便宜"
    elif high and low:
        sync = "估值证据分岔：" + "、".join(high) + " 偏高，" + "、".join(low) + \
               " 偏低；便宜可能集中在少数传统行业，属风格分化而非全市场低估"
    else:
        sync = "估值证据未形成一致读数，不写「便宜/贵」结论"

    # bond_share = 近 250 日 ΔERP 中债券端占比（%），阈值与 mood_core ERP_ILLUSION_SHARE=60 对齐。
    share = bond["value"] if bond else None
    if share is None:
        illusion = "缺 bond_share，无法判断 ERP 是否由债券端造成"
    elif erp["pct"] >= 70 and share >= 60:
        illusion = (f"ERP 高分位且债券端占近 250 日变动 {share:.1f}%（≥60% 错觉阈值）："
                    "警惕低利率造成的「便宜错觉」，须再看股端 EP 是否变便宜")
    elif erp["pct"] >= 70 and share <= 30:
        illusion = (f"ERP 高分位但债券端只占近 250 日变动 {share:.1f}%（<30%）："
                    "便宜主要来自股端，不是低利率造成的错觉")
    else:
        illusion = (f"ERP {erp['pct']} 分位、债券端占变动 {share:.1f}%（30%~60% 之间）："
                    "不满足极端归因条件")
    return {
        "available": True,
        "erp_pct": erp["pct"], "below_net_pct": bn["pct"], "bottom_pct": bot["pct"],
        "bond_share": A.fnum(share, 1),
        "bond_share_pct": bond["pct"] if bond else None,
        "sync": sync, "illusion": illusion,
        "rows": [{"name": x["name"], "pct": x["pct"], "band": x["band"], "date": x["date"]}
                 for x in (erp, bn, bot)] + (
            [{"name": bond["name"], "pct": bond["pct"], "band": bond["band"],
              "date": bond["date"]}] if bond else []),
    }


# ---------------------------------------------------------------- 4. 历史坐标
def _coordinates(ctx) -> list[dict]:
    """全页唯一一张「历史同分位坐标」表。

    v3 起把「今日异常 top-6」与「赔率/状态锚点」并成一张表，避免异常章与结构章
    各渲染一张几乎重复的表；异常章不再携带 analogues。
    """
    top = A.anomaly_scan(ctx.frame, ctx.specs, ctx.as_of, top=6)
    keys = list(dict.fromkeys([r["key"] for r in top] + list(ANCHOR_KEYS)))[:12]
    out = []
    for k in keys:
        row = _pct(ctx, k)
        if not row:
            continue
        out.append({"key": k, "name": row["name"], "pct": row["pct"],
                    "band": row["band"], "date": row["date"],
                    "analogues": row["analogues"]})
    return out


# ---------------------------------------------------------------- 机械主线
def _lines(consensus, valuation, quadrants) -> list[str]:
    out = []
    splits = [c for c in consensus if "分岔" in c["verdict"]]
    agrees = [c for c in consensus if c["verdict"] in ("组内一致偏热", "组内一致偏冷")]
    if agrees:
        parts = []
        for c in agrees:
            # stance=0 的序列（如 ERP）不参与冷热归一：「一致」只基于参与项，写明条数防误读。
            n_usable = sum(1 for x in c["items"] if x["hot_pct"] is not None)
            n_excl = c["n"] - n_usable
            tail = (f"（{n_usable} 条参与判定"
                    + (f"，另 {n_excl} 条无方向未计）" if n_excl else "）"))
            parts.append(f"{c['group']} {c['verdict']}{tail}")
        out.append("跨市场共识：" + "；".join(parts) + "。")
    if splits:
        out.append("跨市场分歧：" + "；".join(
            f"{c['group']} 冷热分位差 {c['spread']}" for c in splits) + "；分歧本身是信息，不做加权。")
    if valuation.get("available"):
        out.append("估值：" + valuation["sync"] + "；" + valuation["illusion"] + "。")
    conflicts = [q for q in quadrants if q["n"] and q["label"] in ("悲观与赔率并存", "热度与赔率反向")]
    if conflicts:
        items = [x for q in conflicts for x in q["items"]]
        head = "、".join(f"{x['name']} {x['pct']} 分位" for x in items[:3])
        more = f" 等 {len(items)} 条" if len(items) > 3 else ""
        out.append("状态与赔率反向的历史依据条目：" + head + more +
                   "；赔率方向依据为项目内先验审计（顶底状态标签审计-20261129），"
                   "最新确认性审计未对其给出显著结论；"
                   "当下悲观与历史同位置赔率是两件事同时成立，不是方向搞反。")
    return out


def build(ctx) -> dict:
    quadrants = _quadrants(ctx)
    consensus = _consensus(ctx)
    valuation = _valuation(ctx)
    coordinates = _coordinates(ctx)
    return {
        "title": TITLE,
        "quadrants": quadrants, "consensus": consensus,
        "valuation": valuation, "coordinates": coordinates,
        "lines": _lines(consensus, valuation, quadrants),
        "method": "组内先按 catalog.stance 归一成「状态偏热程度分位」再比分歧；"
                  "赔率结论只在带 evidence 的序列上给；历史坐标只列同分位带日期，"
                  "不给之后收益分布、不做加权综合分。",
        "disclaimer": "全部为历史位置与结构描述，不是次日预测；"
                      "已定稿的负结果见 research/negative_results_backlog.md。",
    }
