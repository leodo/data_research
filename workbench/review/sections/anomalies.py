# -*- coding: utf-8 -*-
"""今日异常：把全量仪表盘压成「今天最值得看的几件事」。"""
from __future__ import annotations

from workbench.review import analytics as A
from workbench.review.catalog import DIVERGENCE_PAIRS

TITLE = "今日异常"


def build(ctx) -> dict:
    rows = A.anomaly_scan(ctx.frame, ctx.specs, ctx.as_of, top=6)
    # v3：历史同分位坐标统一由 structure.coordinates 给（唯一一张表）；
    # note/evidence 与 evidence.rows 重复且异常表不渲染，一并去掉。
    for r in rows:
        for k in ("analogues", "note", "evidence"):
            r.pop(k, None)
    pairs = A.pair_divergence(ctx.frame, list(DIVERGENCE_PAIRS), ctx.as_of)
    names = ctx.by_key
    for p in pairs:
        p["name_a"] = names[p["a"]].name if p["a"] in names else p["a"]
        p["name_b"] = names[p["b"]].name if p["b"] in names else p["b"]
    return {
        "title": TITLE,
        "rows": rows, "pairs": pairs,
        "n_scanned": len([c for c in ctx.frame.columns if c in ctx.by_key]),
        "method": "水平=全序列 expanding 分位（core.pct_rank）；今日异常度=当日变化的 250 日稳健 z；"
                  "异常分 0.7×分位极值 + 0.3×z；每行给状态/赔率两轴。"
                  "相关性破裂取 60 日 Δ 相关 ≥0.35 且**两条序列共同最后一日** Δ 反向的配对",
        "disclaimer": "异常 = 历史上少见，不等于方向信号；需结合证据表读。"
                      "历史同分位日期见「结构解读 · 历史同分位坐标」。",
    }
