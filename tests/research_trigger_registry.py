# -*- coding: utf-8 -*-
"""P11 触发器登记册契约测试（workbench.research.trigger_registry）。

断言面（修订版 R1）：
1. registry.json 存在且 5 触发器齐全（第 4 个为 industry_ret_dispersion，非 P2 dist_high250）；
2. 每触发器 coverage_start/end/n_fired/base_rate 存在且 base_rate∈[0,1]；
3. redundancy_matrix 10 对（C(5,2)），lift = P(AB)/(P(A)P(B)) 对称，与手算对账；
4. residual_lift_conditional_on_strongest 非最强触发器有值；
5. strongest_trigger 是有效触发器名且 base_rate 最高；
6. verdict_detail 5 条、coverage_disclosure 5 键；
7. trial_log T_V4_P11-<month>-R1 条目 failure_mode=not_applicable；测试不删历史；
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
from workbench.research import trigger_registry as TR  # noqa: E402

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
    entry_id = f"T_V4_P11-{month}-R1"
    jf = Path(DATA) / "research" / "trigger_registry" / "registry.json"
    trial_p = Path(DATA) / "trial_log.json"

    out = TR.run(force=True)
    check("registry written=True", out["written"] is True, str(out))
    check("registry.json 存在", jf.exists())

    payload = json.loads(jf.read_text(encoding="utf-8"))
    triggers = payload["triggers"]
    expect_names = {"cn_stress", "divergence_h20", "lefttail_hv_margin",
                    "industry_ret_dispersion", "iv_inversion"}
    check("5 触发器齐全", set(triggers.keys()) == expect_names, str(set(triggers.keys())))

    for name, t in triggers.items():
        check(f"{name} base_rate∈[0,1]", 0 <= t["base_rate"] <= 1, str(t["base_rate"]))
        check(f"{name} n_fired>=0", t["n_fired"] >= 0)
        check(f"{name} coverage_start/end 存在", bool(t["coverage_start"]) and bool(t["coverage_end"]))

    rm = payload["redundancy_matrix"]
    check("redundancy_matrix 10 对", len(rm) == 10, str(len(rm)))
    for r in rm:
        for k in ("lift_a_given_b", "lift_b_given_a"):
            v = r.get(k)
            if v is not None:
                check(f"{r['a']}×{r['b']} {k}>=0", v >= 0, str(v))
        if r.get("lift_a_given_b") is not None:
            hand = r["p_ab"] / (r["p_a"] * r["p_b"])
            check(f"{r['a']}×{r['b']} lift=手算 P(AB)/(P(A)P(B))",
                  abs(r["lift_a_given_b"] - hand) <= 0.011, f"lift={r['lift_a_given_b']} hand={hand:.4f}")
            check(f"{r['a']}×{r['b']} lift 对称", r["lift_a_given_b"] == r["lift_b_given_a"],
                  f"{r['lift_a_given_b']} vs {r['lift_b_given_a']}")

    strongest = payload["strongest_trigger"]
    check("strongest_trigger 有效", strongest in expect_names, str(strongest))
    br = {k: v["base_rate"] for k, v in triggers.items()}
    check("strongest base_rate 最高", br[strongest] == max(br.values()), str(br))

    residual = payload["residual_lift_conditional_on_strongest"]
    non_null = {k: v for k, v in residual.items() if v is not None}
    check("残余 lift 非最强触发器有值", len(non_null) == 4, str(non_null))
    for k, v in residual.items():
        if k != strongest and v is not None:
            check(f"残余 lift {k}>0", v > 0, str(v))

    check("verdict_detail 5 条", len(payload["verdict_detail"]) == 5, str(len(payload["verdict_detail"])))
    check("coverage_disclosure 5 键", set(payload["coverage_disclosure"].keys()) == expect_names)

    entries = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    te = [e for e in entries if e.get("id") == entry_id]
    check("trial_log 条目恰一条", len(te) == 1, str(len(te)))
    if te:
        check("failure_mode=not_applicable", te[0].get("failure_mode") == "not_applicable",
              str(te[0].get("failure_mode")))
    check("历史初版条目仍在", any(e.get("id") == f"T_V4_P11-{month}" for e in entries))

    out2 = TR.run(force=False)
    check("幂等重跑 written=False", out2["written"] is False, str(out2))
    entries2 = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("幂等 trial 不重复", [e.get("id") for e in entries2].count(entry_id) == 1)

    print(f"[summary] strongest={strongest} base_rates={br} residual={non_null} fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
