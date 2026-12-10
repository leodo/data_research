# -*- coding: utf-8 -*-
"""W8b：覆盖扩展 exploratory 跑批编排契约。

覆盖：未测筛选、计划/spec 生成与确定性、dry-run 零写、独立 audit（不碰主
odds/ic/event audit）、汇总计数/状态分布、失败显式记 error、coverage.json
exploratory 轴 additive、spec 过期重写、CLI 退出码。

零网络、临时目录；绝不写仓库 data/ 或 specs/。

运行：python -m tests.research_coverage_run
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
from pathlib import Path

from tests._harness import Suite, read_json, temp_dir, write_json
from workbench.research import coverage as CV
from workbench.research import coverage_run as CR
from workbench.research import experiment as X

AS_OF = "2026-12-09"
REASON = "W8 覆盖扩展探索"
MAIN_AUDITS = ("odds_audit.json", "ic_audit.json", "event_audit.json")


# ---------------------------------------------------------------- fixtures
def _fixtures(root: Path) -> dict:
    """最小 data 目录：2 条 testable 未测 odds、2 条 testable 未测 ic。"""
    write_json(root / "verifiability.json", {
        "schema_version": 1,
        "meta": {"as_of": AS_OF},
        "rows": [
            {"key": "adv_share", "status": "testable"},
            {"key": "breadth_score", "status": "testable"},
            {"key": "downside_share", "status": "testable"},
            {"key": "pcr", "status": "low_power"},
            {"key": "trin", "status": "unbalanced"},
        ],
    })
    write_json(root / "odds_audit.json", {
        "schema_version": 1,
        "meta": {"experiment": "odds_2026Q4", "as_of": AS_OF,
                 "spec_sha1": "1" * 40, "generated_at": f"{AS_OF}T00:00:00Z"},
        "results": [{"key": "breadth_score", "h": 20, "p": 0.3, "q": 0.9,
                     "status": "null", "reason": "CI 可排除 min_effect"}],
    })
    write_json(root / "ic_audit.json", {
        "schema_version": 1,
        "meta": {"experiment": "ic_2026Q4", "as_of": AS_OF, "kind": "ic",
                 "spec_sha1": "2" * 40, "generated_at": f"{AS_OF}T00:00:00Z"},
        "results": [{"key": "downside_share", "h": 20, "p": 0.5, "q": 0.9}],
    })
    write_json(root / "event_audit.json", {
        "schema_version": 1,
        "meta": {"experiment": "event_2026Q4", "as_of": AS_OF, "kind": "event",
                 "spec_sha1": "3" * 40, "generated_at": f"{AS_OF}T00:00:00Z"},
        "results": [],
    })
    families = root / "families.json"
    write_json(families, {"_schema": 1, "families": {"testfam": {
        "desc": "测试族", "members": ["odds_2026Q4", "ic_2026Q4"], "alpha": 0.05}}})
    coverage = CV.build(data_dir=root, families_path=families)
    CV.write(coverage, root)
    return {"families": families, "coverage": coverage}


def _existing_spec(specdir: Path) -> Path:
    """现有 odds spec 的 as_of 口径（只用于 default_as_of）。"""
    path = specdir / "odds_2026Q4.json"
    write_json(path, {"name": "odds_2026Q4", "as_of": AS_OF})
    return path


def _ok_payload(kind: str, spec: dict, *, reason: str) -> dict:
    """模拟 runner/runner_alt 的 audit payload：首格 tested，其余 gated。"""
    hyps = spec["hypotheses"]
    results = []
    for i, h in enumerate(hyps):
        row = {"key": h["key"], "h": h["horizon"]}
        if i == 0:
            row.update({"p": 0.5, "q": 0.9})
            if kind == "odds":
                row["status"] = "null"
            else:
                row["verdict"] = "不显著"
        else:
            row.update({"p": None, "q": None})
            if kind == "odds":
                row["status"] = "insufficient"
        results.append(row)
    n_tested = sum(1 for r in results if r["p"] is not None)
    return {
        "meta": {
            "experiment": spec["name"], "as_of": spec["as_of"],
            "mode": "exploratory",
            "spec_sha1": hashlib.sha1(
                json.dumps(spec, sort_keys=True).encode("utf-8")).hexdigest(),
            "family": None,
            "n_series": len({h["key"] for h in hyps}),
            "n_cells": len(results), "n_tested": n_tested,
            "n_gated": len(results) - n_tested,
            "exploratory_reason": reason,
            "promotion_blocked_by": ["exploratory", "no_snapshot"],
            "global_q_min": None, "family_q_min": 0.9,
        },
        "results": results,
    }


def _fake_runner(calls: list, *, fail_kind: str | None = None):
    def invoke(kind, spec_path, stage_dir, reason):
        calls.append({"kind": kind, "spec_path": str(spec_path),
                      "stage": str(stage_dir), "reason": reason})
        if fail_kind == kind:
            raise SystemExit("缺少序列：['pretend']")
        spec = read_json(Path(spec_path))
        payload = _ok_payload(kind, spec, reason=reason)
        stage = Path(stage_dir)
        stage.mkdir(parents=True, exist_ok=True)
        write_json(stage / f"coverage_{kind}_audit.json", payload)
        return payload
    return invoke


def _run_main(argv: list[str], invoke=None) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = CR.main(argv, invoke=invoke)
    return code, buf.getvalue()


def _snapshot(root: Path) -> dict:
    """目录快照：相对路径 -> 内容 sha1；不存在返回空 dict。"""
    if not root.exists():
        return {}
    return {str(p.relative_to(root)).replace("\\", "/"):
            hashlib.sha1(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def _audit_snapshot(root: Path) -> dict:
    return {name: (root / name).read_bytes() for name in MAIN_AUDITS
            if (root / name).exists()}


# ---------------------------------------------------------------- cases
def _plan_case(s: Suite) -> None:
    with temp_dir("wb_covrun_plan_") as root:
        _fixtures(root)
        specdir = root / "specs"
        specdir.mkdir()
        _existing_spec(specdir)
        cov = CR.load_coverage(root)
        odds_keys = CR.select_keys(cov, "odds")
        ic_keys = CR.select_keys(cov, "ic")
        s.check("未测筛选 odds = testable && !odds.tested",
                odds_keys == ["adv_share", "downside_share"], str(odds_keys))
        s.check("未测筛选 ic = testable && !ic.tested",
                ic_keys == ["adv_share", "breadth_score"], str(ic_keys))
        s.check("已测过的 kind 不重复入 spec",
                "breadth_score" not in odds_keys and "downside_share" not in ic_keys,
                f"{odds_keys} / {ic_keys}")
        s.check("非 testable 不入选",
                "trin" not in odds_keys + ic_keys and "pcr" not in odds_keys + ic_keys,
                f"{odds_keys} / {ic_keys}")

        as_of = CR.resolve_as_of(cov, specdir)
        s.check("as_of 与现有 spec 一致", as_of == AS_OF, as_of)
        plan = CR.build_plan(cov, as_of=as_of, spec_dir=specdir)
        odds, ic = plan["kinds"]["odds"], plan["kinds"]["ic"]
        s.check("计划 horizon / 单元数",
                odds["horizons"] == [20, 60] and ic["horizons"] == [20, 60]
                and len(odds["spec"]["hypotheses"]) == 4
                and len(ic["spec"]["hypotheses"]) == 4,
                f"{odds['horizons']} {len(odds['spec']['hypotheses'])}")
        spec_o = odds["spec"]
        s.check("spec 名/as_of/preregistered_at 留空",
                spec_o["name"] == "coverage_odds_2026Q4"
                and spec_o["as_of"] == AS_OF
                and spec_o["preregistered_at"] == "", str(spec_o)[:120])
        signs = {(h["key"], h["horizon"]): h["sign"] for h in spec_o["hypotheses"]}
        s.check("赔率方向先验 = -catalog.stance",
                signs[("adv_share", 20)] == -1
                and signs[("downside_share", 60)] == 1, str(signs))
        s.check("赔率 60 日 min_effect 与现有 spec 同口径",
                all(h["min_effect_pp"] == (4.0 if h["horizon"] == 20 else 12.0)
                    for h in spec_o["hypotheses"]))
        s.check("IC spec 无方向、min_effect=0",
                all(h["sign"] == 1 and h["min_effect_pp"] == 0.0
                    for h in ic["spec"]["hypotheses"])
                and ic["spec"]["n_boot"] == 800)
        s.check("spec_sha1 预览稳定",
                odds["spec_sha1"] == CR.spec_from_dict(spec_o).sha1()
                and odds["spec_sha1"] == CR.spec_from_dict(
                    json.loads(CR.render_spec(spec_o))).sha1(),
                odds["spec_sha1"])
        s.check("spec 文本确定性",
                CR.render_spec(spec_o) == CR.render_spec(json.loads(
                    CR.render_spec(spec_o))))
        s.check("计划不写盘", not (specdir / "coverage_odds_2026Q4.json").exists())

    with temp_dir("wb_covrun_asof_") as root:
        _fixtures(root)
        specdir = root / "specs"          # 不存在 → 回退 coverage.as_of
        cov = CR.load_coverage(root)
        s.check("无现有 spec 时 as_of 回退 coverage.as_of",
                CR.resolve_as_of(cov, specdir) == AS_OF)
        s.check("显式 --as-of 优先",
                CR.resolve_as_of(cov, specdir, "2026-12-01") == "2026-12-01")
        try:
            CR.select_keys({}, "odds")
            ok, detail = False, "未报错"
        except CR.CoverageRunError as e:
            ok, detail = "keys" in str(e), str(e)
        s.check("coverage 无 keys → CoverageRunError", ok, detail)
        try:
            CR.select_keys(cov, "event")
            ok, detail = False, "未报错"
        except CR.CoverageRunError as e:
            ok, detail = "kind" in str(e), str(e)
        s.check("未知 kind → CoverageRunError", ok, detail)

    with temp_dir("wb_covrun_nocov_") as root:
        try:
            CR.load_coverage(root)
            ok, detail = False, "未报错"
        except CR.CoverageRunError as e:
            ok, detail = "coverage.json" in str(e), str(e)
        s.check("缺 coverage.json → CoverageRunError", ok, detail)
        code, text = _run_main(["--dry-run", "--data-dir", str(root)])
        s.check("CLI 缺 coverage exit 2 且不崩",
                code == 2 and "拒绝" in text, text)


def _dry_run_case(s: Suite) -> None:
    with temp_dir("wb_covrun_dry_") as root:
        _fixtures(root)
        specdir = root / "specs"
        before, before_specs = _snapshot(root), _snapshot(specdir)
        code, text = _run_main(["--dry-run", "--data-dir", str(root),
                                "--spec-dir", str(specdir)])
        s.check("dry-run exit 0", code == 0, text[-400:])
        s.check("dry-run 打印计划（keys/horizon/输出）",
                "n_keys=2" in text and "coverage_odds_2026Q4" in text
                and "coverage_audits" in text, text)
        s.check("dry-run 零写（数据目录）", _snapshot(root) == before)
        s.check("dry-run 不生成 spec", _snapshot(specdir) == before_specs)
        s.check("dry-run 不创建 coverage_audits",
                not (root / "research" / "coverage_audits").exists())


def _write_specs_case(s: Suite) -> None:
    with temp_dir("wb_covrun_specs_") as root:
        fx = _fixtures(root)
        specdir = root / "specs"
        code, text = _run_main(["--write-specs", "--data-dir", str(root),
                                "--spec-dir", str(specdir)])
        s.check("--write-specs exit 0", code == 0, text)
        op = specdir / "coverage_odds_2026Q4.json"
        ip = specdir / "coverage_ic_2026Q4.json"
        s.check("两份 spec 已生成", op.exists() and ip.exists(), text)
        parsed = X.ExperimentSpec.from_json(op)
        s.check("odds spec 可解析且 series 正确",
                parsed.series == ["adv_share", "downside_share"]
                and len(parsed.hypotheses) == 4
                and parsed.preregistered is False, str(parsed.series))
        parsed_ic = X.ExperimentSpec.from_json(ip)
        s.check("ic spec 可解析且 series 正确",
                parsed_ic.series == ["adv_share", "breadth_score"]
                and {h.kind for h in parsed_ic.hypotheses} == {"ic"})
        raw = op.read_text(encoding="utf-8")
        code2, text2 = _run_main(["--write-specs", "--data-dir", str(root),
                                  "--spec-dir", str(specdir)])
        s.check("重复 --write-specs 幂等（fresh 不重写）",
                code2 == 0 and op.read_text(encoding="utf-8") == raw
                and "fresh=" in text2, text2)

        # spec 被手改 → dry-run 标 stale 且零写；--run 先重写再跑
        op.write_text(raw + "\n", encoding="utf-8")
        before = _snapshot(specdir)
        code3, text3 = _run_main(["--dry-run", "--data-dir", str(root),
                                  "--spec-dir", str(specdir)])
        s.check("stale spec 在 dry-run 计划中标出",
                code3 == 0 and "(stale)" in text3, text3[-400:])
        s.check("dry-run 不修 stale spec", _snapshot(specdir) == before)

        calls: list[dict] = []
        out = CR.run_plan(root, spec_dir=specdir, invoke=_fake_runner(calls),
                          families_path=fx["families"])
        s.check("--run 前把 stale spec 重写为生成内容",
                str(op) in (out["spec_state"]["stale"] + out["spec_state"]["written"])
                and op.read_text(encoding="utf-8") == raw,
                str(out["spec_state"])[:300])


def _run_case(s: Suite) -> None:
    with temp_dir("wb_covrun_run_") as root:
        fx = _fixtures(root)
        specdir = root / "specs"
        before_audits = _audit_snapshot(root)
        calls: list[dict] = []
        out = CR.run_plan(root, spec_dir=specdir, invoke=_fake_runner(calls),
                          families_path=fx["families"])
        base = root / "research" / "coverage_audits"

        s.check("跑批按 odds→ic 调用且带 exploratory 理由",
                [c["kind"] for c in calls] == ["odds", "ic"]
                and all(c["reason"] == REASON for c in calls),
                str([(c["kind"], c["reason"]) for c in calls]))
        s.check("runner data_dir 指向独立 stage/<kind>",
                Path(calls[0]["stage"]) == base / "stage" / "odds"
                and Path(calls[1]["stage"]) == base / "stage" / "ic",
                str([c["stage"] for c in calls]))
        s.check("spec 由计划落盘", (specdir / "coverage_odds_2026Q4.json").exists()
                and (specdir / "coverage_ic_2026Q4.json").exists())

        odds_s = out["summaries"]["odds"]
        ic_s = out["summaries"]["ic"]
        s.check("汇总计数 n_cells/n_tested/n_gated",
                (odds_s["n_cells"], odds_s["n_tested"], odds_s["n_gated"]) == (4, 1, 3),
                str({k: odds_s[k] for k in ("n_cells", "n_tested", "n_gated")}))
        s.check("汇总 status 分布", odds_s["statuses"] == {"insufficient": 3, "null": 1},
                str(odds_s["statuses"]))
        s.check("汇总 keys_tested / keys_gated",
                odds_s["keys_tested"] == ["adv_share"]
                and odds_s["keys_gated"] == ["downside_share"],
                f"{odds_s['keys_tested']} / {odds_s['keys_gated']}")
        s.check("IC 汇总无五态但记 verdict 分布",
                ic_s["statuses"] == {} and ic_s["verdicts"] == {"不显著": 1},
                str((ic_s["statuses"], ic_s["verdicts"])))
        s.check("汇总文件落盘 data/research/coverage_audits/<kind>.json",
                read_json(base / "odds.json")["n_tested"] == 1
                and read_json(base / "ic.json")["n_cells"] == 4)
        s.check("stage audit 独立落盘且被记录",
                odds_s["audit"] == "research/coverage_audits/stage/odds/"
                                    "coverage_odds_audit.json"
                and (base / "stage" / "odds" / "coverage_odds_audit.json").exists()
                and len(odds_s["audit_sha256"]) == 64,
                odds_s["audit"])

        after_audits = _audit_snapshot(root)
        s.check("主 odds/ic/event audit 逐字节未变", after_audits == before_audits)
        s.check("主 audit 未被归档/覆盖", not (root / "audits").exists())
        s.check("未写 trial_log / 主目录产物泄漏",
                not (root / "trial_log.json").exists()
                and not (root / "coverage_odds_audit.json").exists())

        cov = read_json(root / "research" / "coverage.json")
        s.check("coverage.json exploratory 轴 additive",
                cov["exploratory"]["available"] is True
                and cov["exploratory"]["counts"]["odds"]["n_tested"] == 1
                and cov["exploratory"]["counts"]["ic"]["n_cells"] == 4,
                str(cov["exploratory"]["counts"]))
        s.check("confirmatory counts 不被 exploratory 改写",
                cov["counts"] == fx["coverage"]["counts"],
                f"{cov['counts']} vs {fx['coverage']['counts']}")
        chk = CV.check(data_dir=root, families_path=fx["families"])
        s.check("重建后 coverage --check 通过", chk["ok"], str(chk["errors"]))
        s.check("成功跑批 errors 为空", out["errors"] == [], str(out["errors"]))

        code, text = _run_main(["--run", "--data-dir", str(root),
                                "--spec-dir", str(specdir),
                                "--families", str(fx["families"])],
                               invoke=_fake_runner(calls))
        s.check("CLI --run exit 0 且打印汇总",
                code == 0 and "n_tested=1" in text, text[-500:])


def _failure_case(s: Suite) -> None:
    with temp_dir("wb_covrun_fail_") as root:
        fx = _fixtures(root)
        specdir = root / "specs"
        calls: list[dict] = []
        out = CR.run_plan(root, spec_dir=specdir,
                          invoke=_fake_runner(calls, fail_kind="odds"),
                          families_path=fx["families"])
        odds_s = out["summaries"]["odds"]
        s.check("跑批失败显式记录 error（不伪造数字）",
                odds_s["status"] == "error" and "缺少序列" in odds_s["error"]
                and odds_s["n_tested"] is None and odds_s["cells"] == [],
                str({k: odds_s[k] for k in ("status", "error", "n_tested")}))
        s.check("失败也落盘审计汇总",
                read_json(root / "research" / "coverage_audits" / "odds.json")["error"]
                .startswith("缺少序列"))
        s.check("另一个 kind 不受影响", out["summaries"]["ic"]["status"] == "ok")
        s.check("errors 汇总含 kind 前缀",
                any(e.startswith("odds:") for e in out["errors"]), str(out["errors"]))

        code, text = _run_main(["--run", "--data-dir", str(root),
                                "--spec-dir", str(specdir),
                                "--families", str(fx["families"])],
                               invoke=_fake_runner([], fail_kind="odds"))
        s.check("CLI --run 有失败 → exit 2", code == 2, text[-400:])


def _no_keys_case(s: Suite) -> None:
    with temp_dir("wb_covrun_nokeys_") as root:
        fx = _fixtures(root)
        cov = read_json(root / "research" / "coverage.json")
        for key in ("adv_share", "breadth_score"):
            cov["keys"][key]["ic"]["tested"] = True
        write_json(root / "research" / "coverage.json", cov)
        before_cov = (root / "research" / "coverage.json").read_bytes()
        specdir = root / "specs"
        calls: list[dict] = []
        out = CR.run_plan(root, spec_dir=specdir, invoke=_fake_runner(calls),
                          update_coverage=False)
        s.check("某 kind 无未测 key → no_keys 汇总且不调用 runner",
                out["summaries"]["ic"]["status"] == "no_keys"
                and [c["kind"] for c in calls] == ["odds"],
                str((out["summaries"]["ic"]["status"], [c["kind"] for c in calls])))
        s.check("无 key 的 kind 不生成 spec",
                not (specdir / "coverage_ic_2026Q4.json").exists()
                and (specdir / "coverage_odds_2026Q4.json").exists())
        s.check("no_keys 不重建 coverage（--no-update-coverage 零写）",
                (root / "research" / "coverage.json").read_bytes() == before_cov)
        s.check("families fixture 未污染", fx["families"].exists())


def main() -> int:
    s = Suite("research coverage run")
    _plan_case(s)
    _dry_run_case(s)
    _write_specs_case(s)
    _run_case(s)
    _failure_case(s)
    _no_keys_case(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
