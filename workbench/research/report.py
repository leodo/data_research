# -*- coding: utf-8 -*-
"""研究产物：odds_audit.json/.js、run artifacts、trial_log 追加。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §8.3。纪律：

* 规范产物原子写；页面读 ``data/odds_audit.js``；
* run artifacts 落 ``data/research/runs/<run_id>/``，可删可重建；
* trial_log append-only，不修改历史条目；
* 本模块不跑检验，只做序列化与落盘。
"""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import verdict as V
from workbench.research.experiment import ExperimentSpec, Manifest, utc_now


def build_payload(spec: ExperimentSpec, manifest: Manifest,
                  results: list, family_meta: dict) -> dict:
    rows = [r.as_dict() for r in results]
    counts = {k: sum(1 for r in results if r.status == k) for k in V.VERDICTS}
    blocked = sorted({r.reason for r in results
                      if r.status == "weak" and ("OOS" in (r.reason or "")
                                                 or "placebo" in (r.reason or ""))})
    snapshot = None
    if manifest.snapshot_sha256:
        snapshot = {"sha256": manifest.snapshot_sha256, "as_of": manifest.as_of}
    return {
        "schema_version": 1,
        "meta": {
            "experiment": spec.name, "as_of": spec.as_of,
            "spec_sha1": manifest.spec_sha1, "data_sha1": manifest.data_sha1,
            "snapshot": snapshot,
            "git_sha": manifest.git_sha, "python": manifest.python,
            "generated_at": utc_now(),
            "n_series": manifest.n_series, "n_cells": manifest.n_cells,
            "transform": spec.transform,
            "transforms": sorted({h.transform for h in spec.hypotheses}),
            "n_tested": manifest.n_tested, "n_gated": manifest.n_gated,
            "n_verified": counts.get("verified", 0),
            "n_weak": counts.get("weak", 0), "n_null": counts.get("null", 0),
            "n_insufficient": counts.get("insufficient", 0),
            "family_q_min": family_meta.get("family_q_min"),
            "preregistered": spec.preregistered,
            "promotion_blocked_by": blocked,
            "criteria": asdict(V.Criteria()),
            "note": ("研究层产物：只给证据与判定，不是策略回测；"
                     "verified 需要 OOS + placebo + 控价全部通过。"),
        },
        "results": rows,
        "by_key": {k: {str(h): row for (kk, h), row in
                       (((r["key"], r["h"]), r) for r in rows) if kk == k}
                   for k in spec.series},
    }


def write(payload: dict, name: str = "odds_audit", var: str = "ODDS_AUDIT"):
    return core.write_json_js(name, payload, var)


def _jsonable_row(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if isinstance(v, (list, dict, tuple)):
            out[k] = json.dumps(v, ensure_ascii=False)
        else:
            out[k] = v
    return out


def write_run_artifacts(run_id: str, spec: ExperimentSpec, manifest: Manifest,
                        results: list, family_meta: dict) -> dict:
    root = Path(DATA) / "research" / "runs" / run_id
    root.mkdir(parents=True, exist_ok=True)
    core.atomic_write_text(root / "manifest.json",
                           json.dumps(manifest.as_dict(), ensure_ascii=False, indent=1))
    rows = [_jsonable_row(r.as_dict()) for r in results]
    core.atomic_write_text(root / "results.csv",
                           pd.DataFrame(rows).to_csv(index=False))
    lines = [
        f"# 研究跑批：{spec.name}", "",
        f"- as_of: {spec.as_of}",
        f"- spec_sha1: {manifest.spec_sha1}",
        f"- data_sha1: {manifest.data_sha1}",
        f"- snapshot_sha256: {manifest.snapshot_sha256 or '—'}（缺快照时为空，replay 不支持）",
        f"- n_cells / n_tested / n_gated: "
        f"{manifest.n_cells} / {manifest.n_tested} / {manifest.n_gated}",
        f"- n_verified: {manifest.n_verified}",
        f"- family_q_min: {manifest.family_q_min}",
        "", "| key | h | sign | effect_pp | CI | q | n_eff | MDE | wf | placebo | status | reason |",
        "|---|---:|---:|---:|---|---:|---:|---:|---|---:|---|---|",
    ]
    for r in results:
        d = r.as_dict()
        ci = f"{d['ci_pp'][0]} ~ {d['ci_pp'][1]}"
        neff = f"{d['n_eff']:.1f}" if d["n_eff"] is not None else "—"
        mde = f"{d['mde_group_pp']:.1f}" if d["mde_group_pp"] is not None else "—"
        lines.append(f"| {d['key']} | {d['h']} | {d['sign']} | {d['effect_pp']} | "
                     f"{ci} | {d['q']} | {neff} | {mde} | "
                     f"{d['wf_pass']} | {d['placebo_ok']} | "
                     f"{d['status']} | {d['reason']} |")
    lines += ["", f"*生成：{utc_now()}；研究层产物，不构成投资建议。*"]
    core.atomic_write_text(root / "report.md", "\n".join(lines) + "\n")
    return {"dir": str(root), "manifest": str(root / "manifest.json"),
            "results": str(root / "results.csv"), "report": str(root / "report.md")}


def append_trial_log(spec: ExperimentSpec, manifest: Manifest,
                     family_meta: dict, decision: str) -> dict:
    p = Path(DATA) / "trial_log.json"
    obj = {"note": "append-only；改动口径必须新增条目，不得就地修改历史条目",
           "entries": []}
    if p.exists():
        try:
            old = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(old, dict) and isinstance(old.get("entries"), list):
                obj["entries"] = old["entries"]
        except (OSError, ValueError) as e:
            core.log(f"[research] trial_log 不可读，按空日志处理：{type(e).__name__}: {e}")
            obj["entries"] = []
    entry = {
        "id": f"R-{utc_now().replace('-', '').replace(':', '').replace('T', '-').replace('Z', '')}",
        "ts": utc_now(), "round": "research-engine",
        "desc": f"研究引擎跑批：{spec.name}",
        "spec_sha1": manifest.spec_sha1, "data_sha1": manifest.data_sha1,
        "n_tests": manifest.n_tested, "n_gated": manifest.n_gated,
        "n_verified": manifest.n_verified,
        "family_q_min": manifest.family_q_min,
        "decision": decision,
    }
    obj["entries"].append(entry)
    core.atomic_write_text(p, json.dumps(obj, ensure_ascii=False, indent=1))
    return entry
