# -*- coding: utf-8 -*-
"""叙事引擎 P1：把核心指标变成「一句话结论 + 三个锚 + 判定」。

设计原则
--------
1. **不用 AI**：每句话由模板 + 真实统计量填充，模板里没有形容词，只有比较。
2. **三个锚**：自身历史分位、历史中位（当前是它的几倍）、同类位置的 20 日前瞻分布。
3. **判定先于措辞**：判的是「这一档的前瞻分布是否与常态不同」，不是「有没有单调性」。
   - 样本不足：n<20
   - 时期依赖：2017 年后不再成立
   - 与常态无异：与全样本基准差在 1.5 个标准误以内 -> 只说明位置，不说明接下来
   - 有历史差异：差值显著且跨时期一致
4. **只读**：零网络、零写产物；CLI 只打印 markdown。

用法：
    python -m workbench.review.narrative
    python -m workbench.review.narrative --out report.md
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.review import patterns as P

BENCH = "hs300"

SERIES: dict[str, dict] = {
    "adv_share": dict(file="mood_arms.csv", col="adv_share", name="上涨家数占比", kind="pct"),
    "pct_above_ma200": dict(file="mood_breadth.csv", col="pct_above_ma200",
                            name="趋势宽度（年线/季线）", kind="pct"),
    "nh_nl": dict(file="mood_breadth_extra.csv", col="nh_nl", name="新高新低差", kind="diff"),
    "below_net_ratio": dict(file="mood_below_net.csv", col="below_net_ratio",
                            name="破净率", kind="pct"),
    "top5_ratio": dict(file="mood_crowding.csv", col="top5_ratio",
                       name="抱团度（前5%成交额占比）", kind="pct"),
    "trin_vol": dict(file="mood_arms.csv", col="trin_vol", name="阿姆氏 TRIN", kind="ratio"),
    "margin_bal": dict(file="mood_margin.csv", col="margin_bal", name="两融余额", kind="yi"),
    "margin_g60": dict(file="", col="", name="两融60日增速", kind="pct"),
    "adv_minus_vol": dict(file="", col="", name="票的广度 vs 钱的广度", kind="pp"),
    "dec_volx": dict(file="mood_arms.csv", col="dec_volx", name="下跌股放量倍数", kind="x"),
}

# 只作为组合卡的上下文读取，不单独出卡（避免同一结论说两遍）
CONTEXT = {
    "pct_above_ma60": dict(file="mood_breadth.csv", col="pct_above_ma60"),
    "up_vol_share": dict(file="mood_arms.csv", col="up_vol_share"),
    "trin10": dict(file="mood_arms.csv", col="trin10"),
    "up_volx": dict(file="mood_arms.csv", col="up_volx"),
    "effective_n": dict(file="mood_crowding.csv", col="effective_n"),
}

# 每条指标的大白话定义：卡片标题下的小字，让不懂口径的人也能看懂
PLAIN = {
    "adv_share": "今天有多少比例的股票收盘价高于昨天",
    "adv_minus_vol": "涨的股票多，还是流向上涨股的钱多；差值为正表示票比钱广",
    "pct_above_ma200": "有多少股票还在年线上方，代表中期趋势还剩多少",
    "pct_above_ma60": "有多少股票站上了季线（60 日线）",
    "nh_nl": "创一年新高的股票数，减去创新低的股票数",
    "below_net_ratio": "市值跌破净资产的公司占比，越高说明市场越悲观",
    "top5_ratio": "成交额最大的 5% 股票占了全市场多少；折算成「多少只在均分成交量」就是分散程度",
    "trin_vol": "上涨股和下跌股谁更放量：大于 1 表示平均每只下跌股的成交量更大",
    "margin_bal": "借钱买股票的资金总量，代表杠杆水平",
    "margin_g60": "两融余额过去 60 个交易日增加了多少，去掉长期上行趋势后的真实杠杆变化",
    "up_vol_share": "全市场成交量里，有多少流向了上涨的股票",
    "dec_volx": "下跌股的成交额，相对它们自己过去 20 天的常态放大了多少",
}

# 每条指标的「怎么看」：口径 / 正常范围 / 常见误读。人写的静态知识，运行时只查表。
HOW: dict[str, list[str]] = {
    "adv_share": [
        "一只股票一票，不看涨跌多少。A 股经验值：80% 以上算普涨、20% 以下算普跌，50% 附近是常态。",
        "它只数「多少只股票涨」，不数「涨了多少」，所以极端值很容易被小盘股带出来。",
    ],
    "adv_minus_vol": [
        "两张广度相减：上涨家数占比（票）减上涨股成交量占比（钱）。正值 = 涨的股票多、但钱没跟上；负值 = 少数大票扛着指数。",
        "A 股经验：|差值| 超过 5 个百分点就值得看一眼，超过 10 个百分点通常意味着结构失衡（普涨但无量，或指数涨但个股不涨）。",
        "它把「票的广度」和「钱的广度」压成一个数，比单看任何一边都更能说明涨得实不实。",
    ],
    "pct_above_ma200": [
        "年线是中期趋势的分水岭：站上的股票越多，越像趋势行情；越少，说明多数股票在下跌通道里。",
        "经验区间：低于 20% 是深度弱势区，60% 以上才算全面多头结构。A 股 2021 年后很少超过 60%。",
    ],
    "pct_above_ma60": [
        "季线比年线灵敏，反映最近三个月的趋势。它先于年线转向，适合看「修复有没有扩散」。",
    ],
    "nh_nl": [
        "创新高减创新低。正值扩大 = 上涨在扩散，负值扩大 = 下跌在扩散。",
        "它对指数位置不敏感，是少数能区分「指数涨但内部收缩」的指标。",
    ],
    "below_net_ratio": [
        "破净率高 = 市场愿意用低于净资产的价格卖公司，是系统性悲观的程度。",
        "它和历次大底高度重合，但不精确到时点——破净率可以在高位维持几个月。看赔率，不看时点。",
    ],
    "top5_ratio": [
        "成交额最大的 5% 股票占了全市场多少。高 = 抱团，低 = 分散。",
        "A 股近年常态在 40%~50%；超过 50% 说明资金高度集中在少数票上，结构脆弱。",
        "括号里的「有效只数」是把集中度折算成「多少只在均分成交量」——数值越大越分散，它比占比更平滑，适合看趋势。",
    ],
    "trin_vol": [
        "大于 1 = 平均每只下跌股的成交量更大（跌的在放量）；小于 1 = 涨的在放量。",
        "A 股特有的坑：齐涨齐跌会让家数比在极端日失真——普涨日 TRIN 会被机械抬高，那不代表恐慌。必须同时看上涨家数占比。",
        "对中证1000（TRIN 按家数统计、主体是中小市值）：TRIN10 持续 >=1.5 或单日 >=2 历史上偏强，"
        "中间带两侧放量倍数双双 <1 时 20 日偏弱；卡片正文给出今天命中条件的样本与概率。",
    ],
    "margin_bal": [
        "两融余额长期单向上行（A 股杠杆资金规模逐年增长），所以绝对水平的历史分位没有可比性。",
        "正确用法是看增速：60 日增速在 ±10% 以内算平稳，快速上行是加杠杆，快速下行是被动去杠杆。",
    ],
    "margin_g60": [
        "两融余额 60 个交易日的变化率，去掉了长期上行趋势，是杠杆的真实边际变化。",
        "A 股经验：单边快速下降超过 10% 往往伴随被动平仓，是下跌中后段的特征。",
    ],
    "up_vol_share": [
        "成交额里流向上涨股票的比例。它和上涨家数占比的差，就是「钱比票集中」还是「票比钱广」。",
        "差值大于 +5 个百分点：大市值/强势股吸走了成交额；小于 -5：普涨偏轻。",
    ],
    "dec_volx": [
        "下跌股的成交额，相对它们自己过去 20 天的常态放大了多少。1.0 = 持平。",
        "大于 1.2 = 下跌时有承接或出货（有量）；小于 0.9 = 缩量阴跌（没人接也没人砸）。",
        "它受广度影响：普涨日下跌组天然偏向高换手大票，必须和同广度的中位对照着看。",
    ],
}

BANDS = ((90, "极高"), (70, "偏高"), (30, "中性"), (10, "偏低"), (0, "极低"))
BAND_RANGE = {"极高": (90, 100.1), "偏高": (70, 90), "中性": (30, 70),
              "偏低": (10, 30), "极低": (-0.1, 10)}


def band_of(pct: float) -> str:
    for floor, name in BANDS:
        if pct >= floor:
            return name
    return "极低"


def _read(file: str, col: str) -> pd.Series:
    p = DATA / file
    if not p.exists():
        return pd.Series(dtype=float)
    d = pd.read_csv(p, parse_dates=["date"]).set_index("date")
    if col not in d.columns:
        return pd.Series(dtype=float)
    s = pd.to_numeric(d[col], errors="coerce").dropna()
    return s[~s.index.duplicated(keep="last")].sort_index()


def load_all() -> tuple[dict[str, pd.Series], dict[str, pd.Series]]:
    out = {}
    for k, v in SERIES.items():
        if v["file"]:
            out[k] = _read(v["file"], v["col"])
    for k, v in CONTEXT.items():
        out[k] = _read(v["file"], v["col"])
    if len(out.get("margin_bal", [])):
        out["margin_g60"] = (out["margin_bal"].pct_change(60) * 100).dropna()
    adv, vol = out.get("adv_share"), out.get("up_vol_share")
    if adv is not None and vol is not None and len(adv) and len(vol):
        joined = pd.concat([adv, vol], axis=1).dropna()
        if len(joined):
            out["adv_minus_vol"] = (joined.iloc[:, 0] - joined.iloc[:, 1]).dropna()
    total = _read("mood_crowding.csv", "total_amt_yi")
    out["vr"] = (total / total.shift(1).rolling(20, min_periods=20).mean()).dropna()
    out["amt"] = total
    return out, {"hs300": _read("mood_hs300.csv", "hs300")}


def _fmt(key: str, v: float) -> str:
    kind = SERIES[key]["kind"]
    if kind == "pct":
        return f"{v:.2f}%"
    if kind == "pp":
        return f"{v:+.1f} 个百分点"
    if kind == "count":
        return f"{v:,.0f} 只"
    if kind == "diff":
        return f"{v:+.0f} 只"
    if kind == "yi":
        return f"{v / 1e4:.2f} 万亿"
    if kind == "x":
        return f"{v:.2f} 倍"
    return f"{v:.2f}"


@dataclass
class Card:
    key: str
    name: str
    now: str
    pct: float
    band: str
    median: str
    ratio_txt: str
    last_same: str
    fwd_n: int
    fwd: dict
    verdict: str
    headline: str
    body: list[str] = field(default_factory=list)
    closing: str = ""
    lag: str = ""
    key_id: str = ""
    how: list[str] = field(default_factory=list)
    scale: dict = field(default_factory=dict)
    analogs: list[dict] = field(default_factory=list)
    chg: str = ""
    range_note: str = ""
    fwd_note: str = ""
    pct_chg: float | None = None
    band_prev: str = ""
    spark: list = field(default_factory=list)
    streak_ext: int = 0


HORIZONS = (5, 20, 60)


def _extreme_streak(pct_s: pd.Series, pct: float) -> int:
    """尾部连续停留在同一极端档（>=90 或 <=10）的交易日数；非极端档返回 0。"""
    if pct >= 90:
        mask = pct_s >= 90
    elif pct <= 10:
        mask = pct_s <= 10
    else:
        return 0
    n = 0
    for val in reversed(mask.tolist()):
        if not val:
            break
        n += 1
    return n


def _band_stats(pct: pd.Series, fwds: dict, band: str) -> dict:
    """同一分位档在 5/20/60 日三个窗口上的中位涨跌与下跌概率（小数口径）。"""
    lo, hi = BAND_RANGE[band]
    p = pct.reindex(fwds[20].index).dropna()
    out = {}
    for h, f in fwds.items():
        ff = f.reindex(p.index)
        same = ff[(p >= lo) & (p <= hi)].dropna()
        base = ff.dropna()
        out[h] = {
            "n": len(same),
            "med": float(same.median()) if len(same) >= 20 else None,
            "down": float((same < 0).mean() * 100) if len(same) >= 20 else None,
            "base": float(base.median()) if len(base) else None,
            "same": same,
        }
    return out


def _verdict(st: dict) -> str:
    same = st[20]["same"]
    n = len(same)
    if n < 20:
        return "样本不足"
    med = st[20]["med"]
    base_med = st[20]["base"] or 0.0
    se = float(same.std(ddof=1)) / (n ** 0.5) if n > 1 else 1.0
    era = same[same.index >= pd.Timestamp("2017-01-01")]
    # 中位本身接近 0 时，「时期不一致」只是在放大噪声，没有可解释的经济含义
    if len(era) >= 10 and abs(med) >= 0.003:
        e = float(era.median())
        if (med > 0) != (e > 0) or abs(e) < abs(med) * 0.4:
            return "时期依赖"
    return "与常态无异" if abs(med - base_med) <= 1.5 * se else "有历史差异"


def _headline(key: str, s: pd.Series, v: float, pct: float, series: dict | None = None) -> str:
    ctxs = series or {}
    if key == "adv_share":
        return f"{v:.1f}% 的股票在涨，历史 {pct:.0f}% 分位。"
    if key == "adv_minus_vol":
        adv = ctxs.get("adv_share")
        vol = ctxs.get("up_vol_share")
        if adv is not None and vol is not None and len(adv) and len(vol):
            a, o = float(adv.iloc[-1]), float(vol.iloc[-1])
            side = "多" if a - o >= 0 else "少"
            return (f"{a:.1f}% 的股票在涨，但它们只占 {o:.1f}% 的成交额——"
                    f"票比钱{side} {abs(a - o):.1f} 个百分点。")
        return f"票的广度减钱的广度：{v:+.1f} 个百分点。"
    if key == "net_pct":
        return f"净广度 {v:+.1f} 个百分点（涨家数减跌家数占全市场）。"
    if key == "pct_above_ma200":
        ma60 = ctxs.get("pct_above_ma60")
        tail = f"（季线 {float(ma60.iloc[-1]):.1f}%）" if ma60 is not None and len(ma60) else ""
        return (f"只有 {v:.1f}% 的股票还站在 200 日线上{tail}，"
                f"过去十年只有 {pct:.0f}% 的日子比这更少。")
    if key == "pct_above_ma60":
        return f"{v:.1f}% 的股票站在 60 日线上，历史 {pct:.0f}% 分位。"
    if key == "nh_nl":
        word = "新高多于新低" if v > 0 else "新低多于新高"
        return f"{word} {abs(v):.0f} 只。"
    if key == "below_net_ratio":
        return f"每 {1 / (v / 100):.0f} 家公司就有 1 家市值低于净资产（{v:.2f}%）。"
    if key == "top5_ratio":
        eff = ctxs.get("effective_n")
        tail = ""
        if eff is not None and len(eff):
            tail = f"；按集中度折算，相当于 {float(eff.iloc[-1]):.0f} 只在均分成交量"
        return f"成交额最大的 5% 股票，占了全市场 {v:.1f}%{tail}。"
    if key == "effective_n":
        return f"按集中度折算，相当于 {v:.0f} 只股票在均分成交量。"
    if key == "trin_vol":
        return f"TRIN {v:.2f}，历史 {pct:.0f}% 分位。"
    if key == "margin_bal":
        return f"两融余额 {v / 1e4:.2f} 万亿（长期单向上行，分位不可比）。"
    if key == "up_vol_share":
        return f"上涨股拿走了 {v:.1f}% 的成交量。"
    if key == "dec_volx":
        return f"下跌股的成交额，是它们自己过去 20 天均量的 {v:.2f} 倍。"
    if key == "margin_g60":
        word = "加杠杆" if v > 0 else "去杠杆"
        return f"两融余额过去 60 个交易日 {v:+.1f}%，整体在{word}。"
    return f"{SERIES[key]['name']} {_fmt(key, v)}。"


def _trend_rho(s: pd.Series) -> float:
    """与时间的秩相关：接近 ±1 说明序列长期单向漂移，分位不可跨期比较。"""
    n = len(s)
    if n < 60:
        return 0.0
    a = pd.Series(np.arange(n, dtype=float))
    b = pd.Series(np.asarray(s.values, dtype=float))
    return float(a.rank().corr(b.rank()))


def _ratio_text(key: str, v: float, med: float) -> str:
    base = f"历史中位 {_fmt(key, med)}"
    if med == 0 or (v < 0) != (med < 0):
        # 符号相反时谈「几倍」没有意义（如两融增速由 +3.2% 变成 -16.1%）
        tail = "，方向与中位相反" if (v < 0) != (med < 0) else ""
        return f"{base}，现在 {_fmt(key, v)}{tail}"
    r = v / med
    if SERIES[key]["kind"] not in ("pct", "pp", "yi", "x", "ratio"):
        return base
    if r >= 1.5:
        return f"{base}，现在是它的 {r:.1f} 倍"
    if r >= 1:
        return f"{base}，比中位高 {(r - 1) * 100:.0f}%"
    if r >= 0.5:
        return f"{base}，比中位低 {(1 - r) * 100:.0f}%"
    return f"{base}，不到它的一半"


def _episodes(idx, gap_days: int = 28) -> list:
    """把同一档的连续交易日压成「独立时期」：相邻样本至少隔 20 个交易日左右，
    否则前瞻收益窗口互相重叠，n 会被严重高估（199 个交易日可能只有 20 段行情）。"""
    picked, last = [], None
    for dt in sorted(idx):
        if last is None or (dt - last).days >= gap_days:
            picked.append(dt)
            last = dt
    return picked


def _trin_zz_line(as_of: pd.Timestamp | None = None) -> str:
    """TRIN 条件→中证1000 前瞻概率（与 mood_core._trin_fwd_context 同一套优先级规则）。

    只读 mood_arms.csv + index_px/sh000852.csv + mood_hs300.csv；标尺用中证1000，
    沪深300 作对照。命中第一条即给结论，概率只报 20 日窗口已完结的同类日。
    """
    try:
        p = DATA / "mood_arms.csv"
        zz_p = DATA / "index_px" / "sh000852.csv"
        if not p.exists() or not zz_p.exists():
            return ""
        d = pd.read_csv(p, parse_dates=["date"]).set_index("date").sort_index()
        cols = ("trin_vol", "trin10", "dec_volx", "up_volx", "adv_share")
        if any(c not in d.columns for c in cols):
            return ""
        if as_of is not None:
            d = d[d.index <= as_of]
        if len(d) < 120 or not pd.notna(d.iloc[-1]["trin_vol"]):
            return ""
        zz = pd.read_csv(zz_p, parse_dates=["date"]).set_index("date")["close"].sort_index()
        px = zz.reindex(d.index).ffill()
        fwd = pd.DataFrame(index=d.index)
        for k in (1, 5, 20):
            fwd[f"z{k}"] = px.shift(-k) / px - 1
        hs_txt = ""
        if (DATA / "mood_hs300.csv").exists():
            hs = pd.read_csv(DATA / "mood_hs300.csv", parse_dates=["date"]).set_index("date")["hs300"].sort_index()
            hp = hs.reindex(d.index).ffill()
            for k in (1, 20):
                fwd[f"h{k}"] = hp.shift(-k) / hp - 1
        share = d["adv_share"]
        nonx = (share >= 20.0) & (share <= 80.0)
        rules = [
            ("持续极高 TRIN10>=1.5", d["trin10"] >= 1.5, "中证1000 偏强"),
            ("单日极高 TRIN>=2.0", d["trin_vol"] >= 2.0, "中证1000 偏强"),
            ("中间带 TRIN>1 且两侧放量倍数<1（缩量）",
             nonx & (d["trin_vol"] > 1.0) & (d["dec_volx"] < 1.0) & (d["up_volx"] < 1.0),
             "短线中性、20 日偏弱"),
            ("持续偏高 TRIN10>1.0", d["trin10"] > 1.0, "中证1000 温和偏强"),
            ("持续偏低 TRIN10<0.7", d["trin10"] < 0.7, "短线偏弱、20 日偏强"),
            ("中间带单日 TRIN>1.2", nonx & (d["trin_vol"] > 1.2), "轻微偏强"),
        ]
        hit_i = next((i for i, (_, m, _) in enumerate(rules) if bool(m.iloc[-1])), None)
        if hit_i is None:
            mask = pd.Series(True, index=d.index)
            for _, m, _ in rules:
                mask &= ~m.fillna(False)
            name, verdict = "未命中以上极端/持续条件", "无明确倾向"
        else:
            name, _, verdict = rules[hit_i]
            mask = rules[hit_i][1].fillna(False)
        pool = fwd[mask & fwd["z20"].notna()].dropna(subset=["z1", "z5", "z20"])
        if len(pool) < 20:
            return ""
        txt = (f"中证1000 前瞻：命中「{name}」→ {verdict}。历史 {len(pool)} 个同类日"
               f"（20 日窗口已完结），次日下跌率 {(pool['z1'] < 0).mean() * 100:.1f}%"
               f"（均值 {pool['z1'].mean() * 100:+.2f}%）、5 日均值 {pool['z5'].mean() * 100:+.2f}%"
               f"、20 日下跌率 {(pool['z20'] < 0).mean() * 100:.1f}%"
               f"（均值 {pool['z20'].mean() * 100:+.2f}%）")
        if "h20" in fwd:
            hpool = fwd[mask & fwd["h20"].notna()].dropna(subset=["h1", "h20"])
            if len(hpool) >= 20:
                hs_txt = (f"；沪深300 同条件 20 日下跌率 {(hpool['h20'] < 0).mean() * 100:.1f}%"
                          f"（均值 {hpool['h20'].mean() * 100:+.2f}%）")
        if len(pool) < 40:
            txt += "；样本偏小，只作分布记录"
        return txt + hs_txt + "。"
    except Exception:
        return ""


def build_card(key: str, s: pd.Series, fwds: dict, as_of: pd.Timestamp,
               series: dict | None = None, zz_line: str = "") -> Card | None:
    s = s.dropna()
    if len(s) < 120:
        return None
    pct_s = core.pct_rank(s).dropna()
    if not len(pct_s):
        return None
    v, pct = float(s.iloc[-1]), float(pct_s.iloc[-1])
    band = band_of(pct)
    med = float(s.median())
    chg_txt = _fmt_delta(key, v - float(s.iloc[-2])) if len(s) > 1 else ""
    hist = pct_s.map(band_of)
    # 2026-12-13 丰富化：分位的日度变化、昨日档位、近 120 日走势（前端小图用）。
    pct_prev = float(pct_s.iloc[-2]) if len(pct_s) > 1 else None
    band_prev = band_of(pct_prev) if pct_prev is not None else ""
    pct_chg = (pct - pct_prev) if pct_prev is not None else None
    spark = [round(float(x), 4) for x in s.tail(120)]

    # 长期单向上行的序列（两融余额这类），分位只反映「时间过了多久」，不能当冷热读
    tr = _trend_rho(s)
    if abs(tr) > 0.85:
        body = [f"这条序列长期单向上行（与时间的秩相关 {tr:+.2f}），"
                "分位只说明它比过去高，说明不了冷热。"]
        body.append("看它应该用增速，而不是绝对水平——同一页里的「两融 60 日增速」才是可比的。")
        return Card(key=key, name=SERIES[key]["name"], now=_fmt(key, v), pct=pct, band=band,
                    median=_fmt(key, med), ratio_txt="", last_same="", fwd_n=0, fwd={},
                    verdict="水平含趋势",
                    headline=_headline(key, s, v, pct, series), body=body,
                    closing="所以这张卡不算分位结论，只看变化方向。",
                    lag="" if s.index[-1] >= as_of else f"数据截至 {s.index[-1]:%m-%d}",
                    key_id=key, how=HOW.get(key, []),
                    scale={"p10": float(s.quantile(.10)), "p50": med,
                            "p90": float(s.quantile(.90)), "raw": v}, chg=chg_txt,
                    pct_chg=pct_chg, band_prev=band_prev, spark=spark)

    same_days = hist[hist == band]
    prior = same_days[same_days.index < s.index[-1]]
    if len(prior):
        gap = (s.index[-1] - prior.index[-1]).days
        if len(s.index) > 1 and prior.index[-1] == s.index[-2]:
            last_same = "昨天也是这一档"
        elif gap <= 7:
            last_same = f"本周内出现过（{prior.index[-1]:%m-%d}）"
        else:
            last_same = f"上一次是 {prior.index[-1]:%Y-%m-%d}"
    else:
        last_same = "历史上没到过这一档"

    st = _band_stats(pct_s, fwds, band)
    verdict = _verdict(st)
    n = st[20]["n"]
    same = st[20]["same"]

    body = [f"{_ratio_text(key, v, med)}；{last_same}。"]
    if key == "trin_vol" and zz_line:
        body.append(zz_line)
    streak_ext = _extreme_streak(pct_s, pct)
    if streak_ext >= 3:
        body.append(f"该极端档已连续停留 {streak_ext} 个交易日——位置是持续状态，不是单日噪声。")
    if n < 20:
        fwd_note = f"这一档历史上只出现过 {n} 个交易日，样本太少，不给前瞻结论。"
    elif verdict == "时期依赖":
        era = same[same.index >= pd.Timestamp("2017-01-01")]
        fwd_note = (f"这一档历史上出现过 {n} 个交易日，但 2017 年后中位只有 "
                    f"{_pct_txt(float(era.median()) * 100)}（n={len(era)}），方向不延续；"
                    "下面三档是含 2015-2016 的全样本值。")
    else:
        fwd_note = f"这一档历史上出现过 {n} 个交易日，之后中位涨跌与下跌概率："
        # 时期拆分透明化：2017 年后同档的 n 与中位一并给出，防把早期规律当常态。
        era = same[same.index >= pd.Timestamp("2017-01-01")]
        if len(era) >= 10:
            fwd_note += (f"2017 年后同档 n={len(era)}、中位 "
                         f"{_pct_txt(float(era.median()) * 100)}。")
    eps = _episodes(same.index) if n >= 20 else []
    if len(eps) >= 3:
        body.append(f"去掉连续日重叠后，这些是 {len(eps)} 段独立行情；下面的类比日按段取。")
    range_note = (f"历史区间：10% 分位 {_fmt(key, float(s.quantile(.10)))}，"
                  f"中位 {_fmt(key, med)}，90% 分位 {_fmt(key, float(s.quantile(.90)))}。")
    analogs = [{"date": dt.strftime("%Y-%m-%d"), "fwd20": round(float(same.loc[dt]) * 100, 2)}
               for dt in eps[-5:]]

    diff = ((st[20]["med"] or 0.0) - (st[20]["base"] or 0.0)) * 100
    if verdict == "有历史差异":
        side = "高" if diff > 0 else "低"
        if abs(diff) >= 1.0:
            closing = (f"比常态{side} {abs(diff):.1f} 个百分点，"
                       "历史上这个位置确实带了信息，可以当参照，但不是信号。")
        elif abs(diff) >= 0.3:
            closing = f"只比常态{side} {abs(diff):.1f} 个百分点，方向有余、幅度不足。"
        else:
            closing = f"与常态只差 {abs(diff):.1f} 个百分点，基本可以忽略。"
    else:
        closing = {
            "样本不足": "样本不够，这个数今天只能当分布记录。",
            "时期依赖": "这条规律属于 2015-2016 那一段，现在不能照用。",
            "与常态无异": "换句话说：它说明现在在什么位置，不说明接下来会怎样。",
            "水平含趋势": "所以这张卡不算分位结论，只看变化方向。",
        }.get(verdict, "")

    fwd_out = {}
    for h, d in st.items():
        has = d["med"] is not None
        fwd_out[str(h)] = {"n": d["n"],
                           "med": round(d["med"] * 100, 2) if has else None,
                           "down": round(d["down"], 1) if has else None,
                           "base": round(d["base"] * 100, 2) if d["base"] is not None else None}
    return Card(key=key, name=SERIES[key]["name"], now=_fmt(key, v), pct=pct, band=band,
                median=_fmt(key, med), ratio_txt="", last_same=last_same, fwd_n=n,
                fwd=fwd_out, verdict=verdict, fwd_note=fwd_note,
                headline=_headline(key, s, v, pct, series), body=body, closing=closing,
                lag="" if s.index[-1] >= as_of else f"数据截至 {s.index[-1]:%m-%d}",
                key_id=key, how=HOW.get(key, []),
                scale={"p10": float(s.quantile(.10)), "p50": med, "p90": float(s.quantile(.90)),
                       "raw": v},
                analogs=analogs, chg=chg_txt, range_note=range_note,
                pct_chg=pct_chg, band_prev=band_prev, spark=spark, streak_ext=streak_ext)


def build_ctx(series: dict[str, pd.Series]) -> dict:
    ctx = {"last": {}, "pct": {}}
    for key, s in series.items():
        if key in ("vr", "amt") or not len(s):
            continue
        ctx["last"][key] = float(s.iloc[-1])
        p = core.pct_rank(s.dropna()).dropna()
        if len(p):
            ctx["pct"][key] = float(p.iloc[-1])
    vr = series.get("vr")
    if vr is not None and len(vr):
        ctx["vr"] = float(vr.iloc[-1])
        ctx["vr_pct_year"] = float((vr.tail(250) < vr.iloc[-1]).mean() * 100)
    amt = series.get("amt")
    if amt is not None and len(amt):
        ctx["amt_pct_year"] = float((amt.tail(250) < amt.iloc[-1]).mean() * 100)
        ctx["amt_yi"] = float(amt.iloc[-1])
    top5, effn = series.get("top5_ratio"), series.get("effective_n")
    if top5 is not None and len(top5) > 20:
        ctx["top5_chg"] = float(top5.iloc[-1] - top5.tail(20).mean())
    if effn is not None and len(effn) > 20:
        ctx["effn_chg"] = float(effn.iloc[-1] - effn.tail(20).mean())
    return ctx


# 导读语义表：key → {高分位: (好坏标签, 大白话含义), 低分位: (标签, 含义)}。
# 只讲位置的历史含义与好坏倾向，不做方向预测；表外键不附标签、不编造。
DIGEST_SEMANTICS: dict[str, dict[str, tuple[str, str]]] = {
    "adv_share": {"high": ("中性", "上涨家数偏多"), "low": ("中性", "下跌家数偏多")},
    "adv_minus_vol": {
        "high": ("偏坏", "涨的股票多但钱没跟上，上涨缺量承接、结构分歧预警"),
        "low": ("偏好", "钱集中在上涨股，上涨有量承接")},
    "trin_vol": {
        "high": ("偏热", "下跌股相对上涨股更放量，量偏向下跌股（对中证1000看持续性与缩量）"),
        "low": ("偏冷", "上涨股更放量，量偏向上涨股")},
    "pct_above_ma200": {
        "high": ("偏好", "中期趋势结构在修复"),
        "low": ("偏坏", "多数股票仍在下跌通道，趋势弱")},
    "nh_nl": {
        "high": ("偏好", "新高扩散、上涨在扩散"),
        "low": ("偏坏", "新低扩散、下跌在扩散")},
    "below_net_ratio": {
        "high": ("偏好", "估值极冷、历史上与大底高度重合（赔率锚，不给时点）"),
        "low": ("偏坏", "悲观已出清，底部赔率变薄")},
    "top5_ratio": {
        "high": ("偏坏", "成交集中在头部股、上涨面窄"),
        "low": ("偏好", "成交分散、广度健康")},
    "margin_g60": {
        "high": ("偏好", "杠杆仍在扩张"),
        "low": ("偏坏", "去杠杆进行中；历史极低档多对应磨底区")},
    "dec_volx": {
        "high": ("偏坏", "下跌股放量、恐慌卖压"),
        "low": ("偏好", "下跌股缩量、卖压衰减")},
}

# 判定降级注记：进变化行内联，避免与「这些数怎么读」块自相矛盾（2026-12-17 用户反馈）。
_VERDICT_NOTE = {
    "时期依赖": "注：规律时期依赖（2015-2016），仅作位置参照、前瞻分布不适用",
    "样本不足": "注：同档样本 n={n}，前瞻只当分布记录",
    "与常态无异": "注：只说明位置，不说明接下来",
}


def build_digest(cards: list[Card], series: dict | None = None,
                 as_of: str = "") -> dict:
    """每日导读：「今天变了什么」+「这些数怎么读」。

    lead/summary 依赖关系模式命中，安静日会空；导读不依赖模式，每天必有内容：
    变动都在阈值内就明说「安静日」，没有降级事项就给口径总提醒。
    水平含趋势的卡（两融余额）分位作废，不参与「今天变了什么」，只进读法提醒。

    2026-12-17 可读性增强：变化行附好坏标签+大白话含义+单日跳幅背景+判定降级
    内联注记（头条项自带可信度说明，不再与读法块矛盾）；读法块的新鲜度警告
    合并成一行，降级警告只对未进头条的卡保留并给可操作表述。
    """
    usable = [c for c in cards if c.verdict != "水平含趋势"]
    changes: list[str] = []
    movers = [c for c in usable if c.pct_chg is not None and abs(c.pct_chg) >= 0.5]
    movers.sort(key=lambda c: abs(c.pct_chg), reverse=True)
    top = movers[:3]
    seen = {c.key for c in top}
    import zlib
    day_seed = pd.Timestamp(as_of).dayofyear if as_of else 0
    phrases = (
        lambda c: f"{c.name} 历史分位 {c.pct:.1f}（较昨日 {c.pct_chg:+.1f}，{c.band}）",
        lambda c: f"{c.name} 分位 {c.pct:.1f}，较昨日 {c.pct_chg:+.1f}（{c.band}）",
        lambda c: f"{c.name} 今日分位 {c.pct:.1f}（{c.band}，较昨日 {c.pct_chg:+.1f}）",
    )
    for c in top:
        line = phrases[(day_seed + zlib.crc32(c.key.encode()) % 97) % 3](c)
        sem = DIGEST_SEMANTICS.get(c.key)
        if sem:
            tag, txt = sem["high" if c.pct >= 50 else "low"]
            line += f"——{tag}：{txt}"
        if abs(c.pct_chg) >= 20:
            line += f"；单日分位跳 {abs(c.pct_chg):.0f} 点，属历史罕见变动"
        if c.streak_ext >= 5:
            line += f"；极端档已连续 {c.streak_ext} 日"
        if c.key == "adv_minus_vol" and series:
            adv, vol = series.get("adv_share"), series.get("up_vol_share")
            if adv is not None and vol is not None and len(adv) >= 20 and len(vol) >= 20:
                a_t, o_t = float(adv.iloc[-1]), float(vol.iloc[-1])
                a_m, o_m = float(adv.tail(20).mean()), float(vol.tail(20).mean())
                da, do = a_t - a_m, o_t - o_m
                side = "上涨家数端" if abs(da) >= abs(do) else "量能端"
                line += (f"；分解：上涨家数端 {a_t:.1f}%（20 日均 {a_m:.1f}%，{da:+.1f}pp）、"
                         f"量能端 {o_t:.1f}%（均 {o_m:.1f}%，{do:+.1f}pp）——分歧主要由{side}驱动")
        note = _VERDICT_NOTE.get(c.verdict)
        if note:
            line += "；" + (note.format(n=c.fwd_n) if "{n}" in note else note)
        changes.append(line)
    n_trans = 0
    for c in usable:
        if n_trans >= 3:
            break
        if c.band_prev and c.band_prev != c.band and c.key not in seen:
            changes.append(f"{c.name} 档位迁移：{c.band_prev} → {c.band}"
                           f"（今日 {c.pct:.1f} 分位）")
            seen.add(c.key)
            n_trans += 1
    if not changes:
        changes.append("各卡分位较昨日变动均在 0.5 以内、无档位迁移——今天是安静日。")
    caveats: list[str] = []
    lag_cards = [c for c in cards if c.lag]
    if lag_cards:
        # c.lag 自带「数据截至 MM-DD」前缀，合并时只取日期部分，避免重复。
        lag_dates = sorted({c.lag.replace("数据截至", "").strip() for c in lag_cards})
        caveats.append("新鲜度：" + "、".join(c.name for c in lag_cards)
                       + " 数据截至 " + "、".join(lag_dates) + "，不做当日归因。")
    for c in cards:
        if c.key in seen:
            continue  # 头条项的降级注记已内联进变化行，此处不重复
        if c.verdict == "样本不足":
            caveats.append(f"{c.name} 同档样本 n={c.fwd_n}，前瞻只当分布记录")
        elif c.verdict == "水平含趋势":
            caveats.append(f"{c.name} 水平含趋势，分位作废、只看变化方向")
        elif c.verdict == "时期依赖":
            caveats.append(f"{c.name} 规律时期依赖，2017 年后不延续——"
                           "位置参照可用、前瞻分布不适用")
    if not caveats:
        caveats.append(f"{len(cards)} 张卡数据齐备、判定无降级；所有分位为 expanding 历史口径，"
                       "前瞻分布是历史统计、不是预测。")
    criteria = ("入选口径：分位较昨日变动最大的前 3 张卡（阈值 0.5 分位点）——讲「今天动得最多」，"
                "不讲「位置异常」；极端分位的水平异常由导读结论卡与总结句承载，不在此重复。")
    return {"changes": changes, "caveats": caveats, "criteria": criteria}


def _compose_summary(hits: list[dict]) -> str:
    """把命中的模式合成为一句“所以呢”。只有确定能连起来的组合才给，其余留空。"""
    keys = {h["key"] for h in hits}
    if {"breadth_vs_trend", "price_up_volume_down"} <= keys:
        return "合起来：超跌反弹 + 存量资金 = 这是一次修复，不是趋势启动。"
    if "breadth_vs_trend" in keys:
        return "合起来：涨的是跌得深的股票，不是走得强的股票。"
    if "price_up_volume_down" in keys:
        return "合起来：价格在扩散，资金没有跟上。"
    if {"cheap_vs_weak_trend", "leverage_sticky"} <= keys:
        return ("合起来：便宜、杠杆没退、趋势没修复同时成立——结构上更像磨底，"
                "不是加速下跌；磨底给不出时点。")
    if {"leverage_sticky", "deleveraging_vs_cheap"} <= keys:
        return "合起来：杠杆水平仍高、增速在退——去杠杆进行中但未走完。"
    if "cheap_vs_weak_trend" in keys:
        return "合起来：便宜与趋势修复是两件事，同时成立只说明市场处在磨底区间。"
    if "deleveraging_vs_cheap" in keys:
        return "合起来：杠杆在退但估值已冷——去杠杆更像结果而不是原因。"
    if "breadth_money_divergence" in keys:
        return "合起来：扩散靠存量资金，钱没有跟着票走。"
    return ""


def build_report(as_of: pd.Timestamp | None = None, extra: dict | None = None) -> dict:
    series, ref = load_all()
    if as_of is not None:
        series = {k: v[v.index <= as_of] for k, v in series.items()}
        ref = {k: v[v.index <= as_of] for k, v in ref.items()}
    hs = ref["hs300"]
    if not len(hs):
        raise SystemExit("缺少 mood_hs300.csv，无法生成叙事")
    fwds = {h: (hs.shift(-h) / hs - 1).dropna() for h in HORIZONS}
    as_of_ts = max(s.index[-1] for s in series.values() if len(s))
    zz_line = _trin_zz_line(as_of)
    cards = [c for c in (build_card(k, series[k], fwds, as_of_ts, series,
                                    zz_line=zz_line if k == "trin_vol" else "")
                         for k in SERIES) if c]
    cards.sort(key=lambda c: abs(c.pct - 50), reverse=True)
    ctx = build_ctx(series)
    if zz_line:
        ctx["trin_zz"] = zz_line
    # leverage_sticky 模式需要「指数在 60 日线下方」：引擎自己算，不靠 fixture 喂。
    if len(hs) >= 60:
        ma60 = float(hs.rolling(60, min_periods=60).mean().iloc[-1])
        ctx["hs_below_ma60"] = bool(float(hs.iloc[-1]) < ma60)
    if extra:
        ctx.update(extra)
    hits = P.detect(ctx)
    return {"as_of": as_of_ts.strftime("%Y-%m-%d"),
            "market": _market_line(hs, series), "cards": cards,
            "patterns": hits, "summary": _compose_summary(hits), "ctx": ctx,
            "digest": build_digest(cards, series=series,
                                   as_of=as_of_ts.strftime("%Y-%m-%d")),
            "pattern_errors": ctx.get("_pattern_errors", [])}


def card_to_dict(c: "Card") -> dict:
    trend = c.verdict == "水平含趋势"
    return {
        "key": c.key_id, "name": c.name, "now": c.now,
        "pct": None if trend else round(c.pct, 1),
        "band": "不可比" if trend else c.band, "plain": PLAIN.get(c.key_id, ""), "how": c.how,
        "streak_ext": c.streak_ext,
        "headline": c.headline, "body": c.body, "closing": c.closing,
        "verdict": c.verdict, "short": _short_verdict(c),
        "fwd": c.fwd, "fwd_note": c.fwd_note, "range_note": c.range_note, "lag": c.lag,
        "scale": {k: round(v, 4) for k, v in c.scale.items()},
        "scale_txt": {k: _fmt(c.key_id, v) for k, v in c.scale.items()},
        "analogs": c.analogs, "chg": c.chg,
        "pct_chg": None if trend or c.pct_chg is None else round(c.pct_chg, 1),
        "spark": c.spark,
    }


def _market_line(hs: pd.Series, series: dict) -> str:
    v = float(hs.iloc[-1])
    ma60 = float(hs.rolling(60, min_periods=60).mean().iloc[-1])
    yoy = v / float(hs.iloc[-250]) - 1 if len(hs) > 250 else float("nan")
    side = "上方" if v >= ma60 else "下方"
    return (f"沪深300 收 {v:,.0f} 点，在 60 日线{side} {abs(v / ma60 - 1) * 100:.1f}%，"
            f"比一年前 {yoy * 100:+.1f}%。")


def _fmt_delta(key: str, dv: float) -> str:
    kind = SERIES[key]["kind"]
    if kind in ("pct", "pp"):
        dv = 0.0 if abs(dv) < 0.005 else dv
        return f"{dv:+.2f} 个百分点"
    if kind in ("count", "diff"):
        return f"{dv:+.0f} 只"
    if kind == "yi":
        w = dv / 1e4
        w = 0.0 if abs(w) < 0.005 else w
        return f"{w:+.2f} 万亿"
    if kind == "x":
        dv = 0.0 if abs(dv) < 0.0005 else dv
        return f"{dv:+.2f} 倍"
    dv = 0.0 if abs(dv) < 0.005 else dv
    return f"{dv:+.2f}"


def _pct_txt(x: float | None) -> str:
    """-0.00% 这种读起来像噪声，统一归一成 0.00%。"""
    if x is None:
        return "—"
    return f"{0.0 if abs(x) < 0.005 else x:+.2f}%"


def _fwd_text(fwd: dict) -> str:
    """把 5/20/60 三档压成一句话（markdown / 降级文本用）。"""
    parts, downs = [], []
    for h in ("5", "20", "60"):
        d = fwd.get(h) or {}
        if d.get("med") is None:
            continue
        parts.append(f"{h} 日 {_pct_txt(d['med'])}")
        downs.append(f"{d['down']:.0f}%")
    if not parts:
        return ""
    return "之后中位涨跌：" + "、".join(parts) + "；下跌概率 " + " / ".join(downs) + "。"


VERDICT_SHORT = {"与常态无异": "只说明位置", "有历史差异": "有历史信息",
                 "时期依赖": "规律已过期", "样本不足": "样本太少",
                 "水平含趋势": "只看变化"}


def _short_verdict(c: "Card") -> str:
    f20 = (c.fwd or {}).get("20") or {}
    if c.verdict == "有历史差异" and f20.get("med") is not None and f20.get("base") is not None:
        return "之后偏强" if f20["med"] > f20["base"] else "之后偏弱"
    return VERDICT_SHORT.get(c.verdict, c.verdict)


def render_md(rep: dict) -> str:
    out = [f"# {rep['as_of']} · 盘后复盘（叙事版）", ""]
    out.append(rep["market"])
    out.append("")
    out.append("> 数字来自已落盘序列，判定规则固定；只描述历史分布，不预测点位。")
    out.append("")

    dg = rep.get("digest") or {}
    if dg.get("changes"):
        out.append("## 今天变了什么")
        out.append("")
        for t in dg["changes"]:
            out.append(f"- {t}")
        out.append("")
    if dg.get("caveats"):
        out.append("## 这些数怎么读")
        out.append("")
        for t in dg["caveats"]:
            out.append(f"- {t}")
        out.append("")

    out.append("## 今天这三件事")
    out.append("")
    if rep["patterns"]:
        for p in rep["patterns"][:3]:
            out.append(f"**{p['title']}。** {p['text']}")
            out.append("")
    else:
        out.append("今天没有触发任何关系模式——各指标之间没有出现值得单说的组合。")
        out.append("")
    if rep.get("summary"):
        out.append(f"> {rep['summary']}")
        out.append("")

    out.append("## 一句话看全")
    out.append("")
    out.append("| 指标 | 现在 | 历史位置 | 这个位置说明了什么 |")
    out.append("|---|---|---|---|")
    for c in rep["cards"]:
        out.append(f"| {c.name} | {c.now} | {c.pct:.0f}% 分位（{c.band}） | {_short_verdict(c)} |")
    out.append("")

    out.append("## 逐条")
    out.append("")
    for c in rep["cards"]:
        out.append(f"### {c.name}｜{c.now}" + (f"（{c.lag}）" if c.lag else ""))
        out.append("")
        out.append(f"*{PLAIN.get(c.key, '')}*")
        out.append("")
        out.append(f"**{c.headline}**")
        out.append("")
        if c.chg:
            out.append(f"较上一交易日：{c.chg}。")
            out.append("")
        for b in c.body:
            out.append(b)
            out.append("")
        if c.fwd_note:
            out.append(c.fwd_note)
            out.append("")
        fwd_line = _fwd_text(c.fwd)
        if fwd_line:
            out.append(fwd_line)
            out.append("")
        if c.range_note:
            out.append(c.range_note)
            out.append("")
        out.append(f"{c.closing}（判定：{c.verdict}）")
        out.append("")
        if c.analogs:
            items = "、".join(f"{a['date']}（{a['fwd20']:+.1f}%）" for a in c.analogs)
            out.append(f"同档最近 {len(c.analogs)} 段，括号内为之后 20 个交易日沪深300：{items}。")
            out.append("")
        if c.how:
            out.append("**怎么看这一项**：")
            out.append("")
            for h in c.how:
                out.append(f"- {h}")
            out.append("")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    rep = build_report()
    text = render_md(rep)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
