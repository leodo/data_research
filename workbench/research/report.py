# -*- coding: utf-8 -*-
"""研究产物：odds_audit.json/.js、run artifacts、trial_log 追加、审计归档。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §8.3 与 docs/design/RESEARCH_INTEGRITY.md §5.3。
纪律：

* 规范产物原子写；页面读 ``data/odds_audit.js``；
* **写 audit 前先归档旧 audit**（只增不减），归档失败则中止，绝不覆盖未归档审计；
* run artifacts 落 ``data/research/runs/<run_id>/``，可删可重建；
* trial_log append-only，不修改历史条目；
* 本模块不跑检验，只做序列化与落盘。
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import verdict as V
from workbench.research.experiment import ExperimentSpec, Manifest, utc_now

_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.:\-]+$")
_SHA1 = re.compile(r"^[0-9a-f]{40}$")
_INDEX_NOTE = ("append-only；审计只增不减：每次写 audit 前把旧文件完整复制到这里，"
               "修订用新归档，不覆盖旧归档")
_AUDITS = ("research", "audits")
_INDEX_FILE = "index.json"


# ---------------------------------------------------------------- payload
def build_payload(spec: ExperimentSpec, manifest: Manifest,
                  results: list, family_meta: dict, *,
                  mode: str = "", registry_sha1: str = "",
                  preregistered_sha1: str = "", family: str = "",
                  global_q_min: float | None = None,
                  exploratory_reason: str | None = None) -> dict:
    """组装 audit payload；W1 增 mode/registry/preregistered/family/global_q_min。

    ``promotion_blocked_by`` 汇总所有阻断 promoted（catalog 非零）的原因：
    统计证据（OOS/placebo）、运行模式 exploratory、缺快照、全局 FDR 不过/缺失。
    """
    run_mode = mode or manifest.mode or "confirmatory"
    rows = [r.as_dict() for r in results]
    counts = {k: sum(1 for r in results if r.status == k) for k in V.VERDICTS}
    blocked = {r.reason for r in results
               if r.status == "weak" and ("OOS" in (r.reason or "")
                                          or "placebo" in (r.reason or ""))}
    snapshot = None
    if manifest.snapshot_sha256:
        snapshot = {"sha256": manifest.snapshot_sha256, "as_of": manifest.as_of}
    if run_mode != "confirmatory":
        blocked.add("exploratory")
    if snapshot is None:
        blocked.add("no_snapshot")
    if run_mode == "confirmatory" and (global_q_min is None
                                       or float(global_q_min) >= spec.alpha):
        blocked.add("global_fdr")
    return {
        "schema_version": 1,
        "meta": {
            "experiment": spec.name, "as_of": spec.as_of,
            "spec_sha1": manifest.spec_sha1, "data_sha1": manifest.data_sha1,
            "snapshot": snapshot,
            "mode": run_mode,
            "spec_registry_sha1": registry_sha1 or manifest.spec_registry_sha1,
            "preregistered_sha1": (preregistered_sha1
                                   or manifest.preregistered_sha1),
            "family": family or manifest.family or None,
            "global_q_min": global_q_min,
            "exploratory_reason": exploratory_reason,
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
            "promotion_blocked_by": sorted(blocked),
            "criteria": asdict(V.Criteria()),
            "note": ("研究层产物：只给证据与判定，不是策略回测；"
                     "verified 需要 OOS + placebo + 控价 + 全局 FDR + confirmatory 全部通过。"),
        },
        "results": rows,
        "by_key": {k: {str(h): row for (kk, h), row in
                       (((r["key"], r["h"]), r) for r in rows) if kk == k}
                   for k in spec.series},
    }


def write(payload: dict, name: str = "odds_audit", var: str = "ODDS_AUDIT",
          *, data_dir=None):
    return core.write_json_js(name, payload, var, data_dir=data_dir)


# ---------------------------------------------------------------- 审计归档
class ArchiveError(RuntimeError):
    """旧 audit 无法归档；调用方必须中止跑批，不允许覆盖未归档审计。"""


def _data_root(data_dir=None) -> Path:
    return Path(data_dir or DATA)


def audit_index_path(data_dir=None) -> Path:
    return _data_root(data_dir) / Path(*_AUDITS) / _INDEX_FILE


def load_audit_index(data_dir=None) -> list[dict]:
    """读归档索引；缺失返回空列表，损坏抛 ArchiveError（不静默丢历史）。"""
    p = audit_index_path(data_dir)
    if not p.exists():
        return []
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise ArchiveError(f"审计索引不可读：{p}：{type(e).__name__}: {e}") from None
    except ValueError as e:
        raise ArchiveError(f"审计索引损坏（JSON 非法）：{p}：{e}") from None
    entries = obj.get("entries") if isinstance(obj, dict) else None
    if not isinstance(entries, list):
        raise ArchiveError(f"审计索引损坏（entries 不是数组）：{p}")
    return [e for e in entries if isinstance(e, dict)]


def _utc_stamp(now=None) -> str:
    ts = now or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _display_audit_path(path: Path, data: Path) -> str:
    """索引里存相对 data/ 的路径（可跨机器重建），与设计文档兼容。"""
    try:
        return str(path.resolve().relative_to(data.resolve())).replace("\\", "/")
    except ValueError:
        return str(path.resolve())


def archive_pending_audit(experiment: str, *, spec_sha1: str = "",
                          mode: str = "", data_dir=None,
                          out_name: str = "odds_audit", now=None) -> dict | None:
    """把即将被覆盖的旧 audit 复制到 ``audits/<experiment>/<UTC>__<spec12>.json``。

    * 旧文件不存在 → 返回 None（首次跑批无需归档）；
    * 旧文件损坏/目录不可写 → 抛 ArchiveError（调用方必须中止跑批）；
    * 文件名冲突加序号，绝不覆盖同名归档；索引 append-only。
    """
    exp = str(experiment or "")
    if not _SAFE_NAME.fullmatch(exp):
        raise ArchiveError(f"非法实验名，拒绝归档：{experiment!r}")
    data = _data_root(data_dir)
    src = data / f"{out_name}.json"
    if not src.exists():
        return None
    try:
        raw = src.read_text(encoding="utf-8")
    except OSError as e:
        raise ArchiveError(f"旧 audit 不可读，无法归档：{src}：{type(e).__name__}: {e}") from None
    try:
        old = json.loads(raw)
    except ValueError as e:
        raise ArchiveError(f"旧 audit 损坏（JSON 非法），拒绝覆盖：{src}：{e}") from None
    if not isinstance(old, dict):
        raise ArchiveError(f"旧 audit 顶层不是对象，拒绝覆盖：{src}")
    meta = old.get("meta") if isinstance(old.get("meta"), dict) else {}
    old_sha = str(meta.get("spec_sha1") or spec_sha1 or "")
    short = old_sha[:12] if _SHA1.fullmatch(old_sha) else "nosha"
    old_mode = str(meta.get("mode") or mode or "legacy")
    old_exp = str(meta.get("experiment") or exp)
    if not _SAFE_NAME.fullmatch(old_exp):
        old_exp = exp
    # 先校验索引可读（损坏则拒绝覆盖），再复制文件，最后 append-only 追加索引
    index_entries = load_audit_index(data)
    dest_dir = data / Path(*_AUDITS) / old_exp
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = _utc_stamp(now)
        dest = dest_dir / f"{stamp}__{short}.json"
        seq = 1
        while dest.exists():
            dest = dest_dir / f"{stamp}__{short}-{seq}.json"
            seq += 1
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        core.atomic_write_text(dest, raw)
    except OSError as e:
        raise ArchiveError(
            f"归档写入失败（中止跑批，不覆盖旧 audit）：{dest_dir}："
            f"{type(e).__name__}: {e}") from None
    entry = {
        "experiment": old_exp,
        "path": _display_audit_path(dest, data),
        "written_at": utc_now(),
        "spec_sha1": old_sha,
        "mode": old_mode,
        "sha256": digest,
        "source": f"{out_name}.json",
    }
    index_entries.append(entry)
    try:
        core.atomic_write_text(
            audit_index_path(data),
            json.dumps({"_schema": 1, "_note": _INDEX_NOTE,
                        "entries": index_entries},
                       ensure_ascii=False, indent=1, allow_nan=False) + "\n")
    except OSError as e:
        raise ArchiveError(
            f"审计索引写入失败（中止跑批，旧 audit 未覆盖）："
            f"{type(e).__name__}: {e}") from None
    return {"path": str(dest), "sha256": digest, "entry": entry,
            "source": str(src)}


# ---------------------------------------------------------------- run artifacts
def _jsonable_row(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if isinstance(v, (list, dict, tuple)):
            out[k] = json.dumps(v, ensure_ascii=False)
        else:
            out[k] = v
    return out


def write_run_artifacts(run_id: str, spec: ExperimentSpec, manifest: Manifest,
                        results: list, family_meta: dict, *,
                        data_dir=None) -> dict:
    data = Path(data_dir or DATA)
    root = data / "research" / "runs" / run_id
    root.mkdir(parents=True, exist_ok=True)
    core.atomic_write_text(root / "manifest.json",
                           json.dumps(manifest.as_dict(), ensure_ascii=False, indent=1))
    rows = [_jsonable_row(r.as_dict()) for r in results]
    core.atomic_write_text(root / "results.csv",
                           pd.DataFrame(rows).to_csv(index=False))
    lines = [
        f"# 研究跑批：{spec.name}", "",
        f"- as_of: {spec.as_of}",
        f"- mode: {manifest.mode}（verified 仅 confirmatory 可给）",
        f"- family: {manifest.family or '—'}",
        f"- spec_sha1: {manifest.spec_sha1}",
        f"- data_sha1: {manifest.data_sha1}",
        f"- snapshot_sha256: {manifest.snapshot_sha256 or '—'}（缺快照时为空，replay 不支持）",
        f"- registry_sha1: {manifest.spec_registry_sha1 or '—'}",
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
                     family_meta: dict, decision: str, *,
                     data_dir=None) -> dict:
    p = Path(data_dir or DATA) / "trial_log.json"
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
        "mode": manifest.mode, "family": manifest.family or None,
        "spec_sha1": manifest.spec_sha1, "data_sha1": manifest.data_sha1,
        "snapshot_sha256": manifest.snapshot_sha256 or None,
        "spec_registry_sha1": manifest.spec_registry_sha1 or None,
        "n_tests": manifest.n_tested, "n_gated": manifest.n_gated,
        "n_verified": manifest.n_verified,
        "family_q_min": manifest.family_q_min,
        "decision": decision,
    }
    # 2026-12-17 id 去重：utc_now() 秒级精度，同秒多 runner（odds/ic/event）完成会产生
    # 相同 R-<ts> id（已披露存量碰撞 R-20261216-155413 ×2）。append-only 历史不动，
    # 仅对新条目加后缀去重，保证未来追加不碰撞。
    existing_ids = {str(e.get("id", "")) for e in obj["entries"]}
    base_id = entry["id"]
    suffix = 2
    while base_id in existing_ids:
        entry["id"] = f"{base_id}-dup{suffix}"
        suffix += 1
    obj["entries"].append(entry)
    core.atomic_write_text(p, json.dumps(obj, ensure_ascii=False, indent=1))
    return entry
