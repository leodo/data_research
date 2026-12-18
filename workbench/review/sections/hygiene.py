# -*- coding: utf-8 -*-
"""失真日与口径标注：每天自动列出「今天哪几张卡不能按常规读」。

区分两类条目：
* ``hit``   = 今日**动态命中**的读法约束（普涨日 TRIN 失效等）；
* ``always`` = 长期适用的数据边界（曲面历史不足、L2 止于某日等），
  它们每天都成立，不该混进「今日命中数」里把数字灌水。
"""
from __future__ import annotations

from workbench.review import analytics as A

TITLE = "失真与降级标注"


def _last(ctx, key):
    s = ctx.get(key)
    return A.last(s)[0] if not s.empty else None


def build(ctx) -> dict:
    rows = []

    adv = _last(ctx, "adv_share")
    trin = _last(ctx, "trin")
    hit = adv is not None and (adv > 80 or adv < 20)
    rows.append({
        "name": "TRIN 双向机械失真", "level": "warn" if hit else "ok", "hit": bool(hit),
        "always": False,
        "detail": f"上涨家数占比 {A.fnum(adv, 1)}%，TRIN {A.fnum(trin, 3)}",
        "action": "普涨/普跌日家数比失去上界，TRIN 该日不计入有效维度"
                  if hit else "可按常规读，仍需结合家数占比",
    })

    osc, net = _last(ctx, "mcc_osc"), _last(ctx, "net_pct")
    diverge = osc is not None and net is not None and ((osc > 0 and net < -30) or (osc < 0 and net > 30))
    rows.append({
        "name": "McClellan 动能 vs 当日净广度背离", "level": "warn" if diverge else "ok",
        "hit": bool(diverge), "always": False,
        "detail": f"摆动值 {A.fnum(osc, 2)}pp、当日净广度 {A.fnum(net, 1)}pp",
        "action": "摆动值是 EMA19−EMA39 动能差，单日普跌会被 EMA 摊薄，"
                  "两者背离是正常现象，不可当底部信号" if diverge else "两者方向一致",
    })

    stale = [x for x in ctx.lineage if not x.get("fresh") and not x.get("missing")]
    missing = [x for x in ctx.lineage if x.get("missing")]
    rows.append({
        "name": "T+1 / 周频 / 月频源滞后", "level": "warn" if stale else "ok",
        "hit": bool(stale), "always": False,
        "detail": f"{len(stale)} 条序列截止日落后于复盘日；{len(missing)} 条本次缺失",
        "action": "每个数字标自己的截止日，绝不做当日归因；缺口显示「—」不插值",
    })

    q_asof = next((x.get("as_of") for x in ctx.lineage if x["key"] == "qvix_300etf"), None)
    qvix_old = bool(q_asof and q_asof < ctx.date)
    rows.append({
        "name": "死源缓存 QVIX", "level": "info" if qvix_old else "ok", "hit": qvix_old,
        "always": False,
        "detail": f"mood_qvix.csv 截止 {q_asof or '—'}（optbbs 不可达，孤本禁删）",
        "action": "恐贪链已优先自建 IV，本序列只作历史对照，不参与当日结论",
    })

    eod_days = sorted({x["date"] for x in (ctx.raw.get("_eod_pcr") or []) if x.get("date")})
    first = eod_days[0] if eod_days else "尚无归档"
    rows.append({
        "name": "期权逐合约曲面历史不足", "level": "warn", "hit": True, "always": True,
        "detail": f"cache/eod 仅 {len(eod_days)} 个交易日（{first} 起）；"
                  "常驻边界，计入 n_always、不计入今日命中数",
        "action": "IV 期限结构 / 25Δ skew / moneyness 分档只能逐日累积，不可回填；"
                  "注意「CFFEX PCR 可回填 2019-12 起」说的是 PCR 序列而非曲面",
    })

    rows.append({
        "name": "PCR 绝对值不可跨标的比", "level": "info", "hit": False, "always": True,
        "detail": "ETF 期权 / IO / MO 是三个不同标的池、同一算法",
        "action": "只比各自 PIT 分位，不比绝对数值；赔率方向只对 ETF 综合 PCR 有审计依据",
    })
    rows.append({
        "name": "隔夜/日内收益分解未接入", "level": "info", "hit": False, "always": True,
        "detail": "index_px 与逐股缓存只有 close，没有 open",
        "action": "列为 v1；要做必须按 AGENTS.md 走完新序列准入六步，不用 research 探索缓存顶替生产源",
    })
    rows.append({
        "name": "L2 全档（十档+逐笔）止于 2026-11-06", "level": "info",
        "hit": False, "always": True,
        "detail": "项目记录：43 个交易日 303.9GB，补不上今天",
        "action": "只可用于规则级历史标定，不做每日复盘源",
    })

    return {
        "title": TITLE, "rows": rows,
        # 「今日命中」只看动态规则：常驻边界（always=True）每天都成立，不能计入；
        # info 级动态命中（如死源缓存 QVIX 当日落后）仍算命中，不能用 level 过滤。
        "n_hit": sum(1 for r in rows if r["hit"] and not r["always"]),
        "n_always": sum(1 for r in rows if r["always"]),
        "stale": [{"key": x["key"], "name": x["name"], "as_of": x["as_of"],
                   "lag_days": x["lag_days"], "lag_obs": x.get("lag_obs")} for x in stale],
        "missing": [x["key"] for x in missing],
        "method": "规则表逐条判定；命中只标「读法要改」，不删数据、不插值。"
                  "n_hit 只数今日动态命中的读法约束，长期边界单列 n_always。",
    }
