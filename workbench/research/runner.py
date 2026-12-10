# -*- coding: utf-8 -*-
"""研究引擎 CLI：跑一个预登记 spec，产出 evidence + manifest + run artifacts。

用法：
    python -m workbench.research.runner --spec specs/odds_2026Q4.json
    python -m workbench.research.runner --spec ... --as-of 2026-12-09
    python -m workbench.research.runner --spec ... --no-write   # 只打印（只读诊断）
    python -m workbench.research.runner --spec ... --snapshot <sha256>  # 从快照复现
    python -m workbench.research.runner --spec ... --exploratory --reason "敏感性"
    python -m workbench.research.runner --spec ... --relock --reason "修正 min_effect"

纪律：零网络、只读 data/；规范产物写 data/odds_audit.json/.js；
每次跑批追加 trial_log；不改任何生产产物。

W1 研究诚信（docs/design/RESEARCH_INTEGRITY.md）：
* 写产物（write/artifacts/trial_log 任一为真）前强制 ``lock.ensure_run_allowed``：
  无锁 / spec hash 变更 / 预登记晚于锁 一律拒绝，并给出 relock/exploratory 命令；
* ``--exploratory --reason`` 可跑，但 audit 标 exploratory、永不 verified；
* 写 audit 前先把旧 audit 归档（report.archive_pending_audit），失败即中止；
* audit meta 增 mode/spec_registry_sha1/preregistered_sha1/family/global_q_min/
  exploratory_reason；全局 q 来自 cross-spec 的 family BH-FDR。

W2 快照：panel.align + benchmark 之后默认 capture 输入快照（内容寻址，
见 snapshot.py），manifest/audit meta 记录 ``snapshot.sha256``；
``--snapshot`` 直接从快照加载 panel/benchmark（replay 用），
``--no-snapshot`` 跳过 capture（audit 标 ``snapshot=null``，exploratory 用）。
"""
from __future__ import annotations

import argparse
from dataclasses import replace

import pandas as pd

from workbench import core
from workbench.research import experiment as X
from workbench.research import family as FAM
from workbench.research import lock as L
from workbench.research import report as R
from workbench.research import snapshot as SNAP
from workbench.research import stats
from workbench.research import universe
from workbench.research import verdict as V
from workbench.research.panel import Panel
from workbench.research.tests import odds as O
from workbench.research.tests import placebo as PL
from workbench.research.tests import walkforward as WF


def _load_inputs(spec: X.ExperimentSpec, *, snapshot=None, no_snapshot: bool,
                 snapshot_root=None):
    """返回 (panel, benchmark, calendar, snapshot_ref)。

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
    """写产物 → 强制检查（拒绝即 SystemExit）；只读诊断 → 宽松判定。"""
    if enforce:
        return L.ensure_run_allowed(
            spec, exploratory=exploratory, relock=relock, reason=reason,
            registry_path=registry_path)
    if relock:
        raise SystemExit(
            "--relock 会写 specs/registry.json，不能与 --no-write/--no-artifacts/"
            "--no-trial-log 同用；只读诊断请去掉 --relock")
    if exploratory and not str(reason).strip():
        raise SystemExit("--exploratory 必须带 --reason（写进 audit/trial_log）")
    return L.probe_run_mode(spec, exploratory=exploratory, reason=reason,
                            registry_path=registry_path)


def _current_tests(spec: X.ExperimentSpec, results: list) -> list[dict]:
    """把本轮 results 变成全局 FDR 输入（只收 p != null 的 tested 格子）。"""
    tests = []
    for r in results:
        if r.p is None:
            continue
        row = r.as_dict()
        tests.append({
            "id": FAM.cell_id(spec.name, row, {"kind": "odds"}),
            "p": float(r.p), "member": spec.name,
            "key": row.get("key"), "kind": "odds", "h": row.get("h"),
        })
    return tests


def _global_context(spec: X.ExperimentSpec, results: list, *, data_dir=None,
                    families_path=None) -> dict:
    """族系全局 q；缺 family/缺成员 audit 时不中止跑批，只标 global_q_min=null。"""
    try:
        return FAM.runtime_global(spec.name, _current_tests(spec, results),
                                  data_dir=data_dir, families_path=families_path)
    except FAM.FamilyError as e:
        core.log(f"[research] 全局 FDR 不可用（global_q_min=null，verified 被阻断）：{e}")
        return {"family": "", "tests": {}, "q_min": None, "n_tests": 0,
                "n_tests_current": 0, "members": [], "error": str(e)}


def _apply_run_gate(results: list, *, mode: str, snapshot_ok: bool,
                    criteria: V.Criteria, global_q: dict, spec: X.ExperimentSpec):
    """在局部 FDR（finalize）之上叠加 W1 四重 gate，重写 status/reason。

    ``global_q`` 为 ``{id: q}``；空 dict 表示全局 q 缺失（verified 被阻断）。
    注意：exploratory/legacy 永远不给 verified。
    """
    for r in results:
        if r.p is None:
            continue
        row = r.as_dict()
        gq = global_q.get(FAM.cell_id(spec.name, row, {"kind": "odds"}))
        v = V.decide(
            sign=r.sign, effect_pp=r.effect_pp, q=r.q, ci_pp=r.ci_pp,
            power=r.power, subperiod_signs=r.subperiod_signs,
            price_controlled_pp=r.price_controlled_pp,
            wf_pass=r.wf_pass, placebo_ok=r.placebo_ok, criteria=criteria,
            min_effect_pp=r.min_effect_pp, mode=mode, snapshot_ok=snapshot_ok,
            global_q=gq)
        r.status, r.reason = v.status, v.reason


def run(spec: X.ExperimentSpec, *, as_of: str | None = None,
        write: bool = True, artifacts: bool = True,
        trial_log: bool = True, out_name: str = "odds_audit",
        snapshot=None, no_snapshot: bool = False,
        snapshot_root=None, exploratory: bool = False, relock: bool = False,
        reason: str = "", registry_path=None, families_path=None,
        data_dir=None) -> tuple[dict, X.Manifest, list]:
    started = X.utc_now()
    if as_of and as_of != spec.as_of:
        spec = replace(spec, as_of=as_of)
    if snapshot is not None and no_snapshot:
        raise SystemExit("snapshot 与 no_snapshot 不能同时使用")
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
    price = (hs.expanding(min_periods=250).rank(pct=True) * 100.0).reindex(cal)
    fwd = {h: (hs.shift(-h) / hs - 1.0) for h in spec.horizons}
    pct_cache: dict[str, pd.DataFrame] = {}

    def _pct(name: str) -> pd.DataFrame:
        if name not in pct_cache:
            pct_cache[name] = panel.transform(name)
        return pct_cache[name]

    results = []
    for hyp in spec.hypotheses:
        pct = _pct(hyp.transform)
        if hyp.key not in pct.columns:
            raise SystemExit(f"transform={hyp.transform} 无法生成 {hyp.key}（可能样本不足）")
        seed = stats.random_seed(spec.name, hyp.key, "odds", hyp.horizon, hyp.transform)
        x = pct[hyp.key].to_numpy(float)
        y = fwd[hyp.horizon].reindex(cal).to_numpy(float)
        r = O.odds_test(
            x, y,
            key=hyp.key, sign=hyp.sign, horizon=hyp.horizon,
            n_boot=spec.n_boot, seed=seed,
            price=price.to_numpy(float), dates=cal,
            min_blocks=spec.min_blocks, min_effect_pp=hyp.min_effect_pp,
            min_balance=spec.min_balance,
        )
        wf = WF.walkforward_odds(x, y, cal, sign=hyp.sign, horizon=hyp.horizon,
                                 min_effect_pp=hyp.min_effect_pp, min_blocks=6)
        r.wf_pass, r.wf_detail = wf["wf_pass"], wf
        if r.p is not None:
            pr = PL.placebo_rate(
                x, y, sign=hyp.sign, horizon=hyp.horizon, n_rep=30, n_boot=150,
                seed=stats.random_seed(spec.name, hyp.key, "placebo", hyp.horizon,
                                       hyp.transform),
                min_blocks=10, min_effect_pp=1e9)
            r.placebo_rate = pr["rate"]
            r.placebo_ok = PL.placebo_ok(pr["rate"])
        results.append(r)

    criteria = V.Criteria(alpha=spec.alpha)
    fam = O.finalize(results, criteria=criteria, wf_pass=None, placebo_ok=None)
    gctx = _global_context(spec, results, data_dir=data_dir,
                           families_path=families_path)
    _apply_run_gate(results, mode=mode, snapshot_ok=ref is not None,
                    criteria=criteria, global_q=gctx.get("tests") or {},
                    spec=spec)
    n_verified = sum(1 for r in results if r.status == "verified")
    manifest = X.make_manifest(
        spec, data_sha1=panel.hash(), n_cells=len(results),
        n_tested=fam["n_tested"], n_gated=fam["n_gated"],
        n_verified=n_verified, family_q_min=fam["family_q_min"],
        started_at=started, snapshot_sha256=ref.sha256 if ref else "",
        mode=mode, family=gctx.get("family") or "",
        spec_registry_sha1=decision.registry_sha1,
        preregistered_sha1=decision.preregistered_sha1())
    payload = R.build_payload(
        spec, manifest, results, fam, mode=mode,
        registry_sha1=decision.registry_sha1,
        preregistered_sha1=decision.preregistered_sha1(),
        family=gctx.get("family") or "",
        global_q_min=gctx.get("q_min"),
        exploratory_reason=decision.exploratory_reason or None)
    run_id = X.new_run_id(spec.name)
    if write:
        try:
            R.archive_pending_audit(
                spec.name, spec_sha1=manifest.spec_sha1, mode=mode,
                data_dir=data_dir, out_name=out_name)
        except R.ArchiveError as e:
            raise SystemExit(
                f"旧 audit 归档失败，已中止（不允许覆盖未归档审计）：{e}") from None
        R.write(payload, name=out_name, var=out_name.upper(), data_dir=data_dir)
    if artifacts:
        R.write_run_artifacts(run_id, spec, manifest, results, fam,
                              data_dir=data_dir)
    if trial_log:
        R.append_trial_log(
            spec, manifest, fam,
            decision=(f"{mode} 跑批：n_tested={fam['n_tested']}，"
                      f"n_verified={n_verified}，q_min={gctx.get('q_min')}；"
                      "OOS/placebo/全局 FDR 任一未过都不翻 catalog"),
            data_dir=data_dir)
    return payload, manifest, results


def _print_summary(payload: dict, results: list) -> None:
    m = payload["meta"]
    snap = (m.get("snapshot") or {}).get("sha256") or "—"
    print("=== 研究跑批 ===")
    print(f"experiment={m['experiment']} as_of={m['as_of']} mode={m.get('mode')} "
          f"family={m.get('family') or '—'}")
    print(f"spec_sha1={m['spec_sha1'][:12]} data_sha1={m['data_sha1'][:12]} "
          f"snapshot={snap[:12]} cells={m['n_cells']} tested={m['n_tested']} "
          f"gated={m['n_gated']}")
    print(f"verified={m['n_verified']} weak={m['n_weak']} null={m['n_null']} "
          f"insufficient={m['n_insufficient']} q_min={m['family_q_min']} "
          f"global_q_min={m.get('global_q_min')}")
    blocked = m.get("promotion_blocked_by") or []
    if blocked:
        print(f"promotion_blocked_by={blocked}")
    print("key\th\tsign\teffect_pp\tCI\tq\tn_eff\tMDE\tstatus\treason")
    for r in results:
        d = r.as_dict()
        ci = f"{d['ci_pp'][0]}~{d['ci_pp'][1]}"
        neff = f"{d['n_eff']:.1f}" if d["n_eff"] is not None else "—"
        mde = f"{d['mde_group_pp']:.1f}" if d["mde_group_pp"] is not None else "—"
        print(f"{d['key']}\t{d['h']}\t{d['sign']}\t{d['effect_pp']}\t{ci}\t"
              f"{d['q']}\t{neff}\t{mde}\t"
              f"{d['status']}\t{d['reason']}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="指标研究引擎（IC/赔率）跑批")
    ap.add_argument("--spec", required=True, help="实验 spec JSON 路径")
    ap.add_argument("--as-of", default="", help="覆盖 spec.as_of（会改变 spec_sha1）")
    ap.add_argument("--no-write", action="store_true", help="不写 data/odds_audit.*")
    ap.add_argument("--no-artifacts", action="store_true", help="不写 run artifacts")
    ap.add_argument("--no-trial-log", action="store_true", help="不追加 trial_log")
    ap.add_argument("--snapshot", default="", metavar="SHA256",
                    help="从内容寻址输入快照加载 panel/benchmark（复现/replay）")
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
    ap.add_argument("--out", default="odds_audit", help="产物名（默认 odds_audit）")
    args = ap.parse_args(argv)
    if args.snapshot and args.no_snapshot:
        ap.error("--snapshot 与 --no-snapshot 互斥")
    if args.relock and args.exploratory:
        ap.error("--relock 与 --exploratory 互斥")
    spec = X.ExperimentSpec.from_json(args.spec)
    payload, _manifest, results = run(
        spec, as_of=args.as_of or None, write=not args.no_write,
        artifacts=not args.no_artifacts, trial_log=not args.no_trial_log,
        out_name=args.out, snapshot=args.snapshot or None,
        no_snapshot=args.no_snapshot,
        snapshot_root=args.snapshot_root or None,
        exploratory=args.exploratory, relock=args.relock, reason=args.reason,
        registry_path=args.registry or None,
        families_path=args.families or None,
        data_dir=args.data_dir or None)
    _print_summary(payload, results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
