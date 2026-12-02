# -*- coding: utf-8 -*-
"""合并 TDX 尾盘 IV 与尾盘基差/次日收益，做条件统计（IM，2026-07-24~12-01）。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from _stats_common import mean_stats, ols_hac  # noqa: E402

RES = Path(__file__).resolve().parent

stats = mean_stats


iv = pd.read_csv(RES / "_tdx_tail_iv.csv", parse_dates=["date"]).set_index("date")
tail = pd.read_csv(RES / "_tail_intraday_30.csv", parse_dates=["date"])
tail = tail[tail["product"] == "IM"].set_index("date")
panel = pd.read_csv(RES / "_tail_panel.csv", parse_dates=["date"])
panel = panel[panel["product"] == "IM"].set_index("date")

df = iv.join(tail[["tail_basis_bp", "r_next", "spot_ret", "div"]], how="inner")
df = df.join(panel[["spot_ret", "r_next", "div"]], rsuffix="_p")
print("merged n", len(df), df.index.min().date(), df.index.max().date())
print(df[["iv_1430", "div_tail", "tail_basis_bp", "r_next", "div"]].describe().round(2).to_string())

df["tail_widen"] = df["tail_basis_bp"] < 0
df["tail_ivup"] = df["div_tail"] > 0
df["both"] = df["tail_widen"] & df["tail_ivup"]
df["daily_ivup"] = df["div"] > 0
df["both_daily"] = df["tail_widen"] & df["daily_ivup"]

out = {"n": int(len(df)), "range": [str(df.index.min().date()), str(df.index.max().date())]}
for name, cond in (("tail_widen", df["tail_widen"]), ("tail_narrow", ~df["tail_widen"]),
                   ("tail_ivup", df["tail_ivup"]), ("tail_ivdown", ~df["tail_ivup"]),
                   ("both", df["both"]), ("rest", ~df["both"]),
                   ("both_daily", df["both_daily"]), ("all", pd.Series(True, index=df.index))):
    out[name] = stats(df.loc[cond, "r_next"])

out["corr"] = {
    "div_tail_vs_rnext": round(float(df["div_tail"].corr(df["r_next"])), 3),
    "basis_vs_rnext": round(float(df["tail_basis_bp"].corr(df["r_next"])), 3),
    "div_tail_vs_div_daily": round(float(df["div_tail"].corr(df["div"])), 3),
    "div_tail_vs_iv1430": round(float(df["div_tail"].corr(df["iv_1430"])), 3),
}
z = lambda s: (s - s.mean()) / s.std()
df2 = df.dropna(subset=["r_next", "tail_basis_bp", "div_tail", "spot_ret"])
X = np.column_stack([np.ones(len(df2)), z(df2["tail_basis_bp"]), z(df2["div_tail"]),
                     z(df2["spot_ret"])])
out["reg"] = {"beta": None, "t": None}
reg = ols_hac(df2["r_next"].values, X)
out["reg"] = {"cols": ["const", "tail_basis_z", "div_tail_z", "spot_ret_z"],
              "beta": reg["beta"], "t": reg["t"], "n": reg["n"]}

print(json.dumps(out, ensure_ascii=False, indent=1))
(RES / "_tdx_tail_stats.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                          encoding="utf-8")
