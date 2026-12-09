# -*- coding: utf-8 -*-
"""研究层市场：日历与基准价。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §5。默认用 HS300；其它指数只在需要
多指数稳健性时显式指定，不做隐式回退。缺失时返回空 Series，由调用方降级。
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research.panel import load_series
from workbench.research.registry import BY_KEY, SeriesSpec

# 非 review catalog 的基准：直接读 data/index_px/ 已落盘的指数收盘价。
EXTRA = {
    "zz500": {"file": "index_px/sh000905.csv", "field": "close", "name": "中证500"},
    "zz1000": {"file": "index_px/sh000852.csv", "field": "close", "name": "中证1000"},
    "cyb": {"file": "index_px/sz399006.csv", "field": "close", "name": "创业板指"},
}
DEFAULT = "hs300"


def _spec(name: str) -> SeriesSpec:
    if name in BY_KEY:
        return BY_KEY[name]
    if name not in EXTRA:
        raise KeyError(f"未注册的基准：{name!r}；可用：{sorted({'hs300', *EXTRA})}")
    d = EXTRA[name]
    return SeriesSpec(key=name, name=d["name"], group="价格",
                      file=d["file"], field=d["field"], unit="点")


def load_benchmark(name: str = DEFAULT, data_dir=DATA, as_of=None) -> pd.Series:
    """基准收盘价；hs300 缺失时回退 mood_data.json 的 hs300_close。"""
    s = load_series(_spec(name), data_dir=data_dir, as_of=as_of)
    if s.empty and name == DEFAULT:
        p = Path(data_dir) / "mood_data.json"
        if p.exists():
            try:
                obj = json.loads(p.read_text(encoding="utf-8"))
                raw = obj.get("hs300_close") or []
                ser = pd.Series({d: v for d, v in raw if v is not None}, dtype=float)
                ser.index = pd.to_datetime(ser.index, errors="coerce")
                ser = ser[~ser.index.isna()]
                ser = ser[~ser.index.duplicated(keep="last")].sort_index()
                if as_of is not None:
                    ser = ser.loc[ser.index <= pd.Timestamp(as_of)]
                s = ser.rename(name)
            except (OSError, ValueError, TypeError) as e:
                core.log(f"[research] hs300 回退不可读：{type(e).__name__}: {e}")
    return s


def load_calendar(name: str = DEFAULT, data_dir=DATA, as_of=None) -> pd.DatetimeIndex:
    """以基准价的日期作为交易日历（与 L0/L1 的 hs300 日历一致）。"""
    return pd.DatetimeIndex(load_benchmark(name, data_dir=data_dir, as_of=as_of).index)


def available(data_dir=DATA, as_of=None) -> list[str]:
    out = []
    for name in (DEFAULT, *EXTRA):
        if not load_benchmark(name, data_dir=data_dir, as_of=as_of).empty:
            out.append(name)
    return out
