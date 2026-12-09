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
        "margin_bal": 15000.0,
    })
    fx["pct"].update({
        "pct_above_ma200": 10.0, "below_net_ratio": 95.0,
        "top5_ratio": 80.0, "margin_bal": 95.0,
    })
    fx.update({"vr": 0.8, "amt_yi": 8000.0, "amt_pct_year": 10.0,
               "top5_chg": -1.0, "effn_chg": 1.0, "hs_below_ma60": True})
    rep_fx = N.build_report(extra=fx)

    s.check("有日期", bool(re.match(r"# \d{4}-\d{2}-\d{2}", text)), text[:20])
    s.check("卡片 ≥10 条", len(rep["cards"]) >= 10, str(len(rep["cards"])))
    s.check("命中 ≥3 条关系模式（确定性 fixture）", len(rep_fx["patterns"]) >= 3,
            str(len(rep_fx["patterns"])))
    s.check("有合成结论（确定性 fixture）", bool(rep_fx["summary"]), rep_fx["summary"])
    s.check("live 无模式时 summary 为空", bool(rep["patterns"]) or not rep["summary"],
            f'{len(rep["patterns"])}/{rep["summary"]!r}')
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
