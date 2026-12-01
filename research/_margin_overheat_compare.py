# -*- coding: utf-8 -*-
"""
两融「过热」候选指标横评（研究用，不写缓存）
==============================================
背景：户均融资余额（融资余额 ÷ 有负债投资者数）上线后曲线看不出极值效应。
本探针把同一接口里被丢弃的另外两个字段拉进来对比，看谁真的有顶底区分度：
  BALANCE_RATIO   两融余额占A股流通市值比重（%）
  TRADE_AMT_RATIO 两融交易额占A股交易额比重（%）
对比对象：
  bal_per_liab    户均融资余额（万元/户）
  buy_per_active  户均单日融资买入额（万元/户）
评估口径：
  1) 在已知顶/底日的分位（顶应高、底应低，且两端拉得开）
  2) 与未来 20/60 日收益的五分位单调性
  3) 序列形态：年化波动、极值扎堆情况
"""
import sys

import numpy as np
import pandas as pd
import requests

from workbench.core import DATA, throttle

sys.stdout.reconfigure(encoding="utf-8")

URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
BASE = {
    "reportName": "RPTA_WEB_MARGIN_DAILYTRADE", "columns": "ALL",
    "pageSize": "500", "sortColumns": "STATISTICS_DATE", "sortTypes": "1",
    "source": "WEB", "client": "WEB",
}
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}

# 已知顶底（收盘价局部极值，项目历史复核用过同一批）
TOPS = ["2015-06-12", "2018-01-24", "2021-02-18", "2024-10-08", "2026-03-18"]
BOTTOMS = ["2016-01-27", "2019-01-03", "2020-03-23", "2022-04-26",
           "2024-02-05", "2024-09-13", "2025-04-07"]


def fetch_all() -> pd.DataFrame:
    rows, page = [], 1
    while True:
        throttle()
        r = requests.get(URL, params={**BASE, "pageNumber": page},
                         timeout=30, headers=HEADERS)
        r.raise_for_status()
        res = r.json().get("result") or {}
        rows.extend(res.get("data") or [])
        if page >= (res.get("pages") or 0):
            break
        page += 1
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["STATISTICS_DATE"]).dt.normalize()
    return df.sort_values("date").set_index("date")


def build(df: pd.DataFrame) -> pd.DataFrame:
    for c in ("FIN_BALANCE", "MARGIN_BALANCE", "BALANCE_RATIO", "TRADE_AMT_RATIO",
              "FIN_BUY_AMT", "INVESTOR_NUM", "MARGINLIAB_INVESTOR_NUM"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    o = pd.DataFrame(index=df.index)
    o["bal_per_liab"] = df["FIN_BALANCE"] * 1e8 / df["MARGINLIAB_INVESTOR_NUM"] / 1e4
    o["buy_per_active"] = df["FIN_BUY_AMT"] * 1e8 / df["INVESTOR_NUM"] / 1e4
    o["balance_ratio"] = df["BALANCE_RATIO"]          # 两融余额/流通市值 %
    o["trade_amt_ratio"] = df["TRADE_AMT_RATIO"]      # 两融交易额/A股成交额 %
    return o


def main() -> None:
    o = build(fetch_all())
    print(f"区间 {o.index.min().date()} ~ {o.index.max().date()}  n={len(o)}")
    cols = ["bal_per_liab", "buy_per_active", "balance_ratio", "trade_amt_ratio"]

    print("\n=== 1) 各序列的形态 ===")
    for c in cols:
        s = o[c].dropna()
        yearly = s.groupby(s.index.year).mean()
        print(f"\n{c}: 覆盖 {len(s)} 日  min={s.min():.2f} max={s.max():.2f} "
              f"CV={s.std()/s.mean():.3f}")
        print("  年度均值:", " ".join(f"{y}:{v:.1f}" for y, v in yearly.items()))

    print("\n=== 2) 已知顶/底日的全历史分位（顶要高、底要低）===")
    pct = o.rank(pct=True) * 100
    for label, days in (("顶部", TOPS), ("底部", BOTTOMS)):
        print(f"\n{label}:")
        for d in days:
            dt = pd.Timestamp(d)
            if dt not in pct.index:
                dt = pct.index[pct.index.searchsorted(dt)]
            row = " ".join(f"{c}={pct.loc[dt, c]:5.1f}" for c in cols)
            print(f"  {d}  {row}")
        sub = pct.reindex(pd.to_datetime(days)).ffill()
        print("  均值:", " ".join(f"{c}={sub[c].mean():5.1f}" for c in cols))

    print("\n=== 3) 未来 60 日收益五分位（0=序列最低，4=最高）===")
    px = pd.read_csv(DATA / "mood_hs300.csv", parse_dates=["date"]).set_index("date")["hs300"]
    fwd = px.shift(-60) / px - 1
    for c in cols:
        s = o[c].dropna()
        q = pd.qcut(s.rank(method="first"), 5, labels=False)
        g = (fwd.reindex(s.index).groupby(q).mean() * 100).round(2)
        spread = g.iloc[-1] - g.iloc[0]
        print(f"  {c:16} " + " ".join(f"{v:6.2f}" for v in g.values)
              + f"   高-低={spread:6.2f}")

    print("\n=== 4) 极值扎堆：各序列最极端 5% 落在哪些年份 ===")
    for c in cols:
        s = o[c].dropna()
        hi = s[s >= s.quantile(0.95)]
        cnt = hi.groupby(hi.index.year).size().sort_values(ascending=False)
        print(f"  {c:16} 顶5%年份分布: {dict(list(cnt.items())[:5])}")

    print("\n=== 5) 最新值 ===")
    for c in cols:
        s = o[c].dropna()
        print(f"  {c:16} {s.iloc[-1]:8.3f}  全历史分位 {pct[c].dropna().iloc[-1]:5.1f}  "
              f"近5年分位 {s[s.index >= s.index.max() - pd.Timedelta(days=365*5)].rank(pct=True).iloc[-1]*100:5.1f}")


if __name__ == "__main__":
    main()
