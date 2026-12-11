# -*- coding: utf-8 -*-
"""directional_oos_v1 预登记契约：spec 解析 + 锁对账 + 族成员 + 协议要素齐全。

A2 未来 OOS 条件格终考（2026-12-11 深夜预登记）。运行：
    python -m tests.research_oos_spec
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite
from workbench.research.experiment import ExperimentSpec

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "specs" / "directional_oos_v1.json"
REGISTRY = ROOT / "specs" / "registry.json"
FAMILIES = ROOT / "specs" / "families.json"

EXPECTED_SIGNS = {
    ("margin_participation", 60): -1,
    ("rp", 20): 1,
    ("erp_attrib", 20): 1,
    ("qschsl", 60): -1,
}


def main() -> int:
    s = Suite("research oos spec")

    s.section("1/3 spec 解析与 schema")
    spec = ExperimentSpec.from_json(SPEC)
    s.check("name 正确", spec.name == "directional_oos_v1", spec.name)
    s.check("preregistered 非空", spec.preregistered)
    s.check("4 hypotheses", len(spec.hypotheses) == 4,
            str(len(spec.hypotheses)))
    sig = {(h.key, h.horizon): h.sign for h in spec.hypotheses}
    s.check("sign 对账（margin−1/rp+1/erp+1/qschsl−1）",
            sig == EXPECTED_SIGNS, str(sig))
    s.check("min_effect 全 5pp",
            all(h.min_effect_pp == 5.0 for h in spec.hypotheses))
    s.check("kind 全 odds", all(h.kind == "odds" for h in spec.hypotheses))

    s.section("2/3 锁对账（registry append-only，取最新非 legacy）")
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    entries = [e for e in reg["entries"]
               if e["name"] == "directional_oos_v1" and e["mode"] != "legacy"]
    s.check("存在非 legacy 锁条目", len(entries) >= 1, str(len(entries)))
    if entries:
        latest = max(entries, key=lambda e: e["locked_at"])
        s.check("spec_sha1 与当前 spec 一致",
                latest["spec_sha1"] == spec.sha1(),
                f"{latest['spec_sha1'][:12]} vs {spec.sha1()[:12]}")
        s.check("mode=confirmatory", latest["mode"] == "confirmatory",
                latest["mode"])
        s.check("预登记时刻 <= 锁定时刻",
                spec.preregistered_at <= latest.get("locked_at", ""),
                f"{spec.preregistered_at} vs {latest.get('locked_at')}")

    s.section("3/3 族与协议要素")
    fams = json.loads(FAMILIES.read_text(encoding="utf-8"))["families"]
    fam = fams.get("directional_oos_v1")
    s.check("族已登记", fam is not None)
    if fam:
        s.check("族成员 = [directional_oos_v1]",
                fam["members"] == ["directional_oos_v1"], str(fam["members"]))
        s.check("族 alpha=0.05", fam["alpha"] == 0.05)
    rules = spec.extra.get("decision_rules", {})
    s.check("decision_rules 四要素齐全",
            all(k in rules for k in ("pass", "fail", "monitoring", "family")),
            str(sorted(rules)))
    s.check("pass 判据含同号+BH+min_effect+n门槛",
            all(t in rules.get("pass", "")
                for t in ("sign", "q<0.05", "5.0", "n_signal>=30")),
            rules.get("pass", ""))
    sched = spec.extra.get("oos_schedule", {})
    s.check("首次正式复考 >=24 个月已锁",
            "2028-12-31" in sched.get("first_formal_evaluation", ""),
            sched.get("first_formal_evaluation", ""))
    s.check("stop_rule 已登记", "stop_rule" in sched and sched["stop_rule"])
    pw = spec.extra.get("power_disclosure_years_80pct", {})
    s.check("功效披露含 4 目标+方法",
            len(pw) >= 5 and "method" in pw, str(sorted(pw)))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
