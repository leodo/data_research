# -*- coding: utf-8 -*-
"""全球压力广度（GFSI-lite / CSS 式）最小可行性探针。

目的
----
只回答一个问题：以本机可稳定拿到的公开日线，能否复现 BofA GFSI/CSS 的
「10 日内 Δz > 0.5σ 的分项计数」这一构造，并给出 2026-11-25 的读数。

边界
----
- 研究脚本，**不接入** REGISTRY / DAG / 生产页面；产物只落 data/_research/。
- 不写 data/mood_*.csv，不碰 manifest，不影响 verify/repair。
- 网络请求逐个 throttle（workbench.core.throttle，≥0.35s），原始 CSV 缓存到
  data/_research/global_stress/raw/，可离线重跑。

用法
----
python -m research._global_stress_probe
"""
from __future__ import annotations

import io
import json
import os
import time

import pandas as pd
import requests

from workbench.core import throttle

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "_research", "global_stress")
RAW = os.path.join(OUT, "raw")
CBOE = "https://cdn.cboe.com/api/global/us_indices/daily_prices/{name}_History.csv"
SERIES = ["VIX", "VIX3M", "VVIX", "SKEW", "SPX", "VXEEM", "OVX", "GVZ"]


def log(s):
    print(f"[gfsi-probe] {s}", flush=True)


def fetch_cboe(name: str) -> pd.Series:
    """取 CBOE 日线收盘；带重试 + 本地缓存（CDN 偶发 SSL EOF）。"""
    os.makedirs(RAW, exist_ok=True)
    path = os.path.join(RAW, f"{name}_History.csv")
    if not (os.path.exists(path) and os.path.getsize(path) > 1000):
        last = None
        for attempt in range(5):
            throttle()
            try:
                r = requests.get(CBOE.format(name=name), timeout=30,
                                 headers={"User-Agent": "Mozilla/5.0"})
                if r.status_code == 200 and len(r.content) > 1000:
                    with open(path, "wb") as f:
                        f.write(r.content)
                    break
                last = f"HTTP {r.status_code}"
            except Exception as e:  # noqa: BLE001 - 研究脚本，打印后重试
                last = f"{type(e).__name__}: {e}"
            time.sleep(2 + attempt * 2)
        else:
            raise RuntimeError(f"{name} 下载失败: {last}")
        time.sleep(1.0)
    df = pd.read_csv(path)
    df.columns = [c.strip().upper() for c in df.columns]
    dcol = df.columns[0]
    df[dcol] = pd.to_datetime(df[dcol], format="%m/%d/%Y", errors="coerce")
    df = df.dropna(subset=[dcol]).set_index(dcol).sort_index()
    col = "CLOSE" if "CLOSE" in df.columns else df.columns[0]
    return pd.to_numeric(df[col], errors="coerce").dropna()


def load_panel() -> pd.DataFrame:
    data = {name.lower(): fetch_cboe(name) for name in SERIES}
    df = pd.DataFrame(data).dropna(subset=["vix"])
    df["vix_ts"] = df["vix3m"] / df["vix"]
    df["spx_dd"] = df["spx"] / df["spx"].rolling(252, min_periods=60).max() - 1
    return df


def zscore(s: pd.Series, win: int = 504) -> pd.Series:
    m = s.rolling(win, min_periods=120).mean()
    sd = s.rolling(win, min_periods=120).std()
    return (s - m) / sd


# (列名, 压力方向, 说明)
COMPONENTS = [
    ("vix", +1, "VIX 水平"),
    ("vix_ts", -1, "VIX3M/VIX 期限结构（倒挂=压力）"),
    ("vvix", +1, "VVIX 波动率的波动率"),
    ("skew", +1, "CBOE SKEW 偏斜"),
    ("vxeem", +1, "VXEEM 新兴市场波动率"),
    ("ovx", +1, "OVX 原油波动率"),
    ("gvz", +1, "GVZ 黄金波动率"),
    ("spx_dd", -1, "标普 500 距一年高点回撤（加深=压力）"),
]


def snapshot(df: pd.DataFrame, asof: str) -> dict:
    row = {}
    for col, sign, label in COMPONENTS:
        z = zscore(df[col])
        dz = (z - z.shift(10)).loc[asof]
        row[col] = {
            "label": label,
            "value": round(float(df[col].loc[asof]), 4),
            "z": round(float(z.loc[asof]), 3),
            "dz10": round(float(dz), 3),
            "stress_dz10": round(float(sign * dz), 3),
            "flag": bool(sign * dz > 0.5),
        }
    n_flag = sum(1 for v in row.values() if v["flag"])
    spx = df["spx"]
    high_1y = float(spx.loc[:asof].tail(252).max())
    return {
        "as_of": asof,
        "components": row,
        "n_components": len(row),
        "breadth": n_flag,
        "breadth_ratio": round(n_flag / len(row), 3),
        "spx": round(float(spx.loc[asof]), 2),
        "spx_1y_high": round(high_1y, 2),
        "spx_drawdown": round(float(spx.loc[asof] / high_1y - 1), 4),
        "vix_pct_1y": round(float((df["vix"].loc[:asof].tail(252) <= df["vix"].loc[asof]).mean()), 3),
    }


def main() -> int:
    os.makedirs(OUT, exist_ok=True)
    df = load_panel()
    dates = [d for d in ("2026-11-20", "2026-11-25", "2026-12-01") if d in df.index]
    out = {
        "meta": {
            "source": "CBOE CDN daily prices CSV（VIX/VIX3M/VVIX/SKEW/SPX/VXEEM/OVX/GVZ）",
            "method": "滚动 504 日 z-score；10 日 Δz；按压力方向调整；>+0.5σ 记 1 分",
            "window": "504 交易日（约 2 年），min_periods=120",
            "note": "研究探针，不是 BofA GFSI；分项仅覆盖股票/商品波动率，不含信用、MOVE、FX vol、仓位。",
            "data_start": str(df.index[0].date()),
            "data_end": str(df.index[-1].date()),
        },
        "snapshots": {d: snapshot(df, d) for d in dates},
    }
    path = os.path.join(OUT, "probe_nov2026.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    for d, s in out["snapshots"].items():
        log(f"{d}: breadth {s['breadth']}/{s['n_components']}  SPX {s['spx']} "
            f"dd {s['spx_drawdown']:+.1%}  VIX {s['components']['vix']['value']}")
        for k, v in s["components"].items():
            log(f"    {k:8s} dz10={v['dz10']:+.2f} stress={v['stress_dz10']:+.2f} flag={v['flag']}")
    log(f"写出 {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
