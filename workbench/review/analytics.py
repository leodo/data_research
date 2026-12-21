# -*- coding: utf-8 -*-
"""复盘分析原语：全部是纯函数，无 IO、无副作用、不写数值。

分位一律复用 `workbench.core.pct_rank`（expanding(min_periods=20)），
保证与情绪面板、恐贪面板、日报口径一致，也天然不含前视偏差。
"""
from __future__ import annotations

import calendar
from collections import Counter, defaultdict
from datetime import date

import numpy as np
import pandas as pd

from workbench import core
from workbench.review.contract import SeriesSpec


# ---------------------------------------------------------------- 基础数值
def finite(v) -> bool:
    try:
        return v is not None and np.isfinite(float(v))
    except (TypeError, ValueError):
        return False


def fnum(v, nd: int = 2):
    return round(float(v), nd) if finite(v) else None


def signed(v, nd: int = 2):
    return None if not finite(v) else f"{(float(v)):+.{nd}f}"


def as_float_series(s: pd.Series) -> pd.Series:
    s = pd.to_numeric(pd.Series(s), errors="coerce").dropna().astype(float)
    s.index = pd.to_datetime(s.index, errors="coerce")
    s = s[~s.index.isna()]
    return s[~s.index.duplicated(keep="last")].sort_index()


def truncate(s: pd.Series, as_of) -> pd.Series:
    """PIT 截断：任何晚于 as_of 的观测都不可见。"""
    return as_float_series(s).loc[lambda x: x.index <= pd.Timestamp(as_of)]


def last(s: pd.Series):
    s = as_float_series(s)
    return (float(s.iloc[-1]), s.index[-1].date().isoformat()) if len(s) else (None, None)


def prev(s: pd.Series, n: int = 1):
    s = as_float_series(s)
    return float(s.iloc[-1 - n]) if len(s) > n else None


def delta(s: pd.Series, n: int = 1):
    s = as_float_series(s)
    return fnum(s.iloc[-1] - s.iloc[-1 - n], 4) if len(s) > n else None


def pit_pct(s: pd.Series) -> pd.Series:
    return core.pct_rank(as_float_series(s))


def pct_at(s: pd.Series):
    p = pit_pct(s).dropna()
    return (float(p.iloc[-1]), float(p.iloc[-2]) if len(p) > 1 else None) if len(p) else (None, None)


def robust_z(s: pd.Series, win: int = 250):
    """相对最近 win 个观测的中位/MAD 的稳健 z；尺度退化返回 None。"""
    s = as_float_series(s)
    if len(s) < 30:
        return None
    sub = s.tail(win)
    med = float(sub.median())
    mad = float((sub - med).abs().median())
    scale = 1.4826 * mad
    if not finite(scale) or scale <= 0:
        return None
    return fnum((float(s.iloc[-1]) - med) / scale, 3)


def pct_band(p) -> str:
    if p is None:
        return "样本不足"
    if p >= 90:
        return "历史高位"
    if p >= 70:
        return "偏高"
    if p <= 10:
        return "历史低位"
    if p <= 30:
        return "偏低"
    return "中位区间"


def _sign_label(spec: SeriesSpec | None, p, sign: int, positive: str,
                negative: str, neutral: str) -> str:
    """两轴共用的分位→标签映射；分位落中位区间或方向为 0 时不给结论。"""
    if spec is None or p is None or sign == 0:
        return neutral
    if p >= 70:
        return positive if sign > 0 else negative
    if p <= 30:
        return negative if sign > 0 else positive
    return neutral


def stance_of(spec: SeriesSpec | None, p) -> str:
    """高分位对「当下市场状态」的含义。

    「无方向」（序列本身没稳定冷热含义）与「状态中性」（分位落在中位区间）
    必须分开：前者是口径声明，后者是今天的位置，混在一起会把口径数灌水。
    """
    from workbench.review.contract import STANCE_LABELS, STATE_NEUTRAL
    if spec is None or spec.stance == 0 or p is None:
        return STANCE_LABELS[0]
    return _sign_label(spec, p, spec.stance,
                       STANCE_LABELS[1], STANCE_LABELS[-1], STATE_NEUTRAL)


def odds_of(spec: SeriesSpec | None, p) -> str:
    """高分位对「中期赔率」的含义；未验证序列一律返回「未验证」。

    「未验证」是硬红线标签，不能因为分位居中就显示成「赔率中性」。
    """
    from workbench.review.contract import ODDS_LABELS, ODDS_NEUTRAL
    if spec is None or spec.odds == 0 or p is None:
        return ODDS_LABELS[0]
    return _sign_label(spec, p, spec.odds,
                       ODDS_LABELS[1], ODDS_LABELS[-1], ODDS_NEUTRAL)


def history_analogues(s: pd.Series, p: float, band: float = 10.0,
                      limit: int = 5) -> dict:
    """当前 PIT 分位带的**历史同位置日期**（纯历史定位，不给未来分布）。

    只回答「历史上还有哪几天和今天处在同一分位区间」，不回答「之后会涨会跌」，
    因此不构成预测器，也不需要处理样本重叠问题。
    """
    out = {"band": [fnum(max(0.0, p - band), 1), fnum(min(100.0, p + band), 1)],
           "n_total": 0, "n_days": 0, "share": None, "items": []}
    if p is None or s is None or s.empty:
        return out
    ranks = pit_pct(s).dropna()
    if ranks.empty:
        return out
    today = ranks.index[-1]
    hist = ranks.loc[ranks.index < today]
    hit = hist[(hist >= p - band) & (hist <= p + band)]
    out["n_total"] = int(len(hit))
    # 相邻日会连续落在同一分位带，按「间隔 ≥ 20 个观测点」抽样，避免清单被一段行情占满
    picked, last_pos = [], None
    pos = {d: i for i, d in enumerate(hist.index)}
    for d in hit.index[::-1]:                    # 从最近一次往前回溯
        if last_pos is not None and last_pos - pos[d] < 20:
            continue
        picked.append({"date": d.date().isoformat(), "value": fnum(float(s.loc[d]), 4),
                       "pct": fnum(float(hit.loc[d]), 1)})
        last_pos = pos[d]
        if len(picked) >= limit:
            break
    out["items"] = picked
    out["n_days"] = int(len(hist))
    out["share"] = fnum(100.0 * len(hit) / len(hist), 1) if len(hist) else None
    return out


# ---------------------------------------------------------------- 异常扫描
def anomaly_scan(frame: pd.DataFrame, specs: tuple[SeriesSpec, ...],
                  as_of, top: int = 6) -> list[dict]:
    """全序列扫描：分位极值 + 稳健 z + 分位日变化，取最反常的若干条。"""
    rows = []
    by_key = {s.key: s for s in specs}
    for key in frame.columns:
        spec = by_key.get(key)
        if spec is None:
            continue
        s = truncate(frame[key], as_of)
        if len(s) < 25:
            continue
        p, p_prev = pct_at(s)
        if p is None:
            continue
        # 水平用全历史 expanding 分位；「今日」异常程度用当日变化的 250 日稳健 z，
        # 两者互补。对长期趋势型序列（如两融余额），水平 z 会被趋势污染，不可用。
        z = robust_z(s.diff())
        dv = delta(s)
        # 分位极值为主、当日稳健 z 为辅：避免「分位很普通但当日抖动大」霸占榜首
        score = 0.7 * abs(p - 50.0) / 50.0 + 0.3 * min(abs(z or 0.0) / 3.0, 1.5)
        rows.append({
            "key": key, "name": spec.name, "group": spec.group,
            "value": fnum(s.iloc[-1], 4), "prev": prev(s),
            "change": dv, "date": s.index[-1].date().isoformat(),
            "pct": fnum(p, 1), "pct_prev": fnum(p_prev, 1),
            "delta_pct": fnum(p - p_prev, 1) if p_prev is not None else None,
            "z": z, "score": fnum(score, 3),
            "band": pct_band(p),
            "stance": stance_of(spec, p), "odds": odds_of(spec, p),
            "evidence": spec.evidence or None,
            "unit": spec.unit, "note": spec.note,
            "analogues": history_analogues(s, p),
        })
    rows.sort(key=lambda r: (-(r["score"] or 0), -(abs(r["delta_pct"] or 0))))
    return rows[:top]


def pair_divergence(frame: pd.DataFrame, pairs: list[tuple[str, str]],
                    as_of, window: int = 60) -> list[dict]:
    """历史上同向、今天 Δ 反向的指标对（相关性破裂）。"""
    out = []
    for a, b in pairs:
        if a not in frame or b not in frame:
            continue
        sa, sb = truncate(frame[a], as_of), truncate(frame[b], as_of)
        if len(sa) < window + 5 or len(sb) < window + 5:
            continue
        da, db = sa.diff(), sb.diff()
        aligned = pd.concat([da, db], axis=1).dropna()
        if len(aligned) < window + 2:
            continue
        hist = float(aligned.iloc[-window - 1:-1].corr().iloc[0, 1])
        # 必须用两条序列**共同**的最后一天。各自 iloc[-1] 会把月频/滞后序列的
        # 最后观测与日频序列的今天硬凑成「今日」，得出假的相关性破裂。
        joint = aligned.iloc[-1]
        x, y = float(joint.iloc[0]), float(joint.iloc[1])
        joint_date = aligned.index[-1].date().isoformat()
        if not finite(hist) or abs(hist) < 0.35 or not finite(x) or not finite(y):
            continue
        expected_same = hist > 0
        actually_same = (x * y) > 0
        if expected_same == actually_same:
            continue
        out.append({"a": a, "b": b, "hist_corr": fnum(hist, 3),
                    "da": fnum(x, 4), "db": fnum(y, 4), "date": joint_date,
                    "kind": "历史同向今日分道" if expected_same else "历史反向今日同向"})
    return out[:6]


# ---------------------------------------------------------------- 状态转移
def transition_counts(states: pd.Series) -> dict:
    """状态转移计数 + 平均停留天数 + 当前状态已持续天数。"""
    s = pd.Series(states).dropna().astype(str)
    s.index = pd.to_datetime(s.index, errors="coerce")
    s = s[~s.index.isna()].sort_index()
    if len(s) < 2:
        return {"states": [], "matrix": {}, "n": int(len(s))}
    counts: dict[str, Counter] = defaultdict(Counter)
    for (_, a), (_, b) in zip(s.items(), s.iloc[1:].items()):
        counts[a][b] += 1
    durations: dict[str, list[int]] = defaultdict(list)
    run_state, run_len = str(s.iloc[0]), 1
    for v in s.iloc[1:]:
        v = str(v)
        if v == run_state:
            run_len += 1
        else:
            durations[run_state].append(run_len)
            run_state, run_len = v, 1
    durations[run_state].append(run_len)
    matrix = {
        a: {"total": int(sum(c.values())),
            "next": dict(c),
            "p": {k: fnum(v / sum(c.values()), 3) for k, v in c.items()}}
        for a, c in counts.items()
    }
    return {
        "states": sorted({str(x) for x in s}), "matrix": matrix,
        "n": int(len(s)), "current": str(s.iloc[-1]),
        "current_run": int(run_len),
        "avg_run": {k: fnum(float(np.mean(v)), 1) for k, v in durations.items()},
    }


# ---------------------------------------------------------------- 概率校准
CAL_EDGES = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0001)
MIN_INTERPRETABLE = 5
MIN_TOTAL = 20


def brier(p: float, y: int) -> float:
    return float((p - y) ** 2)


def score_brier(records: list[dict]) -> dict:
    """records: [{p, y}]。给总分 + 两条对照基线 + 是否可解读。"""
    done = [r for r in records if finite(r.get("p")) and r.get("y") in (0, 1)]
    n = len(done)
    if not n:
        return {"n": 0, "score": None, "baseline_always50": 0.25,
                "baseline_rate": None, "grade": "无已完结样本"}
    ys = [int(r["y"]) for r in done]
    ps = [float(r["p"]) for r in done]
    score = fnum(float(np.mean([brier(p, y) for p, y in zip(ps, ys)])), 4)
    rate = float(np.mean(ys))
    base_rate = fnum(float(np.mean([brier(rate, y) for y in ys])), 4)
    return {
        "n": n, "score": score, "baseline_always50": 0.25,
        "baseline_rate": base_rate, "event_rate": fnum(rate, 3),
        "edge_vs_50": fnum(0.25 - score, 4),
        "edge_vs_rate": fnum(base_rate - score, 4) if base_rate is not None else None,
        "grade": "样本不足，只报分数不下准不准结论" if n < MIN_TOTAL else "可解读（仍需累积样本）",
        "bins": calibration_bins(done),
        "baseline_note": "恒 0.5 是无信息基线；全历史基率用同一批已完结样本"
                         "事后估计（in-sample 上界，含事后信息），不是可实现的实时基准",
    }


def calibration_bins(records: list[dict]) -> list[dict]:
    out = []
    for lo, hi in zip(CAL_EDGES[:-1], CAL_EDGES[1:]):
        sub = [r for r in records if lo <= float(r["p"]) < hi]
        ys = [int(r["y"]) for r in sub]
        out.append({
            "lo": fnum(lo, 2), "hi": fnum(min(hi, 1.0), 2), "n": len(sub),
            "mean_p": fnum(float(np.mean([float(r["p"]) for r in sub])), 3) if sub else None,
            "freq": fnum(float(np.mean(ys)), 3) if ys else None,
            "interpretable": len(sub) >= MIN_INTERPRETABLE,
        })
    return out


# ---------------------------------------------------------------- ETF 份额（状态量，不作方向预测）
def share_retention(s: pd.Series, *, scale: float = 1e8) -> dict:
    """当前份额 / 同序列历史峰值（%），附峰值日与距峰值的份额差。

    ``scale`` 只换算展示单位（份额默认 1e8→亿份，已聚合的亿份序列传 1）。
    PIT 由调用方先 `truncate`；峰值只能来自**同一接口同一口径**的序列，
    跨源（交易所日频 vs 东财季末）相除没有意义，禁止在这里做。
    份额≠资金额，留存比也不是「国家队仓位」。
    """
    s = as_float_series(s)
    if s.empty:
        return {"cur": None, "peak": None, "peak_date": None,
                "retention_pct": None, "gap": None}
    peak_i = int(np.nanargmax(s.to_numpy(dtype=float)))
    cur, peak = float(s.iloc[-1]), float(s.iloc[peak_i])
    return {
        "cur": fnum(cur / scale, 2),
        "peak": fnum(peak / scale, 2),
        "peak_date": s.index[peak_i].date().isoformat(),
        "retention_pct": fnum(cur / peak * 100.0, 1) if peak > 0 else None,
        "gap": fnum((cur - peak) / scale, 2),
    }


def share_change_z(s: pd.Series, win: int = 250):
    """当日份额变化的稳健 z：异常申赎的**状态**描述，不作涨跌方向预测。"""
    return robust_z(as_float_series(s).diff(), win=win)


def index_stack(frame: pd.DataFrame, *, max_points: int = 1200) -> list[dict]:
    """按指数聚合的份额走势序列（亿份）：周频抽样，PIT 由调用方保证。

    只做等距抽样不做插值；保留首末点，避免长历史把前端 payload 撑大。
    返回的是各组原值（不累加）；前端按独立折线展示、不堆叠。
    """
    if frame is None or frame.empty:
        return []
    df = frame.sort_index()
    df = df.resample("W-FRI").last().dropna(how="all")
    if len(df) > max_points:
        pos = np.linspace(0, len(df) - 1, max_points).astype(int)
        df = df.iloc[np.unique(pos)]
    out = []
    for d, row in df.iterrows():
        item = {"date": d.date().isoformat()}
        item.update({str(k): fnum(v, 2) for k, v in row.items() if pd.notna(v)})
        out.append(item)
    return out


# ---------------------------------------------------------------- 基差工具
def third_friday(year: int, month: int) -> date:
    fridays = [date(year, month, d) for d in range(1, calendar.monthrange(year, month)[1] + 1)
               if date(year, month, d).weekday() == 4]
    return fridays[2]


def days_to_expiry(contract: str, on: date) -> int | None:
    """'IC2612' → 2026-12 第三个周五；解析不了返回 None。

    用前置校验代替 try/except：保持分析层的纯函数性质，也不静默吞掉坏合约。
    """
    tail = "".join(ch for ch in str(contract) if ch.isdigit())
    if len(tail) < 4:
        return None
    yy, mm = int(tail[:2]), int(tail[2:4])
    if not 1 <= mm <= 12:
        return None
    exp = third_friday(2000 + yy, mm)
    return max(1, (exp - on).days)


def annualize_basis(bp: float, days: int | None) -> float | None:
    if not finite(bp) or not days or days <= 0:
        return None
    return fnum(float(bp) * 365.0 / float(days), 1)
