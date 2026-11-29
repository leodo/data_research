# -*- coding: utf-8 -*-
"""P0 探针：底部确认（bottom confirmation）候选定义比较。

现行 confirm（build_turning.py）：
    c1 = 收盘 > 20 日前收盘      （顺势）
    c2 = 200 日宽度 5 日变化 > 0
    c3 = NH-NL 5 日变化 > 0
本探针把它与「停止创新低 / 5 日转向 / RSI 回升 / 缩量 / 放量」等组合比较，
用顶底状态标签（botA/botB/botD/botC）判断哪种定义真的在底部转向时触发。

输出 data/confirm_probe.json；只读，不改生产。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from workbench.factor_utils import DATA, write_json_js

START = pd.Timestamp("2016-01-11")


def load() -> pd.DataFrame:
    hs = pd.read_csv(DATA / "mood_hs300.csv", parse_dates=["date"]).set_index("date")["hs300"]
    b = pd.read_csv(DATA / "mood_breadth.csv", parse_dates=["date"]).set_index("date")["pct_above_ma200"]
    n = pd.read_csv(DATA / "mood_breadth_extra.csv", parse_dates=["date"]).set_index("date")["nh_nl"]
    t = pd.read_csv(DATA / "mood_tech.csv", parse_dates=["date"]).set_index("date")[["rsi14", "bias20"]]
    amt = pd.read_csv(DATA / "mood_crowding.csv", parse_dates=["date"]).set_index("date")["total_amt_yi"]
    df = pd.DataFrame({"close": hs, "breadth": b, "nhnl": n, "rsi14": t["rsi14"],
                       "bias20": t["bias20"], "amt": amt})
    df = df[~df.index.duplicated(keep="last")].sort_index()
    return df


def labels(close: pd.Series) -> dict[str, pd.Series]:
    c = close.values.astype(float)
    n = len(c)
    out = {k: np.zeros(n, bool) for k in ["botD", "botC", "botA", "botB", "topD", "topC"]}
    f60 = np.full(n, np.nan)
    for i in range(n - 60):
        f60[i] = c[i + 60] / c[i] - 1
    for i in range(n):
        if 20 <= i < n - 20:
            w = c[i - 20:i + 21]
            out["botD"][i] = c[i] <= w.min() + 1e-9
            out["topD"][i] = c[i] >= w.max() - 1e-9
        if 60 <= i < n - 60:
            w = c[i - 60:i + 61]
            out["botC"][i] = c[i] <= np.quantile(w, 0.10) + 1e-9
            out["topC"][i] = c[i] >= np.quantile(w, 0.90) - 1e-9
        if i + 60 < n and np.isfinite(f60[i]):
            fut = c[i + 1:i + 61]
            out["botA"][i] = (fut.min() >= 0.98 * c[i]) and (f60[i] > 0)
            out["botB"][i] = (fut.min() >= c[i]) and (f60[i] > 0.03)
    return {k: pd.Series(v, index=close.index) for k, v in out.items()}


def auc(x: pd.Series, y: pd.Series) -> float:
    ok = x.notna() & y.notna()
    x, y = x[ok], y[ok].astype(bool)
    npos, nneg = int(y.sum()), int((~y).sum())
    if npos == 0 or nneg == 0:
        return float("nan")
    r = x.rank().values
    return float((r[y.values].sum() - npos * (npos + 1) / 2) / (npos * nneg))


def event_hit(score: pd.Series, lab: pd.Series, thr: int, dedup: int = 20) -> dict:
    ext = (score >= thr).fillna(False)
    first = ext & ~ext.shift(1, fill_value=False)
    keep, last = [], -10 ** 9
    for i in np.where(first.values)[0]:
        if i - last >= dedup:
            keep.append(i)
            last = i
    keep = np.array(keep, int)
    if len(keep) == 0:
        return {"n": 0, "hit": None, "base": None}
    y = lab.values.astype(bool)
    hit = sum(1 for i in keep if y[i:i + 21].any())
    base_idx = np.arange(20, len(y) - 20, dedup)
    base = sum(1 for i in base_idx if y[i:i + 21].any()) / max(1, len(base_idx))
    return {"n": int(len(keep)), "hit": round(hit / len(keep) * 100, 1),
            "base": round(base * 100, 1)}


def fwd_stats(score: pd.Series, close: pd.Series, h: int, dedup: int = 20) -> dict:
    fwd = close.shift(-h) / close - 1
    df = pd.DataFrame({"s": score, "r": fwd}).dropna()
    hi = df[df.s >= 1].iloc[::dedup]["r"]
    lo = df[df.s == 0].iloc[::dedup]["r"]
    return {"hi_n": len(hi), "hi_mean": round(float(hi.mean()) * 100, 2) if len(hi) else None,
            "hi_win": round(float((hi > 0).mean()) * 100, 1) if len(hi) else None,
            "lo_n": len(lo), "lo_mean": round(float(lo.mean()) * 100, 2) if len(lo) else None,
            "lo_win": round(float((lo > 0).mean()) * 100, 1) if len(lo) else None}


def main():
    df = load().loc[START:]
    c = df["close"]
    labs = labels(c)
    # 条件
    cond = {}
    cond["price20"] = (c > c.shift(20)).astype(int)
    cond["price5"] = (c > c.shift(5)).astype(int)
    cond["low_stop"] = (c > c.rolling(20, min_periods=20).min().shift(1)).astype(int)
    cond["low_stop5"] = ((c > c.rolling(20, min_periods=20).min().shift(1)) & (c > c.shift(5))).astype(int)
    cond["breadth5"] = (df["breadth"].diff(5) > 0).astype(int)
    cond["nhnl5"] = (df["nhnl"].diff(5) > 0).astype(int)
    cond["rsi30"] = ((df["rsi14"] > 30) & (df["rsi14"].shift(1) <= 30)).astype(int)
    cond["rsi40"] = (df["rsi14"] > 40).astype(int)
    amt5 = df["amt"].rolling(5, min_periods=3).mean()
    amt20 = df["amt"].rolling(20, min_periods=10).mean()
    cond["vol_contract"] = ((amt5 / amt20) < 0.8).astype(int)
    cond["vol_expand"] = ((amt5 / amt20) > 1.2).astype(int)

    # 组合
    combos = {
        "C0_现行(price20+breadth5+nhnl5)": ["price20", "breadth5", "nhnl5"],
        "V1(low_stop+breadth5+nhnl5)": ["low_stop", "breadth5", "nhnl5"],
        "V2(price5+breadth5+nhnl5)": ["price5", "breadth5", "nhnl5"],
        "V3(low_stop+price5+breadth5+nhnl5)": ["low_stop", "price5", "breadth5", "nhnl5"],
        "V4(low_stop+breadth5+nhnl5+vol_contract)": ["low_stop", "breadth5", "nhnl5", "vol_contract"],
        "V5(low_stop+breadth5+nhnl5+vol_expand)": ["low_stop", "breadth5", "nhnl5", "vol_expand"],
        "V6(rsi30+breadth5+nhnl5)": ["rsi30", "breadth5", "nhnl5"],
        "V7(low_stop+rsi40+breadth5+nhnl5)": ["low_stop", "rsi40", "breadth5", "nhnl5"],
        "V8(low_stop5+breadth5+nhnl5)": ["low_stop5", "breadth5", "nhnl5"],
    }
    # 校验 C0 与生产 confirm
    prod = pd.read_csv(DATA / "mood_turning.csv", parse_dates=["date"]).set_index("date")["confirm"].loc[START:]
    c0 = sum(cond[k] for k in combos["C0_现行(price20+breadth5+nhnl5)"])
    print("C0 vs 生产 confirm 相等率:", round(float((c0 == prod.reindex(c0.index)).mean()) * 100, 1), "%")

    rows = []
    for name, keys in combos.items():
        s = sum(cond[k] for k in keys)
        freq = round(float((s >= 1).mean()) * 100, 1)
        row = {"name": name, "keys": keys, "freq": freq, "max": int(s.max()),
               "auc": {lk: round(auc(s, labs[lk]), 3) for lk in ["botA", "botB", "botD", "botC"]},
               "hitD": event_hit(s, labs["botD"], 1), "hitC": event_hit(s, labs["botC"], 1),
               "fwd20": fwd_stats(s, c, 20), "fwd60": fwd_stats(s, c, 60)}
        # 分半
        for tag, (a, b) in {"first": ("2016", "2021"), "second": ("2022", "2026")}.items():
            ss = s.loc[a:b]
            row["auc_" + tag] = {lk: round(auc(ss, labs[lk].loc[a:b]), 3) for lk in ["botA", "botB", "botD"]}
        rows.append(row)

    out = {"meta": {"base_date": str(c.index[-1].date()), "start": str(START.date()),
                    "n": len(c), "note": "候选底部确认定义比较；只读，不改生产。"},
           "conditions_freq": {k: round(float(v.mean()) * 100, 1) for k, v in cond.items()},
           "rows": rows}
    write_json_js("confirm_probe", out, "CONFIRM_PROBE")
    print(f"written data/confirm_probe.json ({len(rows)} combos)")
    print(f"{'combo':40s} {'freq':>5s} {'botA':>6s} {'botB':>6s} {'botD':>6s} {'botC':>6s} {'hitD':>12s} {'fwd20hi':>8s}")
    for r in rows:
        print(f"{r['name']:40s} {r['freq']:5.1f} {r['auc']['botA']:6.3f} {r['auc']['botB']:6.3f} "
              f"{r['auc']['botD']:6.3f} {r['auc']['botC']:6.3f} "
              f"{str(r['hitD']['hit'])+'/'+str(r['hitD']['base']):>12s} {str(r['fwd20']['hi_mean']):>8s}")


if __name__ == "__main__":
    main()
