# -*- coding: utf-8 -*-
"""生成 research_golden CI 合成回归锁 fixture：合成输入 → l1_parity → 冻结 ic/q。"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from workbench import config as C
from workbench.research.tests.ic import l1_parity

rng = np.random.default_rng(20261218)
n = 400
dates = pd.bdate_range("2024-01-02", periods=n)
hs = pd.Series(3000 * np.exp(np.cumsum(rng.normal(0, 0.01, n))), index=dates)
factors = [f"f{i:02d}" for i in range(20)]
cols = {}
for i, f in enumerate(factors):
    beta = rng.normal(0, 0.02)
    cols[f"{f}__pct_exp"] = hs * beta + rng.normal(0, 1, n) * (1 + i * 0.1) + np.linspace(0, i, n)
MAT = pd.DataFrame(cols, index=dates)
rows = l1_parity(MAT, hs, factors, horizons=tuple(C.AUDIT_HORIZONS),
                 start=dates[100], seed=20261121)
out = {"rows": [{"key": r.key, "h": r.horizon, "ic": r.ic, "q": getattr(r, "q", None)}
                for r in rows],
       "n": len(rows), "synthetic": True,
       "note": "合成输入回归锁：l1_parity 逻辑任何改动都会破坏与冻结值的精确相等"}
Path("tests/fixtures/research/l1_golden_synthetic.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
print("rows:", len(rows), "horizons:", sorted({r.horizon for r in rows}))
print("sample ic:", [(r.key, r.horizon, round(r.ic or 0, 4)) for r in rows[:3]])
