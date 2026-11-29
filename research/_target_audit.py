# -*- coding: utf-8 -*-
"""顶底状态标签审计 v2（研究探针，只读 / 零网络）。

回答：现有因子/综合分/共振板/确认层，是否真的能识别「事后顶/底」？

与 L1 收益 IC 审计的区别
------------------------
目标变量不是未来收益，而是四种顶/底状态：

  D  精确极值：收盘价是前后各 20 个交易日的最低/最高点（窗口 41 日）
  C  区间极值：收盘价落在前后各 60 个交易日的最低/最高 10% 分位带（窗口 121 日）
  A  路径底：未来 60 日不破位（不低于当日 98%）且 60 日后上涨
  B  严格底：未来 60 日从未低于当日且 60 日后涨幅 >3%
  顶部 A/B 为镜像定义。

统计口径
--------
- 因子值取 L0 的 `pct_exp`（expanding PIT）；标签用未来价格，属事后定义。
- AUC 全样本；显著性用「循环平移标签」零分布（保留标签自相关/聚集），B=1000。
- 22 个主动分数 × 8 标签 = 176 次检验，统一 BH-FDR；价格位置基准与 7 恐贪
  指数单独列出，不进主族系。
- 事件研究：分数最高/最低 10% 分位首次进入（20 日去重），看事后 ±20 日内
  是否出现精确顶/底、当日是否落在区间极值带；基准用同一去重日历。
- 分半稳健性：2016–2021 / 2022–2026 两段 AUC 是否同号。
- 与价格位置（收盘/200 日均线偏离的 expanding 分位）的 Spearman 相关，
  用于区分「机械共线」与「相对独立」的信息。

输出
----
data/target_audit.json / .js   （window.TARGET_AUDIT）
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from workbench.factor_utils import DATA, bh_fdr, write_json_js
from workbench.paths import ROOT

BASE = str(ROOT)
T0 = time.time()
RNG = np.random.default_rng(20261129)
BOOT = 1000
START = pd.Timestamp("2016-01-11")

# ---------------- 1. 数据 ----------------
L0 = json.loads((DATA / "factor_matrix.json").read_text(encoding="utf-8"))
MAT = pd.read_csv(DATA / "factor_matrix.csv", index_col=0, parse_dates=True)
MOOD = json.loads((DATA / "mood_data.json").read_text(encoding="utf-8"))
HS = pd.Series({pd.Timestamp(d): float(v) for d, v in MOOD["hs300_close"]}).sort_index()
PRICE = HS.values.astype(float)
N = len(PRICE)


def log(msg):
    print(f"[target] {msg}", flush=True)


# ---------------- 2. 顶底状态标签 ----------------
def make_labels(price: np.ndarray) -> dict[str, pd.Series]:
    n = len(price)
    out = {k: np.zeros(n, bool) for k in
           ["botD", "botC", "botA", "botB", "topD", "topC", "topA", "topB"]}
    fwd60 = np.full(n, np.nan)
    for i in range(n):
        if i + 60 < n:
            fwd60[i] = price[i + 60] / price[i] - 1.0
    for i in range(n):
        if 20 <= i < n - 20:
            w = price[i - 20:i + 21]
            out["botD"][i] = price[i] <= w.min() + 1e-9
            out["topD"][i] = price[i] >= w.max() - 1e-9
        if 60 <= i < n - 60:
            w = price[i - 60:i + 61]
            out["botC"][i] = price[i] <= np.quantile(w, 0.10) + 1e-9
            out["topC"][i] = price[i] >= np.quantile(w, 0.90) - 1e-9
        if i + 60 < n:
            fut = price[i + 1:i + 61]
            if np.isfinite(fwd60[i]):
                out["botA"][i] = (fut.min() >= 0.98 * price[i]) and (fwd60[i] > 0)
                out["botB"][i] = (fut.min() >= price[i]) and (fwd60[i] > 0.03)
                out["topA"][i] = (fut.max() <= 1.02 * price[i]) and (fwd60[i] < 0)
                out["topB"][i] = (fut.max() <= price[i]) and (fwd60[i] < -0.03)
    return {k: pd.Series(v, index=HS.index) for k, v in out.items()}


LABELS = make_labels(PRICE)
LABEL_DEF = {
    "botD": "精确底：前后各 20 日最低收盘",
    "botC": "区间底：前后各 60 日最低 10% 分位带",
    "botA": "路径底：未来 60 日不破位(-2%)且上涨",
    "botB": "严格底：未来 60 日不破位且涨>3%",
    "topD": "精确顶：前后各 20 日最高收盘",
    "topC": "区间顶：前后各 60 日最高 10% 分位带",
    "topA": "路径顶：未来 60 日不突破(+2%)且下跌",
    "topB": "严格顶：未来 60 日不突破且跌>3%",
}
LAB_KEYS = ["botD", "botC", "botA", "botB", "topD", "topC", "topA", "topB"]

# ---------------- 3. 待审计分数 ----------------
FAMILY = {
    "价格/估值": ["rp", "dgz", "pgjj_zsy", "zzpgnh", "magic", "erp_attrib",
               "below_net", "nhnl", "adv_ratio", "hs300_rsi", "breadth_ma200",
               "breadth_score", "mcclellan"],
    "宽度/量价": ["qschsl", "arms"],
    "杠杆/持仓": ["margin_growth", "margin_index", "etf300_ratio"],
}
KEY2FAM = {k: v for v, ks in FAMILY.items() for k in ks}
NAME = {r["key"]: r["name"] for r in L0["factors"]}

DAILY = {}
for rec in L0["factors"]:
    if not rec.get("in_matrix"):
        continue
    col = f"{rec['key']}__pct_exp"
    if col in MAT.columns:
        DAILY[rec["key"]] = MAT[col].reindex(HS.index).loc[START:]

# 生产周频综合分
comp = pd.DataFrame(MOOD["composite"]["history"])
comp["date"] = pd.to_datetime(comp["date"])
COMP_WEEKLY = comp.set_index("date")["score"].astype(float).sort_index().loc[START:]

# 由 8 个主指标日频 PIT 重建的综合分（诊断用，不是生产口径）
COMP_W = MOOD["composite"]["meta"]["weights"]
_parts = {}
for k, p in MOOD["panels"].items():
    h = pd.DataFrame(p["history"])
    if "pct" not in h.columns:
        continue
    h["date"] = pd.to_datetime(h["date"])
    s = pd.to_numeric(h.set_index("date")["pct"], errors="coerce")
    s = s[~s.index.duplicated(keep="last")].sort_index()
    sc = 100 - s if p.get("reverse") else s
    _parts[k] = sc.reindex(HS.index) * COMP_W.get(k, 1.0)
_num = pd.concat(_parts, axis=1).sum(axis=1)
_den = pd.concat([_parts[k].notna() * COMP_W.get(k, 1.0) for k in _parts], axis=1).sum(axis=1)
COMP_DAILY = (_num / _den).loc[START:]

# 共振板 / 确认层
TURN = pd.DataFrame(MOOD["turning_panel"]["history"])
TURN["date"] = pd.to_datetime(TURN["date"])
TURN = TURN.set_index("date").loc[START:]
TURN = TURN[~TURN.index.duplicated(keep="last")]
RES_BOTTOM = TURN["bottom"].astype(float)
RES_TOP = TURN["top"].astype(float)
CONFIRM = TURN["confirm"].astype(float)

# 价格位置基准：收盘 / 200 日均线偏离的 expanding 分位（PIT）
MA200 = pd.Series(PRICE, index=HS.index).rolling(200, min_periods=200).mean()
DEV = pd.Series(PRICE, index=HS.index) / MA200 - 1.0
PRICE_POS = (DEV.expanding(min_periods=250).rank(pct=True) * 100).loc[START:]

# 7 恐贪指数（2022-10 起，当前 3 个可用）
FG = {}
IDX = json.loads((DATA / "index_data.json").read_text(encoding="utf-8"))
for k, v in IDX.get("indices", {}).items():
    if not v.get("history"):
        continue
    s = pd.Series({pd.Timestamp(r["date"]): float(r["value"]) for r in v["history"]}).sort_index()
    FG[k] = s.loc[START:]

SCORES = []
for k, s in DAILY.items():
    SCORES.append({"key": k, "name": NAME.get(k, k), "group": "分项", "family": KEY2FAM.get(k, "其他"),
                   "kind": "factor", "freq": "D", "score": s, "in_fdr": True})
SCORES += [
    {"key": "composite_weekly", "name": "综合情绪分(生产周频)", "group": "综合", "family": "综合",
     "kind": "composite", "freq": "W", "score": COMP_WEEKLY, "in_fdr": True},
    {"key": "composite_daily", "name": "综合情绪分(日频重建·诊断)", "group": "综合", "family": "综合",
     "kind": "diagnostic", "freq": "D", "score": COMP_DAILY, "in_fdr": False},
    {"key": "resonance_bottom", "name": "底部共振度", "group": "共振板", "family": "综合",
     "kind": "resonance", "freq": "D", "score": RES_BOTTOM, "in_fdr": True},
    {"key": "resonance_top", "name": "顶部共振度", "group": "共振板", "family": "综合",
     "kind": "resonance", "freq": "D", "score": RES_TOP, "in_fdr": True},
    {"key": "confirm", "name": "拐点确认(0-3)", "group": "确认层", "family": "综合",
     "kind": "confirm", "freq": "D", "score": CONFIRM, "in_fdr": True},
    {"key": "baseline_price_pos", "name": "基准：价格位置(收盘/200日线)", "group": "基准", "family": "基准",
     "kind": "baseline", "freq": "D", "score": PRICE_POS, "in_fdr": False},
]
for k, s in FG.items():
    SCORES.append({"key": f"fg_{k}", "name": f"恐贪指数·{k}", "group": "恐贪", "family": "恐贪",
                   "kind": "fear_greed", "freq": "D", "score": s, "in_fdr": False})


# ---------------- 4. 统计工具 ----------------
def auc_from_ranks(ranks: np.ndarray, y: np.ndarray) -> float:
    pos = y.astype(bool)
    npos = int(pos.sum())
    nneg = len(y) - npos
    if npos == 0 or nneg == 0:
        return float("nan")
    return float((ranks[pos].sum() - npos * (npos + 1) / 2.0) / (npos * nneg))


def circular_p(x: np.ndarray, y: np.ndarray, n_boot: int = BOOT) -> tuple[float, float]:
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok].astype(bool)
    n = len(x)
    if n < 200 or y.sum() < 20:
        return float("nan"), float("nan")
    ranks = pd.Series(x).rank().values
    obs = auc_from_ranks(ranks, y)
    pos = np.where(y)[0]
    npos, nneg = len(pos), n - len(pos)
    shifts = RNG.integers(1, n, n_boot)
    extreme = 0
    for s in shifts:
        auc_s = (ranks[(pos + s) % n].sum() - npos * (npos + 1) / 2.0) / (npos * nneg)
        if abs(auc_s - 0.5) >= abs(obs - 0.5):
            extreme += 1
    return obs, (1.0 + extreme) / (n_boot + 1.0)


def wilson(k: int, n: int) -> tuple[float, float]:
    if n <= 0:
        return (0.0, 0.0)
    z = 1.96
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, mid - half), min(1.0, mid + half))


def decile_rates(x: np.ndarray, y: np.ndarray) -> dict:
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    if len(x) < 100:
        return {}
    bins = np.digitize(x, [10, 20, 30, 40, 50, 60, 70, 80, 90])
    rates = []
    for j in range(10):
        m = bins == j
        rates.append(round(float(y[m].mean() * 100), 2) if m.sum() >= 20 else None)
    valid = [(j, v) for j, v in enumerate(rates) if v is not None]
    mono = None
    if len(valid) >= 3:
        rho = float(np.corrcoef([v[0] for v in valid], [v[1] for v in valid])[0, 1])
        mono = round(rho, 3) if np.isfinite(rho) else None
    return {"rates": rates, "mono": mono}


def event_study(score: pd.Series, label: pd.Series, tail: str, dedup: int = 20) -> dict:
    s = score.astype(float)
    y = label.reindex(s.index).astype(bool)
    vals = s.dropna()
    if len(vals) < 200:
        return {"n": 0, "hit": None, "base": None, "lift": None, "ci": None, "thr": None}
    thr = float(vals.quantile(0.90 if tail == "high" else 0.10))
    ext = (s >= thr) if tail == "high" else (s <= thr)
    ext = ext.fillna(False)
    first = ext & ~ext.shift(1, fill_value=False)
    idx = np.where(first.values)[0]
    keep, last = [], -10 ** 9
    for i in idx:
        if i - last >= dedup:
            keep.append(i)
            last = i
    keep = np.array(keep, dtype=int)
    if len(keep) == 0:
        return {"n": 0, "hit": None, "base": None, "lift": None, "ci": None, "thr": round(thr, 2)}
    hit = 0
    for i in keep:
        # 只看事件日及之后 20 日：信号必须先于（或恰在）顶底，晚到不算命中
        lo, hi = i, min(len(y), i + 21)
        if y.iloc[lo:hi].any():
            hit += 1
    base_idx = np.arange(20, len(y) - 20, dedup)
    base_hits = sum(1 for i in base_idx if y.iloc[i:min(len(y), i + 21)].any())
    base = base_hits / max(1, len(base_idx))
    hr = hit / len(keep)
    lo, hi = wilson(hit, len(keep))
    return {"n": int(len(keep)), "hit": round(hr * 100, 1), "base": round(base * 100, 1),
            "lift": round(hr / base, 2) if base > 0 else None,
            "ci": [round(lo * 100, 1), round(hi * 100, 1)], "thr": round(thr, 2)}


def split_auc(x: pd.Series, y: pd.Series) -> dict:
    out = {}
    for tag, (a, b) in {"first": ("2016-01-01", "2021-12-31"),
                        "second": ("2022-01-01", "2026-12-31")}.items():
        xx, yy = x.loc[a:b], y.loc[a:b]
        ok = xx.notna() & yy.notna()
        out[tag] = (round(auc_from_ranks(pd.Series(xx[ok]).rank().values, yy[ok].astype(bool).values), 3)
                    if ok.sum() >= 200 and yy[ok].sum() >= 10 else None)
    out["same_sign"] = (bool((out["first"] - 0.5) * (out["second"] - 0.5) > 0)
                        if out.get("first") is not None and out.get("second") is not None else None)
    return out


def stratified_auc(x: np.ndarray, y: np.ndarray, strat: np.ndarray) -> tuple[float, int]:
    """价格位置分层内 AUC：控制价格位置后，因子是否还有区分度。"""
    ok = np.isfinite(x) & np.isfinite(y) & np.isfinite(strat)
    x, y, strat = x[ok], y[ok].astype(bool), strat[ok]
    if len(x) < 200:
        return float("nan"), 0
    bins = np.digitize(strat, [10, 20, 30, 40, 50, 60, 70, 80, 90])
    num = den = 0.0
    used = 0
    for j in range(10):
        m = bins == j
        if m.sum() < 30 or y[m].sum() < 3 or (~y[m]).sum() < 3:
            continue
        a = auc_from_ranks(pd.Series(x[m]).rank().values, y[m])
        if np.isfinite(a):
            num += a * m.sum()
            den += m.sum()
            used += 1
    return (num / den if den else float("nan")), used


# ---------------- 5. 逐分数逐标签 ----------------
records = []
for rec in SCORES:
    s = rec["score"].reindex(HS.index).astype(float)
    s = s.loc[START:]
    # 周频/恐贪序列用自身索引，避免被日频日历拉长
    if rec["freq"] == "W":
        s = rec["score"].astype(float)
    x_all = s.values
    strat = PRICE_POS.reindex(s.index).values
    row = {"key": rec["key"], "name": rec["name"], "group": rec["group"],
           "family": rec["family"], "kind": rec["kind"], "freq": rec["freq"],
           "in_fdr": rec["in_fdr"], "n": int(np.isfinite(x_all).sum()), "labels": {}}
    for lk in LAB_KEYS:
        y = LABELS[lk].reindex(s.index).astype(float)
        obs, p = circular_p(x_all, y.values)
        n_pos = int(np.nansum(y.values * np.isfinite(x_all)))
        n_neg = int(np.nansum((1 - y.values) * np.isfinite(x_all)))
        sa, sn = stratified_auc(x_all, y.values, strat)
        ev = lk in ("botD", "botC", "topD", "topC") and rec["kind"] != "confirm" and rec["freq"] != "W"
        row["labels"][lk] = {
            "auc": round(obs, 3) if np.isfinite(obs) else None,
            "p": round(p, 4) if np.isfinite(p) else None,
            "auc_strat": round(sa, 3) if np.isfinite(sa) else None,
            "strat_n": sn,
            "n_pos": n_pos, "n_neg": n_neg,
            "dec": decile_rates(x_all, y.values),
            "events_high": event_study(s, LABELS[lk], "high") if ev else None,
            "events_low": event_study(s, LABELS[lk], "low") if ev else None,
            "split": split_auc(s, LABELS[lk]),
        }
    records.append(row)

def direction(auc, lk):
    if auc is None:
        return None
    if lk.startswith("bot"):
        return "高分位偏底" if auc > 0.5 else "高分位偏顶"
    return "高分位偏顶" if auc > 0.5 else "高分位偏底"


def verdict_of(cell):
    if cell["auc"] is None or cell["n_pos"] < 20:
        return "样本不足"
    disc = abs(cell["auc"] - 0.5)
    q = cell["q"] if cell["q"] is not None else 1.0
    same = cell["split"].get("same_sign")
    if q < 0.05 and disc >= 0.10 and same:
        return "有效"
    if q < 0.10 and disc >= 0.05 and same:
        return "弱有效"
    return "不显著"


# FDR：只对 in_fdr 的分数、所有标签
ps = [r["labels"][lk]["p"] for r in records if r["in_fdr"] for lk in LAB_KEYS]
valid = [(i, p) for i, p in enumerate(ps) if p is not None and np.isfinite(p)]
q_map = {}
if valid:
    qs = bh_fdr([p for _, p in valid])
    q_map = {i: float(q) for (i, _), q in zip(valid, qs)}
ptr = 0
for r in records:
    if not r["in_fdr"]:
        for lk in LAB_KEYS:
            cell = r["labels"][lk]
            cell["q"] = None
            cell["verdict"] = ("参考" if cell["auc"] is not None and cell["n_pos"] >= 20
                               else "样本不足")
            cell["dir"] = direction(cell["auc"], lk)
        continue
    for lk in LAB_KEYS:
        cell = r["labels"][lk]
        q = q_map.get(ptr)
        cell["q"] = round(q, 4) if q is not None else None
        cell["verdict"] = verdict_of(cell)
        cell["dir"] = direction(cell["auc"], lk)
        ptr += 1

# 与价格位置基准的共线度（仅日频、共同日期）
BASE_S = PRICE_POS
for r in records:
    if r["freq"] == "W" or r["kind"] in ("diagnostic", "fear_greed"):
        r["corr_price_pos"] = None
        r["collinearity"] = None
        continue
    src = next(x["score"] for x in SCORES if x["key"] == r["key"]).reindex(HS.index).loc[START:]
    ok = src.notna() & BASE_S.notna()
    if ok.sum() < 200:
        r["corr_price_pos"] = None
    else:
        r["corr_price_pos"] = round(float(pd.Series(src[ok]).corr(BASE_S[ok], method="spearman")), 3)
    ac = abs(r["corr_price_pos"]) if r["corr_price_pos"] is not None else None
    r["collinearity"] = ("高度共线" if ac is not None and ac >= 0.7 else
                         "部分共线" if ac is not None and ac >= 0.4 else
                         "相对独立" if ac is not None else None)

# 确认层在顶/底的平均值（用统一 2016 起样本）
cf = CONFIRM
res_confirm = {}
for lk in ("botD", "botC", "topD", "topC"):
    lab = LABELS[lk].reindex(cf.index)
    res_confirm[lk] = {"mean": round(float(cf[lab].mean()), 2),
                       "median": float(cf[lab].median()), "n": int(lab.sum())}

# ---------------- 6. 汇总 ----------------
def top_list(label: str, n: int = 12) -> list:
    rows = []
    for r in records:
        c = r["labels"][label]
        if c["auc"] is None or c["n_pos"] < 20:
            continue
        rows.append({"key": r["key"], "name": r["name"], "family": r["family"],
                     "kind": r["kind"], "in_fdr": r["in_fdr"],
                     "auc": c["auc"], "q": c["q"],
                     "auc_strat": c["auc_strat"], "strat_n": c["strat_n"],
                     "dir": c["dir"], "verdict": c["verdict"],
                     "corr": r.get("corr_price_pos"),
                     "collinearity": r.get("collinearity"),
                     "events_high": c["events_high"], "events_low": c["events_low"]})
    rows.sort(key=lambda d: -abs(d["auc"] - 0.5))
    return rows[:n]


summary = {
    "base_rates": {lk: {"n": int(LABELS[lk].loc[START:].sum()),
                        "rate": round(float(LABELS[lk].loc[START:].mean() * 100), 2)}
                   for lk in LAB_KEYS},
    "verdict_counts": {},
    "top_botC": top_list("botC"), "top_botD": top_list("botD"),
    "top_topC": top_list("topC"), "top_topD": top_list("topD"),
    "top_botA": top_list("botA"), "top_botB": top_list("botB"),
    "top_topA": top_list("topA"), "top_topB": top_list("topB"),
    "confirm_mean": res_confirm,
    "baseline": {
        "price_pos_auc": {lk: next(r for r in records if r["key"] == "baseline_price_pos")["labels"][lk]["auc"]
                          for lk in ("botD", "botC", "topD", "topC")},
        "note": "基准为「收盘/200日均线偏离」的 expanding 分位（PIT），用来区分机械共线与增量信息。",
    },
    "independent": [],
}
for r in records:
    if r["kind"] != "factor":
        continue
    c = r["labels"]["botC"]
    if c["auc"] is None or c["n_pos"] < 20:
        continue
    if (abs(c["auc"] - 0.5) >= 0.05 and r.get("collinearity") == "相对独立"
            and c["auc_strat"] is not None and abs(c["auc_strat"] - 0.5) >= 0.05
            and c["verdict"] in ("有效", "弱有效")):
        summary["independent"].append({"key": r["key"], "name": r["name"],
                                       "auc_botC": c["auc"], "auc_strat": c["auc_strat"],
                                       "q": c["q"], "corr": r.get("corr_price_pos"),
                                       "verdict": c["verdict"]})
for r in records:
    for lk in LAB_KEYS:
        v = r["labels"][lk]["verdict"]
        summary["verdict_counts"][v] = summary["verdict_counts"].get(v, 0) + 1


def incremental_list(label: str, n: int = 10) -> list:
    rows = []
    for r in records:
        if r["kind"] != "factor":
            continue
        c = r["labels"][label]
        if c["auc"] is None or c["auc_strat"] is None or c["n_pos"] < 20:
            continue
        rows.append({"key": r["key"], "name": r["name"], "family": r["family"],
                     "auc": c["auc"], "auc_strat": c["auc_strat"], "q": c["q"],
                     "corr": r.get("corr_price_pos"), "verdict": c["verdict"],
                     "dir": c["dir"]})
    rows.sort(key=lambda d: -abs(d["auc_strat"] - 0.5))
    return rows[:n]


summary["incremental_bottom"] = incremental_list("botC")
summary["incremental_top"] = incremental_list("topC")
summary["fear_greed"] = [
    {"key": r["key"], "name": r["name"], "n": r["n"],
     "botC": r["labels"]["botC"]["auc"], "topC": r["labels"]["topC"]["auc"],
     "botD": r["labels"]["botD"]["auc"], "topD": r["labels"]["topD"]["auc"],
     "n_pos_C": r["labels"]["botC"]["n_pos"], "n_pos_D": r["labels"]["botD"]["n_pos"]}
    for r in records if r["kind"] == "fear_greed"
]

out = {
    "meta": {"base_date": str(HS.index[-1].date()), "start": str(START.date()),
             "n_days": int(len(HS.loc[START:])), "n_scores": len(records), "n_tests": len(ps),
             "bootstrap": BOOT, "seed": 20261129,
             "method": "AUC + 循环平移标签零分布(保留标签自相关) + BH-FDR + 分位阈值事件研究",
             "note": ("标签为事后定义，因子值为 PIT pct_exp；AUC 为原始分数方向"
                      "（>0.5=高分位更可能命中该标签）；共线度为与价格位置基准的 Spearman。"
                      "标签重叠，CI 仍偏窄；所有结论为描述性，不是收益预测。")},
    "labels": {lk: {"def": LABEL_DEF[lk], **summary["base_rates"][lk]} for lk in LAB_KEYS},
    "summary": summary,
    "results": records,
}
n1, n2 = write_json_js("target_audit", out, "TARGET_AUDIT")
log(f"完成 {len(records)} 个分数 × {len(LAB_KEYS)} 个标签 = {len(ps)} 次主族系检验；"
    f"json {n1} bytes / js {n2} bytes；用时 {time.time()-T0:.1f}s")

log("base rates: " + ", ".join(f"{k}={v['rate']}% (n={v['n']})" for k, v in summary["base_rates"].items()))
log("confirm mean: " + json.dumps(res_confirm, ensure_ascii=False))
for lk in ["botC", "botD", "topC", "topD"]:
    log(f"\n== {lk} top ==")
    for row in summary["top_" + lk]:
        log(f"  {row['auc']:.3f}  q={row['q']}  {row['verdict']:5s}  {row['name']}  "
            f"[{row['dir']}] corr={row['corr']} ({row['collinearity']})")
log("\nverdicts: " + json.dumps(summary["verdict_counts"], ensure_ascii=False))
