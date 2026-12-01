# -*- coding: utf-8 -*-
"""两融逐股横截面指标评估（研究用）

读 data/_research/margin_detail_daily.csv（由 _margin_detail_backfill.py 产出），
把每个候选口径做成序列，统一评估「有没有极值效应」：

  1) 顶 5 / 底 7 样本的滚动 3 年分位均值与区分度
  2) 未来 60 日收益五分位（看方向是顺势还是逆向）
  3) 最极端 5% 的年份分布（是否扎堆某一年 = 时代漂移）
  4) 当前值与其分位

候选：
  hhi_buy        融资买入额 HHI（Σw²×1e4）—— 杠杆买入的集中度，越低越分散=散户化
  top50_share    融资买入额前 50 名占比（%）—— 同上，更直观
  chinext_share  双创融资买入额占比（%）—— 结构漂移，仅作对照
  turn_ratio     双创融资换手 ÷ 主板融资换手 —— 去市场整体波动的相对活跃度
  small_buy_share 融资余额后 50% 标的的买入占比（自指代理，仅对照）
  以及各自的 20 日平滑/变化率版本
"""
import sys

import pandas as pd

from workbench.core import DATA

sys.stdout.reconfigure(encoding="utf-8")

SRC = DATA / "_research" / "margin_detail_daily.csv"
TOPS = ["2015-06-12", "2018-01-24", "2021-02-18", "2024-10-08", "2026-03-18"]
BOTTOMS = ["2016-01-27", "2019-01-03", "2020-03-23", "2022-04-26",
           "2024-02-05", "2024-09-13", "2025-04-07"]


def load() -> pd.DataFrame:
    d = pd.read_csv(SRC, dtype={"date": str})
    d["date"] = pd.to_datetime(d["date"], format="%Y%m%d")
    return d.set_index("date").sort_index()


def candidates(d: pd.DataFrame) -> dict[str, pd.Series]:
    c = {
        "hhi_buy": d["hhi_buy"],
        "top50_share": d["top50_share"],
        "chinext_share": d["chinext_share"],
        "turn_ratio": d["turn_ratio"],
        "small_buy_share": d["small_buy_share"],
    }
    out = dict(c)
    for k, s in c.items():
        out[f"{k}_ma20"] = s.rolling(20, min_periods=10).mean()
    out["hhi_z20"] = (c["hhi_buy"] - c["hhi_buy"].rolling(60, min_periods=30).mean()) \
        / c["hhi_buy"].rolling(60, min_periods=30).std()
    out["top50_chg20"] = c["top50_share"].diff(20)
    out["chini_chg60"] = c["chinext_share"].diff(60)
    return out


def evaluate(s: pd.Series, fwd: pd.Series, label: str) -> dict:
    s = s.dropna()
    if len(s) < 500:
        return {"k": label, "n": len(s)}
    p = s.rolling(750, min_periods=400).rank(pct=True) * 100
    top = p.reindex(pd.to_datetime(TOPS)).ffill().mean()
    bot = p.reindex(pd.to_datetime(BOTTOMS)).ffill().mean()
    q = pd.qcut(p.rank(method="first"), 5, labels=False)
    g = fwd.reindex(p.index).groupby(q).mean() * 100
    hi = s[s >= s.quantile(0.95)]
    yrs = dict(list(hi.groupby(hi.index.year).size().sort_values(ascending=False).items())[:3])
    return {
        "k": label, "n": len(s), "top": top, "bot": bot, "gap": top - bot,
        "spread": (g.iloc[-1] - g.iloc[0]) if len(g) == 5 else None,
        "cur": s.iloc[-1], "curp": p.iloc[-1], "yrs": yrs,
    }


def main() -> None:
    d = load()
    print(f"数据 {d.index.min().date()} ~ {d.index.max().date()}，{len(d)} 日")
    px = pd.read_csv(DATA / "mood_hs300.csv", parse_dates=["date"]).set_index("date")["hs300"]
    fwd = px.shift(-60) / px - 1

    rows = [evaluate(s, fwd, k) for k, s in candidates(d).items()]
    rows = [r for r in rows if "top" in r and pd.notna(r["top"])]
    rows.sort(key=lambda r: -abs(r["gap"]))
    print(f"\n{'序列':22}{'n':>6}{'顶均':>7}{'底均':>7}{'区分度':>7}{'60日高低差':>11}{'当前':>10}{'当前分位':>9}  极值年份")
    for r in rows:
        print(f"  {r['k']:20}{r['n']:6}{r['top']:7.1f}{r['bot']:7.1f}{r['gap']:7.1f}"
              f"{r['spread']:11.2f}{r['cur']:10.3f}{r['curp']:9.1f}  {r['yrs']}")


if __name__ == "__main__":
    main()
