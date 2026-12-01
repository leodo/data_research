# -*- coding: utf-8 -*-
"""
两融「散户结构」类指标可行性探针（研究用，不写缓存、不参与构建链）
====================================================================
目的：验证"单笔10万以下小额融资委托占比"这类指标在公开数据上能否成立，
      并在可得的公开字段上，算出与之最接近的代理指标，看其分布与阈值。

数据：东方财富 RPTA_WEB_MARGIN_DAILYTRADE（= ak.stock_margin_account_info 同源，
      即 build_margin.py 已在用的两融账户统计），经 workbench.core.throttle 节流。

输出：仅打印，不落盘。
"""
import sys

import pandas as pd
import requests

from workbench.core import DATA, throttle

sys.stdout.reconfigure(encoding="utf-8")

URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
BASE = {
    "reportName": "RPTA_WEB_MARGIN_DAILYTRADE",
    "columns": "ALL",
    "pageSize": "500",
    "sortColumns": "STATISTICS_DATE",
    "sortTypes": "1",
    "source": "WEB",
    "client": "WEB",
}
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}


def fetch_all() -> pd.DataFrame:
    rows, page = [], 1
    while True:
        throttle()
        r = requests.get(URL, params={**BASE, "pageNumber": page}, timeout=30,
                         headers=HEADERS)
        r.raise_for_status()
        j = r.json()
        res = j.get("result") or {}
        data = res.get("data") or []
        rows.extend(data)
        pages = res.get("pages") or 0
        print(f"  page {page}/{pages} rows={len(data)}", file=sys.stderr)
        if page >= pages or not data:
            break
        page += 1
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["STATISTICS_DATE"]).dt.normalize()
    return df.sort_values("date").set_index("date")


def main() -> None:
    df = fetch_all()
    print(f"\n总行数 {len(df)}  区间 {df.index.min().date()} ~ {df.index.max().date()}")

    num = ["FIN_BALANCE", "MARGINLIAB_INVESTOR_NUM", "INVESTOR_NUM",
           "PERSONAL_INVESTOR_NUM", "ORG_INVESTOR_NUM", "FIN_BUY_AMT",
           "TRADE_AMT_RATIO", "BALANCE_RATIO", "AVG_GUARANTEE_RATIO"]
    for c in num:
        df[c] = pd.to_numeric(df[c], errors="coerce")

    out = pd.DataFrame(index=df.index)
    # 1) 户均融资余额（万元/户）= 融资余额(亿)*1e8 / 有负债投资者数(名)
    out["bal_per_liab"] = df["FIN_BALANCE"] * 1e8 / df["MARGINLIAB_INVESTOR_NUM"] / 1e4
    # 2) 有负债投资者占两融投资者比（加杠杆人群的"持仓占比"）
    total_inv = df["PERSONAL_INVESTOR_NUM"] * 1e4 + df["ORG_INVESTOR_NUM"]
    out["liab_share"] = df["MARGINLIAB_INVESTOR_NUM"] / total_inv * 100
    # 3) 当日参与交易投资者 / 两融投资者总数
    out["active_share"] = df["INVESTOR_NUM"] / total_inv * 100
    # 4) 户均单日融资买入额（万元/户）= 融资买入额(亿)*1e8 / 参与交易投资者数
    out["buy_per_active"] = df["FIN_BUY_AMT"] * 1e8 / df["INVESTOR_NUM"] / 1e4
    # 5) 已有口径对照
    out["trade_amt_ratio"] = df["TRADE_AMT_RATIO"]
    out["guarantee"] = df["AVG_GUARANTEE_RATIO"]
    # 6) 去水平漂移版：流通市值由「两融余额 / 两融余额占流通市值比」反推（亿元）
    circ_mv = df["MARGIN_BALANCE"] / df["BALANCE_RATIO"] * 100
    out["buy_norm"] = df["FIN_BUY_AMT"] / circ_mv * 100     # 融资买入额/流通市值（%/日）
    out["bal_chg60"] = out["bal_per_liab"].pct_change(60) * 100

    print("\n=== 代理序列分布（全历史）===")
    print(out.describe(percentiles=[0.05, 0.25, 0.5, 0.75, 0.95]).round(2).to_string())

    last = out.dropna(how="all").iloc[-1]
    print(f"\n=== 最新 {out.dropna(how='all').index[-1].date()} ===")
    for k, v in last.items():
        if pd.notna(v):
            pct = (out[k].dropna() <= v).mean() * 100
            print(f"{k:16} = {v:10.3f}   历史分位 {pct:5.1f}%")

    print("\n=== 户均融资余额：历史最高 5 天 ===")
    print(out["bal_per_liab"].nlargest(5).round(2).to_string())
    print("\n=== 户均融资余额：2015 股灾前后 ===")
    seg = out.loc["2015-05-01":"2015-09-30", "bal_per_liab"]
    if len(seg):
        print(seg.resample("ME").last().round(2).to_string())

    # 与后市的简单关系（不做因子结论，只看有没有单调性）
    hs = DATA / "mood_hs300.csv"
    if hs.exists():
        px = pd.read_csv(hs, parse_dates=["date"]).set_index("date")["hs300"]
        for h in (20, 60):
            fwd = px.shift(-h) / px - 1
            for col in ("bal_per_liab", "liab_share", "buy_per_active",
                        "buy_norm", "bal_chg60"):
                s = out[col]
                q = pd.qcut(s.rank(method="first"), 5, labels=False)
                g = fwd.reindex(s.index).groupby(q).mean() * 100
                print(f"\nfwd{h}d 按 {col} 五分位（0=最低）:")
                print(g.round(3).to_string())


if __name__ == "__main__":
    main()
