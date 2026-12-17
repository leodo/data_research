# -*- coding: utf-8 -*-
"""P18 季度混杂扫描 Q4-2026 契约测试（workbench.research.confounder_sweep_q4）。

断言面：
1. sweep.json 存在且 2 声称混杂源齐全（801950 gap / dist_high250 attribution toxicity）；
2. 两混杂源实测 verdict 均 absent（声称与实测不符诚实披露）；
3. N15 dist_high250 重跑 p>=0.05 不显著（true_null 降级依据）；
4. dist_high250 expanding valid ratio >=0.5（无毒性）；
5. 801950 窗口覆盖 >=0.95（无缺口）；
6. summary n_present=0 n_absent=2 verdict 含 true_null；
7. trial_log Q-CONFOUNDER-SCAN-2026Q4 存在且 failure_mode=true_null；
8. 幂等：无 force 重跑不重写、trial 不重复。
零网络；用真实 DATA。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench.paths import DATA  # noqa: E402
from workbench.research import confounder_sweep_q4 as SW  # noqa: E402

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  PASS  {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL  {name}  {detail}")


def main() -> int:
    jf = Path(DATA) / "research" / "confounder_sweep_q4_2026" / "sweep.json"
    trial_p = Path(DATA) / "trial_log.json"
    entry_id = "Q-CONFOUNDER-SCAN-2026Q4"

    if trial_p.exists():
        _o = json.loads(trial_p.read_text(encoding="utf-8"))
        _o["entries"] = [e for e in _o.get("entries", []) if e.get("id") != entry_id]
        trial_p.write_text(json.dumps(_o, ensure_ascii=False, indent=1), encoding="utf-8")
    out = SW.run(force=True)
    check("written=True", out["written"] is True, str(out))
    check("trial_appended=True", out["trial_appended"] is True, str(out))
    check("json 存在", jf.exists())

    payload = json.loads(jf.read_text(encoding="utf-8"))
    confs = payload["confounders_claimed_vs_actual"]
    check("2 声称混杂源", len(confs) == 2, str(len(confs)))
    names = {c["name"] for c in confs}
    check("混杂源名齐全", names == {"801950_2017_2021_gap", "dist_high250_attribution_toxicity"}, str(names))
    check("两混杂源均 absent", all(c["verdict"] == "absent" for c in confs),
          str([(c["name"], c["verdict"]) for c in confs]))

    n15 = payload["n15_rerun"]
    check("N15 p>=0.05 不显著", n15["p"] >= 0.05, str(n15["p"]))
    check("N15 sig_q05=False", n15["sig_q05"] is False)
    check("dist valid ratio>=0.5", n15["dist_valid_ratio"] >= 0.5, str(n15["dist_valid_ratio"]))

    c801 = next(c for c in confs if c["name"] == "801950_2017_2021_gap")
    check("801950 窗口覆盖>=0.95", c801["actual_window_coverage"] >= 0.95, str(c801["actual_window_coverage"]))
    check("801950 声称gap实测缺失0日", c801["claimed_gap_window_missing"] == 0, str(c801["claimed_gap_window_missing"]))

    s = payload["summary"]
    check("summary n_present=0", s["n_present"] == 0, str(s))
    check("summary n_absent=2", s["n_absent"] == 2, str(s))
    check("verdict 含 true_null", "true_null" in s["verdict"], s["verdict"])

    entries = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    te = [e for e in entries if e.get("id") == entry_id]
    check("trial_log Q-CONFOUNDER-SCAN-2026Q4 恰一条", len(te) == 1, str(len(te)))
    if te:
        check("failure_mode=true_null", te[0].get("failure_mode") == "true_null", str(te[0].get("failure_mode")))
        check("confounder_detail 非空", bool(te[0].get("confounder_detail")), str(te[0].get("confounder_detail"))[:60])

    out2 = SW.run(force=False)
    check("幂等重跑 written=False", out2["written"] is False, str(out2))
    entries2 = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("幂等 trial 不重复", [e.get("id") for e in entries2].count(entry_id) == 1)

    print(f"[summary] confounders={[(c['name'], c['verdict']) for c in confs]} n15_p={n15['p']} "
          f"verdict={s['verdict'][:50]} fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())