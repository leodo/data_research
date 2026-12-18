# -*- coding: utf-8 -*-
"""A 股压力面板：11 项日频压力分项 → 水平 / 快广度 / 慢广度 / 状态。

数据源
------
- 本地：HS300、宽度、跌停占比、NH-NL、破净率、两融 20 日变化、50ETF 自建 IV；
- 新增：SHIBOR 3M（EM）、中债 AAA 中短票 5Y - 国债 5Y、国债 10Y - 1Y（中债）。

口径
----
- 每个分项按压力方向取正，滚动 504 日 z-score（min_periods=120，winsor ±3）；
- 类别分 = 类内 z 均值；level = 3 个类别分等权（权益 / 宽度+杠杆 / 信用利率），
  避免 4 个宽度分项把 level 拉偏；
- fast = count(Δz₁₀ > 0.5)，slow = count(Δz₆₀ > 0.5)；
- 状态：calm / watch / stress / capitulation（阈值见 STATE_THRESHOLDS）。

输出
----
data/mood_cn_stress.csv      日频：level/fast/slow/state 等（REGISTRY: cn_stress）
data/cn_stress.json / .js   页面数据（window.CN_STRESS）
data/cn_stress_audit.json    连续性审计（短缺口插值逐日登记）

边界：这是“压力状态/确认层”，不是抄底信号；Phase 0 的 15/16 不可直接移植。
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd

from workbench import core
from workbench.core import (DATA, atomic_write_text, audit_daily_continuity,
                            get_or_fetch, log, stamp_manifest, throttle,
                            trade_dates)
from workbench.factor_utils import write_json_js

OUT = DATA / "mood_cn_stress.csv"
AUDIT = DATA / "cn_stress_audit.json"
RAW_DIR = DATA / "cn_stress"
CBOND_RAW = RAW_DIR / "cbond_yield.csv"
START = "2015-10-30"
WIN = 504
MIN_COMPONENTS = 8

# 状态阈值：Phase 0 的分位校准（level 90%≈0.5，99%≈1.1，max≈1.7）
STATE_THRESHOLDS = {
    "watch_level": 0.50, "watch_fast": 5, "watch_slow": 6,
    "stress_level": 1.00, "stress_fast": 7, "stress_slow": 8,
    "capitulation_level": 1.25, "capitulation_dd": -0.20,
}

COMPONENTS = [
    dict(key="hs300_dd", name="沪深300回撤", category="equity", unit="%", direction=-1),
    dict(key="rv20", name="沪深300 RV20", category="equity", unit="%", direction=1),
    dict(key="iv50", name="50ETF 自建IV", category="equity", unit="%", direction=1),
    dict(key="breadth", name="站上200日线占比", category="breadth", unit="%", direction=-1),
    dict(key="limit_down", name="跌停占比", category="breadth", unit="%", direction=1),
    dict(key="nh_nl", name="NH-NL", category="breadth", unit="", direction=-1),
    dict(key="below_net", name="破净率", category="breadth", unit="%", direction=1),
    dict(key="margin20", name="两融20日变化", category="breadth", unit="%", direction=-1),
    dict(key="aaa_spread", name="AAA5Y-国债5Y", category="credit", unit="%", direction=1),
    dict(key="shibor3m", name="SHIBOR 3M", category="credit", unit="%", direction=1),
    dict(key="term_spread", name="国债10Y-1Y", category="credit", unit="%", direction=-1),
]
BY_KEY = {c["key"]: c for c in COMPONENTS}
CATEGORIES = ("equity", "breadth", "credit")


# ---------------------------------------------------------------- 数据采集
def _read_csv_series(path, col):
    df = pd.read_csv(path)
    dcol = "date" if "date" in df.columns else df.columns[0]
    df[dcol] = pd.to_datetime(df[dcol], errors="coerce")
    df = df.dropna(subset=[dcol]).drop_duplicates(dcol, keep="last").set_index(dcol)
    s = pd.to_numeric(df[col], errors="coerce").dropna()
    return s[~s.index.duplicated(keep="last")].sort_index()


def merge_cbond_frames(old: pd.DataFrame | None, new: pd.DataFrame) -> pd.DataFrame:
    """中债长表只增不减合并：旧有新无保留，同日同曲线新值覆盖。"""
    frames = [f for f in (old, new) if f is not None and len(f)]
    out = pd.concat(frames, ignore_index=True)
    out["date"] = pd.to_datetime(out["date"], errors="coerce")
    out = (out.dropna(subset=["date"])
              .drop_duplicates(["date", "曲线名称"], keep="last")
              .sort_values(["date", "曲线名称"]))
    return out


def _cbond_cache_fresh() -> bool:
    """原始表是否可复用：至少覆盖 HS300 最新交易日；否则即使文件很新也要重抓。"""
    if not CBOND_RAW.exists():
        return False
    age_h = (pd.Timestamp.now().timestamp() - CBOND_RAW.stat().st_mtime) / 3600
    if age_h < 1:
        return True
    try:
        last_raw = pd.to_datetime(pd.read_csv(CBOND_RAW, usecols=["date"])["date"]).max()
        last_hs = pd.to_datetime(pd.read_csv(DATA / "mood_hs300.csv", usecols=["date"])["date"]).max()
        if last_raw >= last_hs:
            return True
    except Exception:
        pass
    return age_h < 20


def fetch_cbond_raw(force: bool = False) -> pd.DataFrame:
    """中债收益率曲线长表（2015 起，按年抓，只增不减合并）。"""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    if not force and _cbond_cache_fresh():
        try:
            return pd.read_csv(CBOND_RAW, parse_dates=["date"])
        except Exception as e:  # noqa: BLE001
            log(f"  中债原始缓存不可读（{type(e).__name__}），重抓")
    import akshare as ak

    frames = []
    for y in range(2015, datetime.now().year + 1):
        end = f"{y}1231"
        if y == datetime.now().year:
            end = datetime.now().strftime("%Y%m%d")

        def _get(y=y, end=end):
            throttle()
            return ak.bond_china_yield(start_date=f"{y}0101", end_date=end)

        try:
            df = core.retry(_get, attempts=3, base=1.0, factor=2.0, max_sleep=6.0)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"中债 {y} 年抓取失败：{type(e).__name__}: {e}") from e
        if df is None or df.empty:
            log(f"  中债 {y} 年返回空，跳过")
            continue
        df = df.rename(columns={"日期": "date"})
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        frames.append(df.dropna(subset=["date"]))
        log(f"  中债 {y}: {len(df)} 行")
    if not frames:
        raise RuntimeError("中债全部年份返回空")
    new = pd.concat(frames, ignore_index=True)
    old = None
    if CBOND_RAW.exists():
        try:
            old = pd.read_csv(CBOND_RAW, parse_dates=["date"])
        except Exception as e:  # noqa: BLE001
            log(f"  中债旧缓存不可读，保留新抓：{type(e).__name__}")
    new = merge_cbond_frames(old, new)
    atomic_write_text(CBOND_RAW, new.to_csv(index=False))
    log(f"  中债合并：{len(new)} 行，{new.date.min().date()} ~ {new.date.max().date()}")
    return new


def _cbond_series(cb: pd.DataFrame, tenor: str, curve: str) -> pd.Series:
    sub = cb[cb["曲线名称"] == curve][["date", tenor]].dropna()
    s = pd.to_numeric(sub.set_index("date")[tenor], errors="coerce")
    return s[~s.index.duplicated(keep="last")].sort_index()


def fetch_shibor() -> pd.Series:
    import akshare as ak

    from workbench.core import throttle
    throttle(0.35)
    df = ak.interest_rate_interbank_em(
        market="上海银行同业拆借市场", symbol="Shibor人民币", indicator="3月")
    s = pd.to_numeric(df.set_index("报告日")["利率"], errors="coerce").dropna()
    s.index = pd.to_datetime(s.index)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    s.name = "shibor_3m"
    return s


def fetch_aaa_spread() -> pd.Series:
    cb = fetch_cbond_raw()
    aaa = _cbond_series(cb, "5年", "中债中短期票据收益率曲线(AAA)")
    gov = _cbond_series(cb, "5年", "中债国债收益率曲线")
    s = (aaa - gov).dropna()
    s.name = "aaa_spread"
    return s


def fetch_term_spread() -> pd.Series:
    cb = fetch_cbond_raw()
    t10 = _cbond_series(cb, "10年", "中债国债收益率曲线")
    t1 = _cbond_series(cb, "1年", "中债国债收益率曲线")
    s = (t10 - t1).dropna()
    s.name = "term_spread"
    return s


def ensure_sources(force: bool = False):
    """确保新增源序列在 data/mood_*.csv；失败直接抛，避免产出半面板。"""
    cb = fetch_cbond_raw(force=force)
    if cb.empty:
        raise RuntimeError("中债原始表为空")
    sh = get_or_fetch("shibor_3m", fetch_shibor, source="em interest_rate_interbank_em Shibor人民币 3月",
                      value_col="shibor_3m", max_age_hours=20)
    if sh is None or sh.empty:
        raise RuntimeError("SHIBOR 3M 不可用")
    aaa = get_or_fetch("aaa_spread", fetch_aaa_spread,
                       source="cbond 中债中短期票据AAA 5Y - 国债5Y",
                       value_col="aaa_spread", max_age_hours=0)
    if aaa is None or aaa.empty:
        raise RuntimeError("AAA 信用利差不可用")
    term = get_or_fetch("term_spread", fetch_term_spread,
                        source="cbond 国债10Y - 国债1Y",
                        value_col="term_spread", max_age_hours=0)
    if term is None or term.empty:
        raise RuntimeError("期限利差不可用")


# ---------------------------------------------------------------- 面板
def load_components() -> pd.DataFrame:
    hs = _read_csv_series(DATA / "mood_hs300.csv", "hs300")
    idx = hs.index
    out = pd.DataFrame(index=idx)
    out["hs300"] = hs
    out["hs300_dd"] = (hs / hs.rolling(252, min_periods=60).max() - 1.0) * 100
    ret = np.log(hs / hs.shift(1))
    out["rv20"] = ret.rolling(20, min_periods=20).std() * np.sqrt(252) * 100

    iv = _read_csv_series(DATA / "own_iv" / "50.csv", "iv")
    out["iv50"] = iv.reindex(idx).ffill(limit=2)

    breadth = _read_csv_series(DATA / "mood_breadth.csv", "pct_above_ma200")
    out["breadth"] = breadth.reindex(idx)

    lim = pd.read_csv(DATA / "mood_confirm_limits.csv")
    lim["date"] = pd.to_datetime(lim["date"])
    lim = lim.set_index("date")
    out["limit_down"] = (lim["n_limit_down"] / lim["n_valid"] * 100).reindex(idx)

    extra = _read_csv_series(DATA / "mood_breadth_extra.csv", "nh_nl")
    out["nh_nl"] = extra.reindex(idx)

    bn = _read_csv_series(DATA / "mood_below_net.csv", "below_net_ratio")
    out["below_net"] = bn.reindex(idx).ffill(limit=5)

    m = pd.read_csv(DATA / "mood_margin.csv")
    m["date"] = pd.to_datetime(m["date"])
    m = m.set_index("date")
    out["margin20"] = pd.to_numeric(m["mnt_chg20"], errors="coerce").reindex(idx).ffill(limit=1)

    out["aaa_spread"] = _read_csv_series(DATA / "mood_aaa_spread.csv", "aaa_spread").reindex(idx).ffill(limit=3)
    out["shibor3m"] = _read_csv_series(DATA / "mood_shibor_3m.csv", "shibor_3m").reindex(idx).ffill(limit=3)
    out["term_spread"] = _read_csv_series(DATA / "mood_term_spread.csv", "term_spread").reindex(idx).ffill(limit=3)
    out = out.loc[START:]
    return out


def zscore(s: pd.Series, win: int = WIN) -> pd.Series:
    m = s.rolling(win, min_periods=120).mean()
    sd = s.rolling(win, min_periods=120).std()
    return ((s - m) / sd).clip(-3, 3)


def compute_panel(raw: pd.DataFrame) -> pd.DataFrame:
    """raw -> z / 类别分 / level / fast / slow / state；纯函数，便于测试。"""
    z = pd.DataFrame({c["key"]: zscore(raw[c["key"]] * c["direction"]) for c in COMPONENTS})
    z = z.where(z.notna().sum(axis=1) >= MIN_COMPONENTS)
    panel = pd.DataFrame(index=z.index)
    panel["hs300"] = raw["hs300"]
    panel["dd"] = raw["hs300_dd"] / 100.0
    for c in COMPONENTS:
        panel[c["key"]] = z[c["key"]]
    for cat in CATEGORIES:
        cols = [c["key"] for c in COMPONENTS if c["category"] == cat]
        panel[cat] = z[cols].mean(axis=1)
    panel["level"] = panel[list(CATEGORIES)].mean(axis=1)
    panel["n_level"] = z.notna().sum(axis=1)
    panel["fast"] = (z.diff(10) > 0.5).sum(axis=1).where(z.diff(10).notna().sum(axis=1) >= MIN_COMPONENTS)
    panel["slow"] = (z.diff(60) > 0.5).sum(axis=1).where(z.diff(60).notna().sum(axis=1) >= MIN_COMPONENTS)
    panel["fast_cat"] = sum(
        (z[[c["key"] for c in COMPONENTS if c["category"] == cat]].diff(10) > 0.5).any(axis=1)
        for cat in CATEGORIES)
    panel["slow_cat"] = sum(
        (z[[c["key"] for c in COMPONENTS if c["category"] == cat]].diff(60) > 0.5).any(axis=1)
        for cat in CATEGORIES)
    panel["state"] = [
        state_of(lv, f, sl, dd) for lv, f, sl, dd in
        zip(panel["level"], panel["fast"], panel["slow"], panel["dd"])]
    return panel


def state_of(level, fast, slow, dd) -> str:
    if level is None or not np.isfinite(level):
        return "unknown"
    f = 0 if fast is None or not np.isfinite(fast) else int(fast)
    s = 0 if slow is None or not np.isfinite(slow) else int(slow)
    if level >= STATE_THRESHOLDS["capitulation_level"] and dd <= STATE_THRESHOLDS["capitulation_dd"]:
        return "capitulation"
    if (level >= STATE_THRESHOLDS["stress_level"] or f >= STATE_THRESHOLDS["stress_fast"]
            or s >= STATE_THRESHOLDS["stress_slow"]):
        return "stress"
    if (level >= STATE_THRESHOLDS["watch_level"] or f >= STATE_THRESHOLDS["watch_fast"]
            or s >= STATE_THRESHOLDS["watch_slow"]):
        return "watch"
    return "calm"


# ---------------------------------------------------------------- 输出
def _write_audit(panel: pd.DataFrame):
    s = panel["level"].dropna()
    start = s.index.min().strftime("%Y%m%d")
    end = s.index.max().strftime("%Y%m%d")
    cal = trade_dates(start, end)
    _, report = audit_daily_continuity(s, cal, max_gap=7, label="cn_stress",
                                       expected_start=start)
    report["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    report["source"] = "derived: 11-component A-share stress panel"
    atomic_write_text(AUDIT, json.dumps(report, ensure_ascii=False, indent=1))
    return report


def _component_rows(panel: pd.DataFrame, raw: pd.DataFrame) -> list[dict]:
    last = panel.index[-1]
    rows = []
    for c in COMPONENTS:
        key = c["key"]
        z = panel[key]
        value = raw[key].loc[last] if key in raw.columns and last in raw.index else None
        rows.append({
            "key": key, "name": c["name"], "category": c["category"], "unit": c["unit"],
            "value": None if value is None or pd.isna(value) else round(float(value), 3),
            "z": None if pd.isna(z.loc[last]) else round(float(z.loc[last]), 2),
            "dz10": None if pd.isna(z.diff(10).loc[last]) else round(float(z.diff(10).loc[last]), 2),
            "dz60": None if pd.isna(z.diff(60).loc[last]) else round(float(z.diff(60).loc[last]), 2),
            "flag_fast": bool(z.diff(10).loc[last] > 0.5) if pd.notna(z.diff(10).loc[last]) else False,
            "flag_slow": bool(z.diff(60).loc[last] > 0.5) if pd.notna(z.diff(60).loc[last]) else False,
        })
    return rows


def _history(panel: pd.DataFrame, max_points: int = 900) -> list[dict]:
    h = panel.dropna(subset=["level", "fast", "slow"])
    step = max(1, len(h) // max_points)
    sub = h.iloc[::step]
    if len(sub) == 0 or sub.index[-1] != h.index[-1]:
        sub = pd.concat([sub, h.iloc[[-1]]])
    return [{
        "date": d.strftime("%Y-%m-%d"),
        "level": round(float(row["level"]), 3),
        "fast": int(row["fast"]),
        "slow": int(row["slow"]),
        "hs300": round(float(row["hs300"]), 1),
        "state": row["state"],
    } for d, row in sub.iterrows()]


def _events(panel: pd.DataFrame, max_events: int = 30) -> list[dict]:
    fast = panel["fast"] >= STATE_THRESHOLDS["stress_fast"]
    slow = panel["slow"] >= STATE_THRESHOLDS["stress_slow"]
    stress = (panel["level"] >= STATE_THRESHOLDS["stress_level"]) & (panel["dd"] <= -0.10)
    raw = []
    for d in panel.index[fast.fillna(False) | slow.fillna(False) | stress.fillna(False)]:
        kinds = []
        if bool(fast.loc[d]):
            kinds.append("fast")
        if bool(slow.loc[d]):
            kinds.append("slow")
        if bool(stress.loc[d]):
            kinds.append("level")
        raw.append((d, "+".join(kinds)))
    keep = []
    for d, kind in raw:
        pos = panel.index.get_loc(d)
        if not keep or pos - panel.index.get_loc(keep[-1][0]) > 20:
            keep.append((d, kind))
    return [{
        "date": d.strftime("%Y-%m-%d"), "type": kind,
        "level": round(float(panel["level"].loc[d]), 2),
        "fast": int(panel["fast"].loc[d]) if pd.notna(panel["fast"].loc[d]) else None,
        "slow": int(panel["slow"].loc[d]) if pd.notna(panel["slow"].loc[d]) else None,
        "hs300": round(float(panel["hs300"].loc[d]), 1),
    } for d, kind in keep[-max_events:]]


def _payload(panel: pd.DataFrame, raw: pd.DataFrame) -> dict:
    last = panel.index[-1]
    row = panel.loc[last]
    return {
        "schema_version": 1,
        "meta": {
            "data_date": last.strftime("%Y-%m-%d"),
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "start": panel.index.min().strftime("%Y-%m-%d"),
            "n_dates": int(len(panel)),
            "n_components": len(COMPONENTS),
            "method": "11 项 A 股压力分项；504 日 z（winsor ±3）；fast=Δz10>0.5 计数；"
                      "slow=Δz60>0.5 计数；level=权益/宽度杠杆/信用利率三类 z 等权。",
            "source": "HS300/宽度/两融/破净/50ETFIV + SHIBOR 3M + 中债 AAA-国债 / 10Y-1Y",
            "thresholds": STATE_THRESHOLDS,
            "state": row["state"],
            "note": "压力状态/确认层，不是抄底信号；15/16 不可直接移植。",
        },
        "latest": {
            "date": last.strftime("%Y-%m-%d"),
            "state": row["state"],
            "level": round(float(row["level"]), 3),
            "fast": int(row["fast"]) if pd.notna(row["fast"]) else None,
            "slow": int(row["slow"]) if pd.notna(row["slow"]) else None,
            "fast_cat": int(row["fast_cat"]) if pd.notna(row["fast_cat"]) else None,
            "slow_cat": int(row["slow_cat"]) if pd.notna(row["slow_cat"]) else None,
            "hs300": round(float(row["hs300"]), 1),
            "dd": round(float(row["dd"]), 4),
            "equity": round(float(row["equity"]), 2),
            "breadth": round(float(row["breadth"]), 2),
            "credit": round(float(row["credit"]), 2),
        },
        "components": _component_rows(panel, raw),
        "history": _history(panel),
        "events": _events(panel),
    }


def main():
    if "--force" in sys.argv:
        core.FORCE_REFRESH = True
    log("=" * 64)
    log("A 股压力面板：SHIBOR / 信用利差 / 11 项广度")
    ensure_sources(force="--force" in sys.argv)
    raw = load_components()
    panel = compute_panel(raw)
    panel = panel.dropna(subset=["level", "fast", "slow"])
    if panel.empty:
        raise RuntimeError("压力面板为空")
    out = panel.reset_index().rename(columns={"index": "date"})
    out["date"] = pd.to_datetime(out["date"]).dt.strftime("%Y-%m-%d")
    # 只保留页面/校验需要的列；z 明细在 json 里
    cols = ["date", "hs300", "dd", "level", "equity", "breadth", "credit",
            "fast", "slow", "fast_cat", "slow_cat", "n_level", "state"]
    atomic_write_text(OUT, out[cols].to_csv(index=False))
    report = _write_audit(panel)
    payload = _payload(panel, raw)
    n_json, _ = write_json_js("cn_stress", payload, "CN_STRESS")
    stamp_manifest("cn_stress", source="derived: 11-component A-share stress panel",
                   collector="workbench.pipeline.build_cn_stress.main", freq="D",
                   start=panel.index.min().strftime("%Y-%m-%d"))
    log(f"  写出 {OUT.name} / cn_stress.json（{n_json} 字符）/ {AUDIT.name}")
    log(f"  最新 {payload['latest']['date']}：{payload['latest']['state']} "
        f"level={payload['latest']['level']} fast={payload['latest']['fast']} "
        f"slow={payload['latest']['slow']} dd={payload['latest']['dd']:.1%}")
    log(f"  连续性：{report['n_present']}/{report['n_calendar']}，"
        f"插值 {len(report['interpolated'])}，硬缺口 {len(report['hard_gaps'])}")


if __name__ == "__main__":
    main()
