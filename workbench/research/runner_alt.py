# -*- coding: utf-8 -*-
"""IC / 事件研究跑批：与 odds runner 并列，不混用 FiveState。

用法：
    python -m workbench.research.runner_alt --spec specs/ic_2026Q4.json
    python -m workbench.research.runner_alt --spec specs/event_2026Q4.json

产物：data/ic_audit.json / event_audit.json（按 spec 推导）+ run artifacts + trial_log。
零网络、只读 data/；不改生产产物。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import experiment as X
from workbench.research import report as R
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
                        results: list) -> str:
    root = Path(DATA) / "research" / "runs" / run_id
    root.mkdir(parents=True, exist_ok=True)
    core.atomic_write_text(root / "manifest.json",
                           json.dumps(manifest.as_dict(), ensure_ascii=False, indent=1))
    rows = [_jsonable(r.as_dict()) for r in results]
    core.atomic_write_text(root / "results.csv", pd.DataFrame(rows).to_csv(index=False))
    lines = [f"# IC/事件跑批：{spec.name}", "",
             f"- as_of: {spec.as_of}",
             f"- spec_sha1: {manifest.spec_sha1}",
             f"- n_cells: {manifest.n_cells}", "",
             "| key | kind | h | p | q |"]
    lines += ["|---|---|---:|---:|---:|"]
    for r in results:
        d = r.as_dict()
        lines.append(f"| {d.get('key')} | {d.get('kind', '')} | {d.get('h')} | {d.get('p')} | {d.get('q')} |")
    core.atomic_write_text(root / "report.md", "\n".join(lines) + "\n")
    return str(root)


def run(spec: X.ExperimentSpec, *, write=True, artifacts=True,
        trial_log=True, out_name: str | None = None):
    kinds = {h.kind for h in spec.hypotheses}
    if len(kinds) != 1 or "odds" in kinds:
        raise SystemExit("runner_alt 只接纯 ic 或纯 event spec")
    kind = next(iter(kinds))
    panel = Panel.load(spec.series, as_of=spec.as_of)
    if panel.missing:
        raise SystemExit(f"缺少序列：{list(panel.missing)}")
    hs = universe.load_benchmark(spec.benchmark, as_of=spec.as_of)
    if hs.empty:
        raise SystemExit(f"缺少基准：{spec.benchmark}")
    cal = pd.DatetimeIndex(hs.index)
    panel = panel.align(cal)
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
    e = X.utc_now()
    manifest = X.make_manifest(
        spec, data_sha1=panel.hash(), n_cells=len(results),
        n_tested=len(ps), n_gated=len(results) - len(ps), n_verified=0,
        family_q_min=round(float(min(qs)), 4) if len(qs) else None, started_at=e)
    payload = {
        "schema_version": 1,
        "meta": {
            "experiment": spec.name, "as_of": spec.as_of, "kind": kind,
            "spec_sha1": manifest.spec_sha1, "data_sha1": manifest.data_sha1,
            "n_series": manifest.n_series, "n_cells": manifest.n_cells,
            "n_tested": manifest.n_tested, "n_gated": manifest.n_gated,
            "transforms": sorted({h.transform for h in spec.hypotheses}),
            "family_q_min": manifest.family_q_min,
            "note": ("IC/事件研究产物；IC 不设五态，event 只报命中率/超额；"
                     "不是策略回测。"),
        },
        "results": [r.as_dict() for r in results],
        "by_key": {k: [r.as_dict() for r in results if r.key == k] for k in spec.series},
    }
    name = out_name or ("ic_audit" if kind == "ic" else "event_audit")
    run_id = X.new_run_id(spec.name)
    if write:
        core.write_json_js(name, payload, name.upper())
    if artifacts:
        write_alt_artifacts(run_id, spec, manifest, results)
    if trial_log:
        R.append_trial_log(spec, manifest, {"family_q_min": manifest.family_q_min},
                           decision=f"runner_alt:{kind} n_tests={len(ps)}")
    return payload, manifest, results


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="IC / 事件研究跑批")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", default="")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("--no-artifacts", action="store_true")
    ap.add_argument("--no-trial-log", action="store_true")
    args = ap.parse_args(argv)
    spec = X.ExperimentSpec.from_json(args.spec)
    payload, manifest, results = run(
        spec, write=not args.no_write, artifacts=not args.no_artifacts,
        trial_log=not args.no_trial_log, out_name=args.out or None)
    m = payload["meta"]
    print(f"=== {m['kind']} {m['experiment']} as_of={m['as_of']} ===")
    print(f"cells={m['n_cells']} tested={m['n_tested']} gated={m['n_gated']} "
          f"q_min={m['family_q_min']}")
    for r in results:
        d = r.as_dict()
        print(f"{d.get('key')}\t{d.get('h')}\t{d.get('p')}\t{d.get('q')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
