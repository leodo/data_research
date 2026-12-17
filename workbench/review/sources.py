# -*- coding: utf-8 -*-
"""统一取数层：CSV / JSON 序列 / 归档报告 / 期指逐合约 / 期权 EOD。

只读已落盘产物，**不发任何网络请求、不写任何源缓存**。
所有返回的数值序列都在 `as_of` 处截断，章节拿不到未来数据。
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.review import analytics as A
from workbench.review.contract import SeriesSpec

RAW_FILES = (
    "mood_data", "index_data", "confirm_data", "cn_stress", "futures_data",
    "own_iv", "vix_panel", "efficacy_audit", "odds_audit", "research_cards",
    "daily_report", "option_chain", "home_summary", "fear_greed_qvix_market",
    "v5_factor_deep", "v5_triggers",
)

SPOT_FILES = {
    "IC": "index_px/sh000905.csv",
    "IM": "index_px/sh000852.csv",
    "IF": "mood_hs300.csv",
}
SPOT_COLUMNS = {"IC": "close", "IM": "close", "IF": "hs300"}

CFFEX_UNDERLYINGS = ("000016", "000300", "000852")


# ---------------------------------------------------------------- JSON 产物
def load_raw(data_dir: Path = DATA) -> dict:
    out = {}
    for name in RAW_FILES:
        p = Path(data_dir) / f"{name}.json"
        if not p.exists():
            out[name] = None
            continue
        try:
            out[name] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            out[name] = None
            out[f"_error_{name}"] = f"{type(e).__name__}: {e}"
    return out


def load_reports(data_dir: Path = DATA) -> dict[str, dict]:
    """每日报告归档（只增不减）；key 为 YYYY-MM-DD。"""
    out: dict[str, dict] = {}
    d = Path(data_dir) / "daily_reports"
    if not d.exists():
        return out
    for p in sorted(d.glob("20*.json")):
        try:
            out[p.stem] = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            core.log(f"[review] 跳过不可读归档 {p.name}：{type(e).__name__}: {e}")
            continue
    return out


# ---------------------------------------------------------------- 数值序列
def _load_csv_series(spec: SeriesSpec, data_dir: Path) -> pd.Series:
    p = Path(data_dir) / spec.file
    if not p.exists():
        return pd.Series(dtype=float, name=spec.key)
    try:
        s = core.read_series(p, value_col=spec.field)
    except (OSError, ValueError, KeyError):
        return pd.Series(dtype=float, name=spec.key)
    return A.as_float_series(s).rename(spec.key)


def _load_own_iv_series(spec: SeriesSpec, data_dir: Path) -> pd.Series:
    p = Path(data_dir) / "own_iv.json"
    if not p.exists():
        return pd.Series(dtype=float, name=spec.key)
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        rows = (obj.get("series") or {}).get(spec.field) or []
        df = pd.DataFrame(rows)
        if df.empty or "iv" not in df:
            return pd.Series(dtype=float, name=spec.key)
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        s = pd.to_numeric(df.set_index("date")["iv"], errors="coerce")
        return A.as_float_series(s).rename(spec.key)
    except (OSError, ValueError, KeyError):
        return pd.Series(dtype=float, name=spec.key)


def load_frame(specs: tuple[SeriesSpec, ...], as_of, data_dir: Path = DATA):
    """返回 (frame, lineage, missing)。

    fresh 用「落后几个**交易观测点**」判定：以所有序列日期的并集近似交易日历，
    数出该序列最后观测之后还有多少个观测点（不是自然日、不是官方交易日历，
    混合日频/周频/月频时是近似值，故 lineage 额外标 lag_obs 供人工核对）。
    """
    cols, missing = {}, []
    for spec in specs:
        s = (_load_own_iv_series(spec, data_dir) if spec.kind == "own_iv"
             else _load_csv_series(spec, data_dir))
        s = A.truncate(s, as_of)
        if s.empty:
            missing.append(spec.key)
            continue
        cols[spec.key] = s
    frame = pd.DataFrame(cols).sort_index() if cols else pd.DataFrame()
    dates = frame.index
    lineage = []
    for spec in specs:
        s = cols.get(spec.key)
        if s is None or s.empty:
            lineage.append({"key": spec.key, "name": spec.name, "file": spec.file,
                            "field": spec.field, "as_of": None, "n": 0,
                            "lag_days": spec.lag_days, "unit": spec.unit,
                            "group": spec.group, "stance": spec.stance,
                            "odds": spec.odds, "evidence": spec.evidence,
                            "note": spec.note, "fresh": False, "missing": True})
            continue
        series_last = s.index[-1]
        n_after = int(((dates > series_last) & (dates <= pd.Timestamp(as_of))).sum()) if len(dates) else 0
        lineage.append({
            "key": spec.key, "name": spec.name,
            "file": spec.file, "field": spec.field,
            "as_of": series_last.date().isoformat(), "n": int(len(s)),
            "lag_days": spec.lag_days, "unit": spec.unit, "group": spec.group,
            "stance": spec.stance, "odds": spec.odds, "evidence": spec.evidence,
            "note": spec.note,
            "fresh": n_after <= spec.lag_days, "lag_obs": n_after, "missing": False,
        })
    return frame, lineage, missing


def load_turning(raw: dict, as_of) -> pd.DataFrame:
    """复用日报的 build_frame，避免同一份 turning_panel 两套解析逻辑。"""
    m = raw.get("mood_data")
    if not isinstance(m, dict) or "turning_panel" not in m:
        return pd.DataFrame()
    try:
        from workbench.pipeline.build_daily_report import build_frame
        t = build_frame(m)
        return t.loc[t.index <= pd.Timestamp(as_of)]
    except (ImportError, KeyError, ValueError, TypeError) as e:
        core.log(f"[review] turning_panel 解析失败，概率台账降级：{type(e).__name__}: {e}")
        return pd.DataFrame()


# ---------------------------------------------------------------- ETF 份额（16 只宽表 / 季末锚点）
def load_etf_share(as_of, data_dir: Path = DATA) -> dict:
    """只读已落盘的份额宽表、季末锚点与审计；一律在 as_of 截断。

    这里不做任何网络请求，也不重算份额：季末口径与日频口径分表返回，
    由章节自行标注，禁止跨源相除。
    """
    root = Path(data_dir)
    out: dict = {"wide": pd.DataFrame(), "quarter": pd.DataFrame(),
                 "audit": {}, "anchors": []}

    def _csv(name: str) -> pd.DataFrame:
        p = root / name
        if not p.exists():
            return pd.DataFrame()
        try:
            d = pd.read_csv(p, dtype={"date": str, "code": str})
            d["date"] = pd.to_datetime(d["date"], errors="coerce")
            return d.dropna(subset=["date"]).set_index("date").sort_index()
        except (OSError, ValueError, KeyError):
            return pd.DataFrame()

    wide = _csv("etf_share_wide.csv")
    if not wide.empty:
        out["wide"] = wide.loc[wide.index <= pd.Timestamp(as_of)]
    q = _csv("etf_share_quarterly.csv")
    if not q.empty:
        out["quarter"] = q.loc[q.index <= pd.Timestamp(as_of)]
    ap = root / "etf_share_audit.json"
    if ap.exists():
        try:
            out["audit"] = json.loads(ap.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            core.log(f"[review] ETF 份额审计不可读：{type(e).__name__}: {e}")
    anchor = root / "etf_share_anchor.csv"       # 人工录入的季报持有人锚点，可缺省
    if anchor.exists():
        try:
            d = pd.read_csv(anchor, dtype={"date": str, "code": str})
            d["date"] = pd.to_datetime(d["date"], errors="coerce")
            out["anchors"] = [dict(code=str(r["code"]), date=str(r["date"])[:10],
                                   holder_yi=float(r["holder_yi"]), source=str(r.get("source") or ""))
                              for _, r in d.dropna(subset=["date"]).iterrows()
                              if pd.Timestamp(r["date"]) <= pd.Timestamp(as_of)]
        except (OSError, ValueError, KeyError) as e:
            core.log(f"[review] ETF 季报锚点不可读：{type(e).__name__}: {e}")
    return out


# ---------------------------------------------------------------- 期指逐合约
def load_basis_quotes(as_of, lookback: int = 70, data_dir: Path = DATA) -> pd.DataFrame:
    """从已落盘的逐日逐合约 quote.csv 构造基差期限结构原料。

    basis_bp = (期货收盘/现货收盘 − 1)×10000；年化用「到期月第三个周五」的剩余自然日。
    IF 有现货映射；IC/IM 的 index_px 可能滞后，IH 全期无现货映射。
    凡是取不到「不晚于当日且 5 天内」现货的合约，basis_bp 直接留 NaN，
    由 sections/basis.py 改用同日跨期年化价差，不做假对齐、不留伪基差。
    """
    root = Path(data_dir) / "futures_holdings" / "cache"
    if not root.exists():
        return pd.DataFrame()
    files = sorted(p for p in root.glob("*/quote.csv") if p.stem == "quote")
    files = [p for p in files if p.parent.name <= pd.Timestamp(as_of).strftime("%Y%m%d")][-lookback:]
    frames = []
    for p in files:
        try:
            d = pd.read_csv(p)
            if "contract" not in d:
                core.log(f"[review] 期指 quote 缺 contract 列：{p}")
                continue
            frames.append(d)
        except (OSError, ValueError) as e:
            core.log(f"[review] 跳过不可读期指 quote {p.name}：{type(e).__name__}: {e}")
            continue
    if not frames:
        return pd.DataFrame()
    q = pd.concat(frames, ignore_index=True)
    q["date"] = pd.to_datetime(q["date"], errors="coerce")
    q = q.dropna(subset=["date"])
    q = q.loc[q["date"] <= pd.Timestamp(as_of)]
    if q.empty:
        return pd.DataFrame()

    spots = {}
    for prod, rel in SPOT_FILES.items():
        p = Path(data_dir) / rel
        if not p.exists():
            continue
        try:
            d = pd.read_csv(p)
            d["date"] = pd.to_datetime(d["date"], errors="coerce")
            spots[prod] = d.set_index("date")[SPOT_COLUMNS[prod]].astype(float).dropna()
        except (OSError, ValueError, KeyError) as e:
            core.log(f"[review] 现货 {rel} 不可用，{prod} 走跨期降级：{type(e).__name__}: {e}")
            continue

    # merge_asof：按「不晚于当日的最近现货收盘」对齐，且最多容忍 5 个自然日。
    # 超过容忍度宁可留空让 basis 走跨期口径，也绝不用旧现货硬套今日期货造出假基差。
    if spots:
        long = (pd.DataFrame(spots).sort_index().stack().rename("spot")
                .reset_index().rename(columns={"level_0": "date", "level_1": "product"}))
        long = long[["date", "product", "spot"]].dropna(subset=["spot"]).sort_values("date")
        q = pd.merge_asof(q.sort_values("date"), long, on="date", by="product",
                          direction="backward", tolerance=pd.Timedelta("5D"))
    else:
        q["spot"] = float("nan")
    q["basis_bp"] = (pd.to_numeric(q["close"], errors="coerce") / q["spot"] - 1.0) * 10000
    on = pd.Timestamp(as_of).date()
    q["days"] = [A.days_to_expiry(str(c), d.date())
                 for c, d in zip(q["contract"], q["date"])]
    q["annual_bp"] = [A.annualize_basis(b, dd) if pd.notna(b) else None
                      for b, dd in zip(q["basis_bp"], q["days"])]
    return q


# ---------------------------------------------------------------- 期权 EOD
def load_eod_pcr(as_of, data_dir: Path = DATA) -> list[dict]:
    """逐合约 EOD 的成交 PCR / 持仓 PCR（仅 3 个股指期权标的）。

    边界：目录只有 2026-11-30 起的文件，历史不可回填；由调用方标样本不足。
    """
    root = Path(data_dir) / "option_chain" / "cache" / "eod"
    if not root.exists():
        return []
    out = []
    for p in sorted(root.glob("20*.json")):
        if p.stem > str(as_of)[:10]:
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            rows = d.get("rows") or []
            for u in CFFEX_UNDERLYINGS:
                sub = [r for r in rows if r.get("underlying") == u and r.get("src") == "cffex"]
                if not sub:
                    continue
                vol_c = sum(float(r.get("volume") or 0) for r in sub if r.get("cp") == "C")
                vol_p = sum(float(r.get("volume") or 0) for r in sub if r.get("cp") == "P")
                oi_c = sum(float(r.get("oi") or 0) for r in sub if r.get("cp") == "C")
                oi_p = sum(float(r.get("oi") or 0) for r in sub if r.get("cp") == "P")
                out.append({
                    "date": p.stem, "underlying": u, "n_contracts": len(sub),
                    "volume_pcr": A.fnum(vol_p / vol_c, 3) if vol_c else None,
                    "oi_pcr": A.fnum(oi_p / oi_c, 3) if oi_c else None,
                    "vol_c": A.fnum(vol_c, 0), "vol_p": A.fnum(vol_p, 0),
                    "oi_c": A.fnum(oi_c, 0), "oi_p": A.fnum(oi_p, 0),
                })
        except (OSError, ValueError, TypeError) as e:
            core.log(f"[review] 跳过不可读期权 EOD {p.name}：{type(e).__name__}: {e}")
            continue
    return out
