# -*- coding: utf-8 -*-
"""P13 左尾晋升预登记契约测试（specs/lefttail_promotion_prereg.json）。

断言面：
1. spec JSON 存在且 schema 完整（spec_id/locked_at/final_exam_date/family/power_target/exam_spec/revival_conditions/append_only_chain）；
2. power_target current_value=91 threshold=500 met=false（功率不足诚实披露）；
3. current_evidence significant=false（q=0.2189>0.05）；
4. exam_spec strict_split train_end=2023-12-31 holdout_start=2024-01-02；
5. direction_anchors 与 lefttail/asym.json 一致（margin_participation/qschsl/dgz=-1, rp/erp_attrib=1）；
6. append_only_chain 含 v1 锁定条目；
7. final_exam_date=2028-12-31。
零网络；读 specs/ + data/research/lefttail/asym.json 交叉校验。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench.paths import DATA  # noqa: E402
from workbench.research import v4_ledger  # noqa: E402

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  PASS  {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL  {name}  {detail}")


def main() -> int:
    v4_ledger.record_p13(DATA)
    spec_p = ROOT / "specs" / "lefttail_promotion_prereg.json"
    check("spec JSON 存在", spec_p.exists())
    if not spec_p.exists():
        print("FAILED: spec missing")
        return 1
    spec = json.loads(spec_p.read_text(encoding="utf-8"))

    required = ["spec_id", "locked_at", "final_exam_date", "family", "primary_factors",
                "direction_anchors", "power_target", "exam_spec", "revival_conditions",
                "append_only_chain", "current_evidence"]
    for k in required:
        check(f"schema 键 {k} 存在", k in spec, str(list(spec.keys())))

    pt = spec["power_target"]
    check("power_target current_value=91", pt.get("current_value") == 91, str(pt.get("current_value")))
    check("power_target threshold=500", pt.get("threshold") == 500, str(pt.get("threshold")))
    check("power_target met=false", pt.get("met") is False, str(pt.get("met")))

    ce = spec["current_evidence"]
    check("current_evidence significant=false", ce.get("significant") is False, str(ce.get("significant")))
    check("q_best_cell=0.2189", abs(ce.get("q_best_cell", 0) - 0.2189) < 1e-6, str(ce.get("q_best_cell")))

    es = spec["exam_spec"]
    ss = es.get("strict_split", {})
    check("strict_split train_end=2023-12-31", ss.get("train_end") == "2023-12-31", str(ss.get("train_end")))
    check("strict_split holdout_start=2024-01-02", ss.get("holdout_start") == "2024-01-02", str(ss.get("holdout_start")))
    check("same_sign_required=true", ss.get("same_sign_required") is True)
    check("mde_gate ratio=0.5", es.get("mde_gate", {}).get("ratio") == 0.5, str(es.get("mde_gate")))

    check("final_exam_date=2028-12-31", spec.get("final_exam_date") == "2028-12-31", str(spec.get("final_exam_date")))
    check("family=left_tail", spec.get("family") == "left_tail", str(spec.get("family")))

    # direction_anchors 与 asym.json 交叉校验
    asym_p = Path(DATA) / "research" / "lefttail" / "asym.json"
    if asym_p.exists():
        asym = json.loads(asym_p.read_text(encoding="utf-8"))
        asym_anchors = asym.get("direction_anchors", {})
        spec_anchors = spec.get("direction_anchors", {})
        for fac in spec["primary_factors"]:
            if fac in asym_anchors:
                check(f"anchor {fac} 一致", spec_anchors.get(fac) == asym_anchors[fac],
                      f"spec={spec_anchors.get(fac)} asym={asym_anchors.get(fac)}")
    else:
        print("  WARN  asym.json 不存在，跳过交叉校验")

    chain = spec.get("append_only_chain", [])
    check("append_only_chain 非空", len(chain) >= 1, str(len(chain)))
    check("chain 含 v1 锁定", any("v1" in str(c.get("action", "")) for c in chain), str(chain))

    # trial_log 记账（review 补齐）：T_V4_P13-2026-12 恰一条且 failure_mode=power_insufficient
    try:
        entries = json.loads((Path(DATA) / "trial_log.json").read_text(encoding="utf-8"))["entries"]
        te = [e for e in entries if e.get("id") == v4_ledger.P13_ID]
        check("trial_log T_V4_P13-2026-12 恰一条", len(te) == 1, str(len(te)))
        if te:
            check("P13 trial failure_mode=power_insufficient",
                  te[0].get("failure_mode") == "power_insufficient", str(te[0].get("failure_mode")))
            check("P13 trial confounder_detail 非空", bool(str(te[0].get("confounder_detail", "")).strip()))
    except (OSError, ValueError, KeyError) as e:
        check("P13 trial_log 可读", False, f"{type(e).__name__}: {e}")

    print(f"[summary] spec_id={spec.get('spec_id')} power_current={pt.get('current_value')}/{pt.get('threshold')} "
          f"significant={ce.get('significant')} fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
