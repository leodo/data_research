# -*- coding: utf-8 -*-
"""条件格轨迹：B2 滚动 3 年窗 edge + A2 预登记状态（纯派生，零新序列）。

规则 7：只读已落盘产物（mood_data.json 生产口径 + research_cards 条件格块），
零网络、不写源缓存。目标格 = specs/directional_oos_v1.json hypotheses 锁定的
三格（状态名与 research.states.STATE_NAMES 逐字一致）；滚动 3 年窗 / 6 月步长
与 B2 探针一致（signal_up_rate 同口径，n_boot=400 近似零分布——轨迹是语境，
正式复考按 directional_oos_v1 日程，不用本页数字做判定）。
"""
from __future__ import annotations

import pandas as pd

from workbench.research.directional import forward_up, row_to_dict, signal_up_rate
from workbench.research.states import compute_states
from workbench.review import analytics as A

TITLE = "条件格轨迹"

# specs/directional_oos_v1.json 锁定的三个目标格；group = mood_data.json 里的宿主集合。
TARGETS = (
    {"state": "低波动(RV20分位<30)", "key": "margin_participation",
     "group": "macro_panels", "horizon": 60, "direction": -1, "a2_tier": "primary"},
    {"state": "上涨(60日动量>0)", "key": "qschsl",
     "group": "panels", "horizon": 60, "direction": -1, "a2_tier": "monitoring"},
    {"state": "高波动(RV20分位>=70)", "key": "rp",
     "group": "panels", "horizon": 20, "direction": 1, "a2_tier": "secondary"},
)
WINDOW_YEARS = 3
MIN_N = 20          # 单窗信号日少于 20 记样本不足（与 B2 探针一致）
N_BOOT = 400        # 近似零分布（B2 探针用 1200；轨迹只作语境，不做判定）
TAIL_Q = 0.20
START = "2015-01-01"

METHOD = ("滚动 3 年窗（6 月步长，同 B2 探针）条件 edge：状态掩码 × 卡片分位 × 前瞻收益"
          "在全序列上对齐后按窗过滤；signal_up_rate 与 D2/A2 同口径，n_boot=400 "
          "近似零分布（正式复考用 1200）；单窗 n<20 记样本不足。生产口径"
          "（mood_data.json 矩阵 pct），全部序列在 as_of 截断。")
DISCLAIMER = ("轨迹是语境不是复考：正式确认按 directional_oos_v1（首次复考 ≥24 个月"
              "新 OOS，最早 2028-12-31）；单窗 n 小 se~8pp，看趋势勿抠单点；"
              "未验证 ≠ 反向。")


def _pct(m: dict, group: str, key: str, as_of) -> pd.Series:
    coll = (m.get(group) or {}).get(key) or {}
    pts = [(pd.Timestamp(x["date"]), float(x["pct"]))
           for x in (coll.get("history") or []) if x.get("pct") is not None]
    if not pts:
        return pd.Series(dtype=float, name=key)
    return A.truncate(pd.Series(dict(pts)).sort_index(), as_of)


def build(ctx) -> dict:
    m = ctx.payload("mood_data")
    if not isinstance(m, dict) or not m.get("hs300_close"):
        return {"title": TITLE, "available": False, "cells": [],
                "reason": "mood_data.json 缺失或无 hs300_close，轨迹无法重算。",
                "method": METHOD, "disclaimer": DISCLAIMER}
    # hs300_close = [[date, value], ...]；解析与 research.universe.load_benchmark 回退同口径。
    raw = m.get("hs300_close") or []
    hs = pd.Series({d: v for d, v in raw if v is not None}, dtype=float)
    hs.index = pd.to_datetime(hs.index, errors="coerce")
    hs = hs[~hs.index.isna()]
    hs = hs[~hs.index.duplicated(keep="last")].sort_index()
    hs = A.truncate(hs, ctx.as_of)
    turn = pd.DataFrame((m.get("turning_panel") or {}).get("history") or [])
    states = (compute_states(hs, turn)
              if len(turn) and {"bottom", "confirm"} <= set(turn.columns) else {})
    up_cache: dict[int, pd.Series] = {}
    cells = []
    for t in TARGETS:
        cell = {"state": t["state"], "key": t["key"], "horizon": t["horizon"],
                "direction": t["direction"], "a2_tier": t["a2_tier"],
                "windows": [], "available": True}
        coll = (m.get(t["group"]) or {}).get(t["key"]) or {}
        cell["name"] = coll.get("name") or t["key"]
        pct = _pct(m, t["group"], t["key"], ctx.as_of)
        if hs.empty or pct.empty or t["state"] not in states:
            cell["available"] = False
            cell["reason"] = "序列缺失或状态不可用（turning_panel/hs300 不全）"
            cells.append(cell)
            continue
        mask = (states[t["state"]].reindex(hs.index).fillna(False).astype(bool))
        if t["horizon"] not in up_cache:
            up_cache[t["horizon"]] = forward_up(hs, t["horizon"])
        up = up_cache[t["horizon"]]
        pctr = pct.reindex(hs.index)
        for t0 in pd.date_range(START, ctx.as_of, freq="6MS"):
            t1 = t0 + pd.DateOffset(years=WINDOW_YEARS)
            inwin = (hs.index >= t0) & (hs.index < t1)
            ok = mask & inwin & pctr.notna() & up.notna()
            n = int(ok.sum())
            w = {"start": t0.date().isoformat(), "n": n, "edge_pp": None,
                 "p_shift": None, "insufficient": n < MIN_N}
            if n >= MIN_N:
                r = signal_up_rate(pctr[ok], up[ok], horizon=t["horizon"],
                                   direction=t["direction"], key=t["key"],
                                   name=cell["name"], tail_q=TAIL_Q, n_boot=N_BOOT)
                d = row_to_dict(r)
                w["edge_pp"] = A.fnum(d.get("edge_pp"), 1)
                w["p_shift"] = A.fnum(d.get("p_shift"), 3)
            cell["windows"].append(w)
        cells.append(cell)
    # A2 协议状态读 research_cards 条件格块（块级字段）；缺失时只保留锁定 tier。
    protocol = (ctx.payload("research_cards").get("meta") or {}).get("conditional") or {}
    return {
        "title": TITLE, "available": True, "cells": cells,
        "a2": {"spec": protocol.get("spec") or "directional_oos_v1",
               "locked": protocol.get("locked"),
               "first_evaluation": protocol.get("first_evaluation"),
               "pass_rule": protocol.get("pass_rule"),
               "stop_rule": protocol.get("stop_rule"),
               "as_of": protocol.get("as_of"),
               "tiers": {c["key"]: c["a2_tier"] for c in cells}},
        "method": METHOD, "disclaimer": DISCLAIMER,
    }
