# -*- coding: utf-8 -*-
"""P3 收尾：阈值敏感性、事件收益/成本、慢变量组合、滞后敏感性、与底部反转确认的交互。

只读、零网络。输出 data/bottom_final.json。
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
TRAIN_END = pd.Timestamp("2021-12-31")
TEST_START = pd.Timestamp("2022-01-01")
COST = 0.001  # 单次往返 10bp


def fnum(v, nd=3):
    return round(float(v), nd) if v is not None and np.isfinite(v) else None


def load():
    f = pd.read_csv(DATA / "factor_matrix.csv", index_col=0, parse_dates=True)
    m = json.loads((DATA / "mood_data.json").read_text(encoding="utf-8"))
    hs = pd.Series({pd.Timestamp(d): float(v) for d, v in m["hs300_close"]}).sort_index()
    t = pd.DataFrame(m["turning_panel"]["history"])
    t["date"] = pd.to_datetime(t["date"])
    t = t.set_index("date")
    comp = pd.DataFrame(m["composite"]["history"])
    comp["date"] = pd.to_datetime(comp["date"])
    comp = comp.set_index("date")["score"].astype(float).reindex(hs.index).ffill()
    scores = {
        "below_net": f["below_net__pct_exp"].reindex(hs.index),
        "margin_index": f["margin_index__pct_exp"].reindex(hs.index),
        "composite": 100 - comp,
        "resonance": t["bottom"].astype(float).reindex(hs.index),
    }
    scores["combo2"] = (scores["below_net"] + scores["margin_index"]) / 2
    scores["combo3"] = (scores["below_net"] + scores["margin_index"] + scores["composite"]) / 3
    scores["combo4"] = (scores["below_net"] + scores["margin_index"]
                        + scores["composite"] + scores["resonance"]) / 4
    return hs, scores, t


def labels(close: pd.Series, half: int, q: float | None) -> pd.Series:
    c = close.values.astype(float)
    n = len(c)
    out = np.zeros(n, bool)
    for i in range(n):
        if i < half or i + half >= n:
            continue
        w = c[i - half:i + half + 1]
        out[i] = (c[i] <= w.min() + 1e-9) if q is None else (c[i] <= np.quantile(w, q) + 1e-9)
    return pd.Series(out, index=close.index)


def auc(x, y):
    ok = x.notna() & y.notna()
    x, y = x[ok], y[ok].astype(bool)
    npos, nneg = int(y.sum()), int((~y).sum())
    if npos < 5 or nneg < 20:
        return float("nan")
    r = x.rank().values
    return float((r[y.values].sum() - npos * (npos + 1) / 2) / (npos * nneg))


def event_stats(score, hs, bc, bd, thr, dedup=20):
    # 关键：hs/bc/bd 必须与 score 的索引对齐，否则 keep 的位置会错到 2002 年
    idx = score.index
    c = hs.reindex(idx).values.astype(float)
    yb = bc.reindex(idx).values.astype(bool)
    yd = bd.reindex(idx).values.astype(bool)
    ext = (score >= thr).fillna(False)
    first = ext & ~ext.shift(1, fill_value=False)
    keep, last = [], -10 ** 9
    for i in np.where(first.values)[0]:
        if i - last >= dedup:
            keep.append(i)
            last = i
    keep = np.array(keep, int)
    n = len(c)
    if not len(keep):
        return {"n": 0}
    def fwd(i, h):
        return c[i + h] / c[i] - 1 if i + h < n else np.nan
    r20 = np.array([fwd(i, 20) for i in keep])
    r60 = np.array([fwd(i, 60) for i in keep])
    r20 = r20[np.isfinite(r20)]
    r60 = r60[np.isfinite(r60)]
    hitD = sum(1 for i in keep if yd[i:i + 21].any())
    hitC = sum(1 for i in keep if yb[i:i + 21].any())
    base_idx = np.arange(20, n - 20, dedup)
    baseD = np.mean([yd[i:i + 21].any() for i in base_idx])
    baseC = np.mean([yb[i:i + 21].any() for i in base_idx])
    base_r60 = np.array([fwd(i, 60) for i in base_idx])
    base_r60 = base_r60[np.isfinite(base_r60)]
    return {
        "n": int(len(keep)),
        "hitD": round(hitD / len(keep) * 100, 1),
        "hitC": round(hitC / len(keep) * 100, 1),
        "baseD": round(float(baseD) * 100, 1), "baseC": round(float(baseC) * 100, 1),
        "mean20": round(float(r20.mean()) * 100, 2) if len(r20) else None,
        "win20": round(float((r20 > 0).mean()) * 100, 1) if len(r20) else None,
        "mean60": round(float(r60.mean()) * 100, 2) if len(r60) else None,
        "win60": round(float((r60 > 0).mean()) * 100, 1) if len(r60) else None,
        "net60": round(float(r60.mean()) * 100 - COST * 100, 2) if len(r60) else None,
        "base_mean60": round(float(base_r60.mean()) * 100, 2) if len(base_r60) else None,
        "thr": round(float(thr), 1),
    }


def main():
    hs, scores, turn = load()
    bc = labels(hs, 60, 0.10)
    bd = labels(hs, 20, None)
    bc_core = turn["bc_core"].astype(bool).reindex(hs.index).fillna(False)

    out = {"meta": {"base_date": str(hs.index[-1].date()), "start": str(START.date()),
                    "train_end": str(TRAIN_END.date()), "test_start": str(TEST_START.date()),
                    "cost": COST, "note": "只读描述性统计；事件 hold 20/60 日，成本 10bp 往返。"},
           "thresholds": [], "combo": [], "lag": [], "interaction": []}

    for key, s in scores.items():
        s = s.loc[START:]
        a_c, a_d = auc(s, bc.reindex(s.index)), auc(s, bd.reindex(s.index))
        tr = s.loc[:TRAIN_END]
        te = s.loc[TEST_START:]
        a_tr = auc(tr, bc.reindex(tr.index))
        thr_tr = float(tr.dropna().quantile(0.90)) if tr.notna().sum() >= 200 else np.nan
        test_ev = event_stats(te, hs, bc, bd, thr_tr) if np.isfinite(thr_tr) else {"n": 0}
        row = {"key": key, "auc_C": fnum(a_c), "auc_D": fnum(a_d),
               "train_C": fnum(a_tr), "test_C": fnum(auc(te, bc.reindex(te.index))),
               "test_D": fnum(auc(te, bd.reindex(te.index))),
               "thresholds": {}, "test": test_ev}
        for q in (0.80, 0.85, 0.90, 0.95):
            thr = float(s.dropna().quantile(q))
            ev = event_stats(s, hs, bc, bd, thr)
            row["thresholds"][f"{q:.2f}"] = ev
        out["thresholds"].append(row)
        print(f"{key:14s} C={a_c:.3f} D={a_d:.3f} trainC={a_tr:.3f} "
              f"testC={row['test_C']} testD={row['test_D']} "
              f"q90: n={row['thresholds']['0.90'].get('n')} hitD={row['thresholds']['0.90'].get('hitD')} "
              f"mean60={row['thresholds']['0.90'].get('mean60')} net60={row['thresholds']['0.90'].get('net60')}")

    # 滞后敏感性（只对日频/ffill 分数）
    for key in ("below_net", "margin_index", "composite", "combo2", "combo3"):
        s = scores[key].loc[START:]
        row = {"key": key, "shift": {}}
        for k in (0, 1, 5, 20):
            ss = s.shift(k)
            row["shift"][str(k)] = {"C": fnum(auc(ss, bc.reindex(ss.index))),
                                    "D": fnum(auc(ss, bd.reindex(ss.index)))}
        out["lag"].append(row)
        print("lag", key, row["shift"])

    # 交互：慢变量 top decile 事件中，bc_core 是否成立
    for key in ("below_net", "margin_index", "combo2", "combo3", "resonance"):
        s = scores[key].loc[START:]
        idx = s.index
        c = hs.reindex(idx).values.astype(float)
        core = bc_core.reindex(idx).values.astype(bool)
        yb = bc.reindex(idx).values.astype(bool)
        yd = bd.reindex(idx).values.astype(bool)
        n = len(c)
        thr = float(s.dropna().quantile(0.90))
        ext = (s >= thr).fillna(False)
        first = ext & ~ext.shift(1, fill_value=False)
        keep, last = [], -10 ** 9
        for i in np.where(first.values)[0]:
            if i - last >= 20:
                keep.append(i)
                last = i
        keep = np.array(keep, int)
        if not len(keep):
            continue
        groups = {"with_core": [], "no_core": []}
        for i in keep:
            w = core[i:i + 6]
            if w.any():
                # 实际入场应等到底部反转核心出现，而不是慢变量极值当天
                j = i + int(np.argmax(w))
                groups["with_core"].append(j)
            else:
                groups["no_core"].append(i)
        row = {"key": key, "thr": round(thr, 1), "groups": {}}
        for g, idxs in groups.items():
            idxs = np.array(idxs, int)
            if not len(idxs):
                row["groups"][g] = {"n": 0}
                continue
            r60 = np.array([c[i + 60] / c[i] - 1 for i in idxs if i + 60 < n and np.isfinite(c[i])])
            r60 = r60[np.isfinite(r60)]
            row["groups"][g] = {
                "n": int(len(idxs)),
                "hitD": round(sum(1 for i in idxs if yd[i:i + 21].any()) / len(idxs) * 100, 1),
                "hitC": round(sum(1 for i in idxs if yb[i:i + 21].any()) / len(idxs) * 100, 1),
                "mean60": round(float(r60.mean()) * 100, 2) if len(r60) else None,
                "win60": round(float((r60 > 0).mean()) * 100, 1) if len(r60) else None,
            }
        out["interaction"].append(row)
        print("interaction", key, row["groups"])

    write_json_js("bottom_final", out, "BOTTOM_FINAL")
    print("written data/bottom_final.json")


if __name__ == "__main__":
    main()
