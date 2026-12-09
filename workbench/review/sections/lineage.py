# -*- coding: utf-8 -*-
"""数据血缘与完整性对账：每个数字标源 / 截止日 / 口径 / 降级。"""
from __future__ import annotations

from collections import Counter

TITLE = "数据血缘"

# v3：序列身份（unit/stance/odds/evidence/note）只在 evidence.rows 落一份，
# 这里只留「出处与新鲜度」。name/group 保留是为了空序列日兜底：
# 某条序列当天没有观测时 evidence 表不会出该行，血缘表仍需显示它是谁、属于哪组。
KEEP_FIELDS = ("key", "name", "group", "file", "field", "as_of", "n",
               "lag_days", "lag_obs", "fresh", "missing")

# 上游产物 → 日期字段路径；路径不存在就显示「无日期字段」，不猜。
RAW_DATE_KEYS = {
    "mood_data": "data_date", "index_data": "generated_at",
    "confirm_data": "data_date", "cn_stress": "meta.data_date",
    "futures_data": "meta.data_date", "own_iv": "meta.data_date",
    "vix_panel": "meta.data_date", "efficacy_audit": "meta.base_date",
    "daily_report": "meta.data_date", "option_chain": "meta.data_date",
    "home_summary": "as_of", "fear_greed_qvix_market": "meta.data_date",
}


def _date_of(obj, path):
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return str(cur)[:10] if cur else None


def build(ctx) -> dict:
    lin = ctx.lineage
    by_group = Counter(x["group"] for x in lin)
    # stale 与 missing 互斥：missing 没有截止日，不能算成「截止日落后」。
    stale = [x for x in lin if not x.get("fresh") and not x.get("missing")]
    missing = [x for x in lin if x.get("missing")]
    products = []
    for name, path in RAW_DATE_KEYS.items():
        obj = ctx.raw.get(name)
        products.append({"name": name, "as_of": _date_of(obj, path) if isinstance(obj, dict) else None,
                         "available": isinstance(obj, dict)})
    raw_errors = [{"name": k.removeprefix("_error_"), "detail": v}
                  for k, v in sorted(ctx.raw.items())
                  if k.startswith("_error_") and isinstance(v, str)]
    eod_days = sorted({x["date"] for x in (ctx.raw.get("_eod_pcr") or []) if x.get("date")})
    eod_note = (f"IV 逐合约曲面只有 {len(eod_days)} 个交易日"
                f"（{(eod_days[0] if eod_days else '尚无归档')} 起），不可回填多年"
                if eod_days else "IV 逐合约曲面尚无归档，不可回填多年")
    return {
        "title": TITLE,
        "sources": [{k: x.get(k) for k in KEEP_FIELDS} for x in lin],
        "groups": dict(by_group), "products": products,
        "raw_errors": raw_errors,
        "n_total": len(lin), "n_stale": len(stale), "n_missing": len(missing),
        "n_fresh": len(lin) - len(stale) - len(missing),
        "section_errors": list(ctx.errors),
        "known_boundaries": [
            eod_note,
            "L2 全档止于 2026-11-06，不能补今天",
            "隔夜/日内分解缺 open 序列，列 v1（需走新序列准入六步）",
            "竞价曲线 / 逐笔 / W14 为当日窗口源，隔日被覆盖，v1 起 15:30 归档",
            "股票池为当前在市 A 股，存在幸存者偏差；价格未复权",
            "死源缓存 mood_qvix.csv / fear_greed_qvix_*.csv 为孤本，禁删禁隔离",
        ],
        "method": "所有序列在 as_of 处截断；分位统一 core.pct_rank；缺口显示「—」不插值；"
                  "降级显式标注，不静默回退到当前值。fresh 按各自允许滞后的交易观测点判定，"
                  "missing 与 stale 分开计数。",
        "disclaimer": "本页是派生复盘产物，可由构建链重建；data/ 不入库。",
    }
