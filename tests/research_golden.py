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
        # 2026-12-18 agent-5 P1：CI 无生产数据时原计绿位空过——改跑合成输入回归锁，
        # l1_parity 逻辑任何改动都会破坏与冻结 ic/q 的精确相等（冻结值与合成输入同种子同源生成）。
        s.section("CI 合成输入回归锁（无生产数据回退）")
        import numpy as np
        rng = np.random.default_rng(20261218)
        n = 400
        dates = pd.bdate_range("2024-01-02", periods=n)
        hs = pd.Series(3000 * np.exp(np.cumsum(rng.normal(0, 0.01, n))), index=dates)
        factors = [f"f{i:02d}" for i in range(20)]
        cols = {}
        for i, f in enumerate(factors):
            beta = rng.normal(0, 0.02)
            cols[f"{f}__pct_exp"] = (hs * beta + rng.normal(0, 1, n) * (1 + i * 0.1)
                                      + np.linspace(0, i, n))
        mat = pd.DataFrame(cols, index=dates)
        rows = l1_parity(mat, hs, factors, horizons=tuple(C.AUDIT_HORIZONS),
                         start=dates[100], seed=20261121)
        syn_p = ROOT / "tests" / "fixtures" / "research" / "l1_golden_synthetic.json"
        if not syn_p.exists():
            print("  FAIL  缺合成回归锁 fixture", str(syn_p))
            return s.finish()
        syn = json.loads(syn_p.read_text(encoding="utf-8"))
        s.check("合成行数 = 60", len(rows) == 60 == syn.get("n"), str(len(rows)))
        cur = {(r.key, r.horizon): (round(r.ic or 0, 4), r.q) for r in rows}
        froz = {(r["key"], r["h"]): (round(r["ic"] or 0, 4), r["q"]) for r in syn["rows"]}
        s.check("合成输入 ic/q 与冻结 fixture 精确相等", cur == froz,
                str([(k, cur.get(k), froz.get(k)) for k in list(froz)[:3]
                      if cur.get(k) != froz.get(k)]))
        return s.finish()

    L0 = json.loads((DATA / "factor_matrix.json").read_text(encoding="utf-8"))
    MAT = pd.read_csv(DATA / "factor_matrix.csv", index_col=0, parse_dates=True)
    hs = _hs_from_mood(DATA / "mood_data.json")
    factors = [f["key"] for f in L0["factors"] if f["in_matrix"]]
    horizons = tuple(C.AUDIT_HORIZONS)
    # golden 是固定历史时点：先读 GOLDEN，再按其 data_date 同时截断 MAT 与 hs，
    # 否则生产数据推进后样本数/IC 与冻结快照天然漂移。synthetic fallback 不受此限。
    gold = json.loads(GOLDEN.read_text(encoding="utf-8"))
    gold_data_date = gold["_meta"]["data_date"]
    cutoff = pd.Timestamp(gold_data_date)
    MAT = MAT[MAT.index <= cutoff]
    hs = hs[hs.index <= cutoff]
    s.check("生产数据截断到 golden data_date",
            bool(MAT.index.max() <= cutoff and hs.index.max() <= cutoff),
            f"MAT max={MAT.index.max()} hs max={hs.index.max()} cutoff={cutoff}")
    rows = l1_parity(MAT, hs, factors, horizons=horizons,
                     start=L0["meta"]["start"], seed=20261121)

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
