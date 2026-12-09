# -*- coding: utf-8 -*-
"""研究引擎 CLI：跑一个预登记 spec，产出 evidence + manifest + run artifacts。

用法：
    python -m workbench.research.runner --spec specs/odds_2026Q4.json
    python -m workbench.research.runner --spec ... --as-of 2026-12-09
    python -m workbench.research.runner --spec ... --no-write   # 只打印

纪律：零网络、只读 data/；规范产物写 data/odds_audit.json/.js；
每次跑批追加 trial_log；不改任何生产产物。
"""
from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path

import pandas as pd

from workbench.research import experiment as X
from workbench.research import report as R
from workbench.research import stats
from workbench.research import universe
from workbench.research import verdict as V
from workbench.research.panel import Panel
from workbench.research.tests import odds as O
from workbench.research.tests import placebo as PL
from workbench.research.tests import walkforward as WF


def run(spec: X.ExperimentSpec, *, as_of: str | None = None,
        write: bool = True, artifacts: bool = True,
        trial_log: bool = True, out_name: str = "odds_audit") -> tuple[dict, X.Manifest, list]:
    started = X.utc_now()
    if as_of and as_of != spec.as_of:
        spec = replace(spec, as_of=as_of)
    panel = Panel.load(spec.series, as_of=spec.as_of)
    if panel.missing:
        raise SystemExit(f"缺少序列：{list(panel.missing)}")
    hs = universe.load_benchmark(spec.benchmark, as_of=spec.as_of)
    if hs.empty:
        raise SystemExit(f"缺少基准：{spec.benchmark}")
    cal = pd.DatetimeIndex(hs.index)
    panel = panel.align(cal)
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

    fam = O.finalize(results, criteria=V.Criteria(alpha=spec.alpha),
                     wf_pass=None, placebo_ok=None)
    n_verified = sum(1 for r in results if r.status == "verified")
    manifest = X.make_manifest(
        spec, data_sha1=panel.hash(), n_cells=len(results),
        n_tested=fam["n_tested"], n_gated=fam["n_gated"],
        n_verified=n_verified, family_q_min=fam["family_q_min"],
        started_at=started)
    payload = R.build_payload(spec, manifest, results, fam)
    run_id = X.new_run_id(spec.name)
    if write:
        R.write(payload, name=out_name, var=out_name.upper())
    if artifacts:
        R.write_run_artifacts(run_id, spec, manifest, results, fam)
    if trial_log:
        R.append_trial_log(
            spec, manifest, fam,
            decision=(f"R4 首跑：n_tested={fam['n_tested']}，n_verified={n_verified}；"
                      "OOS/placebo 未在本轮运行，不翻 catalog"))
    return payload, manifest, results


def _print_summary(payload: dict, results: list) -> None:
    m = payload["meta"]
    print("=== 研究跑批 ===")
    print(f"experiment={m['experiment']} as_of={m['as_of']}")
    print(f"spec_sha1={m['spec_sha1'][:12]} data_sha1={m['data_sha1'][:12]} "
          f"cells={m['n_cells']} tested={m['n_tested']} gated={m['n_gated']}")
    print(f"verified={m['n_verified']} weak={m['n_weak']} null={m['n_null']} "
          f"insufficient={m['n_insufficient']} q_min={m['family_q_min']}")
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
    ap.add_argument("--out", default="odds_audit", help="产物名（默认 odds_audit）")
    args = ap.parse_args(argv)
    spec = X.ExperimentSpec.from_json(args.spec)
    payload, _manifest, results = run(
        spec, as_of=args.as_of or None, write=not args.no_write,
        artifacts=not args.no_artifacts, trial_log=not args.no_trial_log,
        out_name=args.out)
    _print_summary(payload, results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
