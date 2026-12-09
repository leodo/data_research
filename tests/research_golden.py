# -*- coding: utf-8 -*-
"""R2 golden：新 IC 插件必须精确复现 L1 的 60 个主检验结果。

依赖生产 data/（factor_matrix.csv + mood_data.json）；CI 没有生产数据时 SKIP。
运行：python -m tests.research_golden
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from tests._harness import Suite
from workbench import config as C
from workbench.research.tests.ic import l1_parity

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
GOLDEN = ROOT / "tests" / "fixtures" / "research" / "l1_golden.json"


def _hs_from_mood(path: Path) -> pd.Series:
    obj = json.loads(path.read_text(encoding="utf-8"))
    return pd.Series({pd.Timestamp(d): float(v) for d, v in obj["hs300_close"]}).sort_index()


def main() -> int:
    s = Suite("research golden (L1 parity)")
    if not (DATA / "factor_matrix.csv").exists() or not (DATA / "mood_data.json").exists():
        print("  SKIP  无生产 factor_matrix.csv / mood_data.json（CI 正常）")
        return s.finish()

    L0 = json.loads((DATA / "factor_matrix.json").read_text(encoding="utf-8"))
    MAT = pd.read_csv(DATA / "factor_matrix.csv", index_col=0, parse_dates=True)
    hs = _hs_from_mood(DATA / "mood_data.json")
    factors = [f["key"] for f in L0["factors"] if f["in_matrix"]]
    horizons = tuple(C.AUDIT_HORIZONS)
    rows = l1_parity(MAT, hs, factors, horizons=horizons,
                     start=L0["meta"]["start"], seed=20261121)

    gold = json.loads(GOLDEN.read_text(encoding="utf-8"))
    grow = {(r["key"], r["h"]): r for r in gold["rows"]}
    s.check("复现行数 = 60", len(rows) == 60, str(len(rows)))
    s.check("fixture 行数 = 60", len(grow) == 60, str(len(grow)))

    by = {(r.key, r.horizon): r for r in rows}
    s.check("key×h 一一对应", set(by) == set(grow),
            str(sorted(set(grow) - set(by))[:5]))

    max_ic = max_p = max_q = 0.0
    bad = []
    for kh, g in grow.items():
        r = by.get(kh)
        if r is None:
            bad.append((kh, "missing"))
            continue
        d_ic = abs((r.ic or 0.0) - (g["ic"] or 0.0))
        d_p = abs((r.p or 0.0) - (g["p"] or 0.0))
        d_q = abs((r.q or 0.0) - (g["q"] or 0.0))
        max_ic = max(max_ic, d_ic)
        max_p = max(max_p, d_p)
        max_q = max(max_q, d_q)
        if (r.n != g["n"]
                or abs((r.ci_lo or 0.0) - (g["ci_lo"] or 0.0)) > 1e-6
                or abs((r.ci_hi or 0.0) - (g["ci_hi"] or 0.0)) > 1e-6
                or d_ic > 1e-6 or d_p > 1e-6 or d_q > 1e-6
                or (r.ir or 0.0) != (g["ir"] or 0.0)
                or r.verdict != g["verdict"]):
            bad.append((kh, r.as_dict(), g))

    s.check("60 行全部一致（n/IC/CI/p/q/IR/verdict）", not bad,
            f"{len(bad)} 行不一致，前 3：{bad[:3]}")
    s.check("max |ΔIC| ≤ 1e-6", max_ic <= 1e-6, f"{max_ic:.3g}")
    s.check("max |Δp| ≤ 1e-6", max_p <= 1e-6, f"{max_p:.3g}")
    s.check("max |Δq| ≤ 1e-6", max_q <= 1e-6, f"{max_q:.3g}")
    n_sig = sum(1 for r in rows if r.q is not None and r.q < 0.05)
    s.check("FDR 后 0 显著（与 L1 基线一致）", n_sig == 0, str(n_sig))
    print(f"  [summary] n={len(rows)} maxΔIC={max_ic:.3g} "
          f"maxΔp={max_p:.3g} maxΔq={max_q:.3g} FDR_sig={n_sig}")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
