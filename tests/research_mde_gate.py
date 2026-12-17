# -*- coding: utf-8 -*-
"""P16 MDE 准入门禁契约测试（workbench.research.mde_gate）。

断言面：
1. admission_log.json 存在且 D1 队列 5 候选齐全；
2. 全部 5 候选 pass=False（连续族 MDE 门禁全灭）；
3. pass_rate=0.0，route 全为 extreme_family_or_deferred_pool；
4. mde_pp/threshold_pp 非 None 且 threshold=0.5×mde；
5. admit() 单元：expected>threshold 时 pass=True route=continuous_family_admit；
6. trial_log T_V4_P16-<month> failure_mode=not_applicable；
7. 幂等：无 force 重跑不重写、trial 不重复。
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
from workbench.research import mde_gate as MG  # noqa: E402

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
    entry_id = f"T_V4_P16-{month}"
    jf = Path(DATA) / "research" / "mde_gate" / "admission_log.json"
    trial_p = Path(DATA) / "trial_log.json"

    if trial_p.exists():
        _o = json.loads(trial_p.read_text(encoding="utf-8"))
        _o["entries"] = [e for e in _o.get("entries", []) if e.get("id") != entry_id]
        trial_p.write_text(json.dumps(_o, ensure_ascii=False, indent=1), encoding="utf-8")
    out = MG.run(force=True)
    check("written=True", out["written"] is True, str(out))
    check("trial_appended=True", out["trial_appended"] is True, str(out))
    check("json 存在", jf.exists())

    payload = json.loads(jf.read_text(encoding="utf-8"))
    b = payload["batch"]
    results = b["results"]
    check("D1 队列 5 候选", len(results) == 5, str(len(results)))
    check("全部 pass=False", all(r["pass"] is False for r in results),
          str([(r["factor"], r["pass"]) for r in results]))
    check("pass_rate=0.0", b["pass_rate"] == 0.0, str(b["pass_rate"]))
    check("route 全 extreme/deferred",
          all(r["route"] == "extreme_family_or_deferred_pool" for r in results),
          str(set(r["route"] for r in results)))

    for r in results:
        check(f"{r['factor']} mde_pp 非 None", r.get("mde_pp") is not None, str(r.get("mde_pp")))
        check(f"{r['factor']} threshold=0.5×mde",
              r.get("threshold_pp") is not None and abs(r["threshold_pp"] - 0.5 * r["mde_pp"]) < 0.01,
              f"thr={r.get('threshold_pp')} mde={r.get('mde_pp')}")

    # admit() 单元：大效应量应 pass
    unit = MG.admit(expected_effect_pp=50.0, n_days=2656, horizon=1, ratio=0.5)
    check("admit 单元大效应 pass=True", unit["pass"] is True, str(unit))
    check("admit 单元 route=continuous", unit["route"] == "continuous_family_admit", str(unit["route"]))
    unit2 = MG.admit(expected_effect_pp=0.1, n_days=2656, horizon=60, ratio=0.5)
    check("admit 单元小效应 pass=False", unit2["pass"] is False, str(unit2))
    check("admit 单元小效应 route=extreme", unit2["route"] == "extreme_family_or_deferred_pool", str(unit2))

    entries = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    te = [e for e in entries if e.get("id") == entry_id]
    check("trial_log 条目恰一条", len(te) == 1, str(len(te)))
    if te:
        check("failure_mode=not_applicable", te[0].get("failure_mode") == "not_applicable",
              str(te[0].get("failure_mode")))

    out2 = MG.run(force=False)
    check("幂等重跑 written=False", out2["written"] is False, str(out2))
    entries2 = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("幂等 trial 不重复", [e.get("id") for e in entries2].count(entry_id) == 1)

    print(f"[summary] n={len(results)} pass_rate={b['pass_rate']} verdict={b['verdict'][:60]} fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())