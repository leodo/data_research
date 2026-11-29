# -*- coding: utf-8 -*-
"""VIX 面板数据：把自建IV与 RV20 代理合成一份轻量 JSON，供 web/vix.html 使用。

- 沪深300 / 中证1000 / 中证500 / 科创50 / 上证50 / 全市场：own_iv.json
- 创业板 / 中证2000：index_data.json 的 volatility 因子（RV20，页面明确标注）
"""
from __future__ import annotations

import json
import time
from datetime import datetime

import numpy as np

from workbench.factor_utils import DATA, write_json_js

TARGETS = [
    ("allmarket", "全市场", "#6b4fd6"),
    ("hs300", "沪深300", "#ff4713"),
    ("zz500", "中证500", "#8b5cf6"),
    ("zz1000", "中证1000", "#0b6fc4"),
    ("zz2000", "中证2000", "#008f8f"),
    ("cyb", "创业板指", "#d97706"),
    ("kcb", "科创50", "#c2185b"),
    ("50", "上证50", "#64748b"),
]
IDX_KEY = {"allmarket": "allmarket", "hs300": "hs300", "zz500": "zz500",
           "zz1000": "zz1000", "zz2000": "zz2000", "cyb": "cyb", "kcb": "kcb", "50": None}


def log(s):
    print(f"[vix-panel] {s}", flush=True)


def load():
    own = json.loads((DATA / "own_iv.json").read_text(encoding="utf-8"))
    idx = json.loads((DATA / "index_data.json").read_text(encoding="utf-8"))
    return own, idx


def idx_vol_series(idx, key):
    """从 index_data 的 volatility 因子取序列（RV20）。"""
    if not key:
        return []
    v = (idx.get("indices") or {}).get(key) or {}
    for fac in v.get("factors") or []:
        if fac.get("key") == "volatility":
            return fac.get("series") or []
    return []


def stats(rows, source):
    if not rows:
        return None
    rows = sorted(rows, key=lambda r: r["date"])
    vals = [float(r["value"]) for r in rows if r.get("value") is not None]
    dates = [r["date"] for r in rows if r.get("value") is not None]
    if not vals:
        return None
    last = vals[-1]
    prev = vals[-2] if len(vals) >= 2 else None
    d1 = round(last - prev, 2) if prev is not None else None
    d20 = round(last - vals[-21], 2) if len(vals) >= 21 else None
    rank_all = sum(1 for v in vals if v <= last) / len(vals) * 100
    tail = vals[-250:]
    rank_1y = sum(1 for v in tail if v <= last) / len(tail) * 100
    return {
        "latest": round(last, 2), "date": dates[-1], "prev": round(prev, 2) if prev is not None else None,
        "d1": d1, "d20": d20,
        "pct_all": round(rank_all, 1), "pct_1y": round(rank_1y, 1),
        "min": round(min(vals), 2), "max": round(max(vals), 2), "n": len(vals),
        "source": source, "start": dates[0],
    }


def main():
    t0 = time.time()
    own, idx = load()
    own_series = own.get("series") or {}
    out_series, cards = {}, []
    all_dates = set()
    for key, name, color in TARGETS:
        rows = own_series.get(key)
        source = "own"
        if not rows:
            rows = idx_vol_series(idx, IDX_KEY.get(key))
            source = "rv"
        if not rows:
            log(f"{key} 无数据，跳过")
            continue
        clean = []
        for r in rows:
            v = r.get("iv") if "iv" in r else r.get("value")
            if v is not None and np.isfinite(float(v)):
                clean.append({"date": r["date"], "value": round(float(v), 2)})
        s = stats(clean, source)
        if not s:
            continue
        s["key"] = key
        s["name"] = name
        s["color"] = color
        cards.append(s)
        out_series[key] = [{"date": r["date"], "value": r["value"]} for r in clean]
        all_dates.update(r["date"] for r in clean)
    if not cards:
        raise RuntimeError("没有可用的 VIX 序列")
    out = {
        "meta": {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "data_date": max(all_dates),
            "start": min(all_dates),
            "n_dates": len(all_dates),
            "method": "30 日期权隐含波动率（近月/次近月 ATM±5%、虚值 5 档、方差插值；r=2%、q=0）",
            "note": "自建近似 VIX，不是交易所官方指数；创业板/中证2000 为 RV20 代理，不能与 IV 直接比较。",
            "own_n": sum(1 for c in cards if c["source"] == "own"),
            "rv_n": sum(1 for c in cards if c["source"] == "rv"),
            "validation": (own.get("validation") or {}),
        },
        "cards": cards,
        "series": out_series,
    }
    n1, n2 = write_json_js("vix_panel", out, "VIX_PANEL")
    log(f"完成 {out['meta']['data_date']}：{len(cards)} 条序列（own {out['meta']['own_n']} / rv {out['meta']['rv_n']}），"
        f"json {n1}B / js {n2}B，用时 {time.time()-t0:.2f}s")
    for c in cards:
        log(f"  {c['name']:8s} {c['latest']:6.2f}  {c['source']:3s}  {c['start']} ~ {c['date']}  n={c['n']}")


if __name__ == "__main__":
    main()
