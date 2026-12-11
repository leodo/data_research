# -*- coding: utf-8 -*-
"""W11/D8 跑批：D2 条件存活格的跨指数复现。

运行：
    python -m workbench.research.replicate_run            # 全量跑批 + 落盘
    python -m workbench.research.replicate_run --dry-run  # 只打印不落盘

输入（零网络、只读本地 data/）：
* data/factor_matrix.csv：市场-wide 因子分位轨 + hs300 收盘（参考日历）；
* data/efficacy_audit.json：因子中文名（方向锚已在 D2 存活格内）；
* data/mood_data.json：hs300 长历史 + turning_panel（状态，同 D2）；
* data/research/directional/conditional.json：D2 存活格（q_cond<0.05）；
* data/index_px/{sh000905,sh000852,sz399006}.csv：目标指数收盘。

端点与判据见 workbench/research/replicate.py：只换目标收益，因子/状态/
日历不变；复现=同号+族 BH q<0.05；解释守卫（复现成功弱证据、显著反转
强证据）写入产物与文档。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from workbench.paths import DATA
from workbench.research.conditional_run import _load_mood_states
from workbench.research.directional_run import (
    AUDIT,
    MATRIX,
    OUT_DIR,
    _load_directions,
    _load_matrix,
)
from workbench.research.replicate import (
    ALPHA,
    TARGET_FILES,
    TARGET_NAMES,
    apply_replication_fdr,
    load_index_close,
    replication_scan,
    survivor_cells,
)

INDEX_PX = Path(DATA) / "index_px"
COND_JSON = OUT_DIR / "conditional.json"
REPLICATE_JSON = OUT_DIR / "replicate.json"
DEFAULT_TARGETS: tuple[str, ...] = ("zz500", "zz1000", "cyb")


def run(*, dry_run: bool = False, n_boot: int = 1200,
        targets: tuple[str, ...] = DEFAULT_TARGETS) -> dict:
    _, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    states = _load_mood_states(close.index)
    if not COND_JSON.exists():
        raise SystemExit("[replicate] conditional.json missing — "
                         "run conditional_run first")
    cond = json.loads(COND_JSON.read_text(encoding="utf-8"))
    cells = survivor_cells(cond.get("rows", []))
    if not cells:
        raise SystemExit("[replicate] no D2 survivors (q_cond<0.05)")

    rows: list[dict] = []
    target_meta: dict[str, dict] = {}
    for code in targets:
        tc = load_index_close(INDEX_PX, code)
        trows = replication_scan(pct, states, tc, close.index, cells,
                                 names=names, n_boot=n_boot)
        for r in trows:
            r["target"] = code
        rows.extend(trows)
        target_meta[code] = {
            "name": TARGET_NAMES.get(code, code), "file": TARGET_FILES[code],
            "first": str(tc.index.min().date()),
            "last": str(tc.index.max().date()), "n": int(len(tc)),
        }
    fdr = apply_replication_fdr(rows)
    guard = ("指数高相关（共同宏观驱动）：复现成功是弱证据（可能只是相关性"
             "的影子）；显著反转才是 hs300 特异的强证据；同号不显著居中。"
             "判读以「显著反转」计数与逐目标分布为准，不以复现计数为据。")
    payload = {
        "_schema": 1,
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "targets": target_meta,
        "n_cells": len(cells),
        "cells": cells,
        "endpoint": ("P(target up | hs300 state, favorable pct_exp tail) "
                     "vs P(up | state)；目标=各指数自身收益，因子/状态/日历同 D2"),
        "rows": rows,
        "fdr": fdr,
        "interpretation_guard": guard,
        "selection_note": ("复现族 = D2 conditional.json q_cond<0.05 全部格"
                           "（程序化提取，无二次挑选）；锚为样本内选择"),
        "experiment_log": {
            "families": [{
                "name": "跨指数复现（directional D8）",
                "n": fdr["n_tests"],
                "p_method": "circular shift（同 D2 signal_up_rate）",
                "fdr": "族内 BH",
                "sig": fdr["fdr_sig"],
                "note": guard,
            }],
        },
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        REPLICATE_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                             indent=1, default=str),
                                  encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _fmt(v, spec=".3f", dash="—"):
    return dash if v is None else format(v, spec)


def _edge(v):
    return "—" if v is None else format(v, "+.1f")


def _write_markdown(p: dict) -> None:
    fdr = p.get("fdr") or {}
    lines = [
        f"# D8 跨指数复现（as_of {p['as_of']}）",
        "",
        f"> 复现族 = D2 存活格 {p['n_cells']} 个（q_cond<{ALPHA}，程序化提取）"
        f" × 目标 {list(p['targets'])}。只换目标收益；因子/状态/日历同 D2。",
        f"> {p['selection_note']}。",
        f"> **解释守卫**：{p['interpretation_guard']}",
        "",
        "## 多重检验校正（BH-FDR，复现族）",
        "",
        f"> n={fdr.get('n_tests')}，raw p<{ALPHA} = {fdr.get('raw_sig')}，"
        f"FDR 后 = {fdr.get('fdr_sig')}，q_min={fdr.get('q_min')}。",
        "",
        "## 逐目标汇总",
        "",
        "| 目标 | 格数 | 复现(FDR) | 同号raw显著 | 显著反转 | 不显著 | 样本不足 |",
        "|---|---|---|---|---|---|---|",
    ]
    for code, d in (fdr.get("per_target") or {}).items():
        lines.append(
            f"| {code} | {d['n']} | {d['replicated']} | {d['same_sign_raw']} | "
            f"{d['reversed_sig']} | {d['not_sig']} | {d['low_sample']} |")
    lines += ["", "## 逐格明细", "",
              "| 目标 | 状态 | 因子 | h | edge(pp) | 参考edge | n信号 | P(up) | 参考P(up) | p | q | verdict |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(p["rows"],
                    key=lambda x: (x["target"], x["state"], x["key"],
                                   x["horizon"])):
        ci = r.get("ci") or [None, None]
        lines.append(
            f"| {r['target']} | {r['state']} | {r['key']} | {r['horizon']} | "
            f"{_edge(r['edge_pp'])} | {_edge(r['ref_edge_pp'])} | "
            f"{_fmt(r['n_signal'], 'd')} | {_fmt(r['p_up'])} | "
            f"{_fmt(r['ref_p_up'])} | {_fmt(r['p_shift'])} | "
            f"{_fmt(r['q'], '.4f')} | {r['verdict']} |")
    el = p["experiment_log"]["families"][0]
    lines += ["", "## experiment_log 登记", "",
              f"- 族：{el['name']}，n={el['n']}，sig={el['sig']}，"
              f"p={el['p_method']}，{el['fdr']}",
              f"- {el['note']}"]
    (OUT_DIR / "replicate.md").write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    cols = ["target", "state", "key", "horizon", "direction", "n_signal",
            "p_up", "ci_lo", "ci_hi", "baseline", "edge_pp", "p_shift",
            "q", "sig", "verdict", "ref_edge_pp", "ref_p_up", "ref_q"]
    with (OUT_DIR / "replicate.csv").open("w", newline="",
                                          encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in p["rows"]:
            ci = r.get("ci") or [None, None]
            w.writerow([
                r["target"], r["state"], r["key"], r["horizon"],
                r["direction"], r["n_signal"], r["p_up"], ci[0], ci[1],
                r["baseline"], r["edge_pp"], r["p_shift"], r["q"],
                r["sig"], r["verdict"], r["ref_edge_pp"], r["ref_p_up"],
                r["ref_q"],
            ])


def main() -> int:
    ap = argparse.ArgumentParser(description="W11/D8 跨指数复现")
    ap.add_argument("--dry-run", action="store_true", help="只打印不落盘")
    ap.add_argument("--n-boot", type=int, default=1200)
    ap.add_argument("--targets", nargs="*", default=list(DEFAULT_TARGETS))
    a = ap.parse_args()
    payload = run(dry_run=a.dry_run, n_boot=a.n_boot,
                  targets=tuple(a.targets))
    fdr = payload.get("fdr") or {}
    print(f"[replicate] cells={payload['n_cells']} "
          f"targets={list(payload['targets'])} as_of={payload['as_of']} "
          f"dry_run={a.dry_run}")
    print(f"[replicate] BH-FDR 复现族: n={fdr.get('n_tests')} "
          f"raw_sig={fdr.get('raw_sig')} fdr_sig={fdr.get('fdr_sig')} "
          f"q_min={fdr.get('q_min')}")
    for code, d in (fdr.get("per_target") or {}).items():
        print(f"  [{code}] 格={d['n']} 复现={d['replicated']} "
              f"同号raw={d['same_sign_raw']} 反转={d['reversed_sig']} "
              f"不显著={d['not_sig']} 样本不足={d['low_sample']}")
    notable = [r for r in payload["rows"]
               if r["verdict"] in ("复现", "显著反转", "同号raw显著")]
    for r in sorted(notable, key=lambda x: (x["target"], x["verdict"])):
        print(f"  {r['verdict']} [{r['target']}] {r['state']} {r['key']} "
              f"h={r['horizon']} edge={_edge(r['edge_pp'])} "
              f"ref={_edge(r['ref_edge_pp'])} p={_fmt(r['p_shift'])} "
              f"q={_fmt(r['q'], '.4f')}")
    print(f"[replicate] guard: {payload['interpretation_guard']}")
    if not a.dry_run:
        print(f"[replicate] written -> {OUT_DIR}/replicate.{{json,md,csv}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
