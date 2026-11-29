# -*- coding: utf-8 -*-
"""P2：底部信号的长历史（2002/2005/2010 起）与多指数复现。

长历史：破净率(2005)、风险溢价(2010)、神奇指标(2002)、沪深300 RSI14(2002)、
生产周频综合分(2003)；按 2002-2009 / 2010-2015 / 2016-2021 / 2022-2026 四段
分别算 botC/botD AUC 与事件命中，检验能否跨 2008/2015 周期。

多指数：把同一组底部分数套到沪深300/中证500/中证1000/创业板指的事后底标签上，
看信号是结构性还是沪深300特例。指数价格用 akshare 抓取并缓存到 data/index_px/。

只读（除缓存）；零交易；输出 data/long_history_audit.json。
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

CACHE = DATA / "index_px"
CACHE.mkdir(exist_ok=True)
START = pd.Timestamp("2002-01-01")


def log(m):
    print(f"[p2] {m}", flush=True)


def read_csv(name, col, date_col=None):
    d = pd.read_csv(DATA / name)
    dc = date_col or d.columns[0]
    d[dc] = pd.to_datetime(d[dc], errors="coerce")
    s = pd.to_numeric(d.set_index(dc)[col], errors="coerce")
    s = s.dropna()
    return s[~s.index.duplicated(keep="last")].sort_index()


def load_scores():
    hs = read_csv("mood_hs300.csv", "hs300")
    below = read_csv("mood_below_net.csv", "below_net_ratio")
    pe = read_csv("mood_all_pe_lg.csv", "all_pe_lg")
    b10 = read_csv("mood_bond10.csv", "bond10", "日期")
    ep = (100.0 / pe)
    idx = ep.index.union(b10.index)
    rp = (ep.reindex(idx).ffill() - b10.reindex(idx).ffill()).dropna()
    rsi = read_csv("mood_tech.csv", "rsi14")
    bond = read_csv("mood_bond_idx.csv", "bond_idx")
    j = hs.index.intersection(bond.index)
    magic = ((hs.loc[j] / hs.loc[j].iloc[0]) / (bond.loc[j] / bond.loc[j].iloc[0])).dropna()
    mood = json.loads((DATA / "mood_data.json").read_text(encoding="utf-8"))
    comp = pd.DataFrame(mood["composite"]["history"])
    comp["date"] = pd.to_datetime(comp["date"])
    comp = comp.set_index("date")["score"].astype(float)

    # 底部分数：越大越偏底
    scores = {
        "below_net": {"name": "破净率", "raw": below, "flip": False, "freq": "D", "pct": True},
        "rp": {"name": "A股风险溢价", "raw": rp, "flip": False, "freq": "D", "pct": True},
        "magic": {"name": "神奇指标", "raw": magic, "flip": True, "freq": "D", "pct": True},
        "hs300_rsi": {"name": "沪深300 RSI14", "raw": rsi, "flip": True, "freq": "D", "pct": True},
        # 综合分本身已是 0-100 分数，不再做二次 expanding 分位（否则要再等 250 周）
        "composite": {"name": "综合情绪分(生产周频)", "raw": comp, "flip": True, "freq": "W", "pct": False},
    }
    for v in scores.values():
        s = v["raw"]
        if v.get("pct", True):
            pct = s.expanding(min_periods=250).rank(pct=True) * 100
            v["score"] = (100 - pct) if v["flip"] else pct
        else:
            v["score"] = (100 - s) if v["flip"] else s
    return hs, scores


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


def auc(x: pd.Series, y: pd.Series) -> float:
    ok = x.notna() & y.notna()
    x, y = x[ok], y[ok].astype(bool)
    npos, nneg = int(y.sum()), int((~y).sum())
    if npos < 5 or nneg < 20:
        return float("nan")
    r = x.rank().values
    return float((r[y.values].sum() - npos * (npos + 1) / 2) / (npos * nneg))


def fnum(v, nd=3):
    return round(float(v), nd) if v is not None and np.isfinite(v) else None


def event(s: pd.Series, y: pd.Series, q=0.90) -> dict:
    thr = float(s.dropna().quantile(q))
    ext = (s >= thr).fillna(False)
    first = ext & ~ext.shift(1, fill_value=False)
    keep, last = [], -10 ** 9
    for i in np.where(first.values)[0]:
        if i - last >= 20:
            keep.append(i)
            last = i
    keep = np.array(keep, int)
    yy = y.values.astype(bool)
    if not len(keep):
        return {"n": 0, "hit": None, "base": None}
    hit = sum(1 for i in keep if yy[i:i + 21].any())
    base = np.mean([yy[i:i + 21].any() for i in range(20, len(yy) - 20, 20)])
    return {"n": int(len(keep)), "hit": round(hit / len(keep) * 100, 1),
            "base": round(float(base) * 100, 1), "thr": round(thr, 1)}


def event_weekly(s: pd.Series, hs: pd.Series, y: pd.Series, q=0.90) -> dict:
    """周频分数：事件在周频上找，命中窗口仍按交易日（20 日）算。"""
    thr = float(s.dropna().quantile(q))
    ext = (s >= thr).fillna(False)
    first = ext & ~ext.shift(1, fill_value=False)
    keep, last = [], -10 ** 9
    for dt in first[first].index:
        i = int(hs.index.get_indexer([dt], method="nearest")[0])
        if i - last >= 20:
            keep.append(i)
            last = i
    yy = y.values.astype(bool)
    if not keep:
        return {"n": 0, "hit": None, "base": None}
    hit = sum(1 for i in keep if yy[i:i + 21].any())
    base = np.mean([yy[i:i + 21].any() for i in range(20, len(yy) - 20, 20)])
    return {"n": int(len(keep)), "hit": round(hit / len(keep) * 100, 1),
            "base": round(float(base) * 100, 1), "thr": round(thr, 1)}


def era(dt):
    y = dt.year
    return ("2002-2009" if y <= 2009 else "2010-2015" if y <= 2015
            else "2016-2021" if y <= 2021 else "2022-2026")


def fetch_index(sym, name):
    p = CACHE / f"{sym}.csv"
    if p.exists():
        d = pd.read_csv(p, parse_dates=["date"]).set_index("date")["close"]
        return d[~d.index.duplicated(keep="last")].sort_index()
    import akshare as ak
    try:
        d = ak.index_zh_daily_sina(symbol=sym)
        d["date"] = pd.to_datetime(d["date"])
        d = d[["date", "close"]].drop_duplicates("date").set_index("date").sort_index()
        d.to_csv(p, index_label="date")
        log(f"抓取 {name}({sym}) {len(d)} 行 {d.index[0].date()}~{d.index[-1].date()}")
        return d["close"]
    except Exception as e:
        log(f"抓取 {name} 失败：{e}")
        return None


def main():
    hs, scores = load_scores()
    bc = labels(hs, 60, 0.10)
    bd = labels(hs, 20, None)

    rows = []
    for key, v in scores.items():
        s = v["score"]
        if v["freq"] == "W":
            # 周频：标签按同日对齐；事件在周频上找，命中窗口按交易日算
            common = s.index.intersection(hs.index)
            ss = s.loc[common]
            cc = bc.reindex(ss.index)
            dd = bd.reindex(ss.index)
            ev_c = event_weekly(ss, hs, bc)
            ev_d = event_weekly(ss, hs, bd)
        else:
            ss = s
            cc = bc.reindex(ss.index)
            dd = bd.reindex(ss.index)
            ev_c = event(ss, cc)
            ev_d = event(ss, dd)
        rec = {"key": key, "name": v["name"], "start": str(ss.dropna().index[0].date()),
               "n": int(ss.notna().sum()), "freq": v["freq"],
               "auc_C": fnum(auc(ss, cc)), "auc_D": fnum(auc(ss, dd)),
               "eras": {}, "events_C": ev_c, "events_D": ev_d}
        for e in ("2002-2009", "2010-2015", "2016-2021", "2022-2026"):
            mask = pd.Series([era(d) == e for d in ss.index], index=ss.index)
            sub_s = ss[mask]
            if sub_s.notna().sum() < 60:
                rec["eras"][e] = None
                continue
            rec["eras"][e] = {
                "C": fnum(auc(sub_s, cc.reindex(sub_s.index))),
                "D": fnum(auc(sub_s, dd.reindex(sub_s.index))),
                "n_pos_C": int(cc.reindex(sub_s.index).sum()),
                "n_pos_D": int(dd.reindex(sub_s.index).sum()),
            }
        rows.append(rec)
        print(f"{key:14s} {v['freq']} start={rec['start']} C={rec['auc_C']:.3f} D={rec['auc_D']:.3f} "
              f"eventsC={rec['events_C']['hit']}%/{rec['events_C']['base']}% "
              f"eras=" + ",".join(f"{e}:{rec['eras'][e]['C'] if rec['eras'][e] else '-'}" for e in rec["eras"]))

    # 多指数
    idx_map = {
        "HS300": ("hs300", hs),
        "ZZ500": ("sh000905", None),
        "ZZ1000": ("sh000852", None),
        "CYB": ("sz399006", None),
    }
    multi = []
    for key, v in scores.items():
        row = {"key": key, "name": v["name"], "by_index": {}}
        for iname, (sym, px) in idx_map.items():
            if px is None:
                px = fetch_index(sym, iname)
            if px is None:
                row["by_index"][iname] = None
                continue
            px = px.dropna().sort_index()
            ic = labels(px, 60, 0.10)
            idd = labels(px, 20, None)
            s = v["score"]
            common = s.index.intersection(px.index)
            ss = s.loc[common]
            row["by_index"][iname] = {
                "C": fnum(auc(ss, ic.reindex(ss.index))),
                "D": fnum(auc(ss, idd.reindex(ss.index))),
                "n": int(ss.notna().sum()),
            }
        multi.append(row)
        print("multi", key, {k: (v["C"] if v else None) for k, v in row["by_index"].items()})

    out = {"meta": {"base_date": str(hs.index[-1].date()),
                    "note": ("长历史用各自起点+expanding(min_periods=250)分位；"
                             "多指数用 akshare index_zh_daily_sina 缓存在 data/index_px/；"
                             "标签均为事后定义，描述性统计，不是收益预测。")},
           "long": rows, "multi": multi}
    write_json_js("long_history_audit", out, "LONG_HISTORY_AUDIT")
    print("written data/long_history_audit.json")


if __name__ == "__main__":
    main()
