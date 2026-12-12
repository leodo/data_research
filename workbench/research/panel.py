# -*- coding: utf-8 -*-
"""研究层面板：原生取数 -> as_of 截断 -> 日历对齐（显式 ffill）-> PIT 变换 -> 稳定 hash。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §5。三条纪律：

1. 取数只读 ``data/``，零网络；路径统一走 ``workbench.paths.DATA`` 或显式 ``data_dir``；
2. 对齐只做 ``ffill(limit)``，并用 ``filled`` 掩码标出"填出来的值"，不把重复值当独立观测；
3. 所有变换都是 trailing/expanding，``as_of`` 之后的数据不可见。

本模块不做显著性判定；那是 tests/ 与 power.py 的事。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from workbench import core
from workbench.factor_utils import make_transforms
from workbench.paths import DATA
from workbench.research.registry import BY_KEY, SeriesSpec, resolve

# 原生频率 -> 默认 ffill 上限（交易日）；月频 25 日覆盖一个自然月。
DEFAULT_FFILL = {"D": 1, "W": 6, "M": 25}


def _clean(s, name: str) -> pd.Series:
    s = pd.to_numeric(pd.Series(s), errors="coerce").dropna().astype(float)
    s.index = pd.to_datetime(s.index, errors="coerce")
    s = s[~s.index.isna()]
    s = s[~s.index.duplicated(keep="last")].sort_index()
    s.name = name
    return s


def _empty(spec: SeriesSpec) -> pd.Series:
    return pd.Series(dtype=float, name=spec.key)


def _load_csv(spec: SeriesSpec, data_dir: Path) -> pd.Series:
    p = Path(data_dir) / spec.file
    if not p.exists():
        return _empty(spec)
    try:
        return _clean(core.read_series(p, value_col=spec.field), spec.key)
    except (OSError, ValueError, KeyError):
        return _empty(spec)


def _load_own_iv(spec: SeriesSpec, data_dir: Path) -> pd.Series:
    p = Path(data_dir) / "own_iv.json"
    if not p.exists():
        return _empty(spec)
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        rows = (obj.get("series") or {}).get(spec.field) or []
        df = pd.DataFrame(rows)
        if df.empty or "iv" not in df:
            return _empty(spec)
        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        return _clean(df.set_index("date")["iv"], spec.key)
    except (OSError, ValueError, KeyError):
        return _empty(spec)


def _load_mood_json(spec: SeriesSpec, data_dir: Path) -> pd.Series:
    p = Path(data_dir) / "mood_data.json"
    if not p.exists():
        return _empty(spec)
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
        if spec.field == "composite":
            hist = (obj.get("composite") or {}).get("history") or []
            value_key = "score"
        else:
            section, key = spec.field.split(".", 1)
            hist = ((obj.get(section) or {}).get(key) or {}).get("history") or []
            value_key = "value"
        rows = [(x.get("date"), x.get(value_key)) for x in hist
                if isinstance(x, dict) and x.get("date") is not None]
        ser = pd.Series({d: v for d, v in rows if v is not None}, dtype=float)
        return _clean(ser, spec.key)
    except (OSError, ValueError, KeyError, TypeError):
        return _empty(spec)


# ---------------- 发布滞后截断（publish_lag）----------------
# M4 PIT 审计（2026-12-12）实测：panel.load_series 此前只有 as_of 上界截断、
# 不强制执行声明的发布滞后，lag>0 且数据写入发生在数据日当天的序列构成前视。
# 用户批准（2026-12-12）后仅对 bond10/shibor_3m/fund_position 三条设
# registry.publish_lag，这里按交易日历回退后再截断；其余 68 条 publish_lag=0，
# 行为与改动前完全一致。

_CAL_TAGS: list[str] | None = None


def _trade_calendar_tags() -> list[str]:
    """缓存交易日历（YYYYMMDD 字符串）；无缓存/读失败返回空表（退化为自然日截断）。"""
    global _CAL_TAGS
    if _CAL_TAGS is None:
        p = Path(DATA) / "_trade_calendar.csv"
        try:
            _CAL_TAGS = sorted(
                pd.read_csv(p)["trade_date"].astype(str).str.strip().tolist())
        except Exception:                                # noqa: BLE001
            _CAL_TAGS = []
    return _CAL_TAGS


def _publish_cutoff(as_of_ts: pd.Timestamp, lag: int) -> pd.Timestamp:
    """as_of 回退 lag 个交易日得截断日；无日历时退化为 lag 个自然日。"""
    if lag <= 0:
        return as_of_ts
    cal = _trade_calendar_tags()
    if cal:
        as_tag = as_of_ts.strftime("%Y%m%d")
        prior = [d for d in cal if d <= as_tag]
        if prior:
            i = max(0, len(prior) - 1 - lag)
            return pd.Timestamp(prior[i])
    return as_of_ts - pd.Timedelta(days=lag)


def load_series(spec: SeriesSpec, data_dir=DATA, as_of=None) -> pd.Series:
    """按 SeriesSpec 读一条原生序列；缺失返回空 Series，不抛异常。

    as_of 截断两段：先按 ``spec.publish_lag`` 回退交易日（仅 publish_lag>0 的
    序列受影响，见上），再按 as_of 上界截断。publish_lag=0 时与旧行为逐位一致。
    """
    root = Path(data_dir)
    if spec.kind == "own_iv":
        s = _load_own_iv(spec, root)
    elif spec.kind == "mood_json":
        s = _load_mood_json(spec, root)
    else:
        s = _load_csv(spec, root)
    if s.empty:
        return s
    if as_of is not None:
        cutoff = _publish_cutoff(
            pd.Timestamp(as_of), int(getattr(spec, "publish_lag", 0) or 0))
        s = s.loc[s.index <= cutoff]
    return s


@dataclass
class Panel:
    """date × canonical key 的研究面板。frame 是当前状态（原生或已对齐）。"""

    frame: pd.DataFrame
    as_of: pd.Timestamp
    specs: tuple[SeriesSpec, ...] = ()
    filled: pd.DataFrame | None = None
    missing: tuple[str, ...] = ()
    meta: dict = field(default_factory=dict)

    # ---------------------------------------------------------------- 取数
    @classmethod
    def load(cls, keys, as_of, data_dir=DATA) -> "Panel":
        as_of_ts = pd.Timestamp(as_of)
        resolved, seen = [], set()
        for k in keys:
            spec = resolve(k)
            if spec.key not in seen:
                seen.add(spec.key)
                resolved.append(spec)
        cols, missing = {}, []
        for spec in resolved:
            s = load_series(spec, data_dir, as_of=as_of_ts)
            if s.empty:
                missing.append(spec.key)
                continue
            cols[spec.key] = s
        frame = pd.DataFrame(cols).sort_index() if cols else pd.DataFrame()
        if len(frame):
            frame.index.name = "date"
        return cls(frame=frame, as_of=as_of_ts, specs=tuple(resolved),
                   missing=tuple(missing),
                   meta={"data_dir": str(data_dir), "n_keys": len(resolved)})

    # ---------------------------------------------------------------- 对齐
    def align(self, calendar, ffill_limit=None) -> "Panel":
        """把原生序列对齐到 calendar；ffill_limit 可为 int / dict / None（按 freq 默认）。"""
        cal = pd.DatetimeIndex(pd.to_datetime(calendar)).sort_values().unique()
        if self.frame.empty:
            return Panel(pd.DataFrame(index=cal), self.as_of, self.specs,
                         filled=pd.DataFrame(index=cal), missing=self.missing,
                         meta={**self.meta, "aligned": True})
        if isinstance(ffill_limit, dict):
            limits = dict(ffill_limit)
        elif ffill_limit is None:
            limits = {s.key: DEFAULT_FFILL.get(s.freq, 1) for s in self.specs}
        else:
            limits = {s.key: int(ffill_limit) for s in self.specs}
        aligned, filled = {}, {}
        for col in self.frame.columns:
            raw = self.frame[col].reindex(cal)
            lim = limits.get(col)
            if lim is None:
                a = raw.ffill()
            elif int(lim) <= 0:
                a = raw.copy()          # 0 = 不填；pandas 的 ffill(limit=0) 会抛错
            else:
                a = raw.ffill(limit=int(lim))
            aligned[col] = a
            filled[col] = a.notna() & raw.isna()
        return Panel(pd.DataFrame(aligned, index=cal), self.as_of, self.specs,
                     filled=pd.DataFrame(filled, index=cal), missing=self.missing,
                     meta={**self.meta, "aligned": True, "calendar": str(cal[-1].date()) if len(cal) else None})

    # ---------------------------------------------------------------- 变换
    def pct_exp(self, min_periods: int = 20) -> pd.DataFrame:
        """全历史 expanding 分位（0-100），与生产 core.pct_rank 同口径。"""
        if self.frame.empty:
            return pd.DataFrame(index=self.frame.index)
        return self.frame.apply(
            lambda s: s.expanding(min_periods=min_periods).rank(pct=True) * 100.0)

    def transform(self, name: str, min_periods: int = 20) -> pd.DataFrame:
        """返回某一种 PIT 变换的宽表；name 见 factor_utils.TRANSFORM_KEYS。"""
        if name == "pct_exp":
            return self.pct_exp(min_periods=min_periods)
        pct = self.pct_exp(min_periods=min_periods)
        out = {}
        for col in self.frame.columns:
            raw = self.frame[col]
            if raw.notna().sum() < max(30, min_periods):
                continue
            try:
                tr = make_transforms(raw, pct[col])
            except (ValueError, TypeError, KeyError) as e:
                core.log(f"[research] 变换失败 {col}/{name}：{type(e).__name__}: {e}")
                continue
            if name in tr and tr[name].notna().any():
                out[col] = tr[name]
        return pd.DataFrame(out) if out else pd.DataFrame(index=self.frame.index)

    # ---------------------------------------------------------------- 指纹
    def hash(self) -> str:
        """稳定 sha1：key / freq / lag / 日期 / 6 位小数值；NaN 跳过。"""
        h = hashlib.sha1()
        h.update(f"as_of={self.as_of.date()}|rows={len(self.frame)}|"
                 f"cols={len(self.frame.columns)}|aligned={bool(self.meta.get('aligned'))}".encode())
        for col in sorted(self.frame.columns):
            spec = BY_KEY.get(col)
            freq = spec.freq if spec else "?"
            lag = spec.lag if spec else -1
            h.update(f"|col={col}|freq={freq}|lag={lag}".encode())
            s = self.frame[col]
            for ts, v in s.items():
                if pd.isna(v):
                    continue
                h.update(f"|{pd.Timestamp(ts).date()}|{float(v):.6f}".encode())
        return h.hexdigest()

    # ---------------------------------------------------------------- 展示
    def describe(self) -> dict:
        if self.frame.empty:
            return {"as_of": self.as_of.date().isoformat(), "rows": 0, "cols": 0,
                    "missing": list(self.missing), "hash": self.hash()}
        return {
            "as_of": self.as_of.date().isoformat(),
            "rows": int(len(self.frame)), "cols": int(len(self.frame.columns)),
            "start": self.frame.index[0].date().isoformat(),
            "end": self.frame.index[-1].date().isoformat(),
            "missing": list(self.missing),
            "filled_cells": int(self.filled.to_numpy().sum()) if self.filled is not None else 0,
            "hash": self.hash(),
        }

    def column(self, key: str) -> pd.Series:
        return self.frame[resolve(key).key].dropna()
