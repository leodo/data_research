# -*- coding: utf-8 -*-
"""今日读数：MO/IO 期权 ATM 隐波（最近到期月、ATM 附近 4 个报价中位数）。

12-01 用 CFFEX 日行情（官方收盘），12-02 用 futsseapi 实时快照（已收盘）；
两者同口径，便于比较当日隐波变化。
"""
from __future__ import annotations

import io
import re
from datetime import datetime

import pandas as pd

from workbench import option_core as oc

SPOT = {"MO": 6195.445, "IO": 4082.268}     # 12-01 000852 / 000300 收盘
SPOT2 = {"MO": 6281.685, "IO": 4076.092}    # 12-02 快照实时价


def atm_from_rows(rows, prefix: str, spot: float, date_s: str):
    """rows: [(expiry, cp, K, price, vol)]"""
    def num(x):
        try:
            return float(x)
        except Exception:
            return None
    cand = []
    for exp, cp, K, p, vol in rows:
        T = oc._T(exp, date_s)
        p, vol = num(p), num(vol)
        if T <= 0 or not p or p <= 0 or not vol or vol <= 0:
            continue
        if abs(K / spot - 1) > 0.05:
            continue
        iv = oc.bs_iv(float(p), spot, float(K), T, cp == "C")
        if iv:
            cand.append((exp, K, iv))
    if not cand:
        return None, 0
    near = min(e for e, _, _ in cand)
    sub = sorted((abs(K / spot - 1), iv) for e, K, iv in cand if e == near)
    ivs = [v for _, v in sub[:4]]
    return float(pd.Series(ivs).median() * 100), len(ivs)


def day_rows(ds: str):
    from workbench.pipeline import build_futures as bf
    raw = bf._http_get(bf.QUOTE_URL.format(ym=ds[:6], dd=ds[6:], ds=ds))
    df = pd.read_csv(io.BytesIO(raw), encoding="gbk")
    df.columns = [str(c).strip() for c in df.columns]
    cols = list(df.columns)
    out = []
    for _, r in df.iterrows():
        code = str(r[cols[0]]).strip()
        m = re.match(r"^(MO|IO)(\d{4})-([CP])-(\d+)$", code)
        if not m:
            continue
        exp = oc.third_friday(2000 + int(m.group(2)[:2]), int(m.group(2)[2:]))
        out.append((m.group(1), exp, m.group(3), float(m.group(4)), r[cols[8]], r[cols[4]]))
    return out


# 12-01 官方
rows = day_rows("20261201")
for pfx in ("MO", "IO"):
    sub = [(e, c, K, p, v) for p_, e, c, K, p, v in rows if p_ == pfx]
    iv, n = atm_from_rows(sub, pfx, SPOT[pfx], "2026-12-01")
    print("2026-12-01", pfx, "atm_iv", None if iv is None else round(iv, 2), "n", n)

# 12-02 实时快照（已收盘）
today = datetime.now()
snap = oc.em_cffex_snapshot()
for pfx in ("MO", "IO"):
    sub = []
    for q in snap:
        m = re.match(rf"^{pfx}(\d{{4}})-([CP])-(\d+)$", str(q.get("dm", "")).strip())
        if not m:
            continue
        exp = oc.third_friday(2000 + int(m.group(1)[:2]), int(m.group(1)[2:]))
        sub.append((exp, m.group(2), float(m.group(3)), q.get("p"), q.get("vol")))
    iv, n = atm_from_rows(sub, pfx, SPOT2[pfx], today.strftime("%Y-%m-%d"))
    print(today.strftime("%Y-%m-%d"), pfx, "atm_iv", None if iv is None else round(iv, 2), "n", n)
