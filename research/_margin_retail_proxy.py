# -*- coding: utf-8 -*-
"""
两融「散户加杠杆」候选指标（研究用，不写缓存）
================================================
前提：中证数据只披露户数，不披露账户资产分层，所以「单笔金额/账户大小」不可得。
但「户数」维度本身就能切出散户行为——余额是钱，户数是人，两者的背离就是
「加杠杆的是更多散户，还是更少的大户」。

候选（全部用公开字段自算，无新增源）：
  new_acct     新增两融投资者率（60日累计新增户数 / 总户数，%）—— 散户开户潮
  new_liab     新增有负债户率（60日累计新增有负债户 / 有负债户数，%）
  per_chg60    户均融资余额 60 日变化率（%）—— 大户化 vs 散户化
  diverge      户数增速 − 余额增速（pp）—— 正值=散户化，负值=大户集中
  liab_share   有负债户占两融投资者比（%）及其 60 日变化
评估：
  1) 顶/底日的滚动3年分位（顶应高、底应低）
  2) 未来 60 日收益五分位单调性
  3) 极值年份分布（是否扎堆近年）
"""
import sys

import pandas as pd
import requests

from workbench.core import DATA, throttle

sys.stdout.reconfigure(encoding="utf-8")

URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
BASE = {"reportName": "RPTA_WEB_MARGIN_DAILYTRADE", "columns": "ALL", "pageSize": "500",
        "sortColumns": "STATISTICS_DATE", "sortTypes": "1", "source": "WEB", "client": "WEB"}
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"}

TOPS = ["2015-06-12", "2018-01-24", "2021-02-18", "2024-10-08", "2026-03-18"]
BOTTOMS = ["2016-01-27", "2019-01-03", "2020-03-23", "2022-04-26",
           "2024-02-05", "2024-09-13", "2025-04-07"]


def fetch_all() -> pd.DataFrame:
    rows, page = [], 1
    while True:
        throttle()
        r = requests.get(URL, params={**BASE, "pageNumber": page}, timeout=30, headers=HEADERS)
        r.raise_for_status()
        res = r.json().get("result") or {}
        rows.extend(res.get("data") or [])
        if page >= (res.get("pages") or 0):
            break
        page += 1
    d = pd.DataFrame(rows)
    d["date"] = pd.to_datetime(d["STATISTICS_DATE"]).dt.normalize()
    return d.sort_values("date").set_index("date")


def build(df: pd.DataFrame) -> pd.DataFrame:
    num = ["FIN_BALANCE", "PERSONAL_INVESTOR_NUM", "ORG_INVESTOR_NUM",
           "INVESTOR_NUM", "MARGINLIAB_INVESTOR_NUM", "TRADE_AMT_RATIO", "FIN_BUY_AMT"]
    for c in num:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    total = df["PERSONAL_INVESTOR_NUM"] * 1e4 + df["ORG_INVESTOR_NUM"]
    bal = df["FIN_BALANCE"]
    liab = df["MARGINLIAB_INVESTOR_NUM"]

    o = pd.DataFrame(index=df.index)
    # 60 日累计新增户数 / 总户数（%）：散户开户潮，流量口径不受名义规模影响
    o["new_acct"] = total.diff(60) / total * 100
    o["new_liab"] = liab.diff(60) / liab * 100
    # 户均余额变化率（%）
    per = bal * 1e8 / liab.where(liab > 0) / 1e4
    o["per_chg60"] = per.pct_change(60) * 100
    # 散户化背离：户数增速 − 余额增速
    o["diverge"] = (total.pct_change(60) - bal.pct_change(60)) * 100
    # 有负债户占比及其变化
    o["liab_share"] = liab / total * 100
    o["liab_share_chg"] = o["liab_share"].diff(60)
    # 对照：已采用的交易额占比
    o["trade_amt_ratio"] = df["TRADE_AMT_RATIO"]
    return o


def main() -> None:
    raw = fetch_all()
    o = build(raw)
    px = pd.read_csv(DATA / "mood_hs300.csv", parse_dates=["date"]).set_index("date")["hs300"]
    fwd = px.shift(-60) / px - 1
    cols = ["new_acct", "new_liab", "per_chg60", "diverge", "liab_share",
            "liab_share_chg", "trade_amt_ratio"]

    print(f"区间 {o.index.min().date()} ~ {o.index.max().date()}")
    print("\n=== 覆盖与形态 ===")
    for c in cols:
        s = o[c].dropna()
        if not len(s):
            continue
        print(f"  {c:15} n={len(s):5} {s.index.min().date()}~{s.index.max().date()} "
              f"min={s.min():8.2f} max={s.max():8.2f}")

    print("\n=== 顶/底 的滚动3年分位 ===")
    print(f"{'序列':16}{'顶均':>7}{'底均':>7}{'区分度':>8}{'60日高低差':>11}{'极值年份':>22}")
    for c in cols:
        s = o[c].dropna()
        if len(s) < 800:
            continue
        p = s.rolling(750, min_periods=450).rank(pct=True) * 100
        top = p.reindex(pd.to_datetime(TOPS)).ffill().mean()
        bot = p.reindex(pd.to_datetime(BOTTOMS)).ffill().mean()
        q = pd.qcut(p.rank(method="first"), 5, labels=False)
        spread = (fwd.reindex(p.index).groupby(q).mean() * 100)
        hi = s[s >= s.quantile(0.95)]
        yrs = dict(list(hi.groupby(hi.index.year).size().sort_values(ascending=False).items())[:3])
        print(f"  {c:16}{top:7.1f}{bot:7.1f}{top-bot:8.1f}"
              f"{spread.iloc[-1]-spread.iloc[0]:11.2f}   {yrs}")

    print("\n=== 明细：顶/底逐日（滚动3年分位）===")
    for c in ["new_acct", "diverge", "per_chg60"]:
        s = o[c].dropna()
        if len(s) < 800:
            continue
        p = s.rolling(750, min_periods=450).rank(pct=True) * 100
        print(f"\n{c}:")
        for tag, days in (("顶", TOPS), ("底", BOTTOMS)):
            vals = []
            for d in days:
                v = p.reindex([pd.Timestamp(d)]).ffill()
                vals.append("—" if v.isna().iloc[0] else f"{float(v.iloc[0]):.0f}")
            print(f"  {tag}: " + " ".join(f"{d[2:7]}={x}" for d, x in zip(days, vals)))

    print("\n=== 最新值 ===")
    for c in cols:
        s = o[c].dropna()
        if not len(s):
            continue
        p = s.rolling(750, min_periods=450).rank(pct=True) * 100
        print(f"  {c:15} {s.iloc[-1]:9.3f}  滚动3年分位 {p.iloc[-1]:5.1f}  "
              f"全历史分位 {(s.expanding(min_periods=60).rank(pct=True)*100).iloc[-1]:5.1f}")


if __name__ == "__main__":
    main()
