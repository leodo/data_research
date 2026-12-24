# -*- coding: utf-8 -*-
"""V3/P8 发布滞后敏感性：registry 声明滞后下的三轨 Spearman IC 衰减表。

动机见 docs/research/RESEARCH_PLAN_V3.md §P8：区分「指标无效」与「指标发布
太晚、收盘信号已过期」。registry 已声明 lag（采集侧）与 publish_lag（面板侧
强制截断，M4 PIT 审计 2026-12-12 后仅 bond10/shibor_3m/fund_position 三条），
本模块对全部 lag>0 或 publish_lag>0 的序列在 h∈{20,60} 上重算三轨 IC：

* lag=0：现状口径——panel.load_series(as_of=收盘末日) 的原样对齐结果
  （publish_lag>0 的三条已含面板截断，即当前研究层实际使用的口径）；
* lag=声明值：对齐后序列整体平移 spec.lag 个交易日（as_of 日取 lag 日前的
  信号值）；
* lag=声明值+1：再多吃一天发布延迟的敏感性轨。

对齐与加载复用 workbench.research.panel（Panel.load + align 到 hs300 收盘
日历，按 freq 默认 ffill 上限）；IC 复用 factor_utils.spearman（min_n=30，
与常驻审计/方向性扫描同口径）；未来收益 = close.shift(-h)/close - 1，与
workbench.research.tests.ic.l1_parity 同一定义。不造第二套对齐逻辑。

衰减率 = (IC_lag0 − IC_lag声明) / IC_lag0；|IC_lag0| < NEAR_ZERO_IC 时标
n/a 不做除法（近零分母无意义）。衰减 > DECAY_FLAG 的序列标「收盘口径高估」
候选注记。纯描述层：无族 BH、无显著性判定。

零网络、只读 data/、可重复执行同 hash 结果。
运行：python -m workbench.research.lag_sensitivity
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from workbench.factor_utils import spearman
from workbench.paths import DATA
from workbench.research import panel as P
from workbench.research.registry import SPECS, SeriesSpec

# 预登记常量（RESEARCH_PLAN_V3.md §P8 锁死）：horizon、近零分母阈值、衰减标记线。
HORIZONS: tuple[int, ...] = (20, 60)
NEAR_ZERO_IC: float = 0.02   # |IC_lag0| 低于此值 → 衰减率 n/a（近零分母）
DECAY_FLAG: float = 0.30     # 衰减率 > 此值 → 「收盘口径高估」候选注记

MATRIX = Path(DATA) / "factor_matrix.csv"
OUT_DIR = Path(DATA) / "research" / "lag_sensitivity"


def target_specs() -> list[SeriesSpec]:
    """registry 全部 lag>0 或 publish_lag>0 的序列（按 SPECS 声明顺序）。"""
    return [s for s in SPECS if s.lag > 0 or s.publish_lag > 0]


def load_close(matrix_path: Path = MATRIX) -> pd.Series:
    """hs300 收盘价序列（与 directional_run._load_matrix 同口径）。"""
    df = pd.read_csv(matrix_path, parse_dates=["date"]).set_index("date").sort_index()
    close = df["hs300"].astype(float)
    return close[close.notna() & (close > 0)]


def aligned_frame(specs: list[SeriesSpec], close: pd.Series) -> tuple[pd.DataFrame, tuple[str, ...]]:
    """现状口径对齐：Panel.load(as_of=收盘末日) + align 到收盘日历。

    publish_lag>0 的序列在 load_series 内已按交易日历回退截断（当前研究层
    实际口径）；align 按 freq 默认 ffill 上限补到日频日历。
    """
    as_of = close.index.max()
    panel = P.Panel.load([s.key for s in specs], as_of=as_of)
    aligned = panel.align(close.index)
    return aligned.frame, tuple(panel.missing)


def shift_track(signal: pd.Series, k: int) -> pd.Series:
    """序列整体平移 k 个交易日：as_of 日取 k 日前的信号值（k<=0 恒等）。"""
    if k <= 0:
        return signal
    return signal.shift(k)


def track_ic(signal: pd.Series, close: pd.Series, h: int) -> dict:
    """单轨单 horizon 的 Spearman IC：signal[t] vs close[t+h]/close[t]-1。"""
    fwd = close.shift(-h) / close - 1.0
    both = pd.concat([signal.rename("s"), fwd.rename("f")], axis=1).dropna()
    ic = spearman(both["s"].to_numpy(float), both["f"].to_numpy(float))
    return {"n": int(len(both)),
            "ic": None if not np.isfinite(ic) else round(float(ic), 4)}


def decay_rate(ic0: float | None, ik: float | None) -> float | None:
    """衰减率 = (IC_lag0 − IC_lag声明) / IC_lag0；近零分母返回 None（n/a）。"""
    if ic0 is None or ik is None:
        return None
    if abs(ic0) < NEAR_ZERO_IC:
        return None
    return round((ic0 - ik) / ic0, 4)


@dataclass
class LagSensitivityRow:
    key: str
    name: str
    freq: str
    lag: int
    publish_lag: int
    file: str
    field: str
    status: str                      # ok | missing | empty
    tracks: dict                      # {lag0|lag_declared|lag_plus1: {h: {n, ic}}}
    decay: dict                       # {h: decay_rate|None}
    flag: bool                        # 任一 horizon 衰减 > DECAY_FLAG
    note: str = ""


def _fmt_ic(v) -> str:
    return "n/a" if v is None else f"{v:+.4f}"


def run(*, write: bool = True) -> dict:
    close = load_close()
    specs = target_specs()
    frame, missing = aligned_frame(specs, close)
    rows: list[LagSensitivityRow] = []
    for s in specs:
        row = LagSensitivityRow(key=s.key, name=s.name, freq=s.freq, lag=s.lag,
                                publish_lag=s.publish_lag, file=s.file,
                                field=s.field, status="ok", tracks={},
                                decay={}, flag=False)
        if s.key in missing:
            row.status = "missing"
            row.note = "load_series 返回空（文件缺失或全空）"
            rows.append(row)
            continue
        sig = frame[s.key]
        if sig.notna().sum() == 0:
            row.status = "empty"
            rows.append(row)
            continue
        decays = {}
        for h in HORIZONS:
            t0 = track_ic(sig, close, h)
            td = track_ic(shift_track(sig, s.lag), close, h)
            tp = track_ic(shift_track(sig, s.lag + 1), close, h)
            row.tracks.setdefault("lag0", {})[str(h)] = t0
            row.tracks.setdefault("lag_declared", {})[str(h)] = td
            row.tracks.setdefault("lag_plus1", {})[str(h)] = tp
            d = decay_rate(t0["ic"], td["ic"])
            decays[h] = d
            if d is not None and d > DECAY_FLAG:
                row.flag = True
        row.decay = decays
        rows.append(row)

    payload = {
        "_schema": 1,
        "stage": "V3_P8_lag_sensitivity",
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "horizons": list(HORIZONS),
        "near_zero_ic": NEAR_ZERO_IC,
        "decay_flag": DECAY_FLAG,
        "method": {
            "alignment": "workbench.research.panel Panel.load(as_of=收盘末日)+align(hs300 日历, freq 默认 ffill)",
            "ic": "factor_utils.spearman(signal_track[t], close[t+h]/close[t]-1), min_n=30",
            "shift": "对齐后序列整体平移 k 个交易日（signal.shift(k)）",
            "decay": "(IC_lag0 − IC_lag声明)/IC_lag0；|IC_lag0|<near_zero_ic → n/a",
            "family": "纯描述层，无 BH",
        },
        "n_target": len(specs),
        "n_flagged": sum(1 for r in rows if r.flag),
        "rows": [_row_dict(r) for r in rows],
    }
    if write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "decay.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        (OUT_DIR / "decay.md").write_text(_render_md(payload), encoding="utf-8")
    return payload


def _row_dict(r: LagSensitivityRow) -> dict:
    return {
        "key": r.key, "name": r.name, "freq": r.freq,
        "lag": r.lag, "publish_lag": r.publish_lag,
        "file": r.file, "field": r.field,
        "status": r.status, "flag": r.flag, "note": r.note,
        "tracks": r.tracks, "decay": r.decay,
    }


def _render_md(payload: dict) -> str:
    lines = [
        f"# V3/P8 发布滞后敏感性：三轨 IC 衰减表（as_of {payload['as_of']}）",
        "",
        f"> 样本 {payload['start']} → {payload['as_of']}；目标序列 {payload['n_target']} 条"
        f"（registry lag>0 或 publish_lag>0）；horizons {payload['horizons']}。",
        f"> 衰减率 = (IC_lag0 − IC_lag声明)/IC_lag0；|IC_lag0|<{payload['near_zero_ic']} → n/a；"
        f"衰减>{payload['decay_flag']} 标 ⚠「收盘口径高估」候选。纯描述层，无 BH。",
        "",
        "## 三轨 IC 表",
        "",
        "| key | 名称 | freq | lag | pl | IC0 h20 | IC声明 h20 | IC+1 h20 | IC0 h60 | IC声明 h60 | IC+1 h60 | 衰减 h20 | 衰减 h60 | 注记 |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in payload["rows"]:
        t = r["tracks"]

        def g(track, h):
            v = (t.get(track) or {}).get(str(h), {}).get("ic")
            return _fmt_ic(v)

        def fdec(h):
            d = r["decay"].get(h) if isinstance(r["decay"], dict) else None
            return "n/a" if d is None else f"{d * 100:+.1f}%"

        flag = "⚠ 收盘口径高估候选" if r["flag"] else ""
        if r["status"] != "ok":
            flag = f"{r['status']}: {r['note']}"
        lines.append(
            f"| {r['key']} | {r['name']} | {r['freq']} | {r['lag']} | {r['publish_lag']} "
            f"| {g('lag0', 20)} | {g('lag_declared', 20)} | {g('lag_plus1', 20)} "
            f"| {g('lag0', 60)} | {g('lag_declared', 60)} | {g('lag_plus1', 60)} "
            f"| {fdec(20)} | {fdec(60)} | {flag} |")
    lines.append("")
    flagged = [r for r in payload["rows"] if r["flag"]]
    lines.append(f"## 衰减 >30% 候选（{len(flagged)} 条）")
    lines.append("")
    if not flagged:
        lines.append("（无）")
    for r in flagged:
        ds = ", ".join(f"h={h}: {d * 100:+.1f}%" for h, d in r["decay"].items() if d is not None)
        lines.append(f"- **{r['key']}**（{r['name']}，lag={r['lag']}）：{ds}")
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    payload = run(write=True)
    print(f"[lag_sensitivity] targets={payload['n_target']} flagged={payload['n_flagged']} "
          f"as_of={payload['as_of']}")
    for r in payload["rows"]:
        if r["flag"]:
            print(f"  ⚠ {r['key']}: decay={r['decay']}")
    print(f"[lag_sensitivity] written -> {OUT_DIR}/decay.{{json,md}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
