# -*- coding: utf-8 -*-
"""关系模式库：把「两个指标同时怎样」翻译成一句人话。

设计约束
--------
1. **只描述关系，不预测方向**。模式输出的是「这两件事同时成立了」，
   后续含义一律交给 narrative 的判定闸门（n/时期/单调/极值）。
2. **每条模式必须有可证伪的触发条件**（数值比较），不允许「感觉偏强」。
3. **话里必须带数**：模板占位符只能填真实统计量，禁止形容词堆砌。
4. 新增模式 = 加一条 Pattern；`hidden` 用于已知失效时静默下线。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class Pattern:
    key: str
    title: str            # 一句话标题（页面小标题）
    priority: int         # 越小越靠前，进「今日三段话」
    when: Callable[[dict], bool]
    say: Callable[[dict], str]
    why: str = ""         # 为什么这条关系值得看（人工注释，不渲染）


def _ok(ctx: dict, *keys) -> bool:
    return all(ctx["last"].get(k) is not None and ctx["pct"].get(k) is not None for k in keys)


PATTERNS: tuple[Pattern, ...] = (
    Pattern(
        key="breadth_vs_trend",
        title="涨得广，但没涨出趋势",
        priority=10,
        when=lambda c: _ok(c, "adv_share", "pct_above_ma200")
        and c["last"]["adv_share"] >= 85 and c["pct"]["pct_above_ma200"] <= 30,
        say=lambda c: (
            f"今天 {c['last']['adv_share']:.1f}% 的股票在涨，但只有 "
            f"{c['last']['pct_above_ma200']:.1f}% 还站在 200 日线上"
            f"（历史 {c['pct']['pct_above_ma200']:.0f}% 分位）。"
            "涨的是跌得够深的股票，不是走得更强的股票。"
        ),
        why="广度与趋势背离是超跌反弹的典型指纹，与「趋势修复」是两种行情",
    ),
    Pattern(
        key="price_up_volume_down",
        title="涨得很广，但没人加钱",
        priority=20,
        when=lambda c: _ok(c, "adv_share") and c["last"]["adv_share"] >= 85
        and c.get("vr") is not None and c["vr"] < 1.0,
        say=lambda c: (
            f"全市场成交额 {c.get('amt_yi', 0) / 1e4:.2f} 万亿，近一年只有 "
            f"{c.get('amt_pct_year', 0):.0f}% 的交易日比这更少；"
            f"相对前 20 天是 {c['vr']:.2f} 倍。"
            f"可上涨家数占比有 {c['last']['adv_share']:.1f}%——价格在扩散，资金没有跟着扩散。"
        ),
        why="量价背离本身不是方向信号，它说的是「这轮上涨的燃料来自存量」",
    ),
    Pattern(
        key="trin_mechanical",
        title="TRIN 高得吓人，但它是算术结果",
        priority=30,
        when=lambda c: _ok(c, "trin_vol", "adv_share")
        and c["last"]["trin_vol"] > 2 and c["last"]["adv_share"] > 85,
        say=lambda c: (
            f"TRIN 冲到 {c['last']['trin_vol']:.2f}，看着像恐慌，其实是普涨日的算术结果——"
            f"涨的股票太多（{c['last']['adv_share']:.0f}%），单只上涨股分到的成交量被摊薄了。"
            "这个数在普涨日里不代表抛压。"
        ),
        why="A 股 TRIN 的家数比在极端单边日失去上界，必须与上涨占比一起读",
    ),
    Pattern(
        key="trin_zz1000",
        title="TRIN 对中证1000的含义",
        priority=35,
        when=lambda c: bool(c.get("trin_zz")),
        say=lambda c: c["trin_zz"],
        why="TRIN 按家数统计，主体是中小市值股票；用中证1000 而非沪深300 作前瞻标尺，"
             "条件表见 narrative._trin_zz_line（优先级互斥，命中第一条即给结论）",
    ),
    Pattern(
        key="concentration_loosening",
        title="钱变散了",
        priority=40,
        when=lambda c: c.get("top5_chg") is not None and c.get("effn_chg") is not None
        and c["top5_chg"] < 0 and c["effn_chg"] > 0,
        say=lambda c: (
            f"成交额最大的 5% 股票占了全市场 {c['last']['top5_ratio']:.1f}%，"
            f"比 20 日均值低 {-c['top5_chg']:.1f} 个百分点；"
            f"按集中度折算相当于有 {c['last']['effective_n']:.0f} 只股票在均分成交量。"
            "抱团在松，但绝对水平仍是历史 "
            f"{c['pct']['top5_ratio']:.0f}% 分位，松得很温和。"
        ),
        why="集中度下降 + 有效只数上升 = 资金从少数票往外溢，但不是撤退",
    ),
    Pattern(
        key="breadth_money_divergence",
        title="票的广度和钱的广度差得多了",
        priority=45,
        when=lambda c: _ok(c, "adv_minus_vol", "adv_share", "up_vol_share")
        and abs(c["last"]["adv_minus_vol"]) >= 5,
        say=lambda c: (
            f"上涨家数占比 {c['last']['adv_share']:.1f}%，上涨股成交额占比 "
            f"{c['last']['up_vol_share']:.1f}%，差 {c['last']['adv_minus_vol']:+.1f} 个百分点"
            f"（该差值历史 {c['pct']['adv_minus_vol']:.0f}% 分位）。"
            + ("票比钱广：涨的股票多、钱没跟上，扩散靠存量。"
               if c["last"]["adv_minus_vol"] > 0
               else "钱比票广：少数大票吸走成交额，指数与个股不同步。")),
        why="|差|≥5pp 是结构失衡阈值（narrative.HOW 口径）；正值=普涨无量，负值=权重扛指数",
    ),
    Pattern(
        key="cheap_vs_euphoria",
        title="便宜和亢奋在同一张盘面上",
        priority=50,
        when=lambda c: _ok(c, "below_net_ratio", "adv_share")
        and c["pct"]["below_net_ratio"] >= 90 and c["last"]["adv_share"] >= 90,
        say=lambda c: (
            f"每 {1 / (c['last']['below_net_ratio'] / 100):.0f} 家公司就有 1 家市值低于净资产"
            f"（破净率 {c['last']['below_net_ratio']:.2f}%，历史 {c['pct']['below_net_ratio']:.0f}% 分位），"
            f"同一天却有 {c['last']['adv_share']:.0f}% 的股票在涨。"
            "估值在极冷的一端，情绪在极热的一端。"
        ),
        why="破净率是慢变量、广度是快变量，两者同时极端说明这是一次「估值修复」而非「估值重估」",
    ),
    Pattern(
        key="cheap_vs_weak_trend",
        title="便宜和趋势修复是两件事",
        priority=55,
        when=lambda c: _ok(c, "below_net_ratio", "pct_above_ma200")
        and c["pct"]["below_net_ratio"] >= 80 and c["pct"]["pct_above_ma200"] <= 30,
        say=lambda c: (
            f"破净率 {c['last']['below_net_ratio']:.2f}%（历史 {c['pct']['below_net_ratio']:.0f}% 分位）"
            f"说明估值在极冷一端；但只有 {c['last']['pct_above_ma200']:.1f}% 的股票还在年线上"
            f"（历史 {c['pct']['pct_above_ma200']:.0f}% 分位）。"
            "便宜是慢变量的赔率锚，趋势是快变量的结构锚——两者同向偏冷说明磨底区间，"
            "不说明反转。"
        ),
        why="破净率（赔率锚）与年线宽度（趋势锚）同读：估值极冷+趋势未修复=磨底结构，区别于反转确认",
    ),
    Pattern(
        key="leverage_sticky",
        title="杠杆没走",
        priority=60,
        when=lambda c: _ok(c, "margin_bal") and c["pct"]["margin_bal"] >= 90
        and c.get("hs_below_ma60") is True,
        say=lambda c: (
            f"两融余额 {c['last']['margin_bal'] / 1e4:.2f} 万亿，仍在历史 "
            f"{c['pct']['margin_bal']:.0f}% 分位；指数却还在 60 日线下方。"
            "杠杆没退，说明这轮调整还没走到「被迫去杠杆」那一步。"
        ),
        why="两融高位 + 指数走弱 = 调整偏温和；两融快速下降才是风险释放",
    ),
    Pattern(
        key="deleveraging_vs_cheap",
        title="杠杆在退，估值已很冷",
        priority=65,
        when=lambda c: _ok(c, "margin_g60", "below_net_ratio")
        and c["last"]["margin_g60"] <= -10 and c["pct"]["below_net_ratio"] >= 70,
        say=lambda c: (
            f"两融余额 60 日增速 {c['last']['margin_g60']:+.1f}%，处于快速下行区间；"
            f"同期破净率 {c['last']['below_net_ratio']:.2f}%、历史 "
            f"{c['pct']['below_net_ratio']:.0f}% 分位。"
            "杠杆在退、估值在极冷一端：历史上快速去杠杆多出现在下跌中后段，"
            "但破净率高位说明悲观已定价了不少。"
        ),
        why="两融 60 日增速 ≤-10% 是被动去杠杆特征（mood.js 事实卡口径）；"
            "与破净率同读区分「下跌加速」与「磨底」",
    ),
)


def detect(ctx: dict) -> list[dict]:
    """按优先级返回命中的模式；单条算不出来会记进 ctx['_pattern_errors']，不静默吞掉。"""
    out = []
    errs = ctx.setdefault("_pattern_errors", [])
    for p in sorted(PATTERNS, key=lambda x: x.priority):
        try:
            if p.when(ctx):
                out.append({"key": p.key, "title": p.title, "text": p.say(ctx),
                            "priority": p.priority})
        except Exception as exc:  # noqa: BLE001 - 单条模式算不出来不应影响其余
            errs.append(f"{p.key}: {type(exc).__name__}: {exc}")
            continue
    return out
