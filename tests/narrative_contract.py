# -*- coding: utf-8 -*-
"""叙事引擎契约：只读、无预测词、判定标签白名单、样本不足必降级。

运行：python -m tests.narrative_contract
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from tests._harness import Suite
from workbench.review import narrative as N
from workbench.review import patterns as P

ROOT = Path(__file__).resolve().parents[1]
SRC = (ROOT / "workbench/review/narrative.py").read_text(encoding="utf-8")

# 这些词一旦出现在结论里，就等于把“历史分布”偷换成“未来判断”
BANNED = ("必然", "一定", "将会", "看多", "看空", "目标价", "建议买入", "建议卖出")
VERDICTS = {"样本不足", "时期依赖", "与常态无异", "有历史差异", "水平含趋势"}


def main() -> int:
    s = Suite("narrative contract")

    # 0/6 插件层研究背景行：纯函数助手（research_line/attach_research），
    # 无数据机器（CI）也能跑；1/6 起才需要真实序列。
    s.section("0/6 研究背景行（插件助手，无需数据）")
    from workbench.review.sections import narrative as SN
    fx_item = {
        "key": "pct_above_ma200", "status": "testable", "mde_pp": 3.25, "balance": 0.98,
        "conditional": {"entries": [{
            "l0_key": "breadth_ma200", "a2_tier": None,
            "d2_cells": [{"state": "高波动(RV20分位>=70)", "horizon": 60,
                          "edge_pp": -28.5, "q_cond": 0.0}],
            "d8": [{"target": "zz500", "sig": True}, {"target": "zz1000", "sig": True},
                   {"target": "cyb", "sig": False}],
        }]},
    }
    line = SN.research_line(fx_item)
    s.check("研究背景行：状态+D2+D8（只列 sig=true）",
            "可检验性=可检验" in line and "D2 存活格" in line
            and "zz500/zz1000" in line and "cyb" not in line, line)
    s.check("研究背景行：含降级纪律措辞",
            "未验证 ≠ 反向" in line and "样本内" in line, line)
    lp = SN.research_line({"status": "low_power", "mde_pp": 9.9,
                           "conditional": {"entries": [
                               {"a2_tier": "primary", "a2_cell": "低波动",
                                "a2_horizon": 60, "a2_sign": -1}]}})
    s.check("研究背景行：A2 层级与无 balance 的 MDE 段",
            "A2 预登记 PRIMARY" in lp and "功效不足" in lp
            and "（20日 MDE 9.90pp）" in lp, lp)
    s.check("研究背景行：无条目 → 空串",
            SN.research_line(None) == "" and SN.research_line({}) == "")
    s.check("研究背景行不含预测词", not [w for w in BANNED if w in line], line)
    cards = [{"key": "pct_above_ma200"}, {"key": "adv_share"}, {"key": "nope"}]
    rc = {"by_key": {"pct_above_ma200": fx_item,
                     "adv_share": {"status": "unbalanced", "mde_pp": 3.6, "balance": 0.61}},
          "aliases": {"breadth_ma200": "pct_above_ma200"}}
    note = SN.attach_research(cards, rc)
    s.check("attach_research：挂 2 线、1 条件格、note 计数一致",
            "research" in cards[0] and "research" in cards[1]
            and "research" not in cards[2]
            and "3 张叙事卡中 2 张有研究校验条目" in note
            and "1 张含条件格校验" in note, str((cards, note)))
    bare = [{"key": "x"}]
    s.check("attach_research：空 rc → 不挂线、空注",
            SN.attach_research(bare, {}) == "" and "research" not in bare[0])

    # 这个契约要用真实序列生成叙事（mood_hs300.csv 等）；CI 的零网络作业没有 data/，
    # 显式跳过并不伪装通过——本地/生产机照常全跑。
    if not (ROOT / "data" / "mood_hs300.csv").exists():
        print("  SKIP  无本地 data/mood_hs300.csv，跳过叙事契约（仅在有数据的机器跑）")
        return s.finish()

    s.section("1/6 只读：不写数据、不发请求")
    for bad in ("to_csv", "to_json", "requests", "urlopen", "akshare"):
        s.check(f"源码不含 {bad}", bad not in SRC)

    s.section("2/6 生成")
    rep = N.build_report()
    text = N.render_md(rep)
    # 关系模式不能依赖"今天恰好命中"：用确定性 ctx 验证模式库能触发 + 能合成；
    # live 报告只验证安静日不崩、无模式时 summary 为空。
    series, _ = N.load_all()
    base = N.build_ctx(series)
    fx = {"last": dict(base["last"]), "pct": dict(base["pct"])}
    fx["last"].update({
        "adv_share": 90.0, "pct_above_ma200": 20.0, "trin_vol": 2.5,
        "below_net_ratio": 6.0, "top5_ratio": 30.0, "effective_n": 800.0,
        "margin_bal": 15000.0, "margin_g60": -12.0,
        "adv_minus_vol": 6.5, "up_vol_share": 83.5,
    })
    fx["pct"].update({
        "pct_above_ma200": 10.0, "below_net_ratio": 95.0,
        "top5_ratio": 80.0, "margin_bal": 95.0, "adv_minus_vol": 80.0,
    })
    fx.update({"vr": 0.8, "amt_yi": 8000.0, "amt_pct_year": 10.0,
               "top5_chg": -1.0, "effn_chg": 1.0, "hs_below_ma60": True})
    rep_fx = N.build_report(extra=fx)

    s.check("有日期", bool(re.match(r"# \d{4}-\d{2}-\d{2}", text)), text[:20])
    s.check("卡片 ≥10 条", len(rep["cards"]) >= 10, str(len(rep["cards"])))
    s.check("命中 ≥8 条关系模式（确定性 fixture，模式库 9 条）", len(rep_fx["patterns"]) >= 8,
            str([p["key"] for p in rep_fx["patterns"]]))
    s.check("有合成结论（确定性 fixture）", bool(rep_fx["summary"]), rep_fx["summary"])
    s.check("live 无模式时 summary 为空", bool(rep["patterns"]) or not rep["summary"],
            f'{len(rep["patterns"])}/{rep["summary"]!r}')
    # 2026-12-13 丰富化：每日导读（安静日也有内容）与卡片走势/分位变化字段
    dg = rep["digest"]
    s.check("导读 changes/caveats 非空", bool(dg["changes"]) and bool(dg["caveats"]), str(dg))
    s.check("导读含真实变动/档位/安静日措辞",
            any(("分位" in t) or ("档位" in t) or ("安静日" in t) for t in dg["changes"]),
            str(dg["changes"]))
    # 2026-12-18 语义表全覆盖门禁：进变动榜的卡必须有语义条目，漏表=治理缺口
    eligible = [c.key for c in rep["cards"] if c.verdict != "水平含趋势"]
    missing_sem = [k for k in eligible if k not in N.DIGEST_SEMANTICS]
    s.check("语义表覆盖全部变动榜卡", not missing_sem, str(missing_sem))
    # 2026-12-25 轮换槽碰撞修复：轮换槽 = (dayofyear + crc32(key)%97) % 3。旧硬编码
    # as_of=2026-12-18（dayofyear 352）与 live 复盘日 12-24（358）相差 6 天、6%3=0 →
    # 同槽同句 → 恒等误报红。改为 live 日 +1/+2/+3 逐个试：连续三天覆盖 mod 3 全部余数，
    # 必有一个与 dg 实际槽位不同（无论 dg 用 seed 0 还是 live dayofyear），轮换必变槽。
    _m_live = re.search(r"^# (\d{4}-\d{2}-\d{2})", text, re.M)
    dg2 = None
    for _delta in (1, 2, 3):
        _cand = ((pd.Timestamp(_m_live.group(1)) + pd.Timedelta(days=_delta)).strftime("%Y-%m-%d")
                 if _m_live else f"2026-12-{17 + _delta}")
        _try = N.build_digest(rep["cards"], as_of=_cand)
        if _try["changes"][:1] and _try["changes"][0] != dg["changes"][0]:
            dg2 = _try
            break
    if dg2 is None:
        dg2 = N.build_digest(rep["cards"], as_of="2026-12-18")
    s.check("句式轮换随日期变化", dg2["changes"][:1] and dg2["changes"][0] != dg["changes"][0],
            f'{dg["changes"][:1]} vs {dg2["changes"][0][:1]}')
    d_live = [N.card_to_dict(c) for c in rep["cards"]]
    s.check("卡片含走势数据（spark≥2 点）",
            all(len(d.get("spark") or []) >= 2 for d in d_live),
            str([len(d.get("spark") or []) for d in d_live]))
    s.check("非趋势卡含分位日度变化", any(d.get("pct_chg") is not None for d in d_live),
            str([d.get("pct_chg") for d in d_live]))
    d0 = N.card_to_dict(rep["cards"][0])
    s.check("卡片含「怎么看」", len(d0["how"]) >= 1, str(len(d0["how"])))
    s.check("卡片含历史区间", set(d0["scale"]) == {"p10", "p50", "p90", "raw"}, str(d0["scale"]))
    s.check("每条序列都写了怎么看", all(N.HOW.get(k) for k in N.SERIES), str(
        [k for k in N.SERIES if not N.HOW.get(k)]))

    s.section("3/6 判定与措辞")
    s.check("判定标签都在白名单", all(c.verdict in VERDICTS for c in rep["cards"]),
            str({c.verdict for c in rep["cards"]}))
    s.check("每张卡都有收尾句", all(c.closing for c in rep["cards"]))
    s.check("每张卡都有口径说明", all(N.PLAIN.get(c.key) for c in rep["cards"]))
    hit = [w for w in BANNED if w in text]
    s.check("结论不含预测词", not hit, str(hit))
    s.check("三件事 ≤3 段", len(rep["patterns"][:3]) <= 3)

    s.section("4/6 样本不足必须降级")
    idx = pd.date_range("2020-01-01", periods=301, freq="D")
    spike = pd.Series([1.0] * 300 + [10.0], index=idx, dtype=float)  # 最高档只有 1 天
    fwds = {h: pd.Series(0.01, index=idx) for h in N.HORIZONS}
    card = N.build_card("nh_nl", spike, fwds, idx[-1])
    s.check("小样本卡判定为样本不足", card is not None and card.verdict == "样本不足",
            card.verdict if card else "None")

    s.section("5/6 趋势守卫与稳定性")
    trend = pd.Series(range(400), index=pd.date_range("2019-01-01", periods=400, freq="D"),
                      dtype=float)
    tfw = {h: pd.Series(0.01, index=trend.index) for h in N.HORIZONS}
    tcard = N.build_card("margin_bal", trend, tfw, trend.index[-1])
    s.check("单调上行序列被判为水平含趋势", tcard is not None and tcard.verdict == "水平含趋势",
            tcard.verdict if tcard else "None")
    s.check("两次生成逐字节一致", N.render_md(N.build_report()) == text)

    s.section("6/6 模式库可空转")
    empty = {"last": {}, "pct": {}}
    s.check("空语境不误报", P.detect(empty) == [])
    s.check("模式均带 why 说明", all(p.why for p in P.PATTERNS))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
