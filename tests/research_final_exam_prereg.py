# -*- coding: utf-8 -*-
"""P17 终考预登记整合契约测试（specs/final_exam_prereg_2028.json）。

断言面：
1. spec JSON 存在且 schema 完整（spec_id/locked_at/exam_date/purpose/families/backlog_revival_conditions/exam_protocol/append_only_chain）；
2. exam_date=2028-12-31；
3. families 含 extreme/continuous/left_tail 三族；
4. extreme.confirmed_structures 含 cn_stress_bottoms（P12 lift=2.206）；
5. continuous.frozen_candidates 含 crowding_share|h60 method_artifact + div20|h5 true_null_candidate；
6. left_tail.prereg_spec 指向 specs/lefttail_promotion_prereg.json 且存在；
7. backlog_revival_conditions N14-N21 全 8 条存在；
8. exam_protocol strict_split train_end=2023-12-31 holdout_start=2024-01-02 与 P13 一致；
9. exam_protocol mde_gate ratio=0.5 与 P16 一致；
10. append_only_chain 含 v1 锁定条目。
零网络；读 specs/ 交叉校验。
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
    v4_ledger.record_p17(DATA)
    spec_p = ROOT / "specs" / "final_exam_prereg_2028.json"
    check("spec JSON 存在", spec_p.exists())
    if not spec_p.exists():
        print("FAILED: spec missing")
        return 1
    spec = json.loads(spec_p.read_text(encoding="utf-8"))

    required = ["spec_id", "locked_at", "exam_date", "purpose", "families",
                "backlog_revival_conditions", "exam_protocol", "append_only_chain"]
    for k in required:
        check(f"schema 键 {k} 存在", k in spec, str(list(spec.keys())))

    check("exam_date=2028-12-31", spec.get("exam_date") == "2028-12-31", str(spec.get("exam_date")))

    fams = spec.get("families", {})
    check("三族齐全", set(fams.keys()) == {"extreme", "continuous", "left_tail"}, str(set(fams.keys())))

    conf = fams.get("extreme", {}).get("confirmed_structures", [])
    check("extreme confirmed 含 cn_stress_bottoms", any(c.get("name") == "cn_stress_bottoms" for c in conf),
          str([c.get("name") for c in conf]))
    cn_bot = next((c for c in conf if c.get("name") == "cn_stress_bottoms"), {})
    check("cn_stress botD lift=2.206 记录", "2.206" in cn_bot.get("evidence", ""), cn_bot.get("evidence", "")[:80])

    frozen = fams.get("continuous", {}).get("frozen_candidates", [])
    check("continuous frozen 含 crowding_share|h60", any(c.get("name") == "crowding_share|h60" for c in frozen),
          str([c.get("name") for c in frozen]))
    h60 = next((c for c in frozen if c.get("name") == "crowding_share|h60"), {})
    check("h60 failure_mode=power_insufficient（R1 修订）", h60.get("failure_mode") == "power_insufficient", str(h60.get("failure_mode")))
    d20 = next((c for c in frozen if c.get("name") == "div20|h5"), {})
    check("div20 failure_mode=true_null_candidate", d20.get("failure_mode") == "true_null_candidate", str(d20.get("failure_mode")))
    pending = fams.get("extreme", {}).get("pending_structures", [])
    names = {c.get("name") for c in pending}
    check("extreme pending 用 industry_ret_dispersion 名称",
          "industry_ret_dispersion" in names and "dist_high250" not in names, str(names))

    lt_prereg = fams.get("left_tail", {}).get("prereg_spec", "")
    check("left_tail prereg_spec 指向 lefttail json", "lefttail_promotion_prereg.json" in lt_prereg, lt_prereg)
    check("lefttail prereg 文件存在", (ROOT / "specs" / "lefttail_promotion_prereg.json").exists())

    backlog = spec.get("backlog_revival_conditions", {})
    expected_ids = [f"N{i}" for i in range(14, 22)]
    check("backlog N14-N21 全 8 条", all(nid in backlog for nid in expected_ids),
          str([nid for nid in expected_ids if nid not in backlog]))

    ep = spec.get("exam_protocol", {})
    ss = ep.get("strict_split", {})
    check("strict_split train_end=2023-12-31", ss.get("train_end") == "2023-12-31", str(ss.get("train_end")))
    check("strict_split holdout_start=2024-01-02", ss.get("holdout_start") == "2024-01-02", str(ss.get("holdout_start")))
    check("mde_gate ratio=0.5", ep.get("mde_gate", {}).get("ratio") == 0.5, str(ep.get("mde_gate")))
    check("bootstrap block=20 n_boot=1200", ep.get("bootstrap", {}).get("block") == 20 and ep.get("bootstrap", {}).get("n_boot") == 1200,
          str(ep.get("bootstrap")))

    chain = spec.get("append_only_chain", [])
    check("append_only_chain 非空", len(chain) >= 1, str(len(chain)))
    check("chain 含 v1 锁定", any("v1 锁定" in str(c.get("action", "")) for c in chain), str(chain))
    v1 = chain[0] if chain else {}
    check("chain consolidates 含 P11-P16", all(f"P{i}" in str(v1.get("consolidates", [])) for i in range(11, 17)),
          str(v1.get("consolidates")))

    try:
        entries = json.loads((Path(DATA) / "trial_log.json").read_text(encoding="utf-8"))["entries"]
        te = [e for e in entries if e.get("id") == v4_ledger.P17_ID]
        check("trial_log T_V4_P17-2026-12 恰一条", len(te) == 1, str(len(te)))
        if te:
            check("P17 trial failure_mode=not_applicable",
                  te[0].get("failure_mode") == "not_applicable", str(te[0].get("failure_mode")))
    except (OSError, ValueError, KeyError) as e:
        check("P17 trial_log 可读", False, f"{type(e).__name__}: {e}")

    print(f"[summary] spec_id={spec.get('spec_id')} exam_date={spec.get('exam_date')} "
          f"families={list(fams.keys())} backlog_n={len(backlog)} fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
