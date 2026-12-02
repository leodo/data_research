# -*- coding: utf-8 -*-
"""补充：把次日收益拆成隔夜跳空（open_{t+1}/close_t-1）与日内（close_{t+1}/open_{t+1}-1）。

数据：新浪指数日线（scale=240，1023 根，约 2022-09 起，含 open）。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from _sina_common import index_kline  # noqa: E402
from _stats_common import mean_stats as stats  # noqa: E402

RES = Path(__file__).resolve().parent
BARS = RES / "_bars"


def daily(sym: str) -> dict[str, dict]:
    f = BARS / f"idx_daily_{sym}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    rows = index_kline(sym, "240", 1023)
    f.write_text(json.dumps({r["day"]: r for r in rows}, ensure_ascii=False), encoding="utf-8")
    return {r["day"]: r for r in rows}



def main():
    p = pd.read_csv(RES / "_tail_panel.csv", parse_dates=["date"])
    p["ds"] = p["date"].dt.strftime("%Y-%m-%d")
    out = {}
    for prod, sym in (("IC", "sh000905"), ("IM", "sh000852")):
        d = daily(sym)
        ks = sorted(d)
        nxt = {ks[i]: ks[i + 1] for i in range(len(ks) - 1)}
        g = p[p["product"] == prod].copy()
        g["nd"] = g["ds"].map(nxt)
        g = g.dropna(subset=["nd"])
        g["nopen"] = [float(d[x]["open"]) for x in g["nd"]]
        g["nclose"] = [float(d[x]["close"]) for x in g["nd"]]
        g["gap"] = (g["nopen"] / g["spot"] - 1) * 100
        g["intra"] = (g["nclose"] / g["nopen"] - 1) * 100
        g = g.dropna(subset=["db_bp", "div"])
        w = g["db_bp"] < 0
        u = g["div"] > 0
        g["full"] = (g["nclose"] / g["spot"] - 1) * 100
        cells = {}
        for a, b in ((True, True), (True, False), (False, True), (False, False)):
            m = (w == a) & (u == b)
            cells[f"{'贴水扩大' if a else '贴水收窄'}|{'隐波升' if b else '隐波降'}"] = {
                "gap": stats(g.loc[m, "gap"]), "intra": stats(g.loc[m, "intra"]),
                "full": stats(g.loc[m, "full"]),
            }
        out[prod] = {"n": int(len(g)), "cells": cells}
    (RES / "_tail_gap.json").write_text(json.dumps(out, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
