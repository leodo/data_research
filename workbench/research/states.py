# -*- coding: utf-8 -*-
"""W9/D2：八个市场状态定义（T 日可知，零网络可复现）。

与 ``workbench/pipeline/audit_efficacy.py`` 的 ``STATES`` 逐字对齐，使条件 P(上涨)
能与既有 conditional_fdr（IC 端点）逐格对照。状态全部由 T 日及之前可知的量定义，
无前视（不用 HMM smoothed、不用未来收益）：

* 上涨/下跌：60 日动量 ``mom60 = hs/hs.shift(60) - 1`` 的符号；
* 高/低波动：``rv20 = hs.pct_change().rolling(20).std()`` 的 expanding(250) 分位
  ``rvpct >= 70`` / ``< 30``；
* 底部共振 >=60 / <60：``turning_panel.bottom`` 阈值；
* confirm >=1 / =0：``turning_panel.confirm`` 阈值。

纪律：纯函数，不读文件、不碰全局；``hs`` 用长历史（含 warmup）以让 rvpct 的
expanding(250) 在分析窗起点已就绪（与 audit_efficacy 同一口径）。
"""
from __future__ import annotations

import pandas as pd

# 状态名（与 audit_efficacy.STATES 键逐字一致，便于逐格对齐）。
STATE_NAMES: tuple[str, ...] = (
    "上涨(60日动量>0)",
    "下跌(60日动量<=0)",
    "高波动(RV20分位>=70)",
    "低波动(RV20分位<30)",
    "底部共振>=60",
    "底部共振<60",
    "confirm>=1",
    "confirm=0",
)


def align_turnover(turn: pd.DataFrame, index: pd.DatetimeIndex) -> pd.DataFrame:
    """把 turning_panel history 对齐到 hs 日历并 ffill(limit=5)，同 audit_efficacy。"""
    t = turn.copy()
    if "date" in t.columns:
        t = t.assign(date=pd.to_datetime(t["date"])).set_index("date")
    t = t[["bottom", "confirm"]].reindex(index)
    return t.ffill(limit=5)


def compute_states(hs: pd.Series, turn: pd.DataFrame) -> dict[str, pd.Series]:
    """返回 8 个状态布尔掩码（indexed by ``hs.index``）。

    参数
    ----
    hs   : hs300 收盘价序列（长历史，供 mom60 / rv20 / rvpct 的 warmup）；
    turn : turning_panel history（含 date/bottom/confirm 列，或已 date 索引）。

    返回 dict 键与 :data:`STATE_NAMES` 一致；值为 bool Series（NaN 比较自动 False）。
    """
    turn = align_turnover(turn, hs.index)
    mom60 = hs / hs.shift(60) - 1.0
    rv20 = hs.pct_change().rolling(20).std()
    rvpct = rv20.expanding(min_periods=250).rank(pct=True) * 100.0
    bottom = turn["bottom"]
    confirm = turn["confirm"]
    return {
        "上涨(60日动量>0)": mom60 > 0,
        "下跌(60日动量<=0)": mom60 <= 0,
        "高波动(RV20分位>=70)": rvpct >= 70,
        "低波动(RV20分位<30)": rvpct < 30,
        "底部共振>=60": bottom >= 60,
        "底部共振<60": bottom < 60,
        "confirm>=1": confirm >= 1,
        "confirm=0": confirm == 0,
    }
