# -*- coding: utf-8 -*-
"""观察清单 → 可证伪事件 → PIT 基率概率 → Brier 结算。

**不改 `daily_reports` 契约**：原报告仍是 label/current/condition/status/note，
这里只在复盘侧把它翻译成可机械判定的二元事件。概率不是人写的主观判断，
而是「截至信息截止日、只看已完结样本」的历史基率，天然防前视泄漏与事后改口。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import pandas as pd

from workbench.review import analytics as A

DEFAULT_HORIZON = 5
MIN_PRIOR_SAMPLES = 8

_TRIGGER_WORDS = {
    "跌破": "<", "低于": "<", "小于": "<", "小于等": "<",
    "升破": ">=", "突破": ">=", "超过": ">=", "回到": ">=",
    "守住": ">=", "不低于": ">=", "≥": ">=", "大于": ">=",
}
_NUM = re.compile(r"-?\d+(?:\.\d+)?")


@dataclass(frozen=True)
class ForecastSpec:
    label: str
    field: str
    op: str
    threshold: float | None       # None = 从 condition 文本解析
    source: str = "turning"       # turning | frame
    horizon: int = DEFAULT_HORIZON
    note: str = ""


def parse_condition(text: str) -> list[tuple[str, float]]:
    """从 '跌破 30 / 升破 40'、'守住 3898.0' 解析出 (op, threshold) 列表。"""
    if not isinstance(text, str):
        return []
    nums = [float(x) for x in _NUM.findall(text)]
    if not nums:
        return []
    op = "<"
    for word, cand in _TRIGGER_WORDS.items():
        if word in text:
            op = cand
            break
    return [(op, nums[0])]


# threshold=None 的两条由 spec_for() 按 condition 文本方向机械翻译（守住/突破 → >=），
# 事件定义是「未来窗口内该条件成立」，不是「不跌破 / 不触及」的否定事件。
# 若发布时条件已成立（如「守住 3898」而当日已在阈值上方），already_true()
# 会判为平凡事件并剔除，不参与 Brier；这类观察项只在即时结算里做状态迁移。
FORECASTS: dict[str, ForecastSpec] = {
    "综合情绪分": ForecastSpec("综合情绪分", "composite", "<", 30.0,
                             note="取 condition 的第一个方向（跌破 30）"),
    "底部共振度": ForecastSpec("底部共振度", "bottom", ">=", 60.0),
    "顶部共振度": ForecastSpec("顶部共振度", "top", ">=", 60.0),
    "底部反转核心": ForecastSpec("底部反转核心", "bc_core", ">=", 1.0,
                                note="布尔条件，成立记 1"),
    "趋势确认": ForecastSpec("趋势确认", "trend_confirm", ">=", 2.0),
    "沪深300 20日低点": ForecastSpec("沪深300 20日低点", "hs300", ">=", None,
                                    note="按 condition 方向机械翻译；发布时条件已成立则判平凡事件剔除"),
    "沪深300 20日高点": ForecastSpec("沪深300 20日高点", "hs300", ">=", None,
                                    note="按 condition 方向机械翻译；阈值从文本解析"),
    "全A站上200日线占比": ForecastSpec("全A站上200日线占比", "pct_above_ma200", ">=", 20.0,
                                      source="frame"),
    "沪深300 RSI14": ForecastSpec("沪深300 RSI14", "rsi14", "<", 30.0, source="frame"),
}


def spec_for(label: str, condition: str) -> ForecastSpec | None:
    spec = FORECASTS.get(label)
    if spec is None:
        return None
    if spec.threshold is None:
        parsed = parse_condition(condition)
        if not parsed:
            return None
        op, thr = parsed[0]
        return ForecastSpec(spec.label, spec.field, op, thr, spec.source,
                            spec.horizon, spec.note)
    return spec


def status_class(status: str) -> str:
    """先判否定、再判肯定：「已突破上方」不能因为含「上方」被判成 off。"""
    if status is None:
        return "unknown"
    s = str(status).strip()
    if any(w in s for w in ("未成立", "未触发", "未突破", "未触及")):
        return "off"
    if any(w in s for w in ("已触发", "已触及", "已突破", "已成立")) or s == "成立":
        return "triggered"
    if "接近" in s:
        return "near"
    if "区间内" in s or s in ("上方", "下方"):
        return "off"
    if "成立" in s:
        return "triggered"
    return "unknown"


def _series(ctx, spec: ForecastSpec) -> pd.Series:
    if spec.source == "frame":
        return ctx.get(spec.field)
    if ctx.turning is not None and spec.field in ctx.turning.columns:
        return A.as_float_series(ctx.turning[spec.field])
    return pd.Series(dtype=float)


def _compare(v: float, op: str, thr: float) -> bool:
    if op == "<":
        return v < thr
    if op == ">":
        return v > thr
    return v >= thr


def already_true(spec: ForecastSpec, series: pd.Series, pos: int) -> bool:
    """信息截止日 pos 时条件已成立 → 事件平凡、不可证伪。

    典型例子：「守住 3898」而当日收盘 3994，未来 5 日「不跌破」几乎是
    必然事件，p≈1 / y=1 / Brier≈0，会把校准分数虚低。这类事件必须剔除，
    否则台账验证的是「已经是事实的事」，而不是判断。
    """
    if spec.threshold is None or pos < 0 or pos >= len(series):
        return True
    v = pd.to_numeric(series.iloc[pos], errors="coerce")
    # 坏值不抛异常、也不静默当「不平凡」：保守剔除，避免污染 Brier。
    if not A.finite(v) or not A.finite(spec.threshold):
        return True
    return _compare(float(v), spec.op, float(spec.threshold))


def resolve(spec: ForecastSpec, series: pd.Series, pos: int) -> int | None:
    """事件在未来 horizon 个观测内是否曾成立；窗口未完结返回 None。"""
    h = spec.horizon
    if spec.threshold is None or len(series) <= pos + h:
        return None
    window = series.iloc[pos + 1: pos + 1 + h]
    if len(window) < h:
        return None
    return int(any(_compare(float(x), spec.op, float(spec.threshold)) for x in window))


def prior(spec: ForecastSpec, series: pd.Series, pos: int) -> tuple[float, int, str]:
    """只用 pos 之前已完结、且**当时条件尚未成立**的非重叠窗口估基率。

    这样 p 的含义是「条件未成立时，未来 h 日内首次成立的条件概率」，
    与 calibration 里被评分的事件定义一致；Laplace 平滑避免 0/1 极端。
    """
    h = spec.horizon
    samples = []
    for p in range(0, max(0, pos - h + 1), h):
        if already_true(spec, series, p):
            continue
        r = resolve(spec, series, p)
        if r is not None:
            samples.append(r)
    n = len(samples)
    if n < MIN_PRIOR_SAMPLES:
        return 0.5, n, f"样本不足({n}<{MIN_PRIOR_SAMPLES})，退回 0.5"
    p = (float(sum(samples)) + 1.0) / (n + 2.0)
    return A.fnum(p, 4), n, "PIT 条件基率（条件未成立 + 非重叠窗口 + Laplace 1/2 平滑）"


def settle_observations(ctx) -> dict:
    """当日即时结算：上一份报告的观察清单，今天状态变成了什么。"""
    dates = sorted(d for d in ctx.reports if d <= ctx.date)
    prev = dates[-2] if len(dates) >= 2 else None
    cur = dates[-1] if dates else None
    cur_pay = ctx.reports.get(cur) or {}
    prev_pay = ctx.reports.get(prev) or {}
    cur_obs = {o.get("label"): o for o in (cur_pay.get("observations") or [])}
    rows = []
    for o in (prev_pay.get("observations") or []):
        label = o.get("label")
        now = cur_obs.get(label)
        a, b = status_class(o.get("status")), status_class(now.get("status")) if now else "unknown"
        if b == "unknown":
            verdict = "今日无对应观察项"
        elif a == b:
            verdict = "维持"
        elif b == "triggered":
            verdict = "转为触发"
        elif a == "triggered":
            verdict = "触发后回落"
        elif b == "near":
            verdict = "接近阈值"
        else:
            verdict = "状态变化"
        rows.append({
            "label": label, "condition": o.get("condition"),
            "prev_status": o.get("status"), "cur_status": now.get("status") if now else None,
            "prev_class": a, "cur_class": b, "verdict": verdict,
            "note": o.get("note"),
        })
    return {"prev_date": prev, "cur_date": cur, "rows": rows,
            "n": len(rows),
            "method": "上一归档日观察清单 → 最新归档日状态迁移（即时结算，不需要前瞻窗口）；"
                      "cur_date 是归档日，不一定等于复盘日，见数据血缘"}


def calibration(ctx) -> dict:
    """概率化校准：所有已归档报告日 × 观察项，只结算已完结、且**可证伪**的窗口。"""
    records, pending, unmapped, trivial = [], 0, [], []
    for date, pay in sorted(ctx.reports.items()):
        if date > ctx.date:
            continue
        for o in (pay.get("observations") or []):
            spec = spec_for(o.get("label", ""), o.get("condition", ""))
            if spec is None:
                unmapped.append(o.get("label"))
                continue
            s = _series(ctx, spec)
            if s.empty:
                pending += 1
                continue
            dates = s.index
            pos_list = [i for i, d in enumerate(dates) if d.date().isoformat() <= date]
            if not pos_list:
                pending += 1
                continue
            pos = pos_list[-1]
            if pos + spec.horizon >= len(s):
                pending += 1
                continue
            # 信息截止日条件已经成立 → 事件平凡，剔除而不是拿来刷低 Brier。
            if already_true(spec, s, pos):
                trivial.append({"date": date, "label": spec.label,
                                "reason": "发布时条件已成立，窗口内几乎必然成立"})
                continue
            p, n, basis = prior(spec, s, pos)
            y = resolve(spec, s, pos)
            if y is None:
                pending += 1
                continue
            records.append({"date": date, "label": spec.label, "p": p, "y": y,
                            "prior_n": n, "basis": basis,
                            "brier": A.fnum(A.brier(p, y), 4)})
    return {
        **A.score_brier(records),
        "records": records[-40:], "n_records": len(records),
        "pending": pending, "unmapped": sorted(set(x for x in unmapped if x)),
        "trivial": trivial[-40:], "n_trivial": len(trivial),
        "horizon": DEFAULT_HORIZON,
        "method": "事件由观察清单机械翻译；p 为截至信息截止日的 PIT 条件基率"
                  "（只统计当时条件尚未成立的非重叠窗口）；outcome 只收已完结窗口；"
                  "未完结记 pending、发布时已成立的平凡事件记 trivial，均不参与评分",
        "disclaimer": "归档天数有限，当前以「状态迁移」为主；Brier 只报分数不下结论。"
                      "全历史基率基线是 in-sample 上界，含事后信息，不可当实时基准。",
    }
