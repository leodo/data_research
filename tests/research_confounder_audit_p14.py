# -*- coding: utf-8 -*-
"""P14 边缘候选混杂审计契约测试（workbench.research.confounder_audit_p14）。

断言面：
1. audit.json 存在且 3 候选齐全（crowding_share|h60/h1、div20|h5）；
2. crowding_share|h60 overall=method_artifact 且 item3 sign_flip=True；
3. crowding_share|h1 overall=power_insufficient；
4. div20|h5 overall=true_null_candidate 且 item4 lag decay<0.5；
5. item2 valid_ratio 全 ≥0.5（crowding）/div20 coverage≥0.5；
6. summary 计数与逐候选一致；
7. trial_log T_V4_P14-<month> failure_mode=not_applicable（审计基础设施层）；
8. 幂等：无 force 重跑不重写、trial 不重复。
零网络；用真实 DATA。
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench.paths import DATA  # noqa: E402
from workbench.research import confounder_audit_p14 as CA  # noqa: E402

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  PASS  {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL  {name}  {detail}")


def main() -> int:
    today = date.today()
    month = f"{today.year}-{today.month:02d}"
    entry_id = f"T_V4_P14-{month}"
    jf = Path(DATA) / "research" / "confounder_audit_p14" / "audit.json"
    trial_p = Path(DATA) / "trial_log.json"

    if trial_p.exists():
        _o = json.loads(trial_p.read_text(encoding="utf-8"))
        _o["entries"] = [e for e in _o.get("entries", []) if e.get("id") != entry_id]
        trial_p.write_text(json.dumps(_o, ensure_ascii=False, indent=1), encoding="utf-8")
    out = CA.run(force=True)
    check("written=True", out["written"] is True, str(out))
    check("trial_appended=True", out["trial_appended"] is True, str(out))
    check("json 存在", jf.exists())

    payload = json.loads(jf.read_text(encoding="utf-8"))
    audits = payload["audits"]
    check("3 候选齐全", len(audits) == 3, str(len(audits)))
    by_cand = {a["candidate"]: a for a in audits}
    check("候选名齐全", set(by_cand.keys()) == {"crowding_share|h60", "crowding_share|h1", "div20|h5"},
          str(set(by_cand.keys())))

    h60 = by_cand["crowding_share|h60"]
    check("h60 overall=method_artifact", h60["overall_failure_mode"] == "method_artifact",
          str(h60["overall_failure_mode"]))
    check("h60 item3 sign_flip=True", h60["item3_window_sensitivity"]["sign_flip"] is True,
          str(h60["item3_window_sensitivity"]))
    check("h60 item2 valid_ratio>=0.5", h60["item2_valid_ratio"]["ratio"] >= 0.5,
          str(h60["item2_valid_ratio"]["ratio"]))

    h1 = by_cand["crowding_share|h1"]
    check("h1 overall=power_insufficient", h1["overall_failure_mode"] == "power_insufficient",
          str(h1["overall_failure_mode"]))

    d20 = by_cand["div20|h5"]
    check("div20 overall=true_null_candidate", d20["overall_failure_mode"] == "true_null_candidate",
          str(d20["overall_failure_mode"]))
    check("div20 item4 lag decay<0.5", (d20["item4_lag_verification"]["decay_0_to_5"] or 1) < 0.5,
          str(d20["item4_lag_verification"]["decay_0_to_5"]))
    check("div20 item1 coverage>=0.5", d20["item1_continuity"]["div_events_coverage"] >= 0.5,
          str(d20["item1_continuity"]["div_events_coverage"]))

    s = payload["summary"]
    check("summary n_candidates=3", s["n_candidates"] == 3, str(s))
    check("summary method_artifact=1", s["n_method_artifact"] == 1, str(s))
    check("summary power_insufficient=1", s["n_power_insufficient"] == 1, str(s))

    entries = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    te = [e for e in entries if e.get("id") == entry_id]
    check("trial_log 条目恰一条", len(te) == 1, str(len(te)))
    if te:
        check("failure_mode=not_applicable", te[0].get("failure_mode") == "not_applicable",
              str(te[0].get("failure_mode")))

    out2 = CA.run(force=False)
    check("幂等重跑 written=False", out2["written"] is False, str(out2))
    entries2 = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("幂等 trial 不重复", [e.get("id") for e in entries2].count(entry_id) == 1)

    print(f"[summary] modes={ {k: v['overall_failure_mode'] for k, v in by_cand.items()} } fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())