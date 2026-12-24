# -*- coding: utf-8 -*-
"""冻结 research_golden L1 parity 夹具：当前生产数据 → l1_parity → 写 tests/fixtures/research/l1_golden.json。

参数与 tests/research_golden.py 生产段完全一致（L0 meta.start / AUDIT_HORIZONS / seed=20261121），
冻结后测试精确比对必过；数据窗口滚动（factor_matrix 边界日变化）导致 n/IC 漂移时重跑本脚本刷新。
运行：python tools/_freeze_l1_golden.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench import config as C  # noqa: E402
from workbench.research.tests.ic import l1_parity  # noqa: E402

DATA = ROOT / "data"
GOLDEN = ROOT / "tests" / "fixtures" / "research" / "l1_golden.json"


def main() -> int:
    l0 = json.loads((DATA / "factor_matrix.json").read_text(encoding="utf-8"))
    mat = pd.read_csv(DATA / "factor_matrix.csv", index_col=0, parse_dates=True)
    mood = json.loads((DATA / "mood_data.json").read_text(encoding="utf-8"))
    hs = pd.Series({pd.Timestamp(d): float(v) for d, v in mood["hs300_close"]}).sort_index()
    factors = [f["key"] for f in l0["factors"] if f["in_matrix"]]
    rows = l1_parity(mat, hs, factors, horizons=tuple(C.AUDIT_HORIZONS),
                     start=l0["meta"]["start"], seed=20261121)
    assert len(rows) == 60, f"行数 {len(rows)} != 60"
    gold = json.loads(GOLDEN.read_text(encoding="utf-8"))
    rows = sorted(rows, key=lambda r: (r.key, r.horizon))  # fixtures_check 断言排序固定
    gold["rows"] = [
        {"key": r.key, "h": r.horizon, "n": r.n, "ic": r.ic,
         "ci_lo": r.ci_lo, "ci_hi": r.ci_hi, "p": r.p, "q": r.q,
         "ir": r.ir, "verdict": r.verdict}
        for r in rows
    ]
    meta = gold.setdefault("_meta", {})
    meta["frozen_at"] = pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S")
    meta["source"] = "tools/_freeze_l1_golden.py from live factor_matrix+mood_data"
    meta["start"] = l0["meta"]["start"]
    meta["data_date"] = mood.get("data_date")
    GOLDEN.write_text(json.dumps(gold, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"冻结完成：60 行 → {GOLDEN.relative_to(ROOT)}  frozen_at={meta['frozen_at']} data_date={meta['data_date']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
