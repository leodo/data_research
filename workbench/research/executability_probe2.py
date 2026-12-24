# -*- coding: utf-8 -*-
"""P3 探针 2：逐格指标 dump，核对缩水标记合理性。"""
from __future__ import annotations

from workbench.research.executability_run import run


def main() -> int:
    p = run(dry_run=True)
    print(f"{'key':20s}|{'state':18s}| h |  nominal | recompute |  cost  |  open  | shrink | n_sig | high_risk | limit_any | liq_gate")
    for r in p["cells"]:
        op = r["edge_open_entry_pp"]
        op_s = "  None " if op is None else f"{op:+7.2f}"
        sh = r["shrink_open_abs_pct"]
        sh_s = "  None " if sh is None else f"{sh:6.1%}"
        print(f"{r['key']:20s}|{r['state']:18s}|{r['horizon']:2d} |"
              f"{r['nominal_edge_pp']:+9.2f} |{r['nominal_edge_recomputed_pp']:+10.2f} |"
              f"{r['edge_after_cost_pp']:+7.2f} |{op_s} |{sh_s} |"
              f"{r['n_signal']:5d} |{r['high_risk_ratio']:10} |"
              f"{r['limit_any_ratio']:10} |{r['liquidity_gate_ratio']}")
    print()
    print("recon:", p["reconciliation"])
    print("summary:", p["summary"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
