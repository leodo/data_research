# -*- coding: utf-8 -*-
"""快照回放：只凭 audit + snapshot 重跑，并比较 results 是否一致。

用法：
    python -m workbench.research.replay \\
        --audit data/research/audits/odds_2026Q4/<file>.json --out /tmp/replay

流程（设计见 docs/design/RESEARCH_SNAPSHOTS.md §6.2）：

1. 读 audit 的 ``meta.snapshot.sha256``；旧 audit 没有快照 → ``supported=false``；
2. 校验快照（hash/manifest/日历）；
3. 用快照 panel/benchmark 替代 ``Panel.load``，调
   ``runner.run(..., write=False, artifacts=False, trial_log=False, snapshot=ref)``；
4. 同一 git commit：results 逐字段一致（浮点用 repr 比较）；
   不同 commit：只比 key/h/sign/effect_pp/q/status，浮点容差 ``--tolerance``，
   并标 ``code_changed=true``（不宣称统计实现变更下可复现）；
5. 输出 ``<out>/replay.json``。

退出码：0 = supported 且 match；1 = 数值/字段不一致；2 = unsupported/快照损坏/spec 变更。
零网络、只读 data/ 与快照；只写 ``--out``。
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from workbench import core
from workbench.paths import DATA, ROOT
from workbench.research import experiment as X
from workbench.research import runner as RUN
from workbench.research import snapshot as S

REPLAY_SCHEMA = 1
DEFAULT_TOLERANCE = 1e-9
REQUIRED_FIELDS = ("key", "h", "sign", "effect_pp", "q", "status")
_NUMERIC = (int, float)


class ReplayError(RuntimeError):
    """audit 不可读/缺字段/无法定位 spec 等回放前置错误。"""


def load_audit(path) -> dict:
    p = Path(path)
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise ReplayError(f"audit 不可读：{p}：{e}") from None
    except ValueError as e:
        raise ReplayError(f"audit JSON 非法：{p}：{e}") from None
    if not isinstance(obj, dict):
        raise ReplayError(f"audit 不是 JSON 对象：{p}")
    if not isinstance(obj.get("results"), list):
        raise ReplayError(f"audit 缺 results 数组：{p}")
    return obj


def find_spec(audit: dict, spec_path=None):
    """定位 spec：显式路径优先，否则 ``specs/<experiment>.json``。"""
    meta = audit.get("meta") or {}
    name = str(meta.get("experiment") or "")
    path = Path(spec_path) if spec_path else (Path(ROOT) / "specs" / f"{name}.json")
    if not path.is_file():
        raise ReplayError(f"找不到 spec：{path}（用 --spec 指定）")
    spec = X.ExperimentSpec.from_json(path)
    if name and spec.name != name:
        raise ReplayError(f"spec.name={spec.name!r} 与 audit.experiment={name!r} 不一致")
    return spec, str(path)


def _is_number(value) -> bool:
    return isinstance(value, _NUMERIC) and not isinstance(value, bool)


def _strict_equal(a, b) -> bool:
    """逐字段比较：浮点走 repr（canonical_json 即 Python 最短往返表示）。"""
    return X.canonical_json(a) == X.canonical_json(b)


def _num_equal(a, b, tol: float) -> bool:
    fa, fb = float(a), float(b)
    if math.isnan(fa) or math.isnan(fb):
        return math.isnan(fa) and math.isnan(fb)
    return abs(fa - fb) <= tol


def _row_key(row: dict):
    try:
        return str(row.get("key")), int(row.get("h"))
    except (TypeError, ValueError):
        raise ReplayError(f"audit.results 行缺合法 key/h：{row!r}") from None


def _delta(row, field, archived, replayed) -> dict:
    out = {"key": row[0], "h": row[1], "field": field,
           "archived": archived, "replayed": replayed}
    if _is_number(archived) and _is_number(replayed):
        out["delta"] = float(replayed) - float(archived)
    return out


def compare_results(archived: list, replayed: list, *, tolerance=None) -> tuple[bool, list]:
    """比较归档 results 与重跑 results。

    ``tolerance is None`` → 严格逐字段（同一 git commit）；
    否则只比关键字段并允许 ``abs(diff) <= tolerance``（跨代码版本）。
    """
    arch, rep = {}, {}
    for i, row in enumerate(archived):
        if not isinstance(row, dict):
            raise ReplayError(f"audit.results[{i}] 不是对象")
        key = _row_key(row)
        if key in arch:
            raise ReplayError(f"audit.results 重复 (key,h)={key}")
        arch[key] = row
    for i, row in enumerate(replayed):
        key = _row_key(row)
        if key in rep:
            raise ReplayError(f"重跑 results 重复 (key,h)={key}")
        rep[key] = row
    deltas: list = []
    for key in sorted(set(arch) | set(rep)):
        if key not in arch or key not in rep:
            deltas.append({"key": key[0], "h": key[1], "field": "_row",
                           "archived": key in arch, "replayed": key in rep})
            continue
        a, b = arch[key], rep[key]
        if tolerance is None:
            for field in sorted(set(a) | set(b)):
                if field not in a or field not in b:
                    deltas.append({"key": key[0], "h": key[1], "field": field,
                                   "archived": a.get(field, "<missing>"),
                                   "replayed": b.get(field, "<missing>")})
                elif not _strict_equal(a[field], b[field]):
                    deltas.append(_delta(key, field, a[field], b[field]))
        else:
            for field in REQUIRED_FIELDS:
                if field not in a or field not in b:
                    deltas.append({"key": key[0], "h": key[1], "field": field,
                                   "archived": a.get(field, "<missing>"),
                                   "replayed": b.get(field, "<missing>")})
                elif _is_number(a[field]) and _is_number(b[field]):
                    if not _num_equal(a[field], b[field], tolerance):
                        deltas.append(_delta(key, field, a[field], b[field]))
                elif not _strict_equal(a[field], b[field]):
                    deltas.append(_delta(key, field, a[field], b[field]))
    return not deltas, deltas[:200]


def _write(out_dir, result: dict) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / "replay.json"
    core.atomic_write_text(path, json.dumps(result, ensure_ascii=False, indent=1,
                                            allow_nan=False) + "\n")
    return result


def replay(audit_path, out_dir, *, spec_path=None, snapshot_root=None,
           tolerance: float = DEFAULT_TOLERANCE):
    """执行回放；返回 (result, exit_code)。"""
    base = {"_schema": REPLAY_SCHEMA, "audit": str(audit_path),
            "generated_at": X.utc_now(), "supported": True, "match": False}
    audit = load_audit(audit_path)
    meta = audit.get("meta") or {}
    kind = str(meta.get("kind") or "odds")
    if kind in ("ic", "event"):
        base.update({"supported": False, "reason": "unsupported_runner",
                     "detail": f"audit.meta.kind={kind}，replay 只支持 odds runner"})
        return _write(out_dir, base), 2
    snap_meta = meta.get("snapshot")
    sha = snap_meta.get("sha256") if isinstance(snap_meta, dict) else None
    if not sha:
        base.update({"supported": False, "reason": "no_snapshot",
                     "detail": "旧 audit 无快照；不迁移、不伪造，replay 不支持"})
        return _write(out_dir, base), 2
    try:
        loaded = S.load(sha, root=snapshot_root)
    except S.SnapshotError as e:
        base.update({"supported": False, "reason": "snapshot_invalid",
                     "detail": str(e)})
        return _write(out_dir, base), 2
    snap_as_of = str(loaded.manifest.get("as_of") or "")
    if snap_as_of != str(meta.get("as_of") or ""):
        base.update({"supported": False, "reason": "snapshot_as_of_mismatch",
                     "detail": f"snapshot.as_of={snap_as_of} vs "
                               f"audit.meta.as_of={meta.get('as_of')!r}"})
        return _write(out_dir, base), 2
    try:
        spec, spec_path_used = find_spec(audit, spec_path)
        audit_spec_sha = str(meta.get("spec_sha1") or "")
        if not audit_spec_sha:
            raise ReplayError("audit.meta 缺 spec_sha1，无法确认预登记 spec 身份")
        if spec.sha1() != audit_spec_sha:
            raise ReplayError(
                f"spec 已变更：audit={audit_spec_sha[:12]} vs 当前={spec.sha1()[:12]}；"
                "回放必须使用同一预登记 spec")
        _payload, manifest, results = RUN.run(
            spec, write=False, artifacts=False, trial_log=False,
            snapshot=loaded.ref, snapshot_root=snapshot_root)
    except ReplayError as e:
        base.update({"supported": False, "reason": "spec_changed", "detail": str(e)})
        return _write(out_dir, base), 2
    except SystemExit as e:
        base.update({"supported": False, "reason": "rerun_failed", "detail": str(e)})
        return _write(out_dir, base), 2

    replayed_rows = [r.as_dict() for r in results]
    audit_git = str(meta.get("git_sha") or "")
    current_git = X.git_sha()
    git_match = bool(audit_git) and audit_git == current_git
    tol = None if git_match else float(tolerance)
    match, deltas = compare_results(audit["results"], replayed_rows, tolerance=tol)
    data_sha_match = bool(meta.get("data_sha1")) and meta["data_sha1"] == manifest.data_sha1
    base.update({
        "supported": True,
        "match": bool(match),
        "git_sha_match": git_match,
        "code_changed": not git_match,
        "experiment": spec.name,
        "snapshot": {"sha256": str(sha), "as_of": snap_as_of},
        "spec": {"path": spec_path_used, "sha1": spec.sha1(),
                 "audit_sha1": str(meta.get("spec_sha1") or "")},
        "archived": {"git_sha": audit_git, "python": str(meta.get("python") or ""),
                     "data_sha1": str(meta.get("data_sha1") or ""),
                     "n_rows": len(audit["results"])},
        "replayed": {"git_sha": current_git, "python": manifest.python,
                     "data_sha1": manifest.data_sha1,
                     "n_rows": len(replayed_rows)},
        "data_sha1_match": data_sha_match,
        "tolerance": tol,
        "deltas": deltas,
        "notes": (["git commit 不同：只做数值容差比较，不宣称可复现"] if not git_match else [])
                 + ([] if data_sha_match else ["重跑 data_sha1 与归档不一致（快照/对齐需人工核查）"]),
    })
    return _write(out_dir, base), (0 if match else 1)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="快照回放：audit + snapshot → 重跑比较")
    ap.add_argument("--audit", required=True, help="audit JSON 路径")
    ap.add_argument("--out", default="",
                    help="输出目录（默认 data/research/replays/<audit-stem>/）")
    ap.add_argument("--spec", default="", help="spec 路径（默认 specs/<experiment>.json）")
    ap.add_argument("--snapshot-root", default="",
                    help="快照根目录（默认 data/research/snapshots）")
    ap.add_argument("--tolerance", type=float, default=DEFAULT_TOLERANCE,
                    help="不同 git commit 的数值容差（默认 1e-9）")
    args = ap.parse_args(argv)
    audit = Path(args.audit)
    out = (Path(args.out) if args.out
           else Path(DATA) / "research" / "replays" / audit.stem)
    result, code = replay(args.audit, out, spec_path=args.spec or None,
                          snapshot_root=args.snapshot_root or None,
                          tolerance=args.tolerance)
    brief = {k: result.get(k) for k in
             ("supported", "match", "code_changed", "reason", "snapshot",
              "data_sha1_match", "n_deltas") if k in result}
    if code == 1:
        brief["n_deltas"] = len(result.get("deltas") or [])
    print(json.dumps(brief, ensure_ascii=False))
    print(f"replay -> {out / 'replay.json'}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
