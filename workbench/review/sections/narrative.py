# -*- coding: utf-8 -*-
"""叙事复盘章节：把 narrative 引擎的输出接进 review_data.json。

只读已落盘序列（经 narrative.load_all 在 ctx.as_of 处截断），零网络、零新序列。
前端渲染见 web/review.js 的 rvNarrative()。

研究背景行（2026-12-11）：把 research_cards 压成一句「研究背景」附在卡片结论
（c.research）与章级 research_note 上；narrative 引擎的判定逻辑（verdict/
closing）完全不动，研究背景只是并列的可读性上下文；research_cards 缺失 →
无线无注（优雅降级）。助手 research_line/attach_research 为纯函数，
tests.narrative_contract 的「0/6」段在无数据机器上也能测。
"""
from __future__ import annotations

from workbench.review import narrative as N

TITLE = "叙事复盘"

STATUS_LABEL = {"testable": "可检验", "unbalanced": "尾部失衡",
                "low_power": "功效不足", "no_data": "无数据"}


def research_line(item: dict | None) -> str:
    """把 research_cards 单行压成叙事卡结论用的研究背景一句；无条目返回 ""。

    只陈述只读体检状态（可检验性/MDE/平衡 + A2 预登记 + D2 存活格 + D8 可复现），
    不产方向判定；未验证 ≠ 反向。

    一个 canonical 行可能挂多条 l0 序列（rp 与 erp_attrib 同映射 erp），故按
    l0_key 归组、逐条单独计数并标注来源序列名，避免两条内容相同的 entry 被
    原样打印两遍（2026-12-12 拆单卡口径）。
    """
    if not item:
        return ""
    parts = []
    st = STATUS_LABEL.get(item.get("status") or "", "无数据")
    seg = f"可检验性={st}"
    mde, bal = item.get("mde_pp"), item.get("balance")
    if mde is not None:
        seg += f"（20日 MDE {mde:.2f}pp"
        seg += f"，尾部平衡 {bal:.2f}）" if bal is not None else "）"
    parts.append(seg)
    entries = (item.get("conditional") or {}).get("entries") or []
    n_entries = len(entries)
    # C3 概率校准（2026-12-12）：候选格概率系统性高估，写进研究背景行。
    calib = (item.get("conditional") or {}).get("calibration") or {}
    if calib.get("overestimate_pp") is not None:
        parts.append(f"概率校准：历史候选格预测均值 {calib.get('mean_pred_before')}"
                     f" vs 实际 {calib.get('mean_actual')}，系统性高估 "
                     f"{float(calib['overestimate_pp']):.1f}pp（brier "
                     f"{calib.get('brier_before')}→{calib.get('brier_after')}；"
                     f"样本内校准，非泛化证据）")
    for e in entries:
        bits = []
        if e.get("a2_tier"):
            bits.append(f"A2 预登记 {str(e['a2_tier']).upper()}"
                        f"（{e.get('a2_cell') or ''}，h{e.get('a2_horizon')}，"
                        f"sign {e.get('a2_sign')}）")
        for cell in e.get("d2_cells") or []:
            seg = (f"D2 存活格 {cell.get('state')} h{cell.get('horizon')} "
                   f"{cell.get('edge_pp'):+.1f}pp（q={cell.get('q_cond'):.3f}，样本内）")
            # C1 参数稳健性（2026-12-12）：缺 robustness.json 时无此字段，
            # 此时不加后缀（降级）；有则标明该格是否只在特定参数下成立。
            if cell.get("robust") is not None:
                seg += (f"；参数稳健性 {float(cell['robust']):.2f}"
                        f"（{cell.get('robust_verdict') or ''}）")
            # M2 体制分层（2026-12-12）：缺 regime.json 时无此字段，
            # 此时不加后缀（降级）；有则标明该格是否只在某一体制下成立。
            # 实测 320 格里只有 22.2% 在趋势/震荡两体制下同样成立，
            # 35 格是真反转（两侧同号检验都强但符号相反）。
            if cell.get("regime_category"):
                seg += f"；适用体制：{cell['regime_category']}"
                if cell.get("regime_diff_pp") is not None:
                    seg += (f"（两体制 edge 差 "
                            f"{float(cell['regime_diff_pp']):.1f}pp）")
            bits.append(seg)
        d8 = [x.get("target") for x in e.get("d8") or [] if x.get("sig")]
        if d8:
            bits.append("D8 可复现 " + "/".join(str(x) for x in d8 if x))
        if not bits:
            continue
        # 多条 entry 时标明来自哪条 l0 序列，单条时不加噪音。
        if n_entries > 1 and e.get("l0_key"):
            bits.insert(0, f"[{e['l0_key']}]")
        parts.append("；".join(bits))
    return "研究背景（只读体检，未验证 ≠ 反向）：" + "。".join(parts) + "。"


def attach_research(cards: list[dict], rc: dict) -> str:
    """给叙事卡挂研究背景行（原地写 c["research"]），返回章级 research_note。

    rc 为空（research_cards 缺失/降级）→ 不挂线、note 为 ""。
    """
    by = (rc or {}).get("by_key") or {}
    al = (rc or {}).get("aliases") or {}
    n_hit = n_cond = 0
    for c in cards or []:
        key = c.get("key")
        item = by.get(al.get(key, key)) if key else None
        line = research_line(item)
        if line:
            c["research"] = line
            n_hit += 1
            if item.get("conditional"):
                n_cond += 1
    if not n_hit:
        return ""
    return (f"研究背景：本期 {len(cards)} 张叙事卡中 {n_hit} 张有研究校验条目"
            f"（{n_cond} 张含条件格校验：A2 预登记层级 / D2 存活格 / D8 可复现性，"
            "均为样本内体检，0 verified）；条件格滚动轨迹与 A2 协议状态见"
            "「条件格轨迹」章。未验证 ≠ 反向。")


def build(ctx) -> dict:
    try:
        rep = N.build_report(as_of=ctx.as_of)
    except Exception as exc:  # noqa: BLE001 - 失败要显式降级，由编排层记录
        ctx.note_error("narrative", exc)
        return {"market": "", "lead": [], "summary": "", "cards": [],
                "n_cards": 0, "research_note": "", "digest": {"changes": [], "caveats": []},
                "degraded": f"{type(exc).__name__}: {exc}"}

    cards = [N.card_to_dict(c) for c in rep["cards"]]
    # v3：不再输出 10 行摘要表——它与 10 张卡逐项同名同值，页面只渲染卡片。
    research_note = attach_research(cards, ctx.payload("research_cards") or {})
    return {
        "title": TITLE,
        "market": rep["market"],
        "lead": rep["patterns"][:3],
        "summary": rep["summary"],
        "cards": cards,
        "n_cards": len(cards),
        "as_of": rep["as_of"],
        "research_note": research_note,
        "digest": rep.get("digest") or {"changes": [], "caveats": []},
    }
