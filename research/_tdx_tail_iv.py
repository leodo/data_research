# -*- coding: utf-8 -*-
"""用通达信 MAC-EX（7727）补「期权尾盘隐波」历史：MO2703（中证1000 股指期权，2027-03 到期）。

思路：
  1) 枚举 MO2703 全部 C/P 合约（TDX 内部代码，如 MO9309KH）；
  2) 每张合约取 30 分钟 K 线（一次 800 根 ≈ 100 天，覆盖 2026-07-21~12-02）；
  3) 每天 14:30 / 15:00 用 000852 指数 30 分钟收盘 + BS 反推 IV；
     只保留有成交量的 bar（vol>0），取最接近平值的 4 个报价中位数；
  4) ΔIV_tail = IV(15:00) − IV(14:30)。

输出：research/_tdx_tail_iv.csv
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import numpy as np
import pandas as pd

from _tdx_common import Period, bars, connect, instruments  # noqa: E402
from workbench.option_core import bs_iv, third_friday  # noqa: E402

RES = Path(__file__).resolve().parent
BARS = RES / "_bars" / "tdx_opt"
BARS.mkdir(parents=True, exist_ok=True)
EXPIRY = third_friday(2027, 3)      # MO2703 到期：2027-03 第三个周五


def bars_cached(c, market, code):
    f = BARS / f"{market}_{code}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    rows = bars(c, market, code, Period.MIN_30, 800)
    out = [[b.datetime.strftime("%Y-%m-%d %H:%M"), float(b.close), float(b.vol or 0)]
           for b in rows]
    f.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    time.sleep(0.3)
    return out


def main():
    idx = json.loads((RES / "_bars" / "idx_sh000852_30.json").read_text(encoding="utf-8"))
    spot = {}
    for r in idx:
        d, hm = r["day"].split(" ")
        spot[(d, hm[:5])] = float(r["close"])

    with connect() as c:
        print("host", getattr(c, "_host", None), flush=True)
        items = instruments(c, 7)
        mo = [x for x in items if "MO2703" in x.name]
        print("MO2703 contracts", len(mo), flush=True)
        rows, meta = {}, {}
        for x in mo:
            m = re.match(r"MO2703-([CP])-(\d+)$", x.name)
            if not m:
                continue
            K = float(m.group(2))
            if not (4000 <= K <= 9000):
                continue
            meta[x.code] = (m.group(1), K)
            try:
                rows[x.code] = {tuple(t.split(" ")): (px, vol)
                                for t, px, vol in bars_cached(c, 7, x.code)}
            except Exception as e:  # noqa: BLE001
                print("bars fail", x.code, type(e).__name__, str(e)[:80], flush=True)
        print("fetched contracts", len(rows), flush=True)

    out = []
    for d in sorted({k[0] for k in spot}):
        if d < "2026-07-21" or d > "2026-12-01":
            continue
        s0, s1 = spot.get((d, "14:30")), spot.get((d, "15:00"))
        if not s0 or not s1:
            continue
        T = (EXPIRY - pd.Timestamp(d).date()).days / 365.0
        rec = {"date": d, "spot14": s0, "spot15": s1}
        ok = True
        for hm, s in (("1430", s0), ("1500", s1)):
            cand = []
            for code, (cp, K) in meta.items():
                bar = rows.get(code, {}).get((d, {"1430": "14:30", "1500": "15:00"}[hm]))
                if not bar:
                    continue
                px, vol = bar
                if px <= 0 or vol <= 0:          # 无成交的 bar 视为陈旧
                    continue
                iv = bs_iv(px, s, K, T, cp == "C")
                if iv and 0.05 < iv < 3.0:
                    cand.append((abs(K / s - 1), iv))
            if len(cand) < 3:
                ok = False
                break
            cand.sort()
            ivs = [v for _, v in cand[:4]]
            rec[f"iv_{hm}"] = round(float(np.median(ivs)) * 100, 2)
            rec[f"n_{hm}"] = len(ivs)
            rec[f"near_{hm}"] = round(cand[0][0], 4)
        if not ok:
            continue
        rec["div_tail"] = round(rec["iv_1500"] - rec["iv_1430"], 2)
        out.append(rec)

    df = pd.DataFrame(out)
    # 清洗：平值最近行权价太远、IV 跳变过大
    bad = (df["near_1430"] > 0.03) | (df["near_1500"] > 0.03) | (df["div_tail"].abs() > 6)
    print("dropped", int(bad.sum()), flush=True)
    df = df[~bad].reset_index(drop=True)
    df.to_csv(RES / "_tdx_tail_iv.csv", index=False, encoding="utf-8")
    print(df.head(3).to_string(index=False))
    print(df.tail(3).to_string(index=False))
    print("n", len(df), df["date"].min(), df["date"].max())
    print("iv1430 mean/sd", round(df["iv_1430"].mean(), 2), round(df["iv_1430"].std(), 2),
          "div_tail mean/sd", round(df["div_tail"].mean(), 3), round(df["div_tail"].std(), 2))


if __name__ == "__main__":
    main()
