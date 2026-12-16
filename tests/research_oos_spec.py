# -*- coding: utf-8 -*-
"""directional_oos_v1 预登记契约：spec 解析 + 锁对账 + 族成员 + 协议要素齐全
+ stop_rule_revision_v1 修订块对账（2026-12-16 用户批准，预登记式：原 stop_rule 文本一字不改）。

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

# 2026-12-16 stop_rule_revision_v1 修订对账常量（锁链全链对账见 2/4 节）：
# LOCKED_SHA1_PREREG = registry 锁链上修订前锁条目 sha1（最新 relock 的 supersedes 目标，历史证据不动）；
# SPEC_SHA1_REV1 = 修订后整文件 sha1 = registry 最新非 legacy relock 条目 sha1。
# 修订时刻 2026-12-16T14:47:20+08:00，原因：V3-P4 regime
# 正式化——PRIMARY 低波动下跌子格 holdout +22.52pp（p=0.01，n=32）确证 vs 低波动上涨 −41.44pp
# 翻转，整格 stop_rule 实测不触发（backlog N19；DIRECTIONAL_V1_RESULTS §5 补遗第 2 条）。
LOCKED_SHA1_PREREG = "53e1a707a3856c3ba348b5f9b2feaaf045c75363"
SPEC_SHA1_REV1 = "5c2ed783872dc4e55e9e8ef2601fb4423db04b21"
# 2026-12-16T15:13:19+08:00 relock v2：basis_note 修订（V3_P10 bond10 扩展回 2002，
# rp/erp 生产口径起点 2010→2002；矩阵窗与终考单行 n 不变披露）。锁链：
# PREREG(53e1a707) → REV1(5c2ed783, stop_rule_revision_v1) → REV2(fdd22042e8cb, basis_note)。
SPEC_SHA1_REV2 = "fdd22042e8cbf017b33dc22455573ee7bfca3761"
ORIG_STOP_RULE = ("PRIMARY/SECONDARY 格连续 2 个年度轨迹翻转且 n>=100 "
                  "→ 降级为 monitoring 并登记 negative backlog")


def main() -> int:
    s = Suite("research oos spec")

    s.section("1/4 spec 解析与 schema")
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

    s.section("2/4 锁对账（registry append-only，取最新非 legacy）")
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    entries = [e for e in reg["entries"]
               if e["name"] == "directional_oos_v1" and e["mode"] != "legacy"]
    s.check("存在非 legacy 锁条目", len(entries) >= 1, str(len(entries)))
    if entries:
        latest = max(entries, key=lambda e: e["locked_at"])
        # 2026-12-16 锁链全链对账（registry append-only）：
        # 最新非 legacy 条目 = REV2（basis_note relock）；链上 REV2.supersedes=REV1、
        # REV1.supersedes=PREREG（历史证据不动）；spec.sha1() 与 REV2 一致。
        s.check("registry 最新锁条目 = REV2 sha1（basis_note relock）",
                latest["spec_sha1"] == SPEC_SHA1_REV2,
                latest["spec_sha1"][:12])
        s.check("锁链 REV2.supersedes = REV1 sha1",
                latest.get("supersedes") == SPEC_SHA1_REV1,
                str(latest.get("supersedes"))[:12])
        rev1 = [e for e in entries if e["spec_sha1"] == SPEC_SHA1_REV1]
        prereg = [e for e in entries if e["spec_sha1"] == LOCKED_SHA1_PREREG]
        s.check("链上 REV1 条目存在且 supersedes=PREREG（append-only）",
                len(rev1) >= 1 and len(prereg) >= 1
                and any(e.get("supersedes") == LOCKED_SHA1_PREREG for e in rev1),
                f"rev1={len(rev1)} prereg={len(prereg)}")
        s.check("spec_sha1 = 最新登记值（SPEC_SHA1_REV2）",
                spec.sha1() == SPEC_SHA1_REV2,
                f"{spec.sha1()[:12]} vs {SPEC_SHA1_REV2[:12]}")
        s.check("mode=confirmatory", latest["mode"] == "confirmatory",
                latest["mode"])
        s.check("预登记时刻 <= 锁定时刻",
                spec.preregistered_at <= latest.get("locked_at", ""),
                f"{spec.preregistered_at} vs {latest.get('locked_at')}")

    s.section("3/4 族与协议要素")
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

    s.section("4/4 stop_rule_revision_v1 修订块（2026-12-16 用户批准）")
    rev = spec.extra.get("stop_rule_revision_v1")
    s.check("revision 块存在且为 dict", isinstance(rev, dict), str(type(rev)))
    if isinstance(rev, dict):
        s.check("revision 块含四键 ts/basis/changes/original_stop_rule_untouched",
                all(k in rev for k in ("ts", "basis", "changes",
                                       "original_stop_rule_untouched")),
                str(sorted(rev)))
        ch = rev.get("changes") or {}
        s.check("changes 含三键 sub_cell_evaluation/flip_year_exclusion/card_boundary",
                all(k in ch for k in ("sub_cell_evaluation", "flip_year_exclusion",
                                       "card_boundary")), str(sorted(ch)))
        s.check("original_stop_rule_untouched = true",
                rev.get("original_stop_rule_untouched") is True,
                repr(rev.get("original_stop_rule_untouched")))
        s.check("ts 带 +08:00 时区", "+08:00" in str(rev.get("ts", "")),
                str(rev.get("ts")))
        s.check("basis 引用 N19 与 regime_formal",
                "N19" in str(rev.get("basis", ""))
                and "regime_formal" in str(rev.get("basis", "")),
                str(rev.get("basis")))
    s.check("原 stop_rule 文本一字不改（与 revision 块并存）",
            sched.get("stop_rule") == ORIG_STOP_RULE, repr(sched.get("stop_rule")))
    s.check("顶层字段未变",
            (spec.name, spec.as_of, spec.preregistered_at, spec.alpha, spec.author)
            == ("directional_oos_v1", "2026-12-11", "2026-12-11T22:30:00+08:00",
                0.05, "lead"), str((spec.as_of, spec.preregistered_at)))
    s.check("extra 键集合 = 修订前 9 键 + stop_rule_revision_v1",
            set(spec.extra) == {"protocol_version", "cell_definitions",
                                "decision_rules", "oos_schedule", "regime_check",
                                "power_disclosure_years_80pct", "basis_note",
                                "contamination_note", "evidence_anchors",
                                "stop_rule_revision_v1"}, str(sorted(spec.extra)))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
