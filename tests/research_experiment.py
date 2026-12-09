# -*- coding: utf-8 -*-
"""R4：实验 spec / manifest / payload / run artifacts / trial_log。

运行：python -m tests.research_experiment
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite, patched, temp_dir
from workbench.research import experiment as X
from workbench.research import report as R
from workbench.research import runner as RUN

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "specs" / "odds_2026Q4.json"


def main() -> int:
    s = Suite("research experiment")
    spec = X.ExperimentSpec.from_json(SPEC)

    s.section("1/3 spec 与 hash")
    s.check("12 个 hypothesis", len(spec.hypotheses) == 12, str(len(spec.hypotheses)))
    s.check("6 条序列", len(spec.series) == 6, str(spec.series))
    s.check("已预登记", spec.preregistered)
    s.check("sha1 稳定", spec.sha1() == X.ExperimentSpec.from_json(SPEC).sha1())
    s.check("canonical 稳定",
            X.canonical_json(spec.canonical())
            == X.canonical_json(X.ExperimentSpec.from_json(SPEC).canonical()))
    h = spec.hypotheses[0]
    try:
        X.ExperimentSpec(name="dup", as_of="2026-12-09", hypotheses=(h, h))
        ok, detail = False, "未抛错"
    except ValueError:
        ok, detail = True, ""
    s.check("重复 hypothesis 报错", ok, detail)
    s.check("min_balance 默认 0.5", spec.min_balance == 0.5, str(spec.min_balance))

    s.section("2/3 只读跑批与 payload")
    payload, manifest, results = RUN.run(spec, write=False, artifacts=False, trial_log=False)
    s.check("12 个结果", len(results) == 12, str(len(results)))
    s.check("manifest spec_sha1 一致", manifest.spec_sha1 == spec.sha1())
    s.check("manifest data_sha1 40 位", len(manifest.data_sha1) == 40,
            str(len(manifest.data_sha1)))
    s.check("payload meta 齐全",
            {"experiment", "as_of", "spec_sha1", "data_sha1", "n_cells",
             "n_tested", "n_gated", "n_verified"} <= set(payload["meta"]))
    s.check("本轮 0 verified", payload["meta"]["n_verified"] == 0,
            str(payload["meta"]["n_verified"]))
    s.check("by_key 6 组", len(payload["by_key"]) == 6, str(len(payload["by_key"])))
    s.check("JSON 严格可序列化",
            bool(json.dumps(payload, ensure_ascii=False, allow_nan=False)))
    s.check("结果含 balance", all("balance" in r.as_dict() for r in results))

    s.section("3/3 产物与 trial_log（临时目录）")
    with temp_dir() as tmp:
        with patched(R, DATA=tmp):
            paths = R.write_run_artifacts("test-run", spec, manifest, results,
                                          {"family_q_min": 0.1})
            ok = all(Path(paths[k]).exists() for k in ("manifest", "results", "report"))
            s.check("run artifacts 落盘", ok, str(paths))
            entry = R.append_trial_log(spec, manifest, {"family_q_min": 0.1}, "test")
            log = json.loads((tmp / "trial_log.json").read_text(encoding="utf-8"))
            s.check("trial_log append", log["entries"][-1]["spec_sha1"] == manifest.spec_sha1,
                    str(entry))
            s.check("trial_log 有 n_tests", "n_tests" in log["entries"][-1])

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
