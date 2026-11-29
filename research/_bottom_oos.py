# -*- coding: utf-8 -*-
"""P1 探针：底部候选的 walk-forward 样本外 + 留一年稳健性。

候选：两融安全垫缺口、破净率、两融余额60日增速、底部共振度，外加价格位置基准。
训练 2016-01-11~2021-12-31 定方向与阈值（90 分位），测试 2022-01-01~2026-11-27。
标签：botC（前后60日最低10%带）、botD（前后20日精确低点）；另做标签窗口敏感性。
只读、零网络；输出 data/bottom_oos.json。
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


def load():
    f = pd.read_csv(DATA / "factor_matrix.csv", index_col=0, parse_dates=True)
    m = json.loads((DATA / "mood_data.json").read_text(encoding="utf-8"))
    hs = pd.Series({pd.Timestamp(d): float(v) for d, v in m["hs300_close"]}).sort_index()
    t = pd.DataFrame(m["turning_panel"]["history"])
    t["date"] = pd.to_datetime(t["date"])
    res = t.set_index("date")["bottom"].astype(float)
    scores = {
        "margin_index": f["margin_index__pct_exp"],
        "below_net": f["below_net__pct_exp"],
        "margin_growth": f["margin_growth__pct_exp"],
        "resonance_bottom": res,
    }
    # 价格位置基准：收盘/200 日线偏离的 expanding 分位；低=底，故用 100-pos 作“底部分”
    ma200 = hs.rolling(200, min_periods=200).mean()
    dev = hs / ma200 - 1
    pos = dev.expanding(min_periods=250).rank(pct=True) * 100
    scores["baseline_price"] = 100 - pos
    return hs, scores


def make_labels(close: pd.Series, half: int, q: float | None) -> dict:
    c = close.values.astype(float)
    n = len(c)
    bot = np.zeros(n, bool)
    for i in range(n):
        if i < half or i + half >= n:
            continue
        w = c[i - half:i + half + 1]
        bot[i] = (c[i] <= w.min() + 1e-9) if q is None else (c[i] <= np.quantile(w, q) + 1e-9)
    return {"bot": pd.Series(bot, index=close.index)}


def auc(x: pd.Series, y: pd.Series) -> float:
    ok = x.notna() & y.notna()
    x, y = x[ok], y[ok].astype(bool)
    npos, nneg = int(y.sum()), int((~y).sum())
    if npos < 5 or nneg < 20:
        return float("nan")
    r = x.rank().values
    return float((r[y.values].sum() - npos * (npos + 1) / 2) / (npos * nneg))


def event(s: pd.Series, y: pd.Series, thr: float, gap: int = 20) -> dict:
    ext = (s >= thr).fillna(False)
    first = ext & ~ext.shift(1, fill_value=False)
    keep, last = [], -10 ** 9
    for i in np.where(first.values)[0]:
        if i - last >= gap:
            keep.append(i)
            last = i
    keep = np.array(keep, int)
    yy = y.values.astype(bool)
    if len(keep) == 0:
        return {"n": 0, "hit": None, "base": None, "lift": None}
    hit = sum(1 for i in keep if yy[i:i + 21].any())
    base_idx = np.arange(20, len(yy) - 20, gap)
    base = sum(1 for i in base_idx if yy[i:i + 21].any()) / max(1, len(base_idx))
    return {"n": int(len(keep)), "hit": round(hit / len(keep) * 100, 1),
            "base": round(base * 100, 1),
            "lift": round((hit / len(keep)) / base, 2) if base > 0 else None}


def main():
    hs, scores = load()
    labels_c = make_labels(hs, 60, 0.10)["bot"]
    labels_d = make_labels(hs, 20, None)["bot"]
    # 标签窗口敏感性
    alt = {"C45": make_labels(hs, 45, 0.10)["bot"], "C90": make_labels(hs, 90, 0.10)["bot"],
           "D15": make_labels(hs, 15, None)["bot"], "D30": make_labels(hs, 30, None)["bot"]}

    rows = []
    for key, raw in scores.items():
        s = raw.reindex(hs.index).loc[START:]
        tr = s.loc[:TRAIN_END]
        te = s.loc[TEST_START:]
        ytr = labels_c.reindex(tr.index)
        # 训练段定方向：AUC<0.5 则翻转
        a_tr = auc(tr, ytr)
        flip = bool(np.isfinite(a_tr) and a_tr < 0.5)
        s_or = (100 - s) if flip else s
        tr_or, te_or = s_or.loc[:TRAIN_END], s_or.loc[TEST_START:]
        a_tr = auc(tr_or, labels_c.reindex(tr_or.index))
        thr = float(np.nanquantile(tr_or.dropna(), 0.90)) if tr_or.notna().sum() >= 200 else np.nan
        # 测试段
        a_c = auc(te_or, labels_c.reindex(te_or.index))
        a_d = auc(te_or, labels_d.reindex(te_or.index))
        ed = event(te_or, labels_d.reindex(te_or.index), thr) if np.isfinite(thr) else {"n": 0}
        ec = event(te_or, labels_c.reindex(te_or.index), thr) if np.isfinite(thr) else {"n": 0}
        # 留一年（全样本，用全样本方向）
        full_or = (100 - s) if flip else s
        full_auc = auc(full_or, labels_c.reindex(full_or.index))
        loo = {}
        for y in (2018, 2022, 2024):
            mask = full_or.index.year != y
            loo[str(y)] = round(auc(full_or[mask], labels_c.reindex(full_or.index)[mask]), 3)
        # 标签窗口敏感性（全样本）
        alt_auc = {k: round(auc(full_or, v.reindex(full_or.index)), 3) for k, v in alt.items()}
        rows.append({
            "key": key, "flip": flip, "train_auc_C": round(a_tr, 3),
            "threshold": round(thr, 1) if np.isfinite(thr) else None,
            "test_auc_C": round(a_c, 3), "test_auc_D": round(a_d, 3),
            "test_hitD": ed.get("hit"), "test_baseD": ed.get("base"), "test_nd": ed.get("n"),
            "test_hitC": ec.get("hit"), "test_baseC": ec.get("base"), "test_nc": ec.get("n"),
            "full_auc_C": round(full_auc, 3), "loo": loo, "alt": alt_auc,
        })
        print(f"{key:18s} flip={flip} trainC={a_tr:.3f} thr={thr:.1f} "
              f"testC={a_c:.3f} testD={a_d:.3f} | D {ed.get('hit')}%/{ed.get('base')}% n={ed.get('n')} "
              f"| C {ec.get('hit')}%/{ec.get('base')}% n={ec.get('n')} | full={full_auc:.3f} loo={loo}")

    out = {"meta": {"base_date": str(hs.index[-1].date()), "start": str(START.date()),
                    "train_end": str(TRAIN_END.date()), "test_start": str(TEST_START.date()),
                    "method": "训练段定方向与90分位阈值；测试段只验证；事件前瞻20日、20日去重",
                    "note": ("两融安全垫缺口的口径是在全样本上四选一选出的，2022+ 不是该定义的干净 OOS；"
                             "其余候选为既有卡片。留一年仅描述性。")},
           "rows": rows}
    write_json_js("bottom_oos", out, "BOTTOM_OOS")
    print("written data/bottom_oos.json")


if __name__ == "__main__":
    main()
