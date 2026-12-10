# -*- coding: utf-8 -*-
"""研究试验族：跨 spec 的全局 BH-FDR（``specs/families.json`` + 最新 audits）。

设计见 docs/design/RESEARCH_INTEGRITY.md §5.4。纪律：

* family 定义入库、只增不减；成员 = 一次多重检验的完整口径；
* 全局 q 只由 ``p != null`` 的 tested 格子参与（gated 不进 FDR）；
* 派生报告 ``data/research/family/<id>.json`` 只读可重建，**不改 audit 数字**；
* ``--backfill`` 只给现有 audit 的 ``meta`` 追加 ``mode=legacy`` / ``global_q_min``；
* 零网络、只读 ``data/``；临时目录 + 显式路径可完全隔离。

CLI：
    python -m workbench.research.family --family efficacy_v1
    python -m workbench.research.family --family efficacy_v1 --check
    python -m workbench.research.family --family efficacy_v1 --backfill
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
from datetime import datetime
from pathlib import Path

from workbench import core
from workbench.paths import DATA, ROOT
from workbench.research import stats

SCHEMA = 1
REPORT_DIR = ("research", "family")
AUDIT_DIR = ("research", "audits")
INDEX_FILE = "index.json"
_SAFE = re.compile(r"^[A-Za-z0-9_.\-]+$")
_KINDS = ("odds", "ic", "event")


class FamilyError(RuntimeError):
    """families.json 非法 / 成员 audit 缺失 / 报告损坏；调用方不得假装成功。"""


# ---------------------------------------------------------------- 路径
def default_families_path() -> Path:
    raw = os.environ.get("WORKBENCH_FAMILIES", "").strip()
    if raw:
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (ROOT / p)
    return ROOT / "specs" / "families.json"


def resolve_families_path(path=None) -> Path:
    return (Path(path).expanduser().resolve() if path is not None
            else default_families_path().resolve())


def _data_root(data_dir=None) -> Path:
    return Path(data_dir or DATA).expanduser().resolve()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _display_path(path: Path, data: Path) -> str:
    """data 内路径显示成 ``data/...``（与设计文档一致），否则给绝对路径。"""
    try:
        return str(path.resolve().relative_to(data.parent)).replace("\\", "/")
    except ValueError:
        return str(path.resolve())


# ---------------------------------------------------------------- family 定义
def load_families(path=None) -> dict:
    p = resolve_families_path(path)
    if not p.exists():
        return {"_schema": SCHEMA, "families": {}}
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise FamilyError(f"families.json 不可读/损坏：{p}：{type(e).__name__}: {e}") from None
    if not isinstance(obj, dict) or obj.get("_schema") != SCHEMA:
        raise FamilyError(f"families.json schema 不支持：{p}")
    fams = obj.get("families")
    if not isinstance(fams, dict):
        raise FamilyError(f"families.json.families 必须是对象：{p}")
    clean: dict[str, dict] = {}
    for fid, spec in fams.items():
        if not isinstance(fid, str) or not _SAFE.fullmatch(fid):
            raise FamilyError(f"family id 非法：{fid!r}")
        if not isinstance(spec, dict):
            raise FamilyError(f"family {fid} 必须是对象")
        members = spec.get("members")
        if not isinstance(members, list) or not members:
            raise FamilyError(f"family {fid} 缺少非空 members")
        for m in members:
            if not isinstance(m, str) or not m.strip():
                raise FamilyError(f"family {fid} 成员非法：{m!r}")
        alpha = spec.get("alpha", 0.05)
        if not isinstance(alpha, (int, float)) or not 0 < float(alpha) < 1:
            raise FamilyError(f"family {fid}.alpha 必须在 (0, 1)：{alpha!r}")
        clean[fid] = {
            "desc": str(spec.get("desc") or ""),
            "members": [str(m) for m in members],
            "alpha": float(alpha),
        }
    return {"_schema": SCHEMA, "families": clean}


def family_of(experiment: str, families: dict | None = None, *,
              families_path=None) -> tuple[str, dict] | None:
    fams = (families or load_families(families_path))["families"]
    for fid, spec in fams.items():
        if experiment in spec["members"]:
            return fid, spec
    return None


# ---------------------------------------------------------------- audit 发现
def _read_json(path: Path) -> dict:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise FamilyError(f"audit 不可读：{path}：{type(e).__name__}: {e}") from None
    except ValueError as e:
        raise FamilyError(f"audit 损坏（JSON 非法）：{path}：{e}") from None
    if not isinstance(obj, dict):
        raise FamilyError(f"audit 顶层必须是对象：{path}")
    return obj


def _meta(obj: dict) -> dict:
    meta = obj.get("meta")
    return meta if isinstance(meta, dict) else {}


def _audit_files(data: Path) -> list[Path]:
    """顶层 audit 产物：同时覆盖 ``odds_audit.json`` 与 ``odds_audit_alt.json`` 变体。"""
    files = set(data.glob("*_audit.json")) | set(data.glob("*_audit_*.json"))
    return sorted(files)


def _audit_candidates(data: Path) -> list[tuple[Path, dict]]:
    """扫顶层 audit 的 (path, meta)，按 generated_at/mtime 从新到旧。"""
    rows: list[tuple[Path, dict]] = []
    for path in _audit_files(data):
        try:
            obj = _read_json(path)
        except FamilyError as e:
            core.log(f"[family] 跳过不可读 audit：{e}")
            continue
        meta = _meta(obj)
        if meta.get("experiment"):
            rows.append((path, meta))
    rows.sort(key=lambda kv: (str(kv[1].get("generated_at") or ""),
                              kv[0].stat().st_mtime_ns), reverse=True)
    return rows


def load_audit_index(data_dir=None) -> list[dict]:
    """读 ``data/research/audits/index.json``；缺失/损坏返回空（索引可重建）。"""
    p = _data_root(data_dir) / Path(*AUDIT_DIR) / INDEX_FILE
    if not p.exists():
        return []
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise FamilyError(f"audit 索引损坏：{p}：{type(e).__name__}: {e}") from None
    entries = obj.get("entries") if isinstance(obj, dict) else None
    return [e for e in (entries or []) if isinstance(e, dict)]


def latest_audit(member: str, *, data_dir=None, candidates=None,
                 index=None) -> tuple[Path, dict, dict] | None:
    """成员最新 audit：优先顶层产物（最新发布），否则回退归档索引。

    返回 ``(path, obj, meta)``。
    """
    data = _data_root(data_dir)
    cands = _audit_candidates(data) if candidates is None else candidates
    for path, meta in cands:
        if str(meta.get("experiment")) == member:
            return path, _read_json(path), meta
    entries = load_audit_index(data) if index is None else index
    rows = [e for e in entries if str(e.get("experiment")) == member]
    rows.sort(key=lambda e: str(e.get("written_at") or ""), reverse=True)
    for entry in rows:
        raw = str(entry.get("path") or "")
        if not raw:
            continue
        path = Path(raw)
        if not path.is_absolute():
            path = data / path
        if not path.exists():
            raise FamilyError(f"归档 audit 缺失（索引指向不存在文件）：{path}")
        obj = _read_json(path)
        return path, obj, _meta(obj)
    return None


# ---------------------------------------------------------------- 检验格子
def _pnum(value) -> float | None:
    if value is None:
        return None
    try:
        p = float(value)
    except (TypeError, ValueError) as e:
        core.log(f"[family] 非法 p 值，按未检验处理：{value!r}（{type(e).__name__}）")
        return None
    if not math.isfinite(p) or p < 0.0 or p > 1.0:
        return None
    return p


def cell_kind(member: str, row: dict, meta: dict) -> str:
    kind = str(row.get("kind") or meta.get("kind") or "odds")
    return kind if kind in _KINDS else "odds"


def cell_id(member: str, row: dict, meta: dict | None = None) -> str:
    """稳定测试 id：``spec:key:kind:horizon``。"""
    m = meta or {}
    return f"{member}:{row.get('key')}:{cell_kind(member, row, m)}:{row.get('h')}"


def tests_from_audit(member: str, obj: dict) -> tuple[list[dict], int, int]:
    """返回 (tests, n_cells, n_tested)；只收 ``p != null`` 的 tested 格子。"""
    meta = _meta(obj)
    rows = obj.get("results")
    if not isinstance(rows, list):
        rows = []
    tests: list[dict] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        p = _pnum(row.get("p"))
        if p is None:
            continue
        tests.append({
            "id": cell_id(member, row, meta), "p": p,
            "member": member, "key": row.get("key"),
            "kind": cell_kind(member, row, meta), "h": row.get("h"),
        })
    return tests, len(rows), len(tests)


def compute_global(tests: list[dict], alpha: float = 0.05) -> list[dict]:
    """全局 BH：输入 tests（id/p），返回追加 ``q_global`` 的新列表（同序）。"""
    if not tests:
        return []
    ps = [t["p"] for t in tests]
    try:
        qs = stats.bh_fdr(ps)
    except (TypeError, ValueError) as e:
        raise FamilyError(f"全局 BH-FDR 失败：{type(e).__name__}: {e}") from None
    out = []
    for test, q in zip(tests, qs):
        row = dict(test)
        row["q_global"] = round(float(q), 6)
        row["alpha"] = float(alpha)
        out.append(row)
    return out


# ---------------------------------------------------------------- 构建 / 校验
def _report_path(family_id: str, data_dir=None, out_dir=None) -> Path:
    if not _SAFE.fullmatch(str(family_id)):
        raise FamilyError(f"family id 非法：{family_id!r}")
    base = Path(out_dir).expanduser() if out_dir else _data_root(data_dir) / Path(*REPORT_DIR)
    return base / f"{family_id}.json"


def _member_audits(family: dict, *, data_dir=None, candidates=None,
                   index=None) -> list[dict]:
    found: list[dict] = []
    missing: list[str] = []
    for member in family["members"]:
        aud = latest_audit(member, data_dir=data_dir, candidates=candidates,
                           index=index)
        if aud is None:
            missing.append(member)
            continue
        path, obj, meta = aud
        found.append({"name": member, "path": path, "obj": obj, "meta": meta})
    if missing:
        raise FamilyError(
            f"family 成员 audit 缺失：{missing}；"
            "先跑对应 runner，或检查 data/ 产物是否完整")
    return found


def build(family_id: str, *, data_dir=None, families_path=None, out_dir=None,
          write: bool = True) -> dict:
    """计算全局 q 并写 ``data/research/family/<id>.json``（只读审计、可重建）。"""
    families = load_families(families_path)
    if family_id not in families["families"]:
        raise FamilyError(f"未定义的 family：{family_id}（见 {resolve_families_path(families_path)}）")
    family = families["families"][family_id]
    data = _data_root(data_dir)
    candidates = _audit_candidates(data)
    index = load_audit_index(data)
    audits = _member_audits(family, data_dir=data, candidates=candidates, index=index)
    all_tests: list[dict] = []
    members = []
    n_cells = 0
    for item in audits:
        tests, cells, tested = tests_from_audit(item["name"], item["obj"])
        all_tests.extend(tests)
        n_cells += cells
        members.append({
            "name": item["name"],
            "spec_sha1": str(item["meta"].get("spec_sha1") or ""),
            "audit": _display_path(item["path"], data),
            "n_cells": cells,
            "n_tested": tested,
        })
    all_tests.sort(key=lambda t: t["id"])
    scored = compute_global(all_tests, family["alpha"])
    qs = [t["q_global"] for t in scored]
    report = {
        "_schema": SCHEMA,
        "family": family_id,
        "desc": family["desc"],
        "generated_at": _now(),
        "alpha": family["alpha"],
        "n_tests": len(scored),
        "n_cells": n_cells,
        "q_min": min(qs) if qs else None,
        "members": members,
        "tests": scored,
    }
    if write:
        path = _report_path(family_id, data_dir=data_dir, out_dir=out_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        core.atomic_write_text(
            path, json.dumps(report, ensure_ascii=False, indent=1, allow_nan=False) + "\n")
        report["_path"] = str(path)
    return report


def check(family_id: str, *, data_dir=None, families_path=None,
          out_dir=None) -> dict:
    """``--check``：报告与当前 audits 的 n_tests/q_min 是否一致（CI/本地校验）。"""
    fresh = build(family_id, data_dir=data_dir, families_path=families_path,
                  out_dir=out_dir, write=False)
    path = _report_path(family_id, data_dir=data_dir, out_dir=out_dir)
    errors: list[str] = []
    report = None
    if not path.exists():
        errors.append(f"family 报告不存在：{path}（先跑 --family {family_id}）")
    else:
        try:
            report = _read_json(path)
        except FamilyError as e:
            errors.append(str(e))
    if report is not None:
        for key in ("n_tests", "n_cells", "q_min", "alpha"):
            if report.get(key) != fresh.get(key):
                errors.append(f"{key} 不一致：报告 {report.get(key)!r} vs 审计 {fresh.get(key)!r}")
        if len(report.get("tests") or []) != fresh["n_tests"]:
            errors.append(
                f"tests 长度不一致：报告 {len(report.get('tests') or [])} vs 审计 {fresh['n_tests']}")
        report_ids = {str(t.get("id")) for t in (report.get("tests") or [])
                      if isinstance(t, dict)}
        fresh_ids = {t["id"] for t in fresh["tests"]}
        if report_ids != fresh_ids:
            errors.append(
                f"测试 id 集合不一致：缺 {sorted(fresh_ids - report_ids)[:3]}，"
                f"多 {sorted(report_ids - fresh_ids)[:3]}")
    return {"ok": not errors, "errors": errors, "fresh": fresh,
            "report": report, "path": str(path)}


def backfill(family_id: str, *, data_dir=None, families_path=None) -> dict:
    """给现有 audit 的 ``meta`` 补 ``mode=legacy``（缺省时）与 ``global_q_min``。

    只动 meta，不改 ``results``；不重跑、不改任何数字。
    """
    families = load_families(families_path)
    if family_id not in families["families"]:
        raise FamilyError(f"未定义的 family：{family_id}")
    family = families["families"][family_id]
    data = _data_root(data_dir)
    fresh = build(family_id, data_dir=data_dir, families_path=families_path, write=False)
    per_member_tests: dict[str, list[float]] = {}
    for test in fresh["tests"]:
        per_member_tests.setdefault(test["member"], []).append(test["q_global"])
    candidates = _audit_candidates(data)
    index = load_audit_index(data)
    updated: list[str] = []
    for item in _member_audits(family, data_dir=data, candidates=candidates, index=index):
        path: Path = item["path"]
        obj = _read_json(path)
        meta = obj.get("meta")
        if not isinstance(meta, dict):
            meta = {}
            obj["meta"] = meta
        qs = per_member_tests.get(item["name"]) or []
        changed = False
        if "mode" not in meta:
            meta["mode"] = "legacy"
            changed = True
        want_q = round(float(min(qs)), 6) if qs else None
        if meta.get("global_q_min") != want_q:
            meta["global_q_min"] = want_q
            changed = True
        if not changed:
            continue
        results_before = json.dumps(obj.get("results"), ensure_ascii=False, sort_keys=True)
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        core.atomic_write_text(path, text)
        results_after = json.dumps(_read_json(path).get("results"),
                                   ensure_ascii=False, sort_keys=True)
        if results_after != results_before:
            raise FamilyError(f"backfill 意外改变了 results：{path}")
        updated.append(str(path))
    return {"family": family_id, "updated": updated,
            "n_updated": len(updated), "n_tests": fresh["n_tests"],
            "q_min": fresh["q_min"]}


# ---------------------------------------------------------------- runner 辅助
def runtime_global(experiment: str, current_tests: list[dict], *, data_dir=None,
                   families_path=None) -> dict:
    """跑批时计算“当前格子 + 族内其它成员最新 audit”的全局 q。

    返回 ``{"family", "alpha", "tests": {id: q}, "q_min": 当前格子最小值,
    "n_tests", "n_tests_current", "members"}``；族不存在时 family 为空、q_min=None。
    """
    families = load_families(families_path)
    found = family_of(experiment, families)
    if found is None:
        return {"family": "", "alpha": None, "tests": {}, "q_min": None,
                "n_tests": 0, "n_tests_current": 0, "members": [],
                "detail": "spec 不在任何 family 中"}
    fid, family = found
    data = _data_root(data_dir)
    candidates = _audit_candidates(data)
    index = load_audit_index(data)
    peers: list[dict] = []
    missing: list[str] = []
    for member in family["members"]:
        if member == experiment:
            continue
        aud = latest_audit(member, data_dir=data, candidates=candidates, index=index)
        if aud is None:
            missing.append(member)
            continue
        peers.extend(tests_from_audit(member, aud[1])[0])
    if missing:
        raise FamilyError(f"family {fid} 成员 audit 缺失：{missing}")
    scored = compute_global(peers + list(current_tests), family["alpha"])
    q_map = {t["id"]: t["q_global"] for t in scored}
    q_current = [q_map[t["id"]] for t in current_tests if t["id"] in q_map]
    return {
        "family": fid, "alpha": family["alpha"], "tests": q_map,
        "q_min": min(q_current) if q_current else None,
        "n_tests": len(scored), "n_tests_current": len(current_tests),
        "members": list(family["members"]),
    }


# ---------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="研究试验族全局 BH-FDR（只读、可重建）")
    ap.add_argument("--family", required=True, help="specs/families.json 里的族 id")
    ap.add_argument("--check", action="store_true", help="校验报告与 audits 一致")
    ap.add_argument("--backfill", action="store_true",
                    help="只给现有 audit 的 meta 补 mode=legacy/global_q_min")
    ap.add_argument("--data-dir", default="", help="data 目录（默认 data/；测试用临时目录）")
    ap.add_argument("--families", default="", help="families.json 路径")
    ap.add_argument("--out-dir", default="", help="报告输出目录（默认 data/research/family）")
    args = ap.parse_args(argv)
    data_dir = args.data_dir or None
    families_path = args.families or None
    out_dir = args.out_dir or None
    try:
        if args.backfill:
            out = backfill(args.family, data_dir=data_dir,
                           families_path=families_path)
            print(f"backfill {out['family']}：更新 {out['n_updated']} 个 audit，"
                  f"n_tests={out['n_tests']} q_min={out['q_min']}（results 未改）")
            return 0
        if args.check:
            out = check(args.family, data_dir=data_dir,
                        families_path=families_path, out_dir=out_dir)
            if out["ok"]:
                print(f"CHECK OK {args.family} n_tests={out['fresh']['n_tests']} "
                      f"q_min={out['fresh']['q_min']}")
                return 0
            for err in out["errors"]:
                print(f"  FAIL  {err}")
            return 2
        report = build(args.family, data_dir=data_dir,
                       families_path=families_path, out_dir=out_dir)
        print(f"family={report['family']} n_tests={report['n_tests']} "
              f"n_cells={report['n_cells']} q_min={report['q_min']}")
        for m in report["members"]:
            print(f"  - {m['name']} tested={m['n_tested']}/{m['n_cells']} "
                  f"spec={m['spec_sha1'][:12]} audit={m['audit']}")
        if report.get("_path"):
            print(f"written={report['_path']}")
        return 0
    except FamilyError as e:
        print(f"[family] 拒绝：{e}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
