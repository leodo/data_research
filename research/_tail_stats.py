# -*- coding: utf-8 -*-
"""尾盘信号研究：条件统计（日频口径）。

信号（t 日收盘可知）：
  widen  = Δ基差(db_bp) < 0        —— 贴水扩大
  ivup   = Δ隐波(div)   > 0        —— 隐波上升
  both   = widen & ivup
目标：
  r_next = 现货 t+1 收盘 / t 收盘 - 1（%）
同时给出：
  - 分位数阈值版（expanding 33/67 分位，避免全样本前视）
  - 控制当日现货涨跌后的回归（Newey-West t）
  - 残差化信号（对当日现货涨跌回归取残差）
  - 分年度稳定性
  - 「收盘基差 - 结算基差」尾盘近似信号（结算价=最后一小时成交量加权均价）
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from _stats_common import mean_stats, ols_hac, wilson  # noqa: E402

RES = Path(__file__).resolve().parent
PANEL = RES / "_tail_panel.csv"


# ---------------------------------------------------------------- 工具
def expanding_q(s, q, min_periods=120):
    return s.expanding(min_periods=min_periods).quantile(q).shift(1)


def cell(df, mask, label):
    d = df[mask]
    return {"label": label, **mean_stats(d["r_next"])}


# ---------------------------------------------------------------- 主流程
def main():
    p = pd.read_csv(PANEL, parse_dates=["date"])
    p["widen"] = p["db_bp"] < 0
    p["ivup"] = p["div"] > 0
    p["both"] = p["widen"] & p["ivup"]
    p["tail_proxy_bp"] = (p["fut_close"] - p["fut_settle"]) / p["spot"] * 1e4
    p["tail_widen"] = p["tail_proxy_bp"] < 0
    p["db5"] = p["db5_bp"]
    p["div5"] = p.groupby("product")["iv"].diff(5)
    out = {"meta": {"generated_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "panel": str(PANEL), "rows": int(len(p))}}

    # 1) 基准
    out["unconditional"] = {k: mean_stats(g["r_next"]) for k, g in p.groupby("product")}

    # 2) 符号 2x2
    sign = {}
    for prod, g in p.groupby("product"):
        g = g.dropna(subset=["db_bp", "div", "r_next"])
        cells = {}
        for w in (True, False):
            for v in (True, False):
                cells[f"{'贴水扩大' if w else '贴水收窄'}|{'隐波升' if v else '隐波降'}"] = \
                    mean_stats(g.loc[(g["widen"] == w) & (g["ivup"] == v), "r_next"])
        rest = mean_stats(g.loc[~g["both"], "r_next"])
        both = mean_stats(g.loc[g["both"], "r_next"])
        # 差异检验：both vs rest，Welch t
        a = g.loc[g["both"], "r_next"].dropna()
        b = g.loc[~g["both"], "r_next"].dropna()
        welch = (a.mean() - b.mean()) / np.sqrt(a.var(ddof=1) / len(a) + b.var(ddof=1) / len(b))
        sign[prod] = {"cells": cells, "both": both, "rest": rest,
                      "diff_both_minus_rest": round(float(a.mean() - b.mean()), 3),
                      "welch_t": round(float(welch), 2)}
    out["sign_2x2"] = sign

    # 3) 分位阈值（expanding 33/67）
    qstats = {}
    for prod, g in p.groupby("product"):
        g = g.copy()
        g["db_lo"] = expanding_q(g["db_bp"], 0.33)
        g["div_hi"] = expanding_q(g["div"], 0.67)
        g["db_large"] = g["db_bp"] < g["db_lo"]
        g["div_large"] = g["div"] > g["div_hi"]
        g = g.dropna(subset=["db_large", "div_large", "r_next"])
        cells = {}
        for a_ in (True, False):
            for b_ in (True, False):
                cells[f"db{'W' if a_ else 'n'}_iv{'U' if b_ else 'd'}"] = \
                    mean_stats(g.loc[(g["db_large"] == a_) & (g["div_large"] == b_), "r_next"])
        qstats[prod] = {"cells": cells,
                        "threshold_note": "expanding(min120) 33% / 67%，前一日阈值，无前视"}
    out["tercile_2x2"] = qstats

    # 4) 回归（控制当日涨跌）
    reg = {}
    for prod, g in p.groupby("product"):
        g = g.dropna(subset=["r_next", "db_bp", "div", "spot_ret"]).copy()
        g["db_z"] = (g["db_bp"] - g["db_bp"].mean()) / g["db_bp"].std()
        g["div_z"] = (g["div"] - g["div"].mean()) / g["div"].std()
        g["ret_z"] = (g["spot_ret"] - g["spot_ret"].mean()) / g["spot_ret"].std()
        X = np.column_stack([np.ones(len(g)), g["db_z"], g["div_z"], g["ret_z"]])
        m1 = ols_hac(g["r_next"].values, X)
        X2 = np.column_stack([np.ones(len(g)), g["db_z"], g["div_z"], g["ret_z"],
                              g["db_z"] * g["div_z"]])
        m2 = ols_hac(g["r_next"].values, X2)
        reg[prod] = {"cols": ["const", "db_z", "div_z", "spot_ret_z"],
                     "m1": m1, "cols_int": ["const", "db_z", "div_z", "spot_ret_z", "db_z*div_z"],
                     "m2": m2}
    out["regression"] = reg

    # 5) 同日涨跌分组内的 2x2（排除“只是跌了一天”的解释）
    within = {}
    for prod, g in p.groupby("product"):
        g = g.dropna(subset=["db_bp", "div", "r_next", "spot_ret"])
        block = {}
        for up, lab in ((True, "当日涨"), (False, "当日跌")):
            gg = g.loc[(g["spot_ret"] > 0) == up]
            block[lab] = {"both": mean_stats(gg.loc[gg["both"], "r_next"]),
                          "rest": mean_stats(gg.loc[~gg["both"], "r_next"]),
                          "n": int(len(gg))}
        within[prod] = block
    out["within_day"] = within

    # 6) 残差化信号：Δ基差 / Δ隐波 对当日现货涨跌回归取残差
    resid = {}
    for prod, g in p.groupby("product"):
        g = g.dropna(subset=["db_bp", "div", "r_next", "spot_ret"]).copy()
        for col, name in (("db_bp", "db_resid"), ("div", "div_resid")):
            X = np.column_stack([np.ones(len(g)), g["spot_ret"]])
            beta = np.linalg.lstsq(X, g[col].values, rcond=None)[0]
            g[name] = g[col].values - X @ beta
        g["rw"] = g["db_resid"] < 0
        g["ru"] = g["div_resid"] > 0
        g["rboth"] = g["rw"] & g["ru"]
        resid[prod] = {"both": mean_stats(g.loc[g["rboth"], "r_next"]),
                       "rest": mean_stats(g.loc[~g["rboth"], "r_next"]),
                       "widen_only": mean_stats(g.loc[g["rw"] & ~g["ru"], "r_next"]),
                       "ivup_only": mean_stats(g.loc[~g["rw"] & g["ru"], "r_next"]),
                       "corr_db_resid_ret": round(float(g["db_resid"].corr(g["r_next"])), 3),
                       "corr_div_resid_ret": round(float(g["div_resid"].corr(g["r_next"])), 3)}
    out["residualized"] = resid

    # 7) 分年度稳定性（both 组均值 / 非both）
    yearly = {}
    for prod, g in p.groupby("product"):
        g = g.dropna(subset=["r_next", "db_bp", "div"]).copy()
        g["year"] = g["date"].dt.year
        rows = {}
        for y, gy in g.groupby("year"):
            a = gy.loc[gy["both"], "r_next"].dropna()
            if len(a) >= 10:
                rows[int(y)] = {"n_both": int(len(a)),
                                "mean_both": round(float(a.mean()), 3),
                                "up_both": round(float((a > 0).mean() * 100), 1),
                                "mean_rest": round(float(gy.loc[~gy["both"], "r_next"].mean()), 3),
                                "mean_all": round(float(gy["r_next"].mean()), 3)}
        yearly[prod] = rows
    out["yearly"] = yearly

    # 8) 5 日口径（趋势而非单日）
    five = {}
    for prod, g in p.groupby("product"):
        g = g.dropna(subset=["db5", "div5", "r_next"]).copy()
        g["w5"] = g["db5"] < 0
        g["u5"] = g["div5"] > 0
        g["b5"] = g["w5"] & g["u5"]
        five[prod] = {"both": mean_stats(g.loc[g["b5"], "r_next"]),
                      "rest": mean_stats(g.loc[~g["b5"], "r_next"]),
                      "widen_only": mean_stats(g.loc[g["w5"] & ~g["u5"], "r_next"]),
                      "ivup_only": mean_stats(g.loc[~g["w5"] & g["u5"], "r_next"])}
    out["five_day"] = five

    # 9) 收盘基差 - 结算基差（尾盘近似，结算价=最后一小时 VWAP）
    tail = {}
    for prod, g in p.groupby("product"):
        g = g.dropna(subset=["tail_proxy_bp", "r_next"]).copy()
        g["tw"] = g["tail_proxy_bp"] < 0
        g["ti"] = g["div"] > 0
        g["tb"] = g["tw"] & g["ti"]
        tail[prod] = {"desc": mean_stats(g["tail_proxy_bp"]),
                      "tail_widen": mean_stats(g.loc[g["tw"], "r_next"]),
                      "tail_narrow": mean_stats(g.loc[~g["tw"], "r_next"]),
                      "corr_tail_ret_next": round(float(g["tail_proxy_bp"].corr(g["r_next"])), 3),
                      "both_tail_iv": mean_stats(g.loc[g["tb"], "r_next"]),
                      "n_both": int(g["tb"].sum())}
    out["tail_proxy"] = tail

    # 10) 强信号：Δ基差 / Δ隐波 同时超过过去 250 日 1 个标准差
    strong = {}
    for prod, g in p.groupby("product"):
        g = g.sort_values("date").copy()
        g["db_sd"] = g["db_bp"].rolling(250, min_periods=120).std().shift(1)
        g["div_sd"] = g["div"].rolling(250, min_periods=120).std().shift(1)
        g["sw"] = g["db_bp"] < -g["db_sd"]
        g["su"] = g["div"] > g["div_sd"]
        g["sb"] = g["sw"] & g["su"]
        d = g.dropna(subset=["sb", "r_next"])
        strong[prod] = {"both": mean_stats(d.loc[d["sb"], "r_next"]),
                        "rest": mean_stats(d.loc[~d["sb"], "r_next"]),
                        "freq_pct": round(float(d["sb"].mean() * 100), 1)}
    out["strong"] = strong

    (RES / "_tail_stats.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                          encoding="utf-8")

    # 控制台摘要
    def fmt(st):
        return (f"n={st['n']:>3}  mean={st['mean']:>6.3f}%  med={st['med']:>6.3f}%  "
                f"up={st['up']:>5.1f}%  t={st['t']:>5.2f}")

    for prod in ("IC", "IM"):
        print(f"\n===== {prod} 无条件: {fmt(out['unconditional'][prod])}")
        for k, v in out["sign_2x2"][prod]["cells"].items():
            print(f"  {k:>16}: {fmt(v)}")
        print(f"  both-rest={out['sign_2x2'][prod]['diff_both_minus_rest']:+.3f}% "
              f"(Welch t={out['sign_2x2'][prod]['welch_t']})")
        print(f"  回归 m1 beta={out['regression'][prod]['m1']['beta']} "
              f"t={out['regression'][prod]['m1']['t']} R2={out['regression'][prod]['m1']['r2']}")
        print(f"  回归 m2 beta={out['regression'][prod]['m2']['beta']} "
              f"t={out['regression'][prod]['m2']['t']} R2={out['regression'][prod]['m2']['r2']}")
        print(f"  当日涨: {fmt(out['within_day'][prod]['当日涨']['both'])} | "
              f"当日跌: {fmt(out['within_day'][prod]['当日跌']['both'])}")
        print(f"  残差 both: {fmt(out['residualized'][prod]['both'])}")
        print(f"  尾盘近似 both: {fmt(out['tail_proxy'][prod]['both_tail_iv'])} "
              f"(n={out['tail_proxy'][prod]['n_both']}) corr={out['tail_proxy'][prod]['corr_tail_ret_next']}")


if __name__ == "__main__":
    main()
