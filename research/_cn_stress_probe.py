# -*- coding: utf-8 -*-
"""Phase 0：A 股压力面板（快/慢/水平三口径）与事件研究。

研究脚本，不接 REGISTRY/DAG/生产页面；产物只落 data/_research/cn_stress/。

面板（2015-10 起，11 项）：
  权益：HS300 回撤、RV20、50ETF 自建 IV
  宽度：>MA200 占比、跌停占比、NH-NL、破净率
  信用/利率：AAA5Y-国债5Y、SHIBOR 3M、国债 10Y-1Y
  杠杆：两融余额 20 日变化

口径：
  z = 滚动 504 日标准化（min_periods=120，winsor ±3），按压力方向取正
  fast_breadth = count(Δz_10 > 0.5)
  slow_breadth = count(Δz_60 > 0.5)
  level_score  = mean(z)

事件：
  botD = HS300 前后各 20 日最低收盘；botC = 前后各 60 日最低 10% 分位带
  触发去重 20 日；看触发后 60 日内是否出现 botD、距离/领先天数、20/60 日收益
  对照：现有 bottom_score>=80、bottom_confirm==1
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
OUT = os.path.join(DATA, "_research", "cn_stress")
RAW = os.path.join(OUT, "raw")
os.makedirs(OUT, exist_ok=True)

START = "2015-10-30"
END = "2026-12-01"
WIN = 504
MIN_COMPONENTS = 8


def log(s):
    print(f"[cn-stress] {s}", flush=True)


def read_csv(path, col=None, ffill=0):
    df = pd.read_csv(path)
    dcol = "date" if "date" in df.columns else df.columns[0]
    df[dcol] = pd.to_datetime(df[dcol], errors="coerce")
    df = df.dropna(subset=[dcol]).drop_duplicates(dcol, keep="last").set_index(dcol).sort_index()
    if col is None:
        col = df.columns[0]
    s = pd.to_numeric(df[col], errors="coerce").dropna()
    if ffill:
        s = s.reindex(s.index.union(pd.DatetimeIndex([])))  # no-op, keep type
    return s


# ---------------- 数据加载 ----------------
def load_master():
    return read_csv(os.path.join(DATA, "mood_hs300.csv"), "hs300").loc[START:END]


def load_cbond():
    df = pd.read_csv(os.path.join(RAW, "cbond_yield.csv"))
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = df.dropna(subset=["date"])
    return df


def cbond_series(df, tenor, curve):
    sub = df[df["曲线名称"] == curve][["date", tenor]].dropna()
    s = sub.set_index("date")[tenor].astype(float)
    return s[~s.index.duplicated(keep="last")].sort_index()


def build_components(master):
    idx = master.index
    comps = {}

    hs = master.astype(float)
    dd = hs / hs.rolling(252, min_periods=60).max() - 1.0
    comps["hs300_dd"] = (-dd).rename("hs300_dd")  # 越深越压力

    ret = np.log(hs / hs.shift(1))
    rv = ret.rolling(20, min_periods=20).std() * np.sqrt(252)
    comps["rv20"] = rv.rename("rv20")

    iv = read_csv(os.path.join(DATA, "own_iv", "50.csv"), "iv")
    comps["iv50"] = iv.reindex(idx).ffill(limit=2).rename("iv50")

    breadth = read_csv(os.path.join(DATA, "mood_breadth.csv"), "pct_above_ma200")
    comps["breadth"] = (-breadth).reindex(idx).rename("breadth")  # 越低越压力

    lim = pd.read_csv(os.path.join(DATA, "mood_confirm_limits.csv"))
    lim["date"] = pd.to_datetime(lim["date"])
    lim = lim.set_index("date")
    ldr = (lim["n_limit_down"] / lim["n_valid"]).clip(lower=0)
    comps["limit_down"] = ldr.reindex(idx).rename("limit_down")

    extra = read_csv(os.path.join(DATA, "mood_breadth_extra.csv"), "nh_nl")
    comps["nh_nl"] = (-extra).reindex(idx).rename("nh_nl")

    bn = read_csv(os.path.join(DATA, "mood_below_net.csv"), "below_net_ratio")
    comps["below_net"] = bn.reindex(idx).ffill(limit=5).rename("below_net")

    cb = load_cbond()
    aaa5 = cbond_series(cb, "5年", "中债中短期票据收益率曲线(AAA)")
    gov5 = cbond_series(cb, "5年", "中债国债收益率曲线")
    gov10 = cbond_series(cb, "10年", "中债国债收益率曲线")
    gov1 = cbond_series(cb, "1年", "中债国债收益率曲线")
    aaa = (aaa5 - gov5).reindex(idx).ffill(limit=3).rename("aaa_spread")
    comps["aaa_spread"] = aaa
    term = (gov10 - gov1).reindex(idx).ffill(limit=3).rename("term_spread")
    comps["term_spread"] = (-term)  # 倒挂/平坦化 = 压力

    sh = read_csv(os.path.join(RAW, "shibor_3m.csv"), "value")
    comps["shibor3m"] = sh.reindex(idx).ffill(limit=3).rename("shibor3m")

    m = pd.read_csv(os.path.join(DATA, "mood_margin.csv"))
    m["date"] = pd.to_datetime(m["date"])
    m = m.set_index("date")
    comps["margin20"] = (-m["mnt_chg20"].astype(float)).reindex(idx).rename("margin20")

    # 可选：USDCNH 10 日变动（若缓存存在）
    fx_path = os.path.join(RAW, "usdcnh.csv")
    if os.path.exists(fx_path):
        fx = read_csv(fx_path, "value")
        fx = fx.reindex(idx).ffill(limit=3)
        comps["usdcnh_ret10"] = (fx / fx.shift(10) - 1.0).rename("usdcnh_ret10")

    return comps


GROUPS = {
    "equity": ["hs300_dd", "rv20", "iv50"],
    "breadth": ["breadth", "limit_down", "nh_nl", "below_net"],
    "credit": ["aaa_spread", "shibor3m", "term_spread"],
    "leverage": ["margin20"],
}


def zscore(s, win=WIN):
    m = s.rolling(win, min_periods=120).mean()
    sd = s.rolling(win, min_periods=120).std()
    return ((s - m) / sd).clip(-3, 3)


def build_panel(comps):
    z = pd.DataFrame({k: zscore(v) for k, v in comps.items()})
    df = pd.DataFrame(index=z.index)
    df["hs300"] = load_master()
    for k in z.columns:
        df[k] = z[k]
    df["fast"] = (z.diff(10) > 0.5).sum(axis=1).where(z.diff(10).notna().sum(axis=1) >= MIN_COMPONENTS)
    df["n_fast"] = z.diff(10).notna().sum(axis=1)
    df["slow"] = (z.diff(60) > 0.5).sum(axis=1).where(z.diff(60).notna().sum(axis=1) >= MIN_COMPONENTS)
    df["n_slow"] = z.diff(60).notna().sum(axis=1)
    df["level"] = z.mean(axis=1).where(z.notna().sum(axis=1) >= MIN_COMPONENTS)
    df["n_level"] = z.notna().sum(axis=1)
    for g, keys in GROUPS.items():
        cols = [k for k in keys if k in z.columns]
        df[f"fast_{g}"] = (z[cols].diff(10) > 0.5).sum(axis=1)
        df[f"slow_{g}"] = (z[cols].diff(60) > 0.5).sum(axis=1)
    return z, df


# ---------------- 事件标签 ----------------
def make_labels(price: pd.Series):
    p = price.values
    n = len(p)
    botd = np.zeros(n, bool)
    botc = np.zeros(n, bool)
    for i in range(n):
        if 20 <= i < n - 20:
            botd[i] = p[i] <= p[i - 20:i + 21].min() + 1e-9
        if 60 <= i < n - 60:
            botc[i] = p[i] <= np.quantile(p[i - 60:i + 61], 0.10) + 1e-9
    return (pd.Series(botd, index=price.index, name="botD"),
            pd.Series(botc, index=price.index, name="botC"))


def dedupe(dates, index, gap=20):
    keep = []
    for d in dates:
        pos = index.get_loc(d)
        if not keep or pos - index.get_loc(keep[-1]) > gap:
            keep.append(d)
    return keep


@dataclass
class EventResult:
    name: str
    triggers: list
    n: int
    hit5: int
    hit10: int
    with_low: int
    med_dist: float | None
    med_lead: float | None
    win20: float | None
    win60: float | None
    med_fwd20: float | None
    med_fwd60: float | None


def study(name, trigger_dates, df, botd, gap=20, horizon=60):
    idx = df.index
    price = df["hs300"]
    pos_botd = [idx.get_loc(d) for d in botd.index[botd]]
    rows = []
    for d in trigger_dates:
        p = idx.get_loc(d)
        fut = [q for q in pos_botd if p <= q <= p + horizon]
        low_pos = min(fut) if fut else None
        dist = lead = None
        if low_pos is not None:
            dist = float(price.iloc[p] / price.iloc[low_pos] - 1.0)
            lead = int(low_pos - p)
        f20 = float(price.iloc[p + 20] / price.iloc[p] - 1.0) if p + 20 < len(price) else None
        f60 = float(price.iloc[p + 60] / price.iloc[p] - 1.0) if p + 60 < len(price) else None
        def _int(v):
            return int(v) if pd.notna(v) else None

        rows.append(dict(date=d, price=float(price.iloc[p]),
                         fast=_int(df["fast"].iloc[p]) if "fast" in df else None,
                         slow=_int(df["slow"].iloc[p]) if "slow" in df else None,
                         level=float(df["level"].iloc[p]) if "level" in df and pd.notna(df["level"].iloc[p]) else None,
                         low_date=(idx[low_pos] if low_pos is not None else None),
                         dist=(dist if dist is not None else None), lead=lead, fwd20=f20, fwd60=f60))
    n = len(rows)
    hit5 = sum(1 for r in rows if r["dist"] is not None and r["dist"] <= 0.05)
    hit10 = sum(1 for r in rows if r["dist"] is not None and r["dist"] <= 0.10)
    with_low = sum(1 for r in rows if r["dist"] is not None)
    ds = [r["dist"] for r in rows if r["dist"] is not None]
    ls = [r["lead"] for r in rows if r["lead"] is not None]
    f20s = [r["fwd20"] for r in rows if r["fwd20"] is not None]
    f60s = [r["fwd60"] for r in rows if r["fwd60"] is not None]
    return EventResult(
        name=name, triggers=rows, n=n, hit5=hit5, hit10=hit10, with_low=with_low,
        med_dist=(float(np.median(ds)) if ds else None),
        med_lead=(float(np.median(ls)) if ls else None),
        win20=(sum(1 for x in f20s if x > 0) / len(f20s) if f20s else None),
        win60=(sum(1 for x in f60s if x > 0) / len(f60s) if f60s else None),
        med_fwd20=(float(np.median(f20s)) if f20s else None),
        med_fwd60=(float(np.median(f60s)) if f60s else None),
    )


def summary_dict(r: EventResult) -> dict:
    return dict(name=r.name, n=r.n, hit5=r.hit5, hit10=r.hit10, with_low=r.with_low,
                hit5_rate=round(r.hit5 / r.n, 3) if r.n else None,
                hit10_rate=round(r.hit10 / r.n, 3) if r.n else None,
                med_dist=round(r.med_dist, 4) if r.med_dist is not None else None,
                med_lead=r.med_lead, win20=round(r.win20, 3) if r.win20 is not None else None,
                win60=round(r.win60, 3) if r.win60 is not None else None,
                med_fwd20=round(r.med_fwd20, 4) if r.med_fwd20 is not None else None,
                med_fwd60=round(r.med_fwd60, 4) if r.med_fwd60 is not None else None)


def trigger_by_col(df, col, k, gap=20):
    return dedupe(list(df.index[(df[col] >= k) & df[col].notna()]), df.index, gap)


def main():
    master = load_master()
    comps = build_components(master)
    z, df = build_panel(comps)
    panel_path = os.path.join(OUT, "panel.csv")
    df.to_csv(panel_path, index_label="date")
    log(f"面板：{df.index[0].date()} ~ {df.index[-1].date()}，{len(df)} 行；"
        f"列 {list(df.columns)}")

    botd, botc = make_labels(df["hs300"])
    botd_dates = dedupe(list(botd.index[botd]), df.index, 40)
    log(f"精确底(botD) {int(botd.sum())} 日，去重后 {len(botd_dates)} 个")

    # 敏感性：fast 阈值
    sens = []
    for k in range(3, 12):
        t = trigger_by_col(df, "fast", k)
        r = study(f"fast>={k}", t, df, botd)
        sens.append(summary_dict(r))
    # slow / level
    for k in range(3, 12):
        t = trigger_by_col(df, "slow", k)
        sens.append(summary_dict(study(f"slow>={k}", t, df, botd)))
    for th in (0.3, 0.5, 0.75, 1.0, 1.25, 1.5):
        sel = (df["level"] >= th) & (df["hs300"] / df["hs300"].rolling(252, min_periods=60).max() - 1 <= -0.10)
        t = dedupe(list(df.index[sel & df["level"].notna()]), df.index, 20)
        sens.append(summary_dict(study(f"level>={th}&dd<=-10%", t, df, botd)))

    # 生产基准
    turn = pd.read_csv(os.path.join(DATA, "mood_turning.csv"))
    turn["date"] = pd.to_datetime(turn["date"])
    turn = turn.set_index("date").reindex(df.index)
    bench = []
    for col, k, label in (("bottom_score", 80, "bottom_score>=80"),
                          ("bottom_score", 60, "bottom_score>=60"),
                          ("bottom_confirm", 1, "bottom_confirm==1")):
        sel = turn[col].astype(float) >= k
        t = dedupe(list(df.index[sel.fillna(False)]), df.index, 20)
        bench.append(summary_dict(study(label, t, df, botd)))

    # 选定阈值的主结果（取 2015-2026 触发约 12-20 次且 hit5 较稳的 k）
    main_fast = 6
    fast_trig = trigger_by_col(df, "fast", main_fast)
    main_slow = 7
    slow_trig = trigger_by_col(df, "slow", main_slow)
    result = {
        "meta": {
            "start": str(df.index[0].date()), "end": str(df.index[-1].date()),
            "n_rows": len(df), "components": [k for k in comps],
            "z_window": WIN, "min_components": MIN_COMPONENTS,
            "botd_dates": [str(d.date()) for d in botd_dates],
        },
        "sensitivity": sens,
        "benchmark": bench,
        "main": {
            "fast_k": main_fast,
            "fast": study(f"fast>={main_fast}", fast_trig, df, botd),
            "slow_k": main_slow,
            "slow": study(f"slow>={main_slow}", slow_trig, df, botd),
        },
        "latest": {
            str(df.index[-1].date()): {
                "fast": int(df["fast"].iloc[-1]) if pd.notna(df["fast"].iloc[-1]) else None,
                "slow": int(df["slow"].iloc[-1]) if pd.notna(df["slow"].iloc[-1]) else None,
                "level": round(float(df["level"].iloc[-1]), 2) if pd.notna(df["level"].iloc[-1]) else None,
            }
        },
    }
    # 转普通类型
    for key in ("fast", "slow"):
        result["main"][key] = summary_dict(result["main"][key])
    with open(os.path.join(OUT, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1, default=str)
    pd.DataFrame(result["sensitivity"]).to_csv(os.path.join(OUT, "sensitivity.csv"), index=False)
    pd.DataFrame(bench).to_csv(os.path.join(OUT, "benchmark.csv"), index=False)
    log(f"写出 {panel_path} 与 summary.json")
    print(json.dumps(result, ensure_ascii=False, indent=1, default=str)[:4000])


if __name__ == "__main__":
    main()
