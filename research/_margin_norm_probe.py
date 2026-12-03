# -*- coding: utf-8 -*-
"""测试「标的数量归一化」后的集中度指标（研究用）。"""
import sys

import pandas as pd

from research._margin_detail_analyze import evaluate
from workbench.core import DATA

sys.stdout.reconfigure(encoding="utf-8")

d = pd.read_csv(DATA / "_research" / "margin_detail_daily.csv", dtype={"date": str})
d["dt"] = pd.to_datetime(d.date, format="%Y%m%d")
d = d.set_index("dt").sort_index()
px = pd.read_csv(DATA / "mood_hs300.csv", parse_dates=["date"]).set_index("date")["hs300"]
fwd = px.shift(-60) / px - 1

hhi = d["hhi_buy"] / 1e4            # 还原成 Σw²
eff_n = 1 / hhi                     # 有效标的数
cands = {
    "hhi_norm": hhi * d["n"],                       # HHI×N：相对均匀分布的集中倍数
    "hhi_norm_ma20": (hhi * d["n"]).rolling(20, min_periods=10).mean(),
    "eff_n": eff_n,
    "eff_n_ma20": eff_n.rolling(20, min_periods=10).mean(),
    "eff_n_share": eff_n / d["n"] * 100,            # 有效标的数 / 全部标的数
    "eff_n_share_ma20": (eff_n / d["n"] * 100).rolling(20, min_periods=10).mean(),
}
hdr = f"{'序列':20}{'顶均':>7}{'底均':>7}{'区分度':>7}{'60日高低差':>11}{'当前':>10}{'分位':>7}  极值年份"
print(hdr)
rows = []
for k, s in cands.items():
    r = evaluate(s, fwd, k)
    if "top" in r and pd.notna(r["top"]):
        rows.append(r)
for r in sorted(rows, key=lambda x: -abs(x["gap"])):
    print(f"  {r['k']:18}{r['top']:7.1f}{r['bot']:7.1f}{r['gap']:7.1f}"
          f"{r['spread']:11.2f}{r['cur']:10.3f}{r['curp']:7.1f}  {r['yrs']}")

print()
for k in ("hhi_norm_ma20", "eff_n_share_ma20"):
    s = cands[k].dropna()
    print(k, "年度中位:", " ".join(f"{y}:{v:.2f}" for y, v in s.groupby(s.index.year).median().items()))
