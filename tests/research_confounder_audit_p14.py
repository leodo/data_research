# -*- coding: utf-8 -*-
"""P14 边缘候选混杂审计契约测试（workbench.research.confounder_audit_p14）。

断言面（修订版 R1）：
1. audit.json 存在且 3 候选齐全（crowding_share|h60/h1、div20|h5）；
2. crowding_share|h60 overall=power_insufficient，item3 like-for-like rolling250 rank pct 与
   expanding250 rank pct 同号（sign_flip=False），item5 跨行业 z-score 同号；
3. crowding_share|h1 overall=power_insufficient，item3/item5 sign_flip=False；
4. div20|h5 overall=true_null_candidate，item4 基于 own_iv div20 lag decay<0.5 且 IC 全正；
5. item2 valid_ratio 全 ≥0.5；div20 窗口覆盖≥0.5；
6. summary 计数：method_artifact=0、power_insufficient=2、data_confounded=0；
7. trial_log T_V4_P14-<month>-R1 failure_mode=not_applicable；测试不删改历史条目；
8. 幂等：无 force 重跑不重写、不新增重复条目。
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
    entry_id = f"T_V4_P14-{month}-R1"
    jf = Path(DATA) / "research" / "confounder_audit_p14" / "audit.json"
    trial_p = Path(DATA) / "trial_log.json"

    out = CA.run(force=True)
    check("written=True", out["written"] is True, str(out))
    check("json 存在", jf.exists())

    payload = json.loads(jf.read_text(encoding="utf-8"))
    audits = payload["audits"]
    check("3 候选齐全", len(audits) == 3, str(len(audits)))
    by_cand = {a["candidate"]: a for a in audits}
    check("候选名齐全", set(by_cand.keys()) == {"crowding_share|h60", "crowding_share|h1", "div20|h5"},
          str(set(by_cand.keys())))

    h60 = by_cand["crowding_share|h60"]
    check("h60 overall=power_insufficient", h60["overall_failure_mode"] == "power_insufficient",
          str(h60["overall_failure_mode"]))
    check("h60 item3 sign_flip=False", h60["item3_window_sensitivity"]["sign_flip"] is False,
          str(h60["item3_window_sensitivity"]))
    check("h60 item3 rolling250 rankpct 同号负",
          h60["item3_window_sensitivity"]["rolling250_rankpct_mean_ic"] < 0,
          str(h60["item3_window_sensitivity"]["rolling250_rankpct_mean_ic"]))
    check("h60 item5 xsect z sign_flip=False",
          h60["item5_xsect_standardization"]["sign_flip"] is False,
          str(h60["item5_xsect_standardization"]["sign_flip"]))
    check("h60 item2 valid_ratio>=0.5", h60["item2_valid_ratio"]["ratio"] >= 0.5,
          str(h60["item2_valid_ratio"]["ratio"]))

    h1 = by_cand["crowding_share|h1"]
    check("h1 overall=power_insufficient", h1["overall_failure_mode"] == "power_insufficient",
          str(h1["overall_failure_mode"]))
    check("h1 item3 sign_flip=False", h1["item3_window_sensitivity"]["sign_flip"] is False,
          str(h1["item3_window_sensitivity"]))

    d20 = by_cand["div20|h5"]
    check("div20 overall=true_null_candidate", d20["overall_failure_mode"] == "true_null_candidate",
          str(d20["overall_failure_mode"]))
    check("div20 item4 lag decay<0.5", (d20["item4_lag_verification"]["decay_0_to_5"] or 1) < 0.5,
          str(d20["item4_lag_verification"]["decay_0_to_5"]))
    check("div20 item4 IC 全正", all(v is not None and v > 0
                                    for v in d20["item4_lag_verification"]["ic_by_lag_h5"].values()),
          str(d20["item4_lag_verification"]["ic_by_lag_h5"]))
    check("div20 item1 coverage>=0.5", d20["item1_continuity"]["window_coverage"] >= 0.5,
          str(d20["item1_continuity"]["window_coverage"]))

    s = payload["summary"]
    check("summary n_candidates=3", s["n_candidates"] == 3, str(s))
    check("summary method_artifact=0", s["n_method_artifact"] == 0, str(s))
    check("summary data_confounded=0", s["n_data_confounded"] == 0, str(s))
    check("summary power_insufficient=2", s["n_power_insufficient"] == 2, str(s))

    entries = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    te = [e for e in entries if e.get("id") == entry_id]
    check("trial_log R1 条目恰一条", len(te) == 1, str(len(te)))
    if te:
        check("failure_mode=not_applicable", te[0].get("failure_mode") == "not_applicable",
              str(te[0].get("failure_mode")))

    out2 = CA.run(force=False)
    check("幂等重跑 written=False", out2["written"] is False, str(out2))
    entries2 = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("幂等 trial 不重复", [e.get("id") for e in entries2].count(entry_id) == 1)
    check("历史条目未删改", any(e.get("id") == f"T_V4_P14-{month}" for e in entries2))

    print(f"[summary] modes={ {k: v['overall_failure_mode'] for k, v in by_cand.items()} } fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
