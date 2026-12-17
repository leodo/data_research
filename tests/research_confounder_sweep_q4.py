# -*- coding: utf-8 -*-
"""P18 季度混杂扫描 Q4-2026 契约测试（R1 复核 + R4 修复后状态）。

断言面：
1. sweep.json 存在且 2 声称混杂源齐全（801950_2017_2021_gap / dist_high250_rolling250_toxicity）；
2. R4 修复后状态：801950 PE 缺口仍 present（源侧 era 洞不可填）；dist_high250 rolling250 毒化已修复 → absent；
3. 801950：audit hard_gap n=1188 且 CSV 缺口区间内 0 行；
4. dist_high250 R4 修复后：h20 有效 IC 天 ≥1311（R1 基线）、ratio≥0.50、sw_industries_audit.json 存在且 7 日系统缺口已插值；
5. attribution 缺失 -1 编码实测 >0（修正初版 np.isnan 误报 0%）；
6. summary n_present=1 n_absent=1，verdict 含 data_confounded（N21）且 N15 升级为 revival_candidate；
7. trial_log Q-CONFOUNDER-SCAN-2026Q4-R1 failure_mode=data_confounded；历史初版条目仍在（append-only）；
8. 幂等：无 force 重跑不重写、不重复追加；测试不删改历史条目。
9. R2 修复尝试产物存在且 any_repaired=False（源侧仍缺）；trial_log R2 failure_mode=data_confounded。
10. R4 修复产物存在；trial_log R4 条目恰一条；sw_industries_audit.json 存在且 7 日系统缺口已登记。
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
    entry_id = "Q-CONFOUNDER-SCAN-2026Q4-R1"
    old_id = "Q-CONFOUNDER-SCAN-2026Q4"

    out = SW.run(force=True)
    check("written=True", out["written"] is True, str(out))
    check("json 存在", jf.exists())

    payload = json.loads(jf.read_text(encoding="utf-8"))
    confs = payload["confounders_claimed_vs_actual"]
    check("2 声称混杂源", len(confs) == 2, str(len(confs)))
    names = {c["name"] for c in confs}
    check("混杂源名齐全", names == {"801950_2017_2021_gap", "dist_high250_rolling250_toxicity"}, str(names))
    check("R4 后 801950 present / dist_high250 absent",
          next(c for c in confs if c["name"] == "801950_2017_2021_gap")["verdict"] == "present" and
          next(c for c in confs if c["name"] == "dist_high250_rolling250_toxicity")["verdict"] == "absent",
          str([(c["name"], c["verdict"]) for c in confs]))

    c801 = next(c for c in confs if c["name"] == "801950_2017_2021_gap")
    check("801950 audit gap n=1188", c801["audit_hard_gap"].get("n") == 1188, str(c801["audit_hard_gap"]))
    check("801950 CSV 缺口区间 0 行", c801["csv_rows_in_gap_range"] == 0, str(c801["csv_rows_in_gap_range"]))
    check("801950 覆盖 <0.95", c801["csv_row_coverage_over_entry_span"] < 0.95,
          str(c801["csv_row_coverage_over_entry_span"]))

    dh = next(c for c in confs if c["name"] == "dist_high250_rolling250_toxicity")
    # R4 修复后 dist_high250 应从 present 翻转为 absent（ratio≥0.5）
    check("dist_high250 R4 修复后 ratio>=0.5", dh["valid_ratio_h20"] >= 0.5, str(dh["valid_ratio_h20"]))
    check("dist_high250 R4 verdict=absent", dh["verdict"] == "absent", str(dh["verdict"]))
    check("dist_high250 valid IC 天 >=1311（R1 基线）", dh["valid_ic_days_h20"] >= 1311, str(dh["valid_ic_days_h20"]))

    am = payload["attribution_missing"]
    check("attribution 缺失率 >0（-1 编码）", am["point_in_time_missing_ratio"] > 0.1,
          str(am["point_in_time_missing_ratio"]))

    s = payload["summary"]
    check("summary n_present=1（801950 仍缺）", s["n_present"] == 1, str(s))
    check("summary n_absent=1（dist_high250 已修复）", s["n_absent"] == 1, str(s))
    check("summary n_repaired=0", s["n_repaired"] == 0, str(s))
    check("verdict 含 data_confounded", "data_confounded" in s["verdict"], s["verdict"])
    check("verdict 声明撤回初版", "撤回" in s["verdict"], s["verdict"])

    entries = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    te = [e for e in entries if e.get("id") == entry_id]
    check("trial_log R1 条目恰一条", len(te) == 1, str(len(te)))
    if te:
        check("failure_mode=data_confounded", te[0].get("failure_mode") == "data_confounded",
              str(te[0].get("failure_mode")))
        check("confounder_detail 非空", bool(te[0].get("confounder_detail")))
    check("历史初版条目仍在（append-only）", any(e.get("id") == old_id for e in entries))

    out2 = SW.run(force=False)
    check("幂等重跑 written=False", out2["written"] is False, str(out2))
    entries2 = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("幂等 trial 不重复", [e.get("id") for e in entries2].count(entry_id) == 1)

    # R2 修复尝试（联网只读探针的落盘产物；测试本身零网络，只读断言）
    ra = Path(DATA) / "research" / "confounder_sweep_q4_2026" / "repair_attempt_2026-12-17.json"
    check("R2 repair_attempt 产物存在", ra.exists(), str(ra))
    if ra.exists():
        rp = json.loads(ra.read_text(encoding="utf-8"))["repair"]
        check("R2 any_repaired=False", rp["any_repaired"] is False, str(rp.get("any_repaired")))
        pe_probe = rp["pe_801950_gap"]["probe"]
        check("R2 PE 探针 801950 count=0", pe_probe[0].get("count") == 0, str(pe_probe[0]))
        check("R2 all PE probes 无数据", all(not r.get("source_has_gap_data") for r in pe_probe),
              str([(r.get("code"), r.get("count")) for r in pe_probe]))
        sws = rp["sw_industries_missing"]["summary"]
        check("R2 31 行业重取成功", sws["fresh_ok_n"] == sws["codes_n"] == 31,
              str((sws.get("fresh_ok_n"), sws.get("codes_n"))))
        check("R2 历史缺失 cell 缓存=新源 4911", sws["historical_missing_cells_cache"] ==
              sws["historical_missing_cells_fresh"] == 4911,
              str((sws.get("historical_missing_cells_cache"), sws.get("historical_missing_cells_fresh"))))
        check("R2 历史缺失日期集合一致", sws["historical_missing_dates_identical_before_2026_11_30"] is True)
    te2 = [e for e in entries2 if e.get("id") == "Q-CONFOUNDER-SCAN-2026Q4-R2"]
    check("trial_log R2 条目恰一条", len(te2) == 1, str(len(te2)))
    if te2:
        check("R2 failure_mode=data_confounded", te2[0].get("failure_mode") == "data_confounded",
              str(te2[0].get("failure_mode")))

    # R4 修复产物断言
    r4jf = Path(DATA) / "research" / "confounder_sweep_q4_2026" / "repair_r4_2026-12-17.json"
    check("R4 repair 产物存在", r4jf.exists(), str(r4jf))
    if r4jf.exists():
        r4p = json.loads(r4jf.read_text(encoding="utf-8"))
        check("R4 n15_status=revival_candidate", r4p.get("n15_status") == "revival_candidate",
              str(r4p.get("n15_status")))
        check("R4 n21_status=data_confounded", r4p.get("n21_status") == "data_confounded",
              str(r4p.get("n21_status")))
        dh_r4 = r4p.get("dist_high250_rerun", {})
        check("R4 dist_high250 ratio>=0.5", dh_r4.get("valid_ratio_h20", 0) >= 0.5,
              str(dh_r4.get("valid_ratio_h20")))
    te4 = [e for e in entries2 if e.get("id") == "Q-CONFOUNDER-SCAN-2026Q4-R4"]
    check("trial_log R4 条目恰一条", len(te4) == 1, str(len(te4)))
    audit_p = Path(DATA) / "sw_industries_audit.json"
    check("sw_industries_audit.json 存在", audit_p.exists(), str(audit_p))
    if audit_p.exists():
        audit = json.loads(audit_p.read_text(encoding="utf-8"))
        check("audit 7日系统缺口已登记", len(audit.get("systematic_gap_dates", [])) == 7,
              str(len(audit.get("systematic_gap_dates", []))))
        check("audit total_interpolated > 0", audit.get("total_interpolated_days", 0) > 0,
              str(audit.get("total_interpolated_days")))

    print(f"[summary] confounders={[(c['name'], c['verdict']) for c in confs]} "
          f"n_present={s['n_present']} attribution_missing={am['point_in_time_missing_ratio']} fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
