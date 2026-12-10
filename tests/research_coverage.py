# -*- coding: utf-8 -*-
"""W8 §3：研究覆盖矩阵（coverage.json）契约。

覆盖：计数与 audit/verifiability 独立对账、per-key tested/verdict/missing、
``--check`` 对账、确定性重建、family 成员缺失降级、CLI 退出码。

零网络、临时目录；绝不写仓库 data/。

运行：python -m tests.research_coverage
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from tests._harness import Suite, temp_dir
from workbench.research import coverage as CV

STALE = "0" * 64
AS_OF = "2026-12-10"


def _write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")


def _audit(experiment: str, as_of: str, results: list[dict],
           kind: str | None = None) -> dict:
    meta = {"experiment": experiment, "as_of": as_of,
            "spec_sha1": (experiment * 4)[:40],
            "generated_at": f"{as_of}T00:00:00Z"}
    if kind:
        meta["kind"] = kind
    return {"schema_version": 1, "meta": meta, "results": results}


def _fixtures(root: Path, as_of: str = AS_OF) -> Path:
    """6 个 key × 4 个 family 成员的最小覆盖输入；返回 families.json 路径。"""
    _write_json(root / "verifiability.json", {
        "schema_version": 1,
        "meta": {"as_of": as_of},
        "rows": [
            {"key": "below_net_ratio", "status": "unbalanced"},
            {"key": "bottom_score", "status": "testable"},
            {"key": "composite", "status": "unbalanced"},
            {"key": "rsi14", "status": "testable"},
            {"key": "pcr", "status": "low_power"},
            {"key": "adv_share", "status": "testable"},
        ],
    })
    _write_json(root / "odds_audit.json", _audit("odds_2026Q4", as_of, [
        {"key": "below_net_ratio", "h": 20, "p": None, "q": None,
         "status": "insufficient", "reason": "尾部分组不平衡：n_lo=66",
         "balance": 0.04},
        {"key": "below_net_ratio", "h": 60, "p": None, "q": None,
         "status": "insufficient", "reason": "尾部分组不平衡：n_lo=66",
         "balance": 0.04},
        {"key": "bottom_score", "h": 20, "p": 0.26, "q": 0.6112,
         "status": "null", "reason": "CI 可排除 min_effect", "balance": 0.55},
        {"key": "bottom_score", "h": 60, "p": 0.489, "q": 0.6112,
         "status": "null", "reason": "CI 可排除 min_effect", "balance": 0.55},
        {"key": "rsi14", "h": 20, "p": 0.9, "q": 0.95,
         "status": "weak", "reason": "未达 verified 的显著性/幅度"},
    ]))
    _write_json(root / "odds_audit_alt.json", _audit("odds_2026Q4_alt", as_of, [
        {"key": "below_net_ratio", "h": 20, "p": 0.248, "q": 0.969,
         "status": "null", "reason": "CI 可排除 min_effect"},
        {"key": "below_net_ratio", "h": 60, "p": 0.607, "q": 0.969,
         "status": "null", "reason": "CI 可排除 min_effect"},
    ]))
    _write_json(root / "ic_audit.json", _audit("ic_2026Q4", as_of, [
        {"key": "bottom_score", "h": 20, "p": 0.5, "q": 0.9},
        {"key": "bottom_score", "h": 60, "p": 0.6, "q": 0.9},
        {"key": "composite", "h": 20, "p": 0.9, "q": 0.99},
    ], kind="ic"))
    _write_json(root / "event_audit.json", _audit("event_2026Q4", as_of, [
        {"key": "below_net_ratio", "h": 60, "p": 0.64, "q": 0.9525},
        {"key": "bottom_score", "h": 60, "p": 0.6, "q": 0.95},
    ], kind="event"))
    families = {"_schema": 1, "families": {
        "testfam": {"desc": "测试族", "alpha": 0.05,
                    "members": ["odds_2026Q4", "odds_2026Q4_alt",
                                "ic_2026Q4", "event_2026Q4"]},
    }}
    path = root / "families.json"
    _write_json(path, families)
    return path


def _load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _reconcile_counts(root: Path) -> dict:
    """独立按 audit/verifiability 原始文件重算计数（不经过 coverage 内部函数）。"""
    ver = _load(root / "verifiability.json")
    keys = {r["key"] for r in ver["rows"]}
    tested = {"odds": set(), "ic": set(), "event": set()}
    for path in sorted(root.glob("*_audit*.json")):
        obj = _load(path)
        meta = obj.get("meta") or {}
        kind = meta.get("kind") or "odds"
        for row in obj.get("results") or []:
            if row.get("p") is not None and row.get("key") in keys:
                tested.setdefault(kind, set()).add(row["key"])
    return {
        "testable": sum(1 for r in ver["rows"] if r.get("status") == "testable"),
        "odds_tested": len(tested["odds"]),
        "ic_tested": len(tested["ic"]),
        "event_tested": len(tested["event"]),
    }


def _contract_case(s: Suite) -> None:
    with temp_dir("wb_coverage_") as root:
        fam_path = _fixtures(root)
        payload = CV.build(data_dir=root, families_path=fam_path)
        keys, counts = payload["keys"], payload["counts"]

        s.check("schema/family/as_of", payload["_schema"] == 1 and
                payload["family"] == "testfam" and payload["as_of"] == AS_OF,
                f"{payload['_schema']}/{payload['family']}/{payload['as_of']}")
        s.check("key 覆盖 verifiability 全量",
                set(keys) == {"below_net_ratio", "bottom_score", "composite",
                              "rsi14", "pcr", "adv_share"}, str(sorted(keys)))
        expected_counts = _reconcile_counts(root)
        s.check("counts 与 audit/verifiability 对账", counts == expected_counts,
                f"{counts} vs {expected_counts}")
        s.check("设计口径计数", counts == {"testable": 3, "odds_tested": 3,
                                          "ic_tested": 2, "event_tested": 2},
                str(counts))
        s.check("expected_h 来自族内实际用过的 horizon",
                payload["meta"]["expected_h"] == {"odds": [20, 60],
                                                  "ic": [20, 60], "event": [60]},
                str(payload["meta"]["expected_h"]))
        s.check("family 成员审计齐全", payload["meta"]["missing_members"] == []
                and payload["meta"]["n_members"] == 4, str(payload["meta"]))

        bn = keys["below_net_ratio"]
        s.check("破净：主口径不可测但 alt 测出 → odds.tested=true",
                bn["odds"]["tested"] is True and bn["odds"]["n_tested"] == 2 and
                bn["odds"]["h"] == [20, 60] and
                bn["odds"]["tested_h"] == [20, 60], str(bn["odds"]))
        s.check("破净：states 覆盖全部审计格（含未测格）",
                bn["odds"]["states"] == {"insufficient": 2, "null": 2},
                str(bn["odds"]["states"]))
        s.check("破净：reason 取未测格原因",
                "尾部分组不平衡" in bn["odds"]["reason"], bn["odds"]["reason"])
        s.check("破净：verdict 取主成员（odds_2026Q4）五态",
                bn["verdict"] == "insufficient", bn["verdict"])
        s.check("破净：IC 未测 → missing 标出可供排期",
                bn["ic"]["tested"] is False and bn["missing"] == ["ic_20", "ic_60"],
                str(bn["missing"]))
        s.check("破净：event 有 tested/best_q",
                bn["event"]["tested"] is True and bn["event"]["best_q"] == 0.9525,
                str(bn["event"]))

        bs = keys["bottom_score"]
        s.check("底共振：三 kind 都测过且无缺失",
                bs["odds"]["tested"] and bs["ic"]["tested"] and bs["event"]["tested"]
                and bs["missing"] == [] and bs["verdict"] == "null", str(bs))
        s.check("底共振：best_q 为族内最小 q",
                bs["odds"]["best_q"] == 0.6112 and bs["ic"]["best_q"] == 0.9 and
                bs["event"]["best_q"] == 0.95, str(bs))
        rsi = keys["rsi14"]
        s.check("rsi14：weak 全量汇总", rsi["verdict"] == "weak" and
                rsi["missing"] == ["odds_60", "ic_20", "ic_60", "event_60"],
                str(rsi["missing"]))
        comp = keys["composite"]
        s.check("composite：只测过 IC → verdict n/a 且列出其余缺口",
                comp["verdict"] == "n/a" and comp["ic"]["tested"] is True and
                comp["missing"] == ["odds_20", "odds_60", "ic_60", "event_60"],
                str(comp["missing"]))
        s.check("未测 key 的 missing 覆盖全部族内 horizon",
                keys["pcr"]["missing"] == ["odds_20", "odds_60", "ic_20", "ic_60",
                                           "event_60"], str(keys["pcr"]["missing"]))
        s.check("verdict 枚举封闭",
                all(k["verdict"] in ("verified", "weak", "null", "insufficient", "n/a")
                    for k in keys.values()),
                str({k["verdict"] for k in keys.values()}))
        schedule = sorted(k for k, v in keys.items()
                          if v["verifiability"] == "testable" and not v["odds"]["tested"])
        s.check("排期列表 = testable && !odds.tested", schedule == ["adv_share"],
                str(schedule))

        # 确定性（同输入同 payload / 同字节）
        payload2 = CV.build(data_dir=root, families_path=fam_path)
        s.check("构建确定性",
                json.dumps(payload, sort_keys=True, ensure_ascii=False) ==
                json.dumps(payload2, sort_keys=True, ensure_ascii=False))
        out = CV.write(payload, root)
        s.check("落盘路径 data/research/coverage.json",
                out == root / "research" / "coverage.json" and out.exists(), str(out))
        raw1 = out.read_text(encoding="utf-8")
        CV.write(payload2, root)
        s.check("重建同字节", raw1 == out.read_text(encoding="utf-8"))

        # --check：一致 → OK；任何一处被改 → 红
        good = CV.check(data_dir=root, families_path=fam_path)
        s.check("--check 对账通过", good["ok"] and good["errors"] == [], str(good["errors"]))
        s.check("CLI 构建 exit 0",
                CV.main(["--data-dir", str(root), "--families", str(fam_path)]) == 0)
        s.check("CLI --check exit 0",
                CV.main(["--data-dir", str(root), "--families", str(fam_path),
                         "--check"]) == 0)

        tampered = _load(out)
        tampered["counts"]["odds_tested"] = 99
        _write_json(out, tampered)
        bad = CV.check(data_dir=root, families_path=fam_path)
        s.check("counts 被改 → --check 红",
                not bad["ok"] and any("counts" in e for e in bad["errors"]),
                str(bad["errors"]))
        s.check("CLI --check 不一致 exit 2",
                CV.main(["--data-dir", str(root), "--families", str(fam_path),
                         "--check"]) == 2)

        tampered = _load(out)
        tampered["keys"]["bottom_score"]["odds"]["tested"] = False
        _write_json(out, tampered)
        bad = CV.check(data_dir=root, families_path=fam_path)
        s.check("per-key tested 被改 → --check 红",
                not bad["ok"] and any("bottom_score.odds.tested" in e
                                      for e in bad["errors"]), str(bad["errors"]))

        tampered = _load(out)
        tampered["keys"]["rsi14"]["missing"] = []
        _write_json(out, tampered)
        bad = CV.check(data_dir=root, families_path=fam_path)
        s.check("missing 被改 → --check 红",
                not bad["ok"] and any("rsi14.missing" in e for e in bad["errors"]),
                str(bad["errors"]))

        # family 成员 audit 缺失：降级不崩，但 --check 对账必须红（输入变了）
        CV.write(payload, root)
        (root / "ic_audit.json").unlink()
        degraded = CV.build(data_dir=root, families_path=fam_path)
        s.check("缺成员 audit：降级不崩并显式记录",
                degraded["meta"]["missing_members"] == ["ic_2026Q4"] and
                degraded["counts"]["ic_tested"] == 0, str(degraded["meta"]))
        bad = CV.check(data_dir=root, families_path=fam_path)
        s.check("缺成员 audit → --check 对账红", not bad["ok"], str(bad["errors"]))


def _exploratory_summary(kind: str, *, n_series: int, n_cells: int,
                         n_tested: int) -> dict:
    """W8b ``coverage_audits/<kind>.json`` 的最小汇总（只做 additive 轴契约）。"""
    return {
        "schema_version": 1, "kind": kind, "status": "ok", "mode": "exploratory",
        "reason": "W8 覆盖扩展探索",
        "spec_name": f"coverage_{kind}_2026Q4",
        "spec_sha1": hashlib.sha1(kind.encode("utf-8")).hexdigest(),
        "as_of": AS_OF, "generated_at": f"{AS_OF}T00:00:00Z",
        "n_series": n_series, "n_cells": n_cells, "n_tested": n_tested,
        "n_gated": n_cells - n_tested,
        "statuses": {"null": n_tested} if kind == "odds" else {},
        "verdicts": {} if kind == "odds" else {"不显著": n_tested},
        "keys_tested": ["adv_share"], "keys_gated": [],
        "audit": f"research/coverage_audits/{kind}.json",
        "audit_sha256": "9" * 64,
        "promotion_blocked_by": ["exploratory", "no_snapshot"],
        "global_q_min": None, "family_q_min": 0.9,
        "errors": [], "error": "",
    }


def _exploratory_case(s: Suite) -> None:
    """W8b：coverage_audits 汇总作为 additive 轴计入 coverage 报告（不改主计数）。"""
    with temp_dir("wb_coverage_expl_") as root:
        fam_path = _fixtures(root)
        base = CV.build(data_dir=root, families_path=fam_path)
        ex = base["exploratory"]
        s.check("无 exploratory 汇总：available=False、无 warnings",
                ex["available"] is False and ex["audits"] == {}
                and ex["warnings"] == [] and
                ex["counts"]["odds"]["n_tested"] is None, str(ex["counts"]))
        CV.write(base, root)
        s.check("基线 --check 通过（无 exploratory）",
                CV.check(data_dir=root, families_path=fam_path)["ok"])

        expl = root / "research" / "coverage_audits"
        expl.mkdir(parents=True)
        _write_json(expl / "odds.json",
                    _exploratory_summary("odds", n_series=2, n_cells=4, n_tested=3))
        _write_json(expl / "ic.json",
                    _exploratory_summary("ic", n_series=1, n_cells=2, n_tested=2))
        payload = CV.build(data_dir=root, families_path=fam_path)
        ex = payload["exploratory"]
        s.check("exploratory 汇总计数可查",
                ex["available"] is True and ex["counts"]["odds"] == {
                    "status": "ok", "n_series": 2, "n_cells": 4,
                    "n_tested": 3, "n_gated": 1}
                and ex["counts"]["ic"]["n_tested"] == 2, str(ex["counts"]))
        s.check("exploratory 不改 confirmatory counts/keys（additive）",
                payload["counts"] == base["counts"]
                and payload["keys"] == base["keys"])
        s.check("exploratory 稳定字段（mode/spec/文件/keys）",
                ex["audits"]["odds"]["mode"] == "exploratory"
                and ex["audits"]["odds"]["spec_name"] == "coverage_odds_2026Q4"
                and ex["audits"]["odds"]["file"] == "research/coverage_audits/odds.json"
                and ex["audits"]["odds"]["keys_tested"] == ["adv_share"],
                str(ex["audits"]["odds"])[:300])
        CV.write(payload, root)
        good = CV.check(data_dir=root, families_path=fam_path)
        s.check("含 exploratory 的 --check 通过", good["ok"], str(good["errors"]))

        stored = _load(root / "research" / "coverage.json")
        stored["exploratory"]["audits"]["odds"]["n_tested"] = 99
        _write_json(root / "research" / "coverage.json", stored)
        bad = CV.check(data_dir=root, families_path=fam_path)
        s.check("exploratory 被改 → --check 红",
                not bad["ok"] and any("exploratory" in e for e in bad["errors"]),
                str(bad["errors"]))
        CV.write(payload, root)

        (expl / "odds.json").write_text("{broken", encoding="utf-8")
        degraded = CV.build(data_dir=root, families_path=fam_path)
        dex = degraded["exploratory"]
        s.check("损坏的 exploratory 汇总降级为 warnings（不崩）",
                dex["available"] is True and set(dex["audits"]) == {"ic"}
                and any("odds" in w for w in dex["warnings"]), str(dex["warnings"]))
        bad = CV.check(data_dir=root, families_path=fam_path)
        s.check("汇总损坏 → --check 红", not bad["ok"], str(bad["errors"]))


def _error_case(s: Suite) -> None:
    with temp_dir("wb_coverage_err_") as root:
        fam_path = root / "families.json"
        _write_json(fam_path, {"_schema": 1, "families": {
            "testfam": {"members": ["odds_2026Q4"], "alpha": 0.05}}})
        try:
            CV.build(data_dir=root, families_path=fam_path)
            ok, detail = False, "未报错"
        except CV.CoverageError as e:
            ok, detail = "verifiability" in str(e), str(e)
        s.check("缺 verifiability → CoverageError", ok, detail)
        s.check("CLI 缺输入 exit 2",
                CV.main(["--data-dir", str(root), "--families", str(fam_path)]) == 2)

        _fixtures(root)
        try:
            CV.build(data_dir=root, families_path=fam_path, family="nope")
            ok, detail = False, "未报错"
        except CV.CoverageError as e:
            ok, detail = "未定义的 family" in str(e), str(e)
        s.check("未知 family → CoverageError", ok, detail)
        s.check("CLI 未知 family exit 2",
                CV.main(["--data-dir", str(root), "--families", str(fam_path),
                         "--family", "nope"]) == 2)

        empty_fams = root / "empty_families.json"
        _write_json(empty_fams, {"_schema": 1, "families": {}})
        try:
            CV.build(data_dir=root, families_path=empty_fams)
            ok, detail = False, "未报错"
        except CV.CoverageError as e:
            ok, detail = "没有任何 family" in str(e), str(e)
        s.check("无 family 定义 → CoverageError", ok, detail)


def _foreign_key_case(s: Suite) -> None:
    """audit 里出现 verifiability 未覆盖的 key：忽略并告警，不污染 horizon/计数。"""
    with temp_dir("wb_coverage_foreign_") as root:
        fam_path = _fixtures(root)
        ic = _load(root / "ic_audit.json")
        ic["results"].append({"key": "unknown_key", "h": 120, "p": 0.5, "q": 0.9})
        _write_json(root / "ic_audit.json", ic)
        payload = CV.build(data_dir=root, families_path=fam_path)
        s.check("野 key 不污染 expected_h",
                payload["meta"]["expected_h"] == {"odds": [20, 60],
                                                  "ic": [20, 60], "event": [60]},
                str(payload["meta"]["expected_h"]))
        s.check("野 key 记入 warnings", any("未覆盖" in w for w in
                                          payload["meta"]["warnings"]),
                str(payload["meta"]["warnings"]))
        s.check("野 key 不进 key 表", "unknown_key" not in payload["keys"])
        s.check("missing 只含族内 horizon",
                all(all(m.rsplit("_", 1)[1] in ("20", "60")
                        for m in v["missing"]) for v in payload["keys"].values()),
                str([m for v in payload["keys"].values() for m in v["missing"]]))

    # canonical key 用了新 horizon → expected_h 扩展，所有 key 都把它列为缺口（排期口径）
    with temp_dir("wb_coverage_horizon_") as root:
        fam_path = _fixtures(root)
        ic = _load(root / "ic_audit.json")
        ic["results"].append({"key": "bottom_score", "h": 120, "p": 0.6, "q": 0.9})
        _write_json(root / "ic_audit.json", ic)
        payload = CV.build(data_dir=root, families_path=fam_path)
        s.check("canonical 新 horizon 进 expected_h",
                payload["meta"]["expected_h"]["ic"] == [20, 60, 120],
                str(payload["meta"]["expected_h"]))
        s.check("新 horizon 对未测 key 列入 missing",
                "ic_120" in payload["keys"]["pcr"]["missing"] and
                "ic_120" not in payload["keys"]["bottom_score"]["missing"],
                str(payload["keys"]["pcr"]["missing"]))


def main() -> int:
    s = Suite("research coverage")
    _contract_case(s)
    _foreign_key_case(s)
    _exploratory_case(s)
    _error_case(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
