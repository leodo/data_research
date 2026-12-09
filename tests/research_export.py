# -*- coding: utf-8 -*-
"""R11：研究信号导出（不产生 PnL）。

运行：python -m tests.research_export
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from tests._harness import Suite, temp_dir
from workbench.research import experiment as X
from workbench.research import export as E
from workbench.research import universe
from workbench.research.panel import Panel

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "specs" / "odds_2026Q4.json"
ALT = ROOT / "specs" / "odds_2026Q4_alt.json"


def _main_case(s: Suite) -> None:
    spec = X.ExperimentSpec.from_json(SPEC)
    with temp_dir() as tmp:
        out = Path(tmp) / "signal.csv"
        pos = Path(tmp) / "positions.csv"
        r1 = E.export(spec, out=out, positions_out=pos)
        s.check("signal 行数 > 1000", r1["rows"] > 1000, str(r1["rows"]))
        sig = pd.read_csv(out)
        p = pd.read_csv(pos)
        s.check("signal 列齐全",
                {"date", "key", "group", "pct", "sign"} <= set(sig.columns),
                str(sig.columns))
        s.check("pct 在 0-100", sig["pct"].between(0, 100).all())
        s.check("positions 取值 -1/0/1", set(p["position"].unique()) <= {-1, 0, 1},
                str(set(p["position"].unique())))
        s.check("行数一致", len(sig) == len(p), f"{len(sig)} vs {len(p)}")
        b1 = out.read_bytes()
        r2 = E.export(spec, out=out, positions_out=pos)
        b2 = out.read_bytes()
        s.check("确定性", r2["rows"] == r1["rows"] and b1 == b2)
        s.check("无 NaN", not sig.isna().any().any())


def _alt_case(s: Suite) -> None:
    """alt spec 声明 pct_r250；导出的 pct 必须与同口径 Panel 逐点一致。"""
    alt = X.ExperimentSpec.from_json(ALT)
    with temp_dir() as tmp:
        out = Path(tmp) / "alt.csv"
        r = E.export(alt, out=out)
        sig = pd.read_csv(out)
        s.check("alt 行数 > 1000", r["rows"] > 1000, str(r["rows"]))
        s.check("alt 三条序列", set(sig["key"]) == set(alt.series),
                f"{set(sig['key'])} vs {set(alt.series)}")
        pan = Panel.load(alt.series, as_of=alt.as_of)
        hs = universe.load_benchmark(alt.benchmark, as_of=alt.as_of)
        pan = pan.align(pd.DatetimeIndex(hs.index))
        ref = pan.transform("pct_r250")
        row = sig[sig["key"] == "erp"].iloc[0]
        d = pd.Timestamp(row["date"])
        want = round(float(ref.loc[d, "erp"]), 2)
        s.check("alt 用 pct_r250", abs(float(row["pct"]) - want) < 1e-9,
                f"{row['pct']} vs {want}")


def _conflict_case(s: Suite) -> None:
    """同一 key 同向同口径才可压成一列；sign/transform 冲突必须拒绝。"""
    h1 = X.Hypothesis(key="erp", sign=1, horizon=20, min_effect_pp=1.0)
    h2 = X.Hypothesis(key="erp", sign=-1, horizon=60, min_effect_pp=1.0)
    spec = X.ExperimentSpec(name="conflict", as_of="2026-12-09",
                            hypotheses=(h1, h2))
    try:
        E._key_plan(spec)
    except SystemExit:
        s.check("sign 冲突拒绝导出", True)
    else:
        s.check("sign 冲突拒绝导出", False, "未抛 SystemExit")


def main() -> int:
    s = Suite("research export")
    if not (ROOT / "data" / "mood_data.json").exists():
        print("  SKIP  无生产 data/mood_data.json（CI 正常）")
        return s.finish()
    _main_case(s)
    _alt_case(s)
    _conflict_case(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
