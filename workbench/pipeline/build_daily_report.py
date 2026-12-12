# -*- coding: utf-8 -*-
"""每日报告（V1）：当日快照 + 自动报告 + 多窗口历史条件分布 + 全指标总览 + 观察清单。

设计原则
--------
- **不预测点位**：只给历史同状态/相似历史日的前瞻收益分布（概率、中位、区间、样本）。
- 三个匹配层：严格同状态 → 放宽 → 相似历史日（k=200 最近邻）；页面显示用了哪一层。
- 多窗口：1 / 5 / 20 / 60 个交易日；样本重叠，`n_eff=n/h`，置信度按有效样本分级。
- 当日报告由本脚本按模板生成，数字全部来自本地数据；不调用 LLM、不发网络请求。

职责边界（与每日复盘）
----------------------
本脚本是**事实层 / 发布层**：记录 T 日「当时可知的读数」与「待验证的观察清单」，
回答「给定当下状态，历史上类似状态之后 1/5/20/60 日的收益分布如何」。
`workbench/review/` 是**审计层 / 解释层**：回答「这个读数在历史上什么位置、
几个市场是否同一个故事、昨天的判断今天对没对」。两者是单向上下游，不是同类视图，
不合并成一份产物：合并会让「发布时的 p」与「事后结算的 y」挤进同一 payload，
改一次结算规则就可能重写历史归档，破坏 PIT 红线。

**`data/daily_reports/` 是不可删的机器可读台账，不是可再生的展示缓存**：
`workbench/review/sources.load_reports()` 读全部历史归档，
`forecasts.calibration()` 把 `observations` 翻译成可证伪事件算 Brier，
`settle_observations()` 做跨归档日状态迁移。删除或改写历史报告会让复盘失去结算依据。
页面产物 `daily_report.json` 可以重跑覆盖，**归档快照只允许同日覆盖**。

输入  data/mood_data.json / confirm_data.json / confidence_data.json / index_data.json
输出  data/daily_report.json / .js（window.DAILY_REPORT）
      data/daily_reports/YYYY-MM-DD.json + index.json（事实台账，只增不减）
"""
from __future__ import annotations

import json
import time
from datetime import datetime

import numpy as np
import pandas as pd

from workbench.core import atomic_write_text
from workbench.factor_utils import DATA, write_json_js

HORIZONS = [1, 5, 20, 60]
K_ANALOG = 200
MIN_EXACT = 30
MIN_RELAX = 30
ARCHIVE = DATA / "daily_reports"
ARCHIVE.mkdir(exist_ok=True)


def log(m):
    print(f"[daily] {m}", flush=True)


def load():
    m = json.loads((DATA / "mood_data.json").read_text(encoding="utf-8"))
    c = json.loads((DATA / "confirm_data.json").read_text(encoding="utf-8"))
    cf = json.loads((DATA / "confidence_data.json").read_text(encoding="utf-8"))
    idx = json.loads((DATA / "index_data.json").read_text(encoding="utf-8"))
    return m, c, cf, idx


def fnum(v, nd=2):
    return round(float(v), nd) if v is not None and np.isfinite(v) else None


def pct(v, nd=1):
    return f"{v:.{nd}f}%"


def composite_date_of(m):
    """综合分自己的 as-of；与 mood.data_date 可能不同（当日缺综合分点时）。"""
    c = m.get("composite") or {}
    d = m.get("composite_date") or c.get("date")
    if not d:
        hist = c.get("history") or []
        d = hist[-1].get("date") if hist else None
    return str(d) if d else None


def build_frame(m):
    t = pd.DataFrame(m["turning_panel"]["history"])
    t["date"] = pd.to_datetime(t["date"])
    t = t.set_index("date").sort_index()
    comp = pd.DataFrame(m["composite"]["history"])
    comp["date"] = pd.to_datetime(comp["date"])
    comp = comp.set_index("date")["score"].astype(float)
    t["composite"] = comp.reindex(t.index).ffill()
    for col in ("bottom", "top", "confirm", "bottom_confirm", "hs300"):
        t[col] = pd.to_numeric(t[col], errors="coerce")
    t["bc_core"] = t.get("bc_core", pd.Series(False, index=t.index)).astype(bool)
    t["trend_confirm"] = t["confirm"].fillna(0)
    t["bottom_confirm"] = t["bottom_confirm"].fillna(0)
    t = t.dropna(subset=["composite", "bottom", "hs300"])
    return t


def stats(arr):
    a = np.asarray(arr, float)
    a = a[np.isfinite(a)]
    if len(a) == 0:
        return {"n": 0}
    q = np.percentile(a, [10, 25, 50, 75, 90])
    return {
        "n": int(len(a)),
        "p_up": fnum(float((a > 0).mean() * 100), 1),
        "mean": fnum(float(a.mean() * 100), 2),
        "median": fnum(float(q[2] * 100), 2),
        "q10": fnum(float(q[0] * 100), 2),
        "q25": fnum(float(q[1] * 100), 2),
        "q75": fnum(float(q[3] * 100), 2),
        "q90": fnum(float(q[4] * 100), 2),
    }


def cbucket(v):
    for i, edge in enumerate((20, 30, 40, 50, 60, 70)):
        if v < edge:
            return i
    return 6


def bbucket(v):
    if v < 40:
        return 0
    if v < 60:
        return 1
    if v < 80:
        return 2
    return 3


def similarity(dist):
    return round(float(1.0 / (1.0 + dist)), 3)


def horizon_table(t, cur):
    close = t["hs300"].astype(float)
    feats = ["composite", "bottom", "top", "bottom_confirm", "trend_confirm"]
    X = t[feats].astype(float)
    mu, sd = X.mean(), X.std(ddof=0).replace(0, np.nan)
    Z = ((X - mu) / sd).fillna(0)
    zcur = ((pd.to_numeric(cur[feats], errors="coerce") - mu) / sd).fillna(0)
    dist = np.sqrt(((Z - zcur) ** 2).sum(axis=1))
    cb, bb, core = cbucket(cur["composite"]), bbucket(cur["bottom"]), int(bool(cur["bc_core"]))

    out = []
    for h in HORIZONS:
        fwd = (close.shift(-h) / close - 1.0)
        valid = fwd.notna()
        base = stats(fwd[valid].values)
        exact_m = valid & (t["composite"].map(cbucket) == cb) & (t["bottom"].map(bbucket) == bb) & (t["bc_core"].astype(int) == core)
        relax_m = valid & ((t["composite"] - cur["composite"]).abs() <= 10) & \
            ((t["bottom"] - cur["bottom"]).abs() <= 20) & (t["bc_core"].astype(int) == core)
        analog_idx = dist[valid].nsmallest(min(K_ANALOG, int(valid.sum()))).index
        exact = stats(fwd[exact_m].values)
        relax = stats(fwd[relax_m].values)
        analog = stats(fwd[analog_idx].values)
        if exact["n"] >= MIN_EXACT:
            primary, pname = exact, "exact"
        elif relax["n"] >= MIN_RELAX:
            primary, pname = relax, "relaxed"
        else:
            primary, pname = analog, "analog"
        n_eff = round(primary["n"] / h, 1) if primary.get("n") else 0
        conf = "A" if n_eff >= 30 else ("B" if n_eff >= 15 else "C")
        edge = None
        if primary.get("p_up") is not None and base.get("p_up") is not None:
            edge = round(primary["p_up"] - base["p_up"], 1)
        if n_eff < 10:
            grade = "样本不足，仅参考"
        elif edge is None:
            grade = "样本不足，仅参考"
        elif abs(edge) < 5:
            grade = "无显著优势"
        elif edge >= 5:
            grade = "弱正优势"
        else:
            grade = "弱负优势"
        # 20 日分布样本（画图用）；最多保留 400 个点
        dist_vals, base_vals = [], []
        if pname == "analog":
            arr = fwd[analog_idx].values
        elif pname == "relaxed":
            arr = fwd[relax_m].values
        else:
            arr = fwd[exact_m].values
        arr = np.asarray(arr, float)
        arr = arr[np.isfinite(arr)]
        if len(arr) > 400:
            arr = np.random.default_rng(20261129).choice(arr, 400, replace=False)
        if h == 20:
            dist_vals = [round(float(x * 100), 2) for x in arr]
            b = np.asarray(fwd[valid].values, float)
            b = b[np.isfinite(b)]
            if len(b) > 400:
                b = np.random.default_rng(20261129).choice(b, 400, replace=False)
            base_vals = [round(float(x * 100), 2) for x in b]
        # 相似历史日 top 5（20 日窗口，按 20 个交易日去重，避免同一段行情重复）
        analogs = []
        if h == 20:
            cand = dist[valid].sort_values()
            kept, kept_pos = [], []
            for dt, dv in cand.items():
                pos = int(t.index.get_loc(dt))
                if all(abs(pos - k) >= 20 for k in kept_pos):
                    kept.append((dt, float(dv)))
                    kept_pos.append(pos)
                if len(kept) >= 5:
                    break
            for dt, dv in kept:
                row = {"date": dt.date().isoformat(), "distance": fnum(dv, 3),
                       "similarity": similarity(dv), "composite": fnum(t.at[dt, "composite"], 2),
                       "bottom": fnum(t.at[dt, "bottom"], 1), "top": fnum(t.at[dt, "top"], 1)}
                for hh in HORIZONS:
                    f = (close.shift(-hh) / close - 1.0)
                    row[f"fwd{hh}"] = fnum(float(f.loc[dt] * 100), 2) if pd.notna(f.loc[dt]) else None
                analogs.append(row)
        out.append({
            "h": h, "label": {1: "次日", 5: "5 日", 20: "20 日", 60: "60 日"}[h],
            "primary": pname, "stats": primary, "base": base,
            "exact": {"n": exact.get("n", 0)}, "relaxed": {"n": relax.get("n", 0)},
            "analog": {"n": analog.get("n", 0), "dist_median": fnum(float(dist[analog_idx].median()), 3),
                       "similarity": similarity(float(dist[analog_idx].median()))},
            "n_eff": n_eff, "confidence": conf, "edge_up": edge, "grade": grade,
            "dist20": dist_vals, "base20": base_vals, "analogs": analogs,
        })
    return out, base


def build_report(m, c, cf, idx, t, cur, hs, research=None):
    # cur 可能是 composite_date 的行（当日缺综合分点时），不能锚定 t 的最后一行。
    cur_ts = pd.Timestamp(cur.name) if getattr(cur, "name", None) is not None else t.index[-1]
    cur_date = cur_ts.date().isoformat()
    try:
        pos = t.index.get_loc(cur_ts)
    except KeyError:
        pos = len(t) - 1
    prev = t.iloc[pos - 1] if isinstance(pos, int) and pos > 0 else cur
    comp = fnum(cur["composite"], 2)
    bottom = fnum(cur["bottom"], 1)
    top = fnum(cur["top"], 1)
    trend = int(cur["trend_confirm"])
    bc = int(cur["bottom_confirm"])
    core = bool(cur["bc_core"])
    state = m["turning_panel"]["current"].get("state", "—")

    d_comp = fnum(cur["composite"] - prev["composite"], 2)
    d_bot = fnum(cur["bottom"] - prev["bottom"], 1)
    d_top = fnum(cur["top"] - prev["top"], 1)
    d_trend = int(cur["trend_confirm"] - prev["trend_confirm"])
    d_bc = int(cur["bottom_confirm"] - prev["bottom_confirm"])

    # 支持 / 逆风：按卡片 state，排除综合分
    items = []
    for coll, group in ((m["panels"], "分项"), (m["macro_panels"], "结构"), (m["signal_panels"], "顶底")):
        for k, p in coll.items():
            if p.get("score") is None:
                continue
            role = p.get("research_role") or {}
            # 支持/逆风只列已进入证据分级的卡片；观察项/未入审计(D)不参与当日结论
            if role.get("level") == "D":
                continue
            items.append({"key": k, "name": p.get("name", k), "group": group,
                          "score": p.get("score"), "pct": p.get("pct_all"),
                          "state": p.get("state"), "role": role.get("role"),
                          "research": _balance_research(k, research)})
    # rp 与 ERP 股债归因 r=1.0，是同一底层序列的两张卡，不在同一份日报里重复出现
    DEDUPE = {"erp_attrib": "rp"}
    def dedupe(rows):
        seen, out = set(), []
        for x in rows:
            if x["key"] in DEDUPE and DEDUPE[x["key"]] in seen:
                continue
            seen.add(x["key"])
            out.append(x)
        return out
    supports = dedupe(sorted([x for x in items if x["state"] == "积极"], key=lambda x: x["score"]))[:3]
    headwinds = dedupe(sorted([x for x in items if x["state"] == "谨慎"], key=lambda x: -x["score"]))[:3]
    # 研究佐证（只读体检状态）：支持/逆风条目里带 A2/D2/D8 标记的才列，未验证 ≠ 反向。
    bal_research = [f"{x['name']}（{x['research']}）"
                    for x in supports + headwinds if x.get("research")]
    balance_extra = ("研究佐证：" + "、".join(bal_research) +
                     "（只读体检，样本内状态，未验证 ≠ 反向）。") if bal_research else ""

    # 数据源日期
    idx_dates = [v.get("date") for v in (idx.get("indices") or {}).values() if v.get("date")]
    idx_date = max(idx_dates) if idx_dates else None
    n_fg = len(idx.get("indices") or {})
    conf_date = c.get("data_date")
    confidence_date = (cf.get("today") or {}).get("date")
    lag = int((t.index[-1] - pd.Timestamp(cur_date)).days)  # 0，保留字段
    # 用 hs300 最后日期与报告日对比
    hs_last = pd.Timestamp(hs[-1][0]) if hs else t.index[-1]
    stale = int(len(t.index[t.index > t.index[-1]]))  # 0

    hz, base = horizon_table(t, cur)
    horizon_text = []
    for x in hz:
        s = x["stats"]
        if not s.get("n"):
            horizon_text.append(f"{x['label']}：样本不足。")
            continue
        horizon_text.append(
            f"{x['label']}：上涨概率 {pct(s['p_up'])}（基准 {pct(x['base']['p_up'])}，优势 {x['edge_up']:+.1f}pp）；"
            f"中位 {s['median']:+.2f}%，10–90% 区间 [{s['q10']:+.2f}%, {s['q90']:+.2f}%]；"
            f"n={s['n']}，有效 n≈{x['n_eff']}，置信度 {x['confidence']}（{x['grade']}）。"
        )
    h20 = next((x for x in hz if x["h"] == 20), None)
    analog_text = ""
    if h20 and h20.get("analogs"):
        vals = [a["fwd20"] for a in h20["analogs"] if a.get("fwd20") is not None]
        analog_text = ("；相似历史日（20 日）：" +
                       "、".join(f"{a['date']} {a['fwd20']:+.2f}%" for a in h20["analogs"]
                                if a.get("fwd20") is not None) +
                       (f"；区间 {min(vals):+.2f}%~{max(vals):+.2f}%，同状态内部差异很大，不能把上涨概率当保证。" if vals else "。"))
        years = sorted({a["date"][:4] for a in h20["analogs"]})
        if len(years) <= 2:
            analog_text += f" 相似日集中在 {'、'.join(years)}，注意单一行情主导。"

    sections = [
        {"key": "summary", "title": "一句话",
         "text": (f"数据至 {cur_date}（恐贪数据至 {idx_date or '—'}，{n_fg}/7 可用）。"
                  f"综合情绪分 {comp}（{state}），底部共振 {bottom}、顶部共振 {top}；"
                  f"趋势确认 {trend}/3、底部确认 {bc}/3，反转核心{'已成立' if core else '未成立'}。")},
        {"key": "changes", "title": "今日变化",
         "text": (f"较上一交易日：综合 {d_comp:+.2f}，底部共振 {d_bot:+.1f}，顶部共振 {d_top:+.1f}；"
                  f"趋势确认 {d_trend:+d}，底部确认 {d_bc:+d}。")},
        {"key": "balance", "title": "支持项 / 逆风项",
         "text": ("支持（偏冷/偏底）：" + ("、".join(f"{x['name']} {x['score']:.0f}" for x in supports) or "—") +
                  "；逆风（偏热/偏紧）：" + ("、".join(f"{x['name']} {x['score']:.0f}" for x in headwinds) or "—") +
                  "。" + balance_extra)},
        {"key": "horizons", "title": "多窗口历史条件分布",
         "text": "；".join(x.rstrip("。") for x in horizon_text) + analog_text},
        {"key": "boundary", "title": "边界",
         "text": ("以上是历史同状态/相似历史日的前瞻收益分布，不是点位预测；样本重叠、"
                  "未计成本与分红，1/5 日通常无显著优势，20 日只在位置极端时略有参考价值。")},
    ]
    return sections, supports, headwinds, {"mood": cur_date, "confirm": conf_date,
                                           "confidence": confidence_date, "fear_greed": idx_date,
                                           "fear_greed_n": n_fg, "unavailable": idx.get("unavailable", [])}, hz


def _research_for(key, research):
    """把 research_cards 的单行压成日报展示字段；缺失返回 None（不是空结论）。"""
    if not research or not research.get("available"):
        return None
    canon = (research.get("aliases") or {}).get(key, key)
    item = (research.get("by_key") or {}).get(canon)
    if not item:
        return None
    odds = (item.get("odds") or {}).get("cells") or {}
    cell = odds.get("20") or (next(iter(odds.values())) if odds else {})
    cond = item.get("conditional") or {}
    entries = cond.get("entries") or []
    cmeta = (research.get("meta") or {}).get("conditional") or {}
    # 一个 canonical 行可能挂多条 l0 序列（rp 与 erp_attrib 同映射 erp）：按序列
    # 归组、逐条计数并带来源标签，避免 tiers 重复与 D2 格数混账（2026-12-12 拆单卡）。
    by_l0: dict[str, list] = {}
    for e in entries:
        by_l0.setdefault(str(e.get("l0_key") or ""), []).append(e)
    per_series = []
    for l0 in sorted(by_l0):
        es = by_l0[l0]
        tiers = sorted({str(e["a2_tier"]).upper() for e in es if e.get("a2_tier")})
        per_series.append({
            "l0_key": l0 or None,
            "tiers": tiers,
            "n_d2_cells": sum(len(e.get("d2_cells") or []) for e in es),
            "d8_replicated": sorted({x.get("target") for e in es
                                     for x in (e.get("d8") or []) if x.get("sig")}),
        })
    return {
        "key": canon,
        "status": item.get("status"),
        "mde_pp": item.get("mde_pp"),
        "balance": item.get("balance"),
        "odds_state": cell.get("state"),
        "effect_pp": cell.get("effect_pp"),
        "q": cell.get("q"),
        "as_of": (research.get("meta") or {}).get("as_of"),
        "conditional": ({
            "n_series": len(per_series),
            "series": per_series,
            "tiers": sorted({t for s in per_series for t in s["tiers"]}),
            "n_d2_cells": sum(s["n_d2_cells"] for s in per_series),
            "d8_replicated": sorted({t for s in per_series for t in s["d8_replicated"]}),
            "first_evaluation": cmeta.get("first_evaluation"),
        } if entries else None),
    }


def _balance_research(key: str, research: dict | None) -> str:
    """支持/逆风条目的研究佐证标记：A2 层级 / D2 存活格数 / D8 可复现目标。

    只陈述只读体检状态；无 research_cards 条目或无相关字段时返回 ""（降级）。

    一个 canonical 行可能挂多条 l0 序列（rp 与 erp_attrib 同映射 erp）：按序列
    归组、逐条计数并标明来源，避免 D2 格数把两张卡混成一个数（2026-12-12 拆单卡）。
    """
    if not research:
        return ""
    by = research.get("by_key") or {}
    al = research.get("aliases") or {}
    it = by.get(al.get(key, key)) or {}
    cond = it.get("conditional") or {}
    entries = cond.get("entries") or []
    by_l0: dict[str, list] = {}
    for e in entries:
        by_l0.setdefault(str(e.get("l0_key") or ""), []).append(e)
    bits = []
    for l0 in sorted(by_l0):
        es = by_l0[l0]
        tiers = sorted({str(e["a2_tier"]).upper() for e in es if e.get("a2_tier")})
        n_d2 = sum(len(e.get("d2_cells") or []) for e in es)
        d8 = sorted({x.get("target") for e in es
                     for x in (e.get("d8") or []) if x.get("sig")})
        if not tiers and not n_d2 and not d8:
            continue
        sub = []
        if tiers:
            sub.append("A2 预登记 " + "/".join(tiers))
        if n_d2:
            sub.append(f"D2 存活格 ×{n_d2}（样本内）")
        if d8:
            sub.append("D8 可复现 " + "/".join(x for x in d8 if x))
        # 多条序列时标明来自哪条，单条时不加噪音。
        bits.append(f"{l0}：" + "；".join(sub) if len(by_l0) > 1 and l0
                    else "；".join(sub))
    return "；".join(bits)


def build_overview(m, composite_date=None, research=None):
    rows = []
    groups = ((m.get("order") or []), "分项指标"), ((m.get("macro_order") or []), "结构观察"), ((m.get("signal_order") or []), "顶底信号")
    for keys, gname in groups:
        coll = {"分项指标": m["panels"], "结构观察": m["macro_panels"], "顶底信号": m["signal_panels"]}[gname]
        for k in keys:
            p = coll.get(k)
            if not p:
                continue
            h = p.get("history") or []
            last = h[-1] if h else {}
            prev = h[-2] if len(h) >= 2 else {}
            dp = None
            if last.get("pct") is not None and prev.get("pct") is not None:
                dp = round(float(last["pct"]) - float(prev["pct"]), 1)
            rows.append({"key": k, "name": p.get("name", k), "group": gname,
                         "value": p.get("value"), "unit": p.get("unit", ""),
                         "pct": p.get("pct_all"), "score": p.get("score"), "state": p.get("state"),
                         "role": p.get("research_role"), "research": _research_for(k, research),
                         "data_date": last.get("date"),
                         "delta_pct": dp, "delta_span": (prev.get("date") and last.get("date") and
                                                           (pd.Timestamp(last["date"]) - pd.Timestamp(prev["date"])).days) or None,
                         "link": f"mood.html#toc_{k}"})
    cd = m.get("crowding_panel") or {}
    if cd:
        h = cd.get("history") or []
        rows.append({"key": "crowding", "name": cd.get("name", "交易拥挤度"), "group": "交易拥挤度",
                     "value": cd.get("value"), "unit": cd.get("unit", ""), "pct": cd.get("pct_all"),
                     "score": cd.get("score"), "state": cd.get("state"),
                     "role": cd.get("research_role"), "research": _research_for("crowding", research),
                     "data_date": h[-1].get("date") if h else None,
                     "delta_pct": None, "delta_span": None, "link": "mood.html#toc_crowding"})
    comp = m.get("composite") or {}
    rows.insert(0, {"key": "composite", "name": "综合情绪分", "group": "总览",
                    "value": comp.get("score"), "unit": "", "pct": None,
                    "score": comp.get("score"), "state": comp.get("state"),
                    "role": comp.get("research_role"),
                    "research": _research_for("composite", research),
                    "data_date": composite_date or (comp.get("history") or [{}])[-1].get("date"),
                    "delta_pct": None, "delta_span": None, "link": "mood.html#toc_overview"})
    return rows


def build_observations(t, m, cur=None):
    cur = t.iloc[-1] if cur is None else cur
    hs = t["hs300"].astype(float)
    last = float(hs.iloc[-1])
    low20, high20 = float(hs.tail(20).min()), float(hs.tail(20).max())
    low60, high60 = float(hs.tail(60).min()), float(hs.tail(60).max())
    breadth = (m["macro_panels"].get("breadth_ma200") or {}).get("value")
    rsi = (m["signal_panels"].get("hs300_rsi") or {}).get("value")
    def mark(ok, near=False):
        return "已触发" if ok else ("接近" if near else "未触发")
    obs = [
        {"label": "综合情绪分", "current": fnum(cur["composite"], 2), "condition": "跌破 30 / 升破 40",
         "status": "区间内 (30–40)" if 30 <= cur["composite"] < 40 else "区间外",
         "note": "位置指标，非择时"},
        {"label": "底部共振度", "current": fnum(cur["bottom"], 1), "condition": "回到 60 以上",
         "status": mark(cur["bottom"] >= 60, cur["bottom"] >= 55), "note": "阈值最稳的慢变量"},
        {"label": "顶部共振度", "current": fnum(cur["top"], 1), "condition": "升破 60",
         "status": mark(cur["top"] >= 60, cur["top"] >= 50), "note": "顶部警戒"},
        {"label": "底部反转核心", "current": "成立" if cur["bc_core"] else "未成立",
         "condition": "回撤≥8% + 昨日20日新低今收涨", "status": mark(bool(cur["bc_core"])),
         "note": "迟到过滤器，不保证不破位"},
        {"label": "趋势确认", "current": f"{int(cur['trend_confirm'])}/3", "condition": "≥2",
         "status": mark(cur["trend_confirm"] >= 2), "note": "顺势/顶部确认"},
        {"label": "沪深300 20日低点", "current": fnum(last, 0), "condition": f"守住 {fnum(low20, 0)}",
         "status": "上方" if last > low20 else "已触及", "note": "破位需重估"},
        {"label": "沪深300 20日高点", "current": fnum(last, 0), "condition": f"突破 {fnum(high20, 0)}",
         "status": "下方" if last < high20 else "已突破", "note": "突破才谈右侧"},
        {"label": "全A站上200日线占比", "current": fnum(breadth, 1), "condition": "回到 20% / 40%",
         "status": mark(breadth is not None and breadth >= 20, breadth is not None and breadth >= 15), "note": "宽度修复"},
        {"label": "沪深300 RSI14", "current": fnum(rsi, 1), "condition": "跌破 30 / 升破 70",
         "status": "区间内" if rsi is not None and 30 <= rsi <= 70 else "区间外", "note": "价格类，非独立"},
    ]
    return obs


def main():
    t0 = time.time()
    m, c, cf, idx = load()
    # 周频研究刷新：非到期周立即返回；失败只记录，不阻塞日报
    from workbench.research.refresh import run_if_due
    rr = run_if_due()
    if rr.get("ran"):
        log(f"[research] 周频刷新完成：{rr.get('done')}")
    elif rr.get("error"):
        log(f"[research] 周频刷新失败（不影响日报）：{rr['error']}")
    # 构建联动：把研究校验发布成单一事实源（缺产物则 available=False，不写空文件）
    from workbench.research.cards import publish as publish_research_cards
    research = publish_research_cards()
    t = build_frame(m)
    cd = composite_date_of(m)
    if cd:
        cand = t[t.index <= pd.Timestamp(cd)]
        cur = cand.iloc[-1] if len(cand) else t.iloc[-1]
    else:
        cur = t.iloc[-1]
    sections, supports, headwinds, sources, hz = build_report(m, c, cf, idx, t, cur, m.get("hs300_close"), research=research)
    overview = build_overview(m, composite_date=cd, research=research)
    obs = build_observations(t, m, cur=cur)
    rm = research.get("meta") or {}
    out = {
        "meta": {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "data_date": t.index[-1].date().isoformat(),
            "composite_date": cd,
            "start": t.index[0].date().isoformat(),
            "n_days": int(len(t)),
            "horizons": HORIZONS,
            "k_analog": K_ANALOG,
            "method": "严格同状态 → 放宽 → 相似历史日(k=200)；历史条件分布，非点位预测",
            "research": {"available": bool(research.get("available")),
                         "as_of": rm.get("as_of"),
                         "cards_sha1": rm.get("cards_sha1"),
                         "counts": rm.get("counts") or {}},
        },
        "snapshot": {
            "date": cd or t.index[-1].date().isoformat(),
            "data_date": t.index[-1].date().isoformat(),
            "composite_date": cd,
            "state": (m["turning_panel"]["current"] or {}).get("state"),
            "level": (m["turning_panel"]["current"] or {}).get("level"),
            "composite": fnum((m.get("composite") or {}).get("score", cur["composite"]), 2),
            "bottom": fnum(cur["bottom"], 1),
            "top": fnum(cur["top"], 1),
            "trend_confirm": int(cur["trend_confirm"]),
            "bottom_confirm": int(cur["bottom_confirm"]),
            "bc_core": bool(cur["bc_core"]),
            "confidence": cf.get("today", {}),
            "fear_greed": {"n": sources["fear_greed_n"], "date": sources["fear_greed"],
                           "indices": [{"key": k, "name": v.get("name", k), "value": v.get("value"),
                                        "desc": v.get("desc"), "date": v.get("date")}
                                       for k, v in (idx.get("indices") or {}).items()]},
        },
        "sections": sections,
        "horizons": hz,
        "overview": overview,
        "observations": obs,
        "sources": sources,
    }
    # 历史存档：每日一份，index 供页面日期切换；同日重跑覆盖当天
    date = out["meta"]["data_date"]
    summary = {k: out["snapshot"].get(k) for k in
               ("date", "state", "composite", "bottom", "top", "trend_confirm",
                "bottom_confirm", "bc_core")}
    summary["generated_at"] = out["meta"]["generated_at"]
    idx_path = ARCHIVE / "index.json"
    try:
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        items = [x for x in idx.get("items", []) if x.get("date") != date]
    except Exception:
        items = []
    items.append(summary)
    items.sort(key=lambda x: x["date"], reverse=True)
    history_index = {"generated_at": out["meta"]["generated_at"],
                     "latest": items[0]["date"] if items else date,
                     "dates": [x["date"] for x in items],
                     "items": items}
    atomic_write_text(idx_path, json.dumps(history_index, ensure_ascii=False,
                                           allow_nan=False, separators=(",", ":")))
    out["history_index"] = items[:60]
    atomic_write_text(ARCHIVE / f"{date}.json",
                      json.dumps(out, ensure_ascii=False, allow_nan=False,
                                 separators=(",", ":")))
    n1, n2 = write_json_js("daily_report", out, "DAILY_REPORT")
    log(f"完成 {date}：{len(overview)} 张卡、{len(hz)} 个窗口、"
        f"json {n1}B / js {n2}B，历史 {len(items)} 天，用时 {time.time()-t0:.1f}s")
    # W5 Phase 2：构建期 pages 签名（供 server:restart 规则对比 live 签名）。
    try:
        from workbench.web.server import compute_pages_sig
        atomic_write_text(DATA / "pages_sig", compute_pages_sig())
    except Exception as exc:  # noqa: BLE001 - 签名是增强项，失败不影响日报
        log(f"[ops] pages_sig 写入失败（不影响日报）：{type(exc).__name__}: {exc}")
    # W5 Phase 2a：best-effort 落盘运维状态（ops_status.json + alerts.jsonl）；
    # 快照失败只 log，绝不影响已产出的日报/复盘。
    try:
        from workbench.ops.status import write_status
        ops_doc = write_status()
        log(f"[ops] 状态快照已更新：{len(ops_doc.get('alerts') or [])} 条告警")
    except Exception as exc:  # noqa: BLE001 - 运维快照失败不能把日报打成失败
        log(f"[ops] 状态快照写入失败（不影响日报）：{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
