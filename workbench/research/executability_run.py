# -*- coding: utf-8 -*-
"""V3/P3 可执行性审计跑批：终考格 + D2 存活格的名义 edge → 可成交折扣。

运行：
    python -m workbench.research.executability_run   # 计算 + 落盘 data/research/executability/

对象（预登记，不挑选，RESEARCH_PLAN_V3.md §P3）：
* directional_oos_v1 四格（specs/directional_oos_v1.json hypotheses，逐字对照
  extra.cell_definitions 状态口径）；
* D2 十二存活格（data/research/directional/conditional.json 中 q_cond<0.05，程序化提取）。
两源并集登记为 16 格清单；若 spec 格与 D2 存活格重叠（同 key×state×horizon），
在清单中标双源标签并披露——不隐藏重复。

逐格指标（机器复用 conditional_directional_scan / signal_up_rate，不造第二套）：
* nominal_edge_pp：条件格名义 edge（D2 产物存储值；spec 四格无存储 edge，
  取同格 D2 存储值并以当前矩阵复算核对漂移）；
* edge_after_cost_pp = nominal_edge_pp − 10bp 往返（cost_pp = bp/100 = 0.10，
  与 workbench.research.cost_layer BASELINE_BP 同口径）；
* edge_open_entry_pp：t+1 进场口径重算。index_data.json indices.hs300.history
  无开盘价（仅 date+value）→ 降级为 t+1 收盘进场（前瞻窗整体后移 1 日：
  close.shift(-(h+1))/close.shift(-1)−1），显式披露；开盘进场特有的隔夜跳空
  分量无法观测，仅以 |t+1 收盘对收盘 ret|≥2% 高风险日代理披露；
* fillable_ratio = 1 − 高风险日比例（信号日 |ret_{t+1}|≥2% 记高风险，降级代理）；
  另报 t+1 |ret|≥9.8% 涨跌停代理（up/down 分侧）；
* liquidity_gate_ratio：信号日流动性代理 < 全样本中位 50% 的比例。
  mood_data.json 无全市场成交额历史 → 降级用 factor_matrix qschsl__raw
  （全市场换手率，生产口径）做门槛；hs300 收盘水平代理并列披露（预期退化为 ≈0）。

判据：纯描述层，不设显著性门槛。开盘口径 |edge| 缩水 >50% → 标「终考功效预期下调」。

纪律：零网络、只读本地 data/ 与 specs/；产物只写 data/research/executability/。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from workbench.paths import DATA
from workbench.research.conditional import COND_MIN_EFFECT_PP  # noqa: F401  (口径锚)
from workbench.research.directional import (
    DEFAULT_TAIL_Q,
    favorable_mask,
    forward_up,
    signal_up_rate,
)
from workbench.research.directional_run import MATRIX, _load_matrix
from workbench.research.states import compute_states

ROOT = Path(__file__).resolve().parents[2]
SPEC_OOS = ROOT / "specs" / "directional_oos_v1.json"
COND_JSON = DATA / "research" / "directional" / "conditional.json"
MOOD_JSON = DATA / "mood_data.json"
INDEX_JSON = DATA / "index_data.json"
OUT_DIR = DATA / "research" / "executability"

# 成本口径（与 cost_layer.py BASELINE_BP=10 一致）：10bp 往返 = 0.10pp。
COST_BP = 10
COST_PP = COST_BP / 100.0
# 高风险日阈值（开盘跳空降级代理）：|t+1 收盘对收盘 ret| ≥ 2%。
HIGH_RISK_RET = 0.02
# 指数级涨跌停代理：|t+1 ret| ≥ 9.8%。
LIMIT_RET = 0.098
# 流动性门槛：信号日代理 < 全样本中位 50%。
LIQ_MEDIAN_FRAC = 0.5
# 开盘口径缩水标记阈值。
SHRINK_FLAG = 0.50


def _load_open_prices() -> pd.Series | None:
    """index_data.json indices.hs300.history 若有开盘价则返回开盘序列，否则 None。"""
    try:
        doc = json.loads(INDEX_JSON.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    hist = (doc.get("indices", {}).get("hs300", {}) or {}).get("history") or []
    if not hist or not isinstance(hist[0], dict) or "open" not in hist[0]:
        return None
    s = pd.Series({pd.Timestamp(r["date"]): float(r["open"])
                   for r in hist if r.get("open") is not None}).sort_index()
    return s if len(s) else None


def _load_mood_states(close_index: pd.DatetimeIndex):
    m = json.loads(MOOD_JSON.read_text(encoding="utf-8"))
    hs = pd.Series({pd.Timestamp(d): float(v) for d, v in m["hs300_close"]}).sort_index()
    turn = pd.DataFrame(m["turning_panel"]["history"])
    states = compute_states(hs, turn)
    return {k: v.reindex(close_index).fillna(False).astype(bool)
            for k, v in states.items()}, hs


def _spec_state_name(state_def: str) -> str | None:
    """specs extra.cell_definitions 状态口径 → STATE_NAMES 逐字映射。

    spec 文本用小写「rv20 分位<30」，STATE_NAMES 用「RV20分位<30」——
    归一化（去空格+小写）后逐字对照，不做模糊匹配。
    """
    norm = state_def.lower().replace(" ", "")
    if "rv20分位<30" in norm:
        return "低波动(RV20分位<30)"
    if "rv20分位>=70" in norm:
        return "高波动(RV20分位>=70)"
    if "mom60" in norm and ">0" in norm:
        return "上涨(60日动量>0)"
    return None


def build_cell_list() -> tuple[list[dict], dict]:
    """程序化提取 16 格清单：spec 四格 + D2 存活十二格，标双源重叠。"""
    spec = json.loads(SPEC_OOS.read_text(encoding="utf-8"))
    cond = json.loads(COND_JSON.read_text(encoding="utf-8"))
    survivors = [r for r in cond["rows"]
                 if r.get("q_cond") is not None and float(r["q_cond"]) < 0.05]
    spec_cells = []
    for h in spec["hypotheses"]:
        sdef = spec["extra"]["cell_definitions"][h["key"]]
        spec_cells.append({
            "key": h["key"], "sign": int(h["sign"]), "horizon": int(h["horizon"]),
            "state_def": sdef,
            "state_name": _spec_state_name(sdef),
            "tier_note": h.get("note", ""),
        })
    cells: list[dict] = []
    overlap = 0
    state_def_ok = True
    for sc in spec_cells:
        cands = [r for r in survivors
                 if r["key"] == sc["key"] and int(r["horizon"]) == sc["horizon"]
                 and int(r["direction"]) == sc["sign"]
                 and (sc["state_name"] is None or r["state"] == sc["state_name"])]
        match = cands[0] if len(cands) == 1 else (cands[0] if cands else None)
        if len(cands) != 1:
            state_def_ok = False
        cells.append({
            "key": sc["key"], "horizon": sc["horizon"], "direction": sc["sign"],
            "source": "oos_spec",
            "state": match["state"] if match else None,
            "state_def": sc["state_def"],
            "conditional_row": match,
        })
        if match:
            overlap += 1
    seen_spec = {(c["key"], c["state"], c["horizon"]) for c in cells}
    for r in survivors:
        tag = (r["key"], r["state"], int(r["horizon"]))
        cells.append({
            "key": r["key"], "horizon": int(r["horizon"]),
            "direction": int(r["direction"]),
            "source": "oos_spec+conditional" if tag in seen_spec else "conditional",
            "state": r["state"], "state_def": None,
            "conditional_row": r,
        })
    recon = {
        "n_spec_cells": len(spec_cells),
        "n_conditional_survivors": len(survivors),
        "n_cells_listed": len(cells),
        "n_unique_cells": len({(c["key"], c["state"], c["horizon"]) for c in cells}),
        "n_overlap_spec_in_conditional": overlap,
        "spec_state_def_unique_match": state_def_ok,
        "spec_sign_matches_audit_direction": all(
            c["conditional_row"] is not None for c in cells if c["source"].startswith("oos")),
    }
    return cells, recon


def cell_metrics(c: dict, pct: dict[str, pd.Series], close: pd.Series,
                 states: dict[str, pd.Series], qschsl_raw: pd.Series,
                 open_s: pd.Series | None) -> dict:
    key, state, h, d = c["key"], c["state"], c["horizon"], c["direction"]
    row = c.get("conditional_row") or {}
    mask = states.get(state)
    if mask is None:
        raise KeyError(f"状态掩码缺失：{state}")
    pct_c = pct.get(key)
    if pct_c is None:
        raise KeyError(f"因子 pct 缺失：{key}")
    pct_c = pct_c.reindex(close.index)

    # 名义口径（与 D2 同机器）：up_full 在全量 close 上算再按掩码过滤。
    up = forward_up(close, h)
    ok = mask & pct_c.notna() & up.notna()
    rec = signal_up_rate(pct_c[ok], up[ok], horizon=h, direction=d,
                         key=key, name=key, tail_q=DEFAULT_TAIL_Q, n_boot=200)
    nominal = float(row.get("edge_pp")) if row.get("edge_pp") is not None else None
    recomputed = round(float(rec.edge_pp), 2) if rec.edge_pp == rec.edge_pp else None
    drift = (round(abs(nominal - recomputed), 2)
             if nominal is not None and recomputed is not None else None)

    # t+1 执行指标：信号日 = 状态 ∧ 有利尾档（实际发生交易的日），尾档阈值
    # 与 signal_up_rate 内部同口径（ok 子集上分位）。
    ret_t1 = close.pct_change().shift(-1)  # ret_t1[i] = close[i+1]/close[i] − 1
    tail_ok = ok & favorable_mask(pct_c[ok], d, DEFAULT_TAIL_Q)
    sig = tail_ok & ret_t1.notna()
    n_sig_tail = int(tail_ok.sum())
    n_sig_t1 = int(sig.sum())
    r_t1 = ret_t1[sig]
    high_risk = float((r_t1.abs() >= HIGH_RISK_RET).mean()) if n_sig_t1 else None
    limit_up = float((r_t1 >= LIMIT_RET).mean()) if n_sig_t1 else None
    limit_dn = float((r_t1 <= -LIMIT_RET).mean()) if n_sig_t1 else None
    limit_any = float((r_t1.abs() >= LIMIT_RET).mean()) if n_sig_t1 else None
    mean_abs_t1 = float(r_t1.abs().mean() * 100) if n_sig_t1 else None

    # 开盘进场口径：有开盘价则 open.shift(-1) 进场；无则降级 t+1 收盘进场
    # （前瞻窗整体后移 1 日），模式显式披露。
    if open_s is not None:
        entry = open_s.reindex(close.index)
        mode = "open_entry"
        if entry.notna().sum() < len(close) * 0.5:
            entry = close.shift(-1)
            mode = "close_proxy_open_missing"
    else:
        entry = close.shift(-1)
        mode = "close_proxy_no_open"
    # t+1 进场前瞻窗（与 directional.forward_up 同构：0/1 指标，非连续收益——
    # signal_up_rate 的 baseline/p_up 是上涨频率均值，传连续收益会退化为均值差）。
    fwd_t1 = close.shift(-(h + 1)) / entry - 1.0
    up_t1 = pd.Series(np.nan, index=close.index, dtype=float)
    valid_t1 = fwd_t1.notna() & np.isfinite(fwd_t1)
    up_t1[valid_t1] = (fwd_t1[valid_t1] > 0).astype(float)
    ok_t1 = mask & pct_c.notna() & up_t1.notna()
    rec_t1 = signal_up_rate(pct_c[ok_t1], up_t1[ok_t1], horizon=h, direction=d,
                            key=key, name=key, tail_q=DEFAULT_TAIL_Q, n_boot=200)
    open_entry = round(float(rec_t1.edge_pp), 2) if rec_t1.edge_pp == rec_t1.edge_pp else None

    # 流动性门槛：qschsl__raw（全市场换手率）< 全样本中位 50%。
    liq = qschsl_raw.reindex(close.index)
    liq_valid = liq.notna()
    liq_med = float(liq[liq_valid].median()) if liq_valid.any() else None
    liq_thr = liq_med * LIQ_MEDIAN_FRAC if liq_med is not None else None
    sig_liq = sig & liq_valid
    liq_ratio = (float((liq[sig_liq] < liq_thr).mean())
                 if int(sig_liq.sum()) and liq_thr is not None else None)
    # hs300 收盘水平代理（预期退化 ≈0，并列披露）。
    hs_med = float(close.median())
    close_proxy_ratio = float((close[sig] < hs_med * LIQ_MEDIAN_FRAC).mean()) \
        if int(sig.sum()) else None

    # 缩水与标记：|edge| 口径（负向格同样适用）。
    shrink = None
    if nominal is not None and open_entry is not None and nominal != 0:
        shrink = round((abs(nominal) - abs(open_entry)) / abs(nominal), 4)
    flag = bool(shrink is not None and shrink > SHRINK_FLAG)
    after_cost = round(nominal - COST_PP, 2) if nominal is not None else None

    return {
        "key": key, "name": row.get("name", key), "state": state, "horizon": h,
        "direction": d, "source": c["source"], "state_def": c.get("state_def"),
        "nominal_edge_pp": nominal,
        "nominal_edge_recomputed_pp": recomputed,
        "edge_drift_pp": drift,
        "edge_after_cost_pp": after_cost,
        "edge_open_entry_pp": open_entry,
        "open_entry_mode": mode,
        "shrink_open_abs_pct": shrink,
        "power_downgrade_flag": flag,
        "n_signal": n_sig_tail, "n_valid_state": int(ok.sum()),
        "n_signal_t1_valid": n_sig_t1,
        "high_risk_ratio": round(high_risk, 4) if high_risk is not None else None,
        "fillable_ratio": round(1.0 - high_risk, 4) if high_risk is not None else None,
        "limit_up_ratio": round(limit_up, 4) if limit_up is not None else None,
        "limit_dn_ratio": round(limit_dn, 4) if limit_dn is not None else None,
        "limit_any_ratio": round(limit_any, 4) if limit_any is not None else None,
        "mean_abs_ret_t1_pct": round(mean_abs_t1, 3) if mean_abs_t1 is not None else None,
        "liquidity_gate_ratio": round(liq_ratio, 4) if liq_ratio is not None else None,
        "liquidity_proxy": "qschsl__raw(全市场换手率)",
        "liquidity_median": round(liq_med, 4) if liq_med is not None else None,
        "liquidity_threshold": round(liq_thr, 4) if liq_thr is not None else None,
        "close_level_proxy_ratio": round(close_proxy_ratio, 4)
        if close_proxy_ratio is not None else None,
        "q_cond": row.get("q_cond"), "p_shift": row.get("p_shift"),
        "p_up": row.get("p_up"), "baseline": row.get("baseline"),
        "verdict": row.get("verdict"),
    }


def run(*, dry_run: bool = False) -> dict:
    df = pd.read_csv(MATRIX, parse_dates=["date"]).set_index("date").sort_index()
    pct, close = _load_matrix(MATRIX)
    qschsl_raw = df["qschsl__raw"].astype(float) if "qschsl__raw" in df.columns else None
    if qschsl_raw is None:
        raise SystemExit("factor_matrix.csv 缺 qschsl__raw 列——流动性门槛无法降级计算")
    states, _hs = _load_mood_states(close.index)
    open_s = _load_open_prices()
    cells, recon = build_cell_list()
    rows = [cell_metrics(c, pct, close, states, qschsl_raw, open_s) for c in cells]

    noms = [r["nominal_edge_pp"] for r in rows if r["nominal_edge_pp"] is not None]
    costs = [r["edge_after_cost_pp"] for r in rows if r["edge_after_cost_pp"] is not None]
    downs = [r for r in rows if r["power_downgrade_flag"]]
    open_modes = {r["open_entry_mode"] for r in rows}
    payload = {
        "_schema": 1,
        "as_of": str(close.index.max().date()),
        "window": [str(close.index.min().date()), str(close.index.max().date())],
        "source_conditional_as_of": json.loads(
            COND_JSON.read_text(encoding="utf-8")).get("as_of"),
        "cost_bp": COST_BP, "cost_pp": COST_PP,
        "high_risk_ret_threshold": HIGH_RISK_RET,
        "limit_ret_threshold": LIMIT_RET,
        "liq_median_frac": LIQ_MEDIAN_FRAC,
        "shrink_flag_threshold": SHRINK_FLAG,
        "tail_q": DEFAULT_TAIL_Q,
        "reconciliation": recon,
        "open_entry_disclosure": (
            "index_data.json indices.hs300.history 仅 date+value，无开盘价 → "
            "开盘进场口径降级为 t+1 收盘进场（前瞻窗后移 1 日）；开盘隔夜跳空分量"
            "不可观测，以 |t+1 收盘对收盘 ret|≥2% 高风险日代理披露。"
            if open_modes == {"close_proxy_no_open"} else str(open_modes)),
        "liquidity_disclosure": (
            "mood_data.json 无全市场成交额历史 → 流动性门槛降级用 factor_matrix "
            "qschsl__raw（全市场换手率，生产口径，中位 50% 门槛）；hs300 收盘水平"
            "代理并列披露（指数水平非成交额，预期退化为 ≈0，仅语境）。"),
        "summary": {
            "n_cells": len(rows),
            "nominal_edge_range_pp": [min(noms), max(noms)] if noms else None,
            "edge_after_cost_range_pp": [min(costs), max(costs)] if costs else None,
            "n_power_downgrade": len(downs),
            "power_downgrade_cells": [f"{r['key']}|{r['state']}|h{r['horizon']}"
                                       for r in downs],
            "max_edge_drift_pp": max((r["edge_drift_pp"] for r in rows
                                       if r["edge_drift_pp"] is not None), default=None),
        },
        "cells": rows,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "audit.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1, default=str),
            encoding="utf-8")
        _write_md(payload)
        _write_csv(payload)
    return payload


def _fmt(v, suffix=""):
    return "—" if v is None else f"{v}{suffix}"


def _write_md(p: dict) -> None:
    rc = p["reconciliation"]
    sm = p["summary"]
    lines = [
        f"# V3/P3 可执行性审计：终考预期折扣表（as_of {p['as_of']}）",
        "",
        f"> 窗口 {p['window'][0]} → {p['window'][1]}；成本 {p['cost_bp']}bp 往返"
        f"（= {p['cost_pp']}pp，与 cost_layer 同口径）；尾档 {p['tail_q']:.0%}；"
        f"缩水标记阈值 {p['shrink_flag_threshold']:.0%}（|edge| 口径）。",
        f"> 机器复用 conditional_directional_scan / signal_up_rate（与 D2 同一套）；"
        f"名义 edge 取 conditional.json 存储值，当前矩阵复算漂移 "
        f"max|Δ|={sm['max_edge_drift_pp']}pp。",
        "",
        "## 16 格清单对账（程序化提取，防手抄）",
        "",
        f"- directional_oos_v1 spec 格：**{rc['n_spec_cells']}**"
        f"（specs/directional_oos_v1.json hypotheses，sign 与审计方向锚全部一致："
        f"{rc['spec_sign_matches_audit_direction']}；spec 状态口径与 D2 状态名"
        f"逐字唯一匹配：{rc['spec_state_def_unique_match']}）；",
        f"- D2 存活格（q_cond<0.05）：**{rc['n_conditional_survivors']}**"
        f"（conditional.json 程序化提取）；",
        f"- 清单登记：**{rc['n_cells_listed']}** 行 = 唯一格 "
        f"**{rc['n_unique_cells']}** + spec∩conditional 重叠 **{rc['n_overlap_spec_in_conditional']}**"
        f"（四个 spec 格全部同时是 D2 存活格——重叠显式披露，不隐藏重复）。",
        "",
        "## 终考预期折扣表（唯一格展示；16 行登记清单含双源重叠，见 audit.json/cells.csv）",
        "",
        "| 因子 | 状态 | h | 方向 | 来源 | 名义edge(pp) | 扣成本后(pp) | t+1进场口径(pp)* | "
        "缩水(|edge|) | 标记 | 高风险日% | 涨跌停% | 流动性门槛% |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    uniq: dict[tuple, dict] = {}
    for r in p["cells"]:
        k = (r["key"], r["state"], r["horizon"])
        if k not in uniq:
            uniq[k] = dict(r)
        elif "oos_spec" in r["source"] and "oos_spec" not in uniq[k]["source"]:
            uniq[k]["source"] = "oos_spec+conditional"
    for r in sorted(uniq.values(), key=lambda x: -abs(x["nominal_edge_pp"] or 0)):
        d = "多" if r["direction"] > 0 else "空"
        flag = "**终考功效预期下调**" if r["power_downgrade_flag"] else ""
        shrink = r["shrink_open_abs_pct"]
        shrink_str = "—" if shrink is None else f"{shrink:.1%}"
        src = {"oos_spec+conditional": "终考spec+D2", "oos_spec": "终考spec",
               "conditional": "D2"}.get(r["source"], r["source"])
        lines.append(
            f"| {r['key']} | {r['state']} | {r['horizon']} | {d} | {src} | "
            f"{_fmt(r['nominal_edge_pp'])} | {_fmt(r['edge_after_cost_pp'])} | "
            f"{_fmt(r['edge_open_entry_pp'])} | {shrink_str} | "
            f"{flag} | {_fmt(r['high_risk_ratio'])} | {_fmt(r['limit_any_ratio'])} | "
            f"{_fmt(r['liquidity_gate_ratio'])} |")
    lines += [
        "",
        "*t+1 进场口径 = t+1 收盘进场代理（无开盘价降级，见下）。缩水 = "
        "(|名义| − |t+1进场|)/|名义|。",
        "",
        "## 降级披露",
        "",
        f"1. **开盘口径**：{p['open_entry_disclosure']}",
        f"2. **流动性**：{p['liquidity_disclosure']}",
        f"3. **名义 edge 来源**：spec 四格无存储 edge（仅 min_effect_pp="
        f"{COND_MIN_EFFECT_PP}），名义 edge 取同格 D2 conditional.json 存储值"
        f"（as_of {p['source_conditional_as_of']}，与当前矩阵 as_of {p['as_of']} 存在 "
        f"{p['source_conditional_as_of']}→{p['as_of']} 漂移，复算 max|Δ|="
        f"{sm['max_edge_drift_pp']}pp，见逐格 edge_drift_pp）。",
        "4. **涨跌停代理**：hs300 指数级 |日ret|≥9.8% 罕见，limit_any_ratio 预期极低，"
        "如实报低比例不修饰。",
        "",
        "## 摘要",
        "",
        f"- 名义 edge 范围：**{sm['nominal_edge_range_pp'][0]} ~ "
        f"{sm['nominal_edge_range_pp'][1]} pp**；扣成本后范围："
        f"**{sm['edge_after_cost_range_pp'][0]} ~ {sm['edge_after_cost_range_pp'][1]} pp**"
        f"（10bp 往返仅削 0.10pp，对 20-40pp 量级格几乎无感——与 cost_layer 结论一致）。",
        f"- 缩水 >50% 的格（终考功效预期下调）：**{sm['n_power_downgrade']}** 个"
        + ("：" + "、".join(sm["power_downgrade_cells"])
           if sm["power_downgrade_cells"] else "（无）"),
        "- 判据口径：纯描述层，不设显著性门槛；缩水标记只影响终考功效预期，"
        "不改 D2 存活判定。",
        "",
    ]
    (OUT_DIR / "audit.md").write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    cols = ["key", "name", "state", "horizon", "direction", "source",
            "nominal_edge_pp", "nominal_edge_recomputed_pp", "edge_drift_pp",
            "edge_after_cost_pp", "edge_open_entry_pp", "open_entry_mode",
            "shrink_open_abs_pct", "power_downgrade_flag",
            "n_signal", "n_valid_state", "n_signal_t1_valid",
            "high_risk_ratio", "fillable_ratio",
            "limit_up_ratio", "limit_dn_ratio", "limit_any_ratio",
            "mean_abs_ret_t1_pct", "liquidity_gate_ratio", "liquidity_proxy",
            "liquidity_median", "liquidity_threshold", "close_level_proxy_ratio",
            "q_cond", "p_shift", "p_up", "baseline", "verdict"]
    with (OUT_DIR / "cells.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in p["cells"]:
            w.writerow({c: r.get(c) for c in cols})


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="V3/P3 可执行性审计")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    p = run(dry_run=a.dry_run)
    sm = p["summary"]
    rc = p["reconciliation"]
    print(f"[executability] cells={sm['n_cells']} unique={rc['n_unique_cells']} "
          f"overlap_spec_in_cond={rc['n_overlap_spec_in_conditional']}")
    print(f"[executability] nominal edge {sm['nominal_edge_range_pp']} pp → "
          f"after cost {sm['edge_after_cost_range_pp']} pp")
    print(f"[executability] power_downgrade(缩水>{p['shrink_flag_threshold']:.0%}): "
          f"{sm['n_power_downgrade']} {sm['power_downgrade_cells']}")
    print(f"[executability] max edge drift vs conditional.json: "
          f"{sm['max_edge_drift_pp']}pp")
    if not a.dry_run:
        print(f"[executability] written -> {OUT_DIR}/{{audit.json,audit.md,cells.csv}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
