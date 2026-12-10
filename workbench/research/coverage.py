# -*- coding: utf-8 -*-
"""研究覆盖矩阵：每条序列「测过什么、结论是什么、还缺什么」。

设计：docs/design/RESEARCH_COVERAGE.md §3。纪律：

* 只读 ``data/verifiability.json`` + 试验族（family）各成员的最新 audit；
* 零网络、不重跑检验、不重算 p 值、不产生方向信号（未测 ≠ 反向，0 verified 可接受）；
* 输出 ``data/research/coverage.json``（可重建、字节确定）；
* ``--check`` 把已落盘 coverage 与「按当前 audit 重算」的结果对账。

口径（与卡片的展示元数据区分）：

* ``verifiability``：该 key 的 20 日赔率可检验性（testable/unbalanced/low_power/no_data）；
* ``odds`` / ``ic`` / ``event``：按 family 全部成员的最新 audit 汇总；
  ``tested`` = 至少一个成员在该 kind 上有 ``p != null`` 的格子；
* ``verdict``：五态汇总。按 family 成员顺序取「第一个给出 status 的成员」的格子，
  枚举优先级 verified > weak > null > insufficient > n/a；没有任何五态判定记 n/a
  （只测过 IC/事件或完全未测）；
* ``missing``：该 kind 在族内实际使用过的 horizon（如 odds_20/odds_60）里，
  还没有任何成员测出 p 值的条目——即「还缺什么」；
* ``exploratory``（W8b，additive）：只读 ``data/research/coverage_audits/<kind>.json``
  的覆盖扩展跑批汇总；**不计入** confirmatory counts，也不改变任何 verdict/verified。

用法：
    python -m workbench.research.coverage
    python -m workbench.research.coverage --family efficacy_v1
    python -m workbench.research.coverage --check
"""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from pathlib import Path

from workbench import core
from workbench.paths import DATA
from workbench.research import family as FAM

SCHEMA = 1
KINDS = ("odds", "ic", "event")
EXPLORATORY_KINDS = ("odds", "ic")     # W8b：覆盖扩展只跑赔率/IC，不强行补事件
EXPLORATORY_FILES = {"odds": "odds.json", "ic": "ic.json"}
DEFAULT_FAMILY = "efficacy_v1"
REL_DIR = ("research", "coverage.json")
EXPLORATORY_REL_DIR = ("research", "coverage_audits")
# 五态汇总优先级：越靠前越「有结论」。insufficient 是「测不了」，null 是「测了但无证据」，
# 所以前者排后：只要某个成员真的给出 null，就比主口径的不可测更有信息量。
_VERDICT_ORDER = ("verified", "weak", "null", "insufficient", "n/a")


class CoverageError(RuntimeError):
    """输入缺失 / family 非法 / 落盘产物损坏；调用方不得假装成功。"""


# ---------------------------------------------------------------- 读输入
def _data_root(data_dir=None) -> Path:
    return Path(data_dir or DATA)


def _report_path(data_dir=None) -> Path:
    return _data_root(data_dir) / Path(*REL_DIR)


def _read_json(path: Path, what: str) -> dict:
    try:
        obj = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as e:
        raise CoverageError(f"{what}不可读：{path}：{type(e).__name__}: {e}") from None
    except ValueError as e:
        raise CoverageError(f"{what}损坏（JSON 非法）：{path}：{e}") from None
    if not isinstance(obj, dict):
        raise CoverageError(f"{what}顶层必须是对象：{path}")
    return obj


def resolve_family(family: str | None = None, *,
                   families_path=None) -> tuple[str, dict]:
    """选 family：显式 --family > default(efficacy_v1) > 唯一族；都不满足即报错。"""
    try:
        families = FAM.load_families(families_path)["families"]
    except FAM.FamilyError as e:
        raise CoverageError(f"families.json 不可用：{e}") from None
    if not families:
        raise CoverageError(
            f"没有任何 family 定义（{families_path or FAM.resolve_families_path()}）；"
            "coverage 需要 family 成员列表")
    if family:
        if family not in families:
            raise CoverageError(
                f"未定义的 family：{family}（可用：{sorted(families)}）")
        return family, families[family]
    if DEFAULT_FAMILY in families:
        return DEFAULT_FAMILY, families[DEFAULT_FAMILY]
    if len(families) == 1:
        fid = next(iter(families))
        return fid, families[fid]
    raise CoverageError(
        f"存在多个 family 且未指定 --family（可用：{sorted(families)}）")


def _load_member_audits(family: dict, data) -> tuple[list[dict], list[str], list[str]]:
    """按 family 成员顺序取最新 audit；缺失成员只降级记 warnings，不伪造数字。"""
    found: list[dict] = []
    missing: list[str] = []
    warnings: list[str] = []
    for member in family["members"]:
        try:
            aud = FAM.latest_audit(member, data_dir=data)
        except FAM.FamilyError as e:
            warnings.append(f"{member}: {e}")
            missing.append(member)
            continue
        if aud is None:
            missing.append(member)
            continue
        path, obj, meta = aud
        found.append({"name": member, "path": path, "obj": obj, "meta": meta})
    return found, missing, warnings


def _num(x, nd: int = 4):
    """JSON 安全浮点（NaN/Inf/bool/字符串一律 None）。"""
    if x is None or isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    f = float(x)
    if not math.isfinite(f):
        return None
    return round(f, nd)


def collect_cells(audits: list[dict]) -> list[dict]:
    """把各成员 audit 的 results 摊平成带 kind/member 的格子列表（稳定排序）。"""
    cells: list[dict] = []
    for audit in audits:
        member = audit["name"]
        obj = audit["obj"]
        meta = audit["meta"] if isinstance(audit.get("meta"), dict) else {}
        rows = obj.get("results")
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            key = row.get("key")
            if not isinstance(key, str) or not key:
                continue
            kind = FAM.cell_kind(member, row, meta)
            cells.append({
                "member": member,
                "kind": kind,
                "key": key,
                "h": row.get("h") if isinstance(row.get("h"), int) else None,
                "p": _num(row.get("p"), 6),
                "q": _num(row.get("q"), 6),
                "status": str(row.get("status") or ""),
                "reason": str(row.get("reason") or ""),
                "balance": _num(row.get("balance"), 3),
                "n_eff": _num(row.get("n_eff"), 1),
            })
    cells.sort(key=lambda c: (c["kind"], str(c["key"]), c["h"] if c["h"] is not None else -1,
                              c["member"]))
    return cells


def _expected_horizons(cells: list[dict]) -> dict[str, list[int]]:
    """族内在该 kind 上实际用过的 horizon（只统计 canonical key，避免野 key 污染排期）。"""
    return {kind: sorted({c["h"] for c in cells
                          if c["kind"] == kind and isinstance(c["h"], int)})
            for kind in KINDS}


def _kind_summary(cells: list[dict]) -> dict:
    """单个 key × kind 的汇总；cells 已按 (member 顺序, h) 排序。"""
    tested = [c for c in cells if c["p"] is not None]
    qs = [c["q"] for c in tested if c["q"] is not None]
    # states 覆盖该 kind 的全部审计格（含因不平衡/功效未测的格子），反映族内真实判定分布；
    # tested / n_tested 单独表示「是否真的测出了 p」。
    states = Counter(c["status"] for c in cells if c["status"])
    untested = [c for c in cells if c["p"] is None and c["reason"]]
    return {
        "tested": bool(tested),
        "n_cells": len(cells),
        "n_tested": len(tested),
        "h": sorted({c["h"] for c in cells if isinstance(c["h"], int)}),
        "tested_h": sorted({c["h"] for c in tested if isinstance(c["h"], int)}),
        "best_q": round(min(qs), 4) if qs else None,
        "states": dict(sorted(states.items())),
        "reason": untested[0]["reason"] if untested else "",
    }


def _verdict(cells: list[dict], member_order: list[str]) -> str:
    """五态汇总：按成员顺序取第一个给出 status 的成员，再按枚举优先级取值。"""
    for member in member_order:
        statuses = [c["status"] for c in cells
                    if c["member"] == member and c["status"] in _VERDICT_ORDER]
        if statuses:
            for verdict in _VERDICT_ORDER:
                if verdict in statuses:
                    return verdict
    return "n/a"


# ---------------------------------------------------------------- exploratory 轴（W8b）
def exploratory_dir(data_dir=None) -> Path:
    """``data/research/coverage_audits/``：W8b 覆盖扩展跑批汇总（独立产物）。"""
    return _data_root(data_dir) / Path(*EXPLORATORY_REL_DIR)


def _int_or_none(value):
    """只接受真正的 int（bool/float/字符串一律 None），避免把计数伪装成数字。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _str_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return sorted({str(v) for v in value if isinstance(v, str) and v})


def _exploratory_entry(path: Path, kind: str) -> dict:
    """读一份覆盖扩展汇总，抽取稳定字段；损坏/kind 不符抛 CoverageError。"""
    obj = _read_json(path, "exploratory 覆盖汇总")
    if str(obj.get("kind") or "") != kind:
        raise CoverageError(
            f"exploratory 汇总 kind 不符：{path}：{obj.get('kind')!r} != {kind!r}")
    statuses = obj.get("statuses")
    verdicts = obj.get("verdicts")
    return {
        "audit": str(obj.get("audit") or ""),
        "audit_sha256": str(obj.get("audit_sha256") or ""),
        "as_of": obj.get("as_of"),
        "generated_at": obj.get("generated_at"),
        "mode": str(obj.get("mode") or ""),
        "spec_name": str(obj.get("spec_name") or ""),
        "spec_sha1": str(obj.get("spec_sha1") or ""),
        "reason": str(obj.get("reason") or ""),
        "status": str(obj.get("status") or "unknown"),
        "n_series": _int_or_none(obj.get("n_series")),
        "n_cells": _int_or_none(obj.get("n_cells")),
        "n_tested": _int_or_none(obj.get("n_tested")),
        "n_gated": _int_or_none(obj.get("n_gated")),
        "statuses": dict(sorted(statuses.items())) if isinstance(statuses, dict) else {},
        "verdicts": dict(sorted(verdicts.items())) if isinstance(verdicts, dict) else {},
        "keys_tested": _str_list(obj.get("keys_tested")),
        "keys_gated": _str_list(obj.get("keys_gated")),
        "errors": [str(e) for e in obj.get("errors") or [] if str(e)],
        "error": str(obj.get("error") or ""),
        "global_q_min": _num(obj.get("global_q_min"), 6),
        "family_q_min": _num(obj.get("family_q_min"), 6),
        "promotion_blocked_by": _str_list(obj.get("promotion_blocked_by")),
    }


def load_exploratory(data_dir=None) -> dict:
    """汇总 ``coverage_audits/<kind>.json``；缺失/损坏降级为 warnings，不伪造数字。"""
    root = exploratory_dir(data_dir)
    audits: dict[str, dict] = {}
    warnings: list[str] = []
    for kind in EXPLORATORY_KINDS:
        path = root / EXPLORATORY_FILES[kind]
        if not path.exists():
            continue
        try:
            entry = _exploratory_entry(path, kind)
        except CoverageError as e:
            warnings.append(str(e))
            continue
        entry["file"] = "/".join(EXPLORATORY_REL_DIR + (EXPLORATORY_FILES[kind],))
        audits[kind] = entry
    counts = {}
    for kind in EXPLORATORY_KINDS:
        row = audits.get(kind) or {}
        counts[kind] = {
            "status": row.get("status"),
            "n_series": row.get("n_series"),
            "n_cells": row.get("n_cells"),
            "n_tested": row.get("n_tested"),
            "n_gated": row.get("n_gated"),
        }
    return {
        "available": bool(audits),
        "counts": counts,
        "audits": audits,
        "warnings": warnings,
        "note": ("W8b 覆盖扩展 exploratory 汇总（只读 data/research/coverage_audits/）；"
                 "只作『测过什么』的证据，不计入 confirmatory counts，也不改变 verdict。"),
    }


def build(data_dir=None, *, family: str | None = None, families_path=None) -> dict:
    """按 verifiability + family 成员最新 audit 生成覆盖矩阵（不写盘）。"""
    data = _data_root(data_dir)
    ver_path = data / "verifiability.json"
    if not ver_path.exists():
        raise CoverageError(
            f"缺少 {ver_path}，先跑 python -m workbench.research.verifiability")
    ver = _read_json(ver_path, "verifiability")
    rows = ver.get("rows")
    if not isinstance(rows, list) or not rows:
        raise CoverageError(f"verifiability.json 无有效 rows：{ver_path}")
    fid, fam = resolve_family(family, families_path=families_path)
    audits, missing_members, warnings = _load_member_audits(fam, data)
    member_order = [a["name"] for a in audits]
    cells = collect_cells(audits)

    ver_rows = {r["key"]: r for r in rows
                if isinstance(r, dict) and isinstance(r.get("key"), str)}
    by_key: dict[str, list[dict]] = {}
    for cell in cells:
        if cell["key"] in ver_rows:
            by_key.setdefault(cell["key"], []).append(cell)
    extra_keys = sorted({c["key"] for c in cells} - set(ver_rows))
    if extra_keys:
        warnings.append(f"audit 里有 verifiability 未覆盖的 key（已忽略）：{extra_keys}")
    canonical_cells = [c for c in cells if c["key"] in ver_rows]
    expected_h = _expected_horizons(canonical_cells)

    def _ordered(key: str) -> list[dict]:
        # 先按成员顺序（主口径在前），再按 horizon / kind，保证确定性。
        rank = {m: i for i, m in enumerate(member_order)}
        return sorted(by_key.get(key) or [],
                      key=lambda c: (rank.get(c["member"], 10 ** 6),
                                     c["h"] if c["h"] is not None else -1,
                                     c["kind"]))

    keys_payload: dict[str, dict] = {}
    for key in sorted(ver_rows):
        ordered = _ordered(key)
        summaries = {kind: _kind_summary([c for c in ordered if c["kind"] == kind])
                     for kind in KINDS}
        missing = [f"{kind}_{h}" for kind in KINDS
                   for h in expected_h.get(kind, [])
                   if h not in summaries[kind]["tested_h"]]
        keys_payload[key] = {
            "verifiability": str(ver_rows[key].get("status") or "no_data"),
            "odds": summaries["odds"],
            "ic": summaries["ic"],
            "event": summaries["event"],
            "verdict": _verdict(ordered, member_order),
            "missing": missing,
        }

    counts = {
        "testable": sum(1 for k in keys_payload.values()
                        if k["verifiability"] == "testable"),
        "odds_tested": sum(1 for k in keys_payload.values() if k["odds"]["tested"]),
        "ic_tested": sum(1 for k in keys_payload.values() if k["ic"]["tested"]),
        "event_tested": sum(1 for k in keys_payload.values() if k["event"]["tested"]),
    }
    members_meta = []
    for audit in audits:
        meta = audit["meta"] if isinstance(audit.get("meta"), dict) else {}
        rows_a = audit["obj"].get("results")
        rows_a = rows_a if isinstance(rows_a, list) else []
        kinds = sorted({c["kind"] for c in cells if c["member"] == audit["name"]})
        members_meta.append({
            "name": audit["name"],
            "kinds": kinds,
            "as_of": meta.get("as_of"),
            "spec_sha1": meta.get("spec_sha1"),
            "n_cells": len(rows_a),
            "n_tested": sum(1 for r in rows_a
                            if isinstance(r, dict) and _num(r.get("p"), 6) is not None),
        })
    return {
        "_schema": SCHEMA,
        "as_of": (ver.get("meta") or {}).get("as_of"),
        "family": fid,
        "keys": keys_payload,
        "counts": counts,
        "meta": {
            "n_keys": len(keys_payload),
            "n_members": len(audits),
            "members": members_meta,
            "missing_members": missing_members,
            "expected_h": {kind: expected_h[kind] for kind in KINDS},
            "warnings": warnings,
            "note": "只读派生：verifiability + family 成员最新 audit；tested=p!=null；"
                    "verdict 为五态汇总，未测/不可测不代表反向；missing=族内实际用过的 "
                    "kind_horizon 里尚未测出的条目。",
        },
        "exploratory": load_exploratory(data),
    }


# ---------------------------------------------------------------- 写 / 对账
def write(payload: dict, data_dir=None) -> Path:
    """写 ``data/research/coverage.json``（原子写；同输入同字节）。"""
    path = _report_path(data_dir)
    text = json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True,
                      allow_nan=False)
    core.atomic_write_text(path, text + "\n")
    return path


def check(data_dir=None, *, family: str | None = None, families_path=None) -> dict:
    """``--check``：已落盘 coverage 与当前 audit/verifiability/exploratory 重算结果对账。"""
    fresh = build(data_dir, family=family, families_path=families_path)
    path = _report_path(data_dir)
    errors: list[str] = []
    stored = None
    if not path.exists():
        errors.append(f"coverage 不存在：{path}（先跑 python -m workbench.research.coverage）")
    else:
        try:
            stored = _read_json(path, "coverage")
        except CoverageError as e:
            errors.append(str(e))
    if stored is not None:
        for field in ("_schema", "as_of", "family"):
            if stored.get(field) != fresh.get(field):
                errors.append(f"{field} 不一致：落盘 {stored.get(field)!r} vs "
                              f"重算 {fresh.get(field)!r}")
        if stored.get("counts") != fresh.get("counts"):
            errors.append(f"counts 不一致：落盘 {stored.get('counts')!r} vs "
                          f"重算 {fresh.get('counts')!r}")
        if stored.get("exploratory") != fresh.get("exploratory"):
            errors.append("exploratory 不一致：落盘与 coverage_audits 重算结果不同"
                          "（重跑 python -m workbench.research.coverage 重建）")
        s_keys = stored.get("keys") if isinstance(stored.get("keys"), dict) else {}
        f_keys = fresh["keys"]
        if set(s_keys) != set(f_keys):
            errors.append(f"key 集合不一致：多 {sorted(set(s_keys) - set(f_keys))[:3]}，"
                          f"缺 {sorted(set(f_keys) - set(s_keys))[:3]}")
        for key in sorted(set(s_keys) & set(f_keys)):
            s_row = s_keys[key] if isinstance(s_keys[key], dict) else {}
            f_row = f_keys[key]
            for field in ("verifiability", "verdict", "missing"):
                if s_row.get(field) != f_row.get(field):
                    errors.append(f"{key}.{field} 不一致：落盘 {s_row.get(field)!r} vs "
                                  f"重算 {f_row.get(field)!r}")
            for kind in KINDS:
                s_tested = ((s_row.get(kind) or {}).get("tested")
                            if isinstance(s_row.get(kind), dict) else None)
                if s_tested != f_row[kind]["tested"]:
                    errors.append(f"{key}.{kind}.tested 不一致：落盘 {s_tested!r} vs "
                                  f"重算 {f_row[kind]['tested']!r}")
    return {"ok": not errors, "errors": errors, "fresh": fresh,
            "stored": stored, "path": str(path)}


# ---------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="研究覆盖矩阵（只读、可重建）")
    ap.add_argument("--family", default="", help=f"family id（默认 {DEFAULT_FAMILY}）")
    ap.add_argument("--data-dir", default="", help="data 目录（默认 data/；测试用临时目录）")
    ap.add_argument("--families", default="", help="families.json 路径")
    ap.add_argument("--check", action="store_true", help="校验落盘 coverage 与 audit 一致")
    args = ap.parse_args(argv)
    data_dir = args.data_dir or None
    families_path = args.families or None
    try:
        if args.check:
            out = check(data_dir, family=args.family or None,
                        families_path=families_path)
            if out["ok"]:
                fresh = out["fresh"]
                print(f"CHECK OK {fresh['family']} as_of={fresh['as_of']} "
                      f"counts={fresh['counts']}")
                return 0
            for err in out["errors"]:
                print(f"  FAIL  {err}")
            return 2
        payload = build(data_dir, family=args.family or None,
                        families_path=families_path)
        path = write(payload, data_dir)
        counts = payload["counts"]
        print(f"coverage {payload['family']} as_of={payload['as_of']} "
              f"keys={payload['meta']['n_keys']} counts={counts}")
        expl = payload.get("exploratory") or {}
        if expl.get("available"):
            parts = [f"{kind}: tested={row.get('n_tested')}/{row.get('n_series')}"
                     for kind, row in sorted((expl.get("counts") or {}).items())]
            print("exploratory " + " ".join(parts))
        for member in payload["meta"]["missing_members"]:
            print(f"  WARN  缺成员 audit：{member}（相关 key 按未测处理）")
        print(f"written={path}")
        return 0
    except (CoverageError, FAM.FamilyError) as e:
        print(f"[coverage] 拒绝：{e}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
