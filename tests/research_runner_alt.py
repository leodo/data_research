# -*- coding: utf-8 -*-
"""R10：IC / 事件 runner（runner_alt）跑批契约。

运行：python -m tests.research_runner_alt
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite
from workbench.research import experiment as X
from workbench.research import runner_alt as RA

ROOT = Path(__file__).resolve().parents[1]
IC = ROOT / "specs" / "ic_2026Q4.json"
EV = ROOT / "specs" / "event_2026Q4.json"


def main() -> int:
    s = Suite("research runner_alt")
    if not (ROOT / "data" / "mood_data.json").exists():
        print("  SKIP  无生产 data/mood_data.json（CI 正常）")
        return s.finish()
    sic = X.ExperimentSpec.from_json(IC)
    sev = X.ExperimentSpec.from_json(EV)
    s.check("IC 20 格", len(sic.hypotheses) == 20, str(len(sic.hypotheses)))
    s.check("event 6 格", len(sev.hypotheses) == 6, str(len(sev.hypotheses)))
    s.check("IC 全是 ic", all(h.kind == "ic" for h in sic.hypotheses))
    s.check("event 全是 event", all(h.kind == "event" for h in sev.hypotheses))
    s.check("event tail 合法", all(h.tail in ("high", "low") for h in sev.hypotheses))

    p_ic, m_ic, r_ic = RA.run(sic, write=False, artifacts=False, trial_log=False)
    s.check("IC 20 格结果", len(r_ic) == 20, str(len(r_ic)))
    s.check("IC kind 标记", p_ic["meta"]["kind"] == "ic")
    s.check("IC q 已赋值", all(r.q is not None for r in r_ic))
    s.check("IC JSON 严格", bool(json.dumps(p_ic, ensure_ascii=False, allow_nan=False)))

    p_ev, m_ev, r_ev = RA.run(sev, write=False, artifacts=False, trial_log=False)
    s.check("event 6 格结果", len(r_ev) == 6, str(len(r_ev)))
    s.check("event kind 标记", p_ev["meta"]["kind"] == "event")
    s.check("event q 已赋值", all(r.q is not None for r in r_ev))
    s.check("event JSON 严格", bool(json.dumps(p_ev, ensure_ascii=False, allow_nan=False)))

    odds = X.ExperimentSpec(name="odds", as_of="2026-12-09", hypotheses=(
        X.Hypothesis("hs300", 1, 20, 1.0, kind="odds"),))
    try:
        RA.run(odds, write=False, artifacts=False, trial_log=False)
        ok, detail = False, "未拒绝"
    except SystemExit:
        ok, detail = True, ""
    s.check("runner_alt 拒绝 odds spec", ok, detail)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
