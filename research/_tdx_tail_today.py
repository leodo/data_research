# -*- coding: utf-8 -*-
"""今日（2026-12-02）尾盘 20 分钟：贴水变化 + MO2703 ATM 隐波变化（TDX 5 分钟线）。

口径：14:40 与 15:00 两个 5 分钟 bar 的收盘价；期指 IM2612 / 现货 000852（新浪 5 分钟）；
      期权用 MO2703 最近平值的 4 个报价（C/P 各 2 档）中位数，BS 反推（r=2%）。
"""
from __future__ import annotations

import json
import re
from datetime import date

import numpy as np

from _tdx_common import Period, bars, connect, instruments  # noqa: E402
from workbench.option_core import bs_iv, third_friday  # noqa: E402

from _sina_common import fut_minline, index_kline  # noqa: E402

EXP = third_friday(2027, 3)


def sina5(sym):
    return {r["day"][:16]: float(r["close"]) for r in index_kline(sym, "5", 100)}


fut = {r["d"][:16]: float(r["c"]) for r in fut_minline("IM2612", "5")}
spot = sina5("sh000852")
for d in ("2026-12-02", "2026-12-01"):
    f0, f1 = fut.get(f"{d} 14:40"), fut.get(f"{d} 15:00")
    s0, s1 = spot.get(f"{d} 14:40"), spot.get(f"{d} 15:00")
    if None in (f0, f1, s0, s1):
        continue
    b0, b1 = (f0 / s0 - 1) * 1e4, (f1 / s1 - 1) * 1e4
    print(f"{d} IM2612 基差 14:40={b0:.1f}bp 15:00={b1:.1f}bp  Δ={b1-b0:+.1f}bp", flush=True)

# 期权：MO2703 平值附近
with connect() as c:
    items = instruments(c, 7)
    mo = []
    for x in items:
        m = re.match(r"MO2703-([CP])-(\d+)$", x.name)
        if m and 5800 <= float(m.group(2)) <= 6800:
            mo.append((x.code, m.group(1), float(m.group(2))))
    print("contracts", len(mo), flush=True)
    prices = {}
    for code, cp, K in mo:
        rows = bars(c, 7, code, Period.MIN_5, 20)
        prices[code] = {b.datetime.strftime("%Y-%m-%d %H:%M"): (float(b.close), float(b.vol or 0))
                        for b in rows}
    for d in ("2026-12-02", "2026-12-01"):
        s0, s1 = spot.get(f"{d} 14:40"), spot.get(f"{d} 15:00")
        if not s0 or not s1:
            continue
        T = (EXP - date.fromisoformat(d)).days / 365
        res = {}
        for hm, S in (("14:40", s0), ("15:00", s1)):
            cand = []
            for code, cp, K in mo:
                bar = prices[code].get(f"{d} {hm}")
                if not bar:
                    continue
                px, vol = bar
                if px <= 0 or vol <= 0:
                    continue
                iv = bs_iv(px, S, K, T, cp == "C")
                if iv and 0.05 < iv < 3:
                    cand.append((abs(K / S - 1), iv))
            cand.sort()
            if len(cand) >= 3:
                res[hm] = float(np.median([v for _, v in cand[:4]])) * 100
                res[hm + "_n"] = len(cand[:4])
        if "14:40" in res and "15:00" in res:
            print(f"{d} MO2703 ATM IV 14:40={res['14:40']:.2f}% 15:00={res['15:00']:.2f}% "
                  f"Δ={res['15:00']-res['14:40']:+.2f}pt n={res.get('14:40_n')}/{res.get('15:00_n')}",
                  flush=True)
