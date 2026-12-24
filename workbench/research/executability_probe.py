# -*- coding: utf-8 -*-
"""P3 探针：确认 16 格来源、方向锚、状态掩码可复算性（一次性诊断，非产物）。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from workbench.paths import DATA
from workbench.research.directional_run import AUDIT, MATRIX, _load_directions, _load_matrix
from workbench.research.states import compute_states

MOOD = Path(DATA) / "mood_data.json"
COND = Path(DATA) / "research" / "directional" / "conditional.json"
SPEC = Path("specs") / "directional_oos_v1.json"


def main() -> int:
    direction, names = _load_directions(AUDIT)
    print("direction anchors (h=60 IC sign):")
    for k in ("margin_participation", "rp", "erp_attrib", "qschsl",
              "breadth_ma200", "dgz", "magic"):
        print(f"  {k:22s} name={names.get(k)} dir={direction.get(k)}")

    doc = json.loads(COND.read_text(encoding="utf-8"))
    surv = [r for r in doc["rows"]
            if r.get("q_cond") is not None and float(r["q_cond"]) < 0.05]
    print(f"\nD2 survivors (q_cond<0.05): {len(surv)}")
    for r in sorted(surv, key=lambda x: float(x["q_cond"])):
        print(f"  {r['key']:22s} | {r['state']:24s} | h={r['horizon']:3d} | "
              f"dir={r['direction']:+d} | edge={r['edge_pp']:+7.2f}pp | "
              f"p_up={r['p_up']:.3f} base={r['baseline']:.3f} | "
              f"n_sig={r['n_signal']:4d} | q={r['q_cond']:.4f} | "
              f"p_shift={r['p_shift']}")

    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    print(f"\nOOS spec cells: {len(spec['hypotheses'])}")
    for h in spec["hypotheses"]:
        print(f"  {h['key']:22s} sign={h['sign']:+d} h={h['horizon']:3d} "
              f"state_def={spec['extra']['cell_definitions'][h['key']]}")
        print(f"    audit_dir={direction.get(h['key'])} spec_sign_matches="
              f"{direction.get(h['key']) == h['sign']}")

    # 状态掩码复算验证
    m = json.loads(MOOD.read_text(encoding="utf-8"))
    hs = pd.Series({pd.Timestamp(d): float(v) for d, v in m["hs300_close"]}).sort_index()
    turn = pd.DataFrame(m["turning_panel"]["history"])
    states = compute_states(hs, turn)
    pct, close = _load_matrix(MATRIX)
    print(f"\nclose index: {close.index.min().date()} -> {close.index.max().date()} n={len(close)}")
    for sname, mask in states.items():
        mm = mask.reindex(close.index).fillna(False)
        print(f"  {sname:24s} n_state(matrix window)={int(mm.sum())}")

    # qschsl raw = 全市场换手率？查 efficacy_audit name
    a = json.loads(AUDIT.read_text(encoding="utf-8"))
    for x in a.get("single", []):
        if x.get("key") == "qschsl":
            print(f"\nqschsl audit entry: name={x.get('name')} ic={x.get('ic')}")
            break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
