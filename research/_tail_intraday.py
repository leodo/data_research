# -*- coding: utf-8 -*-
"""尾盘信号研究：日内 30/15 分钟口径（数据可得范围内的真·尾盘）。

数据源：新浪期货分钟线（type=30/15）+ 新浪指数分钟线（scale=30/15），
         每品种约 1023 根，30 分钟≈127 个交易日、15 分钟≈64 个交易日。
口径：
  tail basis = (F_15:00/S_15:00 - 1) - (F_14:30/S_14:30 - 1)   [30 分钟版]
             = (F_15:00/S_15:00 - 1) - (F_14:45/S_14:45 - 1)   [15 分钟版]
  next-day return = 现货 t+1 收盘 / t 收盘 - 1
注意：期权隐波日内历史不可得，这里的 Δ隐波仍是日频（收盘对收盘），仅作分层。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from _sina_common import fut_minline, index_kline  # noqa: E402

RES = Path(__file__).resolve().parent
BARS = RES / "_bars"
BARS.mkdir(exist_ok=True)


def fut_bars(sym: str, typ: str) -> list[dict]:
    f = BARS / f"fut_{sym}_{typ}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    rows = fut_minline(sym, typ)
    f.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return rows


def idx_bars(sym: str, scale: str) -> list[dict]:
    f = BARS / f"idx_{sym}_{scale}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    rows = index_kline(sym, scale, 1023)
    f.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return rows


def at(rows_by_ts: dict, ts: str):
    r = rows_by_ts.get(ts)
    if not isinstance(r, dict):
        return None
    v = r.get("c", r.get("close"))
    return float(v) if v is not None else None


def build(panel: pd.DataFrame, typ: str, t0: str, t1: str) -> pd.DataFrame:
    idx_sym = {"IC": "sh000905", "IM": "sh000852"}
    last_ts = {"30": ("14:30:00", "15:00:00"), "15": ("14:45:00", "15:00:00")}[typ]
    out = []
    for prod, g in panel.groupby("product"):
        g = g[(g["date"] >= t0) & (g["date"] <= t1)].copy()
        contracts = sorted(g["contract"].unique())
        ib = {}
        for r in idx_bars(idx_sym[prod], typ):
            ib.setdefault(pd.Timestamp(r["day"]).strftime("%Y-%m-%d"), {})[
                pd.Timestamp(r["day"]).strftime("%H:%M:%S")] = r
        fb = {}
        for c in contracts:
            for r in fut_bars(c, typ):
                fb.setdefault(c, {}).setdefault(pd.Timestamp(r["d"]).strftime("%Y-%m-%d"), {})[
                    pd.Timestamp(r["d"]).strftime("%H:%M:%S")] = r
        for _, row in g.iterrows():
            d = row["date"].strftime("%Y-%m-%d")
            fr = fb.get(row["contract"], {}).get(d, {})
            ir = ib.get(d, {})
            f0, f1 = at(fr, last_ts[0]), at(fr, last_ts[1])
            s0, s1 = at(ir, last_ts[0]), at(ir, last_ts[1])
            if None in (f0, f1, s0, s1):
                continue
            b0 = (f0 / s0 - 1) * 1e4
            b1 = (f1 / s1 - 1) * 1e4
            out.append({
                "date": row["date"], "product": prod, "contract": row["contract"],
                "f0": f0, "f1": f1, "s0": s0, "s1": s1,
                "basis0_bp": b0, "basis1_bp": b1, "tail_basis_bp": b1 - b0,
                "fut_tail_ret": (f1 / f0 - 1) * 100, "spot_tail_ret": (s1 / s0 - 1) * 100,
                "div": row["div"], "spot_ret": row["spot_ret"], "r_next": row["r_next"],
            })
    return pd.DataFrame(out)


def stats(df: pd.DataFrame, label: str) -> dict:
    res = {}
    for prod, g in df.groupby("product"):
        g = g.dropna(subset=["tail_basis_bp", "r_next"])
        x = g["tail_basis_bp"]
        y = g["r_next"]
        corr = x.corr(y)
        w = g["tail_basis_bp"] < 0
        both = w & (g["div"] > 0)
        def m(mask):
            z = g.loc[mask, "r_next"].dropna()
            if len(z) < 3:
                return {"n": int(len(z))}
            return {"n": int(len(z)), "mean": round(float(z.mean()), 3),
                    "med": round(float(z.median()), 3),
                    "up": round(float((z > 0).mean() * 100), 1),
                    "t": round(float(z.mean() / (z.std(ddof=1) / np.sqrt(len(z)))), 2)}
        # 回归：r_next ~ tail_basis_z + div_z + spot_ret_z
        gg = g.dropna(subset=["div", "spot_ret"]).copy()
        if len(gg) > 20:
            z = lambda s: (s - s.mean()) / s.std()
            X = np.column_stack([np.ones(len(gg)), z(gg["tail_basis_bp"]),
                                 z(gg["div"]), z(gg["spot_ret"])])
            beta = np.linalg.lstsq(X, gg["r_next"].values, rcond=None)[0]
            resid = gg["r_next"].values - X @ beta
            r2 = 1 - (resid @ resid) / ((gg["r_next"] - gg["r_next"].mean()) ** 2).sum()
            reg = {"beta": [round(float(b), 3) for b in beta], "r2": round(float(r2), 3)}
        else:
            reg = None
        res[prod] = {"n": int(len(g)), "corr_tail_next": round(float(corr), 3),
                     "tail_widen": m(w), "tail_narrow": m(~w),
                     "tail_widen_ivup": m(both), "n_both": int(both.sum()),
                     "reg": reg}
    print(f"\n== {label}")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


def main():
    panel = pd.read_csv(RES / "_tail_panel.csv", parse_dates=["date"])
    out = {}
    for typ, t0, label in (("30", "2026-05-28", "30 分钟（14:30→15:00）"),
                           ("15", "2026-08-27", "15 分钟（14:45→15:00）")):
        # 用日频面板里该窗口的主力合约序列
        df = build(panel, typ, t0, "2026-12-01")
        df.to_csv(RES / f"_tail_intraday_{typ}.csv", index=False, encoding="utf-8")
        out[typ] = stats(df, label)
    (RES / "_tail_intraday_stats.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\nsaved")


if __name__ == "__main__":
    main()
