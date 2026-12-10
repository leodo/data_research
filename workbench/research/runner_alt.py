# -*- coding: utf-8 -*-
"""IC / 事件研究跑批：与 odds runner 并列，不混用 FiveState。

用法：
    python -m workbench.research.runner_alt --spec specs/ic_2026Q4.json
    python -m workbench.research.runner_alt --spec specs/event_2026Q4.json
    python -m workbench.research.runner_alt --spec ... --no-write
    python -m workbench.research.runner_alt --spec ... --snapshot <sha256>
    python -m workbench.research.runner_alt --spec ... --exploratory --reason "敏感性"
    python -m workbench.research.runner_alt --spec ... --relock --reason "修正口径"

产物：data/ic_audit.json / event_audit.json（按 spec 推导）+ run artifacts + trial_log。
零网络；只读输入序列，写 data/ 研究产物（audit / run artifacts / trial_log / 输入快照），
不改 catalog 与生产代码。

W1b 研究诚信（docs/design/RESEARCH_INTEGRITY.md，与 odds runner 同语义）：
* 写产物（write/artifacts/trial_log 任一为真）前强制 ``lock.ensure_run_allowed``：
  无锁 / spec hash 变更 / 预登记晚于锁 一律拒绝；``--exploratory --reason`` 可跑，
  但 audit 标 exploratory、永不 verified；``--relock --reason`` 先追加新锁再跑；
* 写 audit 前先把旧 audit 归档（复用 ``report.archive_pending_audit``），失败即中止；
* audit meta 增 mode/spec_registry_sha1/preregistered_sha1/family/global_q_min/
  exploratory_reason/promotion_blocked_by；IC/event 的 tested 格子经
  ``family.runtime_global`` 参与 efficacy_v1 族系全局 BH-FDR。

W2 快照：panel.align + benchmark 之后默认 capture 输入快照（复用
``snapshot.capture``），manifest/payload meta 记录 ``snapshot``；``--snapshot``
从快照加载（复现用）；``--no-snapshot`` 跳过 capture（audit 标 snapshot=null，
``promotion_blocked_by`` 记 no_snapshot）。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import experiment as X
from workbench.research import family as FAM
from workbench.research import lock as L
from workbench.research import report as R
from workbench.research import snapshot as SNAP
from workbench.research import stats
from workbench.research import universe
from workbench.research.panel import Panel
from workbench.research.tests import event as EV
from workbench.research.tests import ic as IC


def _jsonable(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        out[k] = json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict, tuple)) else v
    return out


def write_alt_artifacts(run_id: str, spec: X.ExperimentSpec, manifest: X.Manifest,
                        results: list, *, data_dir=None) -> str:
    data = Path(data_dir or DATA)
    root = data / "research" / "runs" / run_id
    root.mkdir(parents=True, exist_ok=True)
    core.atomic_write_text(root / "manifest.json",
                           json.dumps(manifest.as_dict(), ensure_ascii=False, indent=1))
    rows = [_jsonable(r.as_dict()) for r in results]
    core.atomic_write_text(root / "results.csv", pd.DataFrame(rows).to_csv(index=False))
    lines = [f"# IC/事件跑批：{spec.name}", "",
             f"- as_of: {spec.as_of}",
             f"- mode: {manifest.mode}（IC/event 不产生五态，n_verified 恒 0）",
             f"- family: {manifest.family or '—'}",
             f"- spec_sha1: {manifest.spec_sha1}",
             f"- data_sha1: {manifest.data_sha1}",
             f"- snapshot_sha256: {manifest.snapshot_sha256 or '—'}（缺快照时为空）",
             f"- spec_registry_sha1: {manifest.spec_registry_sha1 or '—'}",
             f"- n_cells / n_tested / n_gated: "
             f"{manifest.n_cells} / {manifest.n_tested} / {manifest.n_gated}",
             f"- n_verified: {manifest.n_verified}",
             f"- family_q_min: {manifest.family_q_min}", "",
             "| key | kind | h | p | q |"]
    lines += ["|---|---|---:|---:|---:|"]
    for r in results:
        d = r.as_dict()
        lines.append(f"| {d.get('key')} | {d.get('kind', '')} | {d.get('h')} | "
                     f"{d.get('p')} | {d.get('q')} |")
    core.atomic_write_text(root / "report.md", "\n".join(lines) + "\n")
    return str(root)


# ---------------------------------------------------------------- W2 输入快照
def _load_inputs(spec: X.ExperimentSpec, *, snapshot=None, no_snapshot: bool,
                 snapshot_root=None):
    """返回 (panel, benchmark, calendar, snapshot_ref)；语义与 odds runner 一致。

    优先级：``snapshot`` 从快照加载（不重复 capture）> 正常加载后 capture >
    ``no_snapshot`` 跳过 capture。
    """
    if snapshot is not None:
        try:
            loaded = SNAP.load(snapshot, root=snapshot_root)
        except SNAP.SnapshotError as e:
            raise SystemExit(f"快照加载失败：{e}") from None
        snap_as_of = str(loaded.manifest.get("as_of") or "")
        if snap_as_of != str(spec.as_of)[:10]:
            raise SystemExit(
                f"快照 as_of={snap_as_of} 与 spec.as_of={spec.as_of} 不一致")
        return loaded.panel, loaded.benchmark, loaded.calendar, loaded.ref
    panel = Panel.load(spec.series, as_of=spec.as_of)
    if panel.missing:
        raise SystemExit(f"缺少序列：{list(panel.missing)}")
    hs = universe.load_benchmark(spec.benchmark, as_of=spec.as_of)
    if hs.empty:
        raise SystemExit(f"缺少基准：{spec.benchmark}")
    cal = pd.DatetimeIndex(hs.index)
    panel = panel.align(cal)
    ref = None
    if not no_snapshot:
        try:
            ref = SNAP.capture(panel, hs, spec.as_of, spec.series,
                               spec.benchmark, [spec.name], root=snapshot_root)
        except (SNAP.SnapshotError, OSError) as e:
            raise SystemExit(f"输入快照 capture 失败（中止跑批，不写 audit）：{e}") from None
    return panel, hs, cal, ref


# ---------------------------------------------------------------- W1 诚信 gate
def _resolve_mode(spec: X.ExperimentSpec, *, enforce: bool, exploratory: bool,
                  relock: bool, reason: str, registry_path) -> L.RunMode:
    """写产物 → 强制检查（拒绝即 SystemExit）；只读诊断 → 宽松判定（同 runner）。"""
    if enforce:
        return L.ensure_run_allowed(
            spec, exploratory=exploratory, relock=relock, reason=reason,
            registry_path=registry_path)
    if relock:
        raise SystemExit(
            "--relock 会写 specs/registry.json，不能与只读跑批同用；"
            "只读诊断请去掉 --relock")
    if exploratory and not str(reason).strip():
        raise SystemExit("--exploratory 必须带 --reason（写进 audit/trial_log）")
    return L.probe_run_mode(spec, exploratory=exploratory, reason=reason,
                            registry_path=registry_path)


# ---------------------------------------------------------------- 全局 FDR
def _current_tests(spec: X.ExperimentSpec, results: list, kind: str) -> list[dict]:
    """把本轮 results 变成全局 FDR 输入（只收 p != null 的 tested 格子）。"""
    tests = []
    for r in results:
        if r.p is None:
            continue
        row = r.as_dict()
        tests.append({
            "id": FAM.cell_id(spec.name, row, {"kind": kind}),
            "p": float(r.p), "member": spec.name,
            "key": row.get("key"), "kind": kind, "h": row.get("h"),
        })
    return tests


def _global_context(spec: X.ExperimentSpec, results: list, kind: str, *,
                    data_dir=None, families_path=None) -> dict:
    """族系全局 q；缺 family/缺成员 audit 时不中止跑批，只标 global_q_min=null。"""
    try:
        return FAM.runtime_global(spec.name, _current_tests(spec, results, kind),
                                  data_dir=data_dir, families_path=families_path)
    except FAM.FamilyError as e:
        core.log(f"[research-alt] 全局 FDR 不可用（global_q_min=null）：{e}")
        family_id = ""
        try:
            found = FAM.family_of(spec.name, families_path=families_path)
            family_id = found[0] if found else ""
        except FAM.FamilyError:
            family_id = ""
        return {"family": family_id, "tests": {}, "q_min": None, "n_tests": 0,
                "n_tests_current": 0, "members": [], "error": str(e)}


def _promotion_blocked(*, mode: str, snapshot_ok: bool,
                       global_q_min, alpha: float) -> list[str]:
    """promotion 阻断原因；IC/event 无五态，n_verified 恒 0 不依赖此列表。"""
    blocked = set()
    if mode != "confirmatory":
        blocked.add("exploratory")
    if not snapshot_ok:
        blocked.add("no_snapshot")
    if mode == "confirmatory" and (global_q_min is None
                                   or float(global_q_min) >= float(alpha)):
        blocked.add("global_fdr")
    return sorted(blocked)


def run(spec: X.ExperimentSpec, *, write=True, artifacts=True,
        trial_log=True, out_name: str | None = None,
        snapshot=None, no_snapshot: bool = False, snapshot_root=None,
        exploratory: bool = False, relock: bool = False, reason: str = "",
        registry_path=None, families_path=None, data_dir=None):
    kinds = {h.kind for h in spec.hypotheses}
    if len(kinds) != 1 or "odds" in kinds:
        raise SystemExit("runner_alt 只接纯 ic 或纯 event spec")
    kind = next(iter(kinds))
    if snapshot is not None and no_snapshot:
        raise SystemExit("snapshot 与 no_snapshot 不能同时使用")
    started = X.utc_now()
    enforce = bool(write or artifacts or trial_log)
    # 先做“confirmatory 必须快照”的廉价检查，避免 --relock 先写了 registry 再拒绝
    if enforce and not exploratory and no_snapshot:
        L.ensure_snapshot_allowed(spec, "confirmatory", no_snapshot=True)
    decision = _resolve_mode(
        spec, enforce=enforce, exploratory=exploratory, relock=relock,
        reason=reason, registry_path=registry_path)
    if enforce:
        L.ensure_snapshot_allowed(spec, decision.mode, no_snapshot=no_snapshot)
    mode = decision.mode
    panel, hs, cal, ref = _load_inputs(
        spec, snapshot=snapshot, no_snapshot=no_snapshot,
        snapshot_root=snapshot_root)
    fwd = {h: (hs.shift(-h) / hs - 1.0).reindex(cal) for h in spec.horizons}
    pct_cache: dict[str, pd.DataFrame] = {}

    def _pct(name: str) -> pd.DataFrame:
        if name not in pct_cache:
            pct_cache[name] = panel.transform(name)
        return pct_cache[name]

    results = []
    for hyp in spec.hypotheses:
        pct = _pct(hyp.transform)
        if hyp.key not in pct.columns:
            raise SystemExit(f"transform={hyp.transform} 无法生成 {hyp.key}")
        x = pct[hyp.key].to_numpy(float)
        y = fwd[hyp.horizon].to_numpy(float)
        seed = stats.random_seed(spec.name, hyp.key, hyp.kind, hyp.horizon, hyp.transform)
        if hyp.kind == "ic":
            r = IC.run_ic(x, y, key=hyp.key, horizon=hyp.horizon, block=hyp.horizon,
                          n_boot=spec.n_boot, seed=seed)
        else:
            r = EV.event_study(x, y, key=hyp.key, tail=hyp.tail,
                               horizon=hyp.horizon, n_boot=spec.n_boot, seed=seed)
        results.append(r)

    ps = [r.p for r in results if r.p is not None]
    qs = stats.bh_fdr(ps) if ps else []
    for r, q in zip([r for r in results if r.p is not None], qs):
        r.q = round(float(q), 4)
    gctx = _global_context(spec, results, kind, data_dir=data_dir,
                           families_path=families_path)
    global_q_min = gctx.get("q_min")
    n_verified = 0
    manifest = X.make_manifest(
        spec, data_sha1=panel.hash(), n_cells=len(results),
        n_tested=len(ps), n_gated=len(results) - len(ps), n_verified=n_verified,
        family_q_min=round(float(min(qs)), 4) if len(qs) else None,
        started_at=started, snapshot_sha256=ref.sha256 if ref else "",
        mode=mode, family=gctx.get("family") or "",
        spec_registry_sha1=decision.registry_sha1,
        preregistered_sha1=decision.preregistered_sha1())
    snapshot_meta = ({"sha256": ref.sha256, "as_of": ref.as_of} if ref else None)
    payload = {
        "schema_version": 1,
        "meta": {
            "experiment": spec.name, "as_of": spec.as_of, "kind": kind,
            "spec_sha1": manifest.spec_sha1, "data_sha1": manifest.data_sha1,
            "snapshot": snapshot_meta,
            "mode": mode,
            "spec_registry_sha1": decision.registry_sha1,
            "preregistered_sha1": decision.preregistered_sha1(),
            "family": gctx.get("family") or None,
            "global_q_min": global_q_min,
            "exploratory_reason": decision.exploratory_reason or None,
            "n_series": manifest.n_series, "n_cells": manifest.n_cells,
            "n_tested": manifest.n_tested, "n_gated": manifest.n_gated,
            "n_verified": n_verified,
            "family_q_min": manifest.family_q_min,
            "transforms": sorted({h.transform for h in spec.hypotheses}),
            "preregistered": spec.preregistered,
            "generated_at": X.utc_now(),
            "git_sha": manifest.git_sha, "python": manifest.python,
            "promotion_blocked_by": _promotion_blocked(
                mode=mode, snapshot_ok=ref is not None,
                global_q_min=global_q_min, alpha=spec.alpha),
            "note": ("IC/事件研究产物；IC 不设五态，event 只报命中率/超额；"
                     "不是策略回测，n_verified 恒为 0。"),
        },
        "results": [r.as_dict() for r in results],
        "by_key": {k: [r.as_dict() for r in results if r.key == k] for k in spec.series},
    }
    name = out_name or ("ic_audit" if kind == "ic" else "event_audit")
    run_id = X.new_run_id(spec.name)
    if write:
        try:
            R.archive_pending_audit(
                spec.name, spec_sha1=manifest.spec_sha1, mode=mode,
                data_dir=data_dir, out_name=name)
        except R.ArchiveError as e:
            raise SystemExit(
                f"旧 audit 归档失败，已中止（不允许覆盖未归档审计）：{e}") from None
        core.write_json_js(name, payload, name.upper(), data_dir=data_dir)
    if artifacts:
        write_alt_artifacts(run_id, spec, manifest, results, data_dir=data_dir)
    if trial_log:
        R.append_trial_log(
            spec, manifest, {"family_q_min": manifest.family_q_min},
            decision=(f"runner_alt:{kind} mode={mode} n_tests={len(ps)} "
                      f"q_min={manifest.family_q_min} global_q_min={global_q_min}；"
                      "IC/event 不产生五态，n_verified=0"),
            data_dir=data_dir)
    return payload, manifest, results


def _print_summary(payload: dict, results: list) -> None:
    m = payload["meta"]
    snap = (m.get("snapshot") or {}).get("sha256") or "—"
    print(f"=== {m['kind']} {m['experiment']} as_of={m['as_of']} "
          f"mode={m.get('mode')} family={m.get('family') or '—'} ===")
    print(f"spec_sha1={m['spec_sha1'][:12]} data_sha1={m['data_sha1'][:12]} "
          f"snapshot={snap[:12]} cells={m['n_cells']} tested={m['n_tested']} "
          f"gated={m['n_gated']}")
    print(f"verified={m['n_verified']} q_min={m['family_q_min']} "
          f"global_q_min={m.get('global_q_min')}")
    blocked = m.get("promotion_blocked_by") or []
    if blocked:
        print(f"promotion_blocked_by={blocked}")
    for r in results:
        d = r.as_dict()
        print(f"{d.get('key')}\t{d.get('h')}\t{d.get('p')}\t{d.get('q')}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="IC / 事件研究跑批")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--no-write", action="store_true", help="不写 data/<ic|event>_audit.*")
    ap.add_argument("--no-artifacts", action="store_true", help="不写 run artifacts")
    ap.add_argument("--no-trial-log", action="store_true", help="不追加 trial_log")
    ap.add_argument("--snapshot", default="", metavar="SHA256",
                    help="从内容寻址输入快照加载 panel/benchmark（复现用）")
    ap.add_argument("--no-snapshot", action="store_true",
                    help="不 capture 输入快照（exploratory；audit 标 snapshot=null）")
    ap.add_argument("--snapshot-root", default="",
                    help="快照根目录（默认 data/research/snapshots）")
    ap.add_argument("--exploratory", action="store_true",
                    help="探索性跑批：不改 registry，audit 标 exploratory，永不 verified")
    ap.add_argument("--reason", default="", help="exploratory/relock 的公开理由（必填）")
    ap.add_argument("--relock", action="store_true",
                    help="spec 变更后追加新锁再跑（必须带 --reason）")
    ap.add_argument("--registry", default="",
                    help="预登记 registry 路径（默认 specs/registry.json）")
    ap.add_argument("--families", default="",
                    help="families.json 路径（默认 specs/families.json）")
    ap.add_argument("--data-dir", default="",
                    help="产物目录（默认 data/；测试用临时目录）")
    args = ap.parse_args(argv)
    if args.snapshot and args.no_snapshot:
        ap.error("--snapshot 与 --no-snapshot 互斥")
    if args.relock and args.exploratory:
        ap.error("--relock 与 --exploratory 互斥")
    spec = X.ExperimentSpec.from_json(args.spec)
    payload, _manifest, results = run(
        spec, write=not args.no_write, artifacts=not args.no_artifacts,
        trial_log=not args.no_trial_log, out_name=args.out or None,
        snapshot=args.snapshot or None, no_snapshot=args.no_snapshot,
        snapshot_root=args.snapshot_root or None,
        exploratory=args.exploratory, relock=args.relock, reason=args.reason,
        registry_path=args.registry or None,
        families_path=args.families or None,
        data_dir=args.data_dir or None)
    _print_summary(payload, results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
