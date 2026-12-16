# -*- coding: utf-8 -*-
"""V3/P1 跑批：共线性聚类剪枝 + 代表因子 D1 同口径重扫，落 data/research/cluster/。

运行：
    python -m workbench.research.cluster_prune_run             # 全量执行 + 落盘
    python -m workbench.research.cluster_prune_run --dry-run   # 只打印不落盘

输入（零网络、只读本地 data/）：
* data/factor_matrix.csv                 — __pct_exp 年内分位轨 + hs300 收盘（与 D1 同源）；
* data/efficacy_audit.json               — 方向锚（h=60 IC 符号，与 D1 同源）；
* data/research/directional/scan.json    — D1 基线产物：程序化提取 20 因子清单 +
  剪枝前族系统计（n_tests/raw_sig/fdr_sig/q_min），不手抄。

预登记跑数前锁定（docs/research/V3_P1_cluster.md §预登记）：距离 = 1 − 带符号
Spearman ρ、average linkage、切割 ρ≥0.85（距离≤0.15 固定）、代表 = 簇内 medoid
（不用结果变量挑选）、重扫 = D1 同口径（pct_exp × h{1,3,5,10,20,60} 尾部 edge +
circular_shift p + 族内 BH，tail_q=0.20、n_boot=1200）、样本窗 2016-01-11→最新。
机器复用 directional.directional_scan / apply_directional_fdr / directional_run
的加载函数，不造第二套口径。
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from workbench.paths import DATA
from workbench.research.cluster_prune import (
    DIST_CUT,
    RHO_CUT,
    cluster_prune,
)
from workbench.research.directional import (
    DEFAULT_HORIZONS,
    DEFAULT_TAIL_Q,
    apply_directional_fdr,
    decay_curve,
    directional_scan,
    row_to_dict,
)
from workbench.research.directional_run import (
    AUDIT,
    MATRIX,
    _load_directions,
    _load_matrix,
)

OUT_DIR = Path(DATA) / "research" / "cluster"
D1_SCAN_JSON = Path(DATA) / "research" / "directional" / "scan.json"

START = "2016-01-11"          # 预登记样本窗起点（与 D1 scan.json start 对齐）
N_BOOT = 1200                 # 与 D1/directional_v1 同口径
FAMILY_RATIO = 0.60           # 预登记判据：剪枝后族系 ≤ 原族系 60%


def _d1_factor_list(pct_keys: set[str], direction: dict[str, int]) -> tuple[list[str], list[str], dict]:
    """程序化提取 D1 因子清单：scan.json rows keys ∩ 矩阵 pct_exp ∩ 方向锚非零。"""
    if not D1_SCAN_JSON.exists():
        raise FileNotFoundError(
            f"D1 基线缺失：{D1_SCAN_JSON}——先跑 python -m workbench.research.directional_run")
    d1 = json.loads(D1_SCAN_JSON.read_text(encoding="utf-8"))
    keys = sorted({r["key"] for r in d1.get("rows", [])})
    used = sorted(k for k in keys if k in pct_keys and direction.get(k))
    dropped = sorted(set(keys) - set(used))
    return used, dropped, d1


def _mean_rho(rho: pd.DataFrame, m: str, members: list[str]) -> float:
    others = [float(rho.loc[m, o]) for o in members if o != m
              and pd.notna(rho.loc[m, o])]
    return float(sum(others) / len(others)) if others else float("nan")


def run(*, dry_run: bool = False) -> dict:
    direction, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    d1_keys, dropped, d1_payload = _d1_factor_list(set(pct), direction)

    # 样本窗过滤（预登记：2016-01-11→最新，与 D1 对齐）。
    start_ts = pd.Timestamp(START)
    pct_win = {k: v.loc[v.index >= start_ts] for k, v in pct.items() if k in d1_keys}
    close_win = close.loc[close.index >= start_ts]

    # ---- 聚类剪枝（纯函数，确定性）----
    res = cluster_prune(pct_win, rho_cut=RHO_CUT, start=START)
    assign, medoids = res["assign"], res["medoids"]
    rho = res["rho"]

    # rp/erp 同簇预期核对（D7/D0 证同源共线 → 预期同簇；如实登记）。
    rp_erp_rho = float(rho.loc["rp", "erp_attrib"]) if ("rp" in rho.index
                                                         and "erp_attrib" in rho.index) else None
    rp_erp_same = (assign.get("rp") is not None
                    and assign.get("rp") == assign.get("erp_attrib"))

    # ---- 代表因子集 D1 同口径重扫 ----
    reps = {k: pct_win[k] for k in medoids.values()}
    rows = directional_scan(reps, close_win, direction_map=direction,
                             names=names, horizons=DEFAULT_HORIZONS,
                             tail_q=DEFAULT_TAIL_Q, n_boot=N_BOOT)
    rows_dict = [row_to_dict(r) for r in rows]
    fdr = apply_directional_fdr(rows_dict)

    # ---- 同窗对照轨：D1 全 20 因子在同窗（2016-01-11→矩阵最新）重跑 ----
    # D1 发布基线 as_of=2026-12-11，矩阵已推进到最新（P0 披露的漂移）；
    # 同窗复现剥离窗口漂移，使剪枝前后对比严格同口径。不改预登记端点，仅对照披露。
    rows_all = directional_scan(pct_win, close_win, direction_map=direction,
                                 names=names, horizons=DEFAULT_HORIZONS,
                                 tail_q=DEFAULT_TAIL_Q, n_boot=N_BOOT)
    rows_all_dict = [row_to_dict(r) for r in rows_all]
    fdr_all = apply_directional_fdr(rows_all_dict)

    # ---- 剪枝前后对比（基线程序化读自 D1 scan.json）----
    base_fdr = d1_payload.get("fdr") or {}
    family_before = base_fdr.get("n_tests")
    family_after_cells = len(medoids) * len(DEFAULT_HORIZONS)
    family_after = fdr.get("n_tests")
    criterion_ok = (family_after is not None and family_before
                    and family_after <= FAMILY_RATIO * family_before)
    cells_ok = family_after_cells <= FAMILY_RATIO * (family_before or family_after_cells)

    raw_sig_after = fdr.get("raw_sig") or 0
    fdr_sig_after = fdr.get("fdr_sig") or 0
    q_min_after = fdr.get("q_min")
    if fdr_sig_after > 0:
        decision = (f"剪枝后族系 BH 存活 {fdr_sig_after} 格（q_min={q_min_after}）；"
                    f"族系 {family_before}→{family_after} 格"
                    f"（{'达标' if criterion_ok else '未达标'}≤60% 判据）——"
                    f"剪枝确实缩小了族系且真实效应通过了多重检验筛。")
    elif raw_sig_after > 0:
        decision = (f"剪枝后 raw 显著 {raw_sig_after} 格但 BH 后 0 存活"
                    f"（q_min={q_min_after}≥0.05）；族系 {family_before}→{family_after} 格"
                    f"（{'达标' if criterion_ok else '未达标'}≤60% 判据）——"
                    f"族系缩小未换来 FDR 存活，瓶颈更偏向效应量本身。")
    else:
        decision = (f"剪枝后仍 0 raw 显著（q_min={q_min_after}）；族系 "
                    f"{family_before}→{family_after} 格"
                    f"（{'达标' if criterion_ok else '未达标'}≤60% 判据）——"
                    f"剪枝不解决功效问题，瓶颈是效应量本身（预登记明许的有效结论）。")

    as_of = str(close_win.index.max().date())
    payload = {
        "_schema": 1,
        "as_of": as_of,
        "start": START,
        "window_rows": res["window"]["rows"],
        "rho_cut": RHO_CUT,
        "dist_cut": DIST_CUT,
        "linkage": "average",
        "distance": "1 - signed spearman rho (workbench.factor_utils.spearman); NaN rho -> 1.0",
        "medoid_rule": "max mean signed rho to cluster members; tie -> lexicographic key; outcome-free",
        "factor_list": d1_keys,
        "factor_list_source": ("data/research/directional/scan.json rows keys ∩ matrix "
                               "__pct_exp columns ∩ direction anchor (efficacy_audit h=60 IC sign) non-zero"),
        "direction_map": direction,
        "dropped_factors": dropped,
        "n_clusters": res["n_clusters"],
        "clusters": res["clusters"],
        "assign": assign,
        "medoids": medoids,
        "rp_erp_rho": rp_erp_rho,
        "rp_erp_same_cluster": rp_erp_same,
        "rho_matrix": {k: {c: (None if pd.isna(v) else round(float(v), 4))
                           for c, v in row.items()} for k, row in rho.iterrows()},
        "dist_matrix": {k: {c: round(float(v), 4) for c, v in row.items()}
                        for k, row in res["dist"].iterrows()},
        "family_before": family_before,
        "family_after_cells": family_after_cells,
        "family_after_bh": family_after,
        "family_ratio_criterion": FAMILY_RATIO,
        "criterion_ok": bool(criterion_ok),
        "cells_criterion_ok": bool(cells_ok),
        "baseline_source": str(D1_SCAN_JSON),
        "baseline_fdr": base_fdr,
        "decision": decision,
    }
    rescan_payload = {
        "_schema": 1,
        "as_of": as_of,
        "start": START,
        "horizons": list(DEFAULT_HORIZONS),
        "tail_q": DEFAULT_TAIL_Q,
        "n_boot": N_BOOT,
        "direction_source": "efficacy_audit.json h=60 IC sign (same as D1)",
        "endpoint": "P(hs300 up over next h days | favorable pct_exp tail) vs baseline",
        "representatives": sorted(medoids.values()),
        "representatives_cluster_of": {k: assign[k] for k in medoids.values()},
        "n_representatives": len(medoids),
        "rows": rows_dict,
        "fdr": fdr,
        "decay": decay_curve(rows),
        "baseline_samewindow": {
            "note": ("D1 全 20 因子在同窗（2016-01-11→矩阵最新）同机器重跑，"
                     "剥离 D1 发布基线（as_of 2026-12-11）与当前矩阵的窗口漂移"),
            "as_of": as_of,
            "n_factors": len(pct_win),
            "family_cells": len(rows_all_dict),
            "raw_sig": fdr_all.get("raw_sig"),
            "fdr_sig": fdr_all.get("fdr_sig"),
            "q_min": fdr_all.get("q_min"),
            "fdr": fdr_all,
        },
        "comparison": {
            "before": {"n_factors": len(d1_keys), "family_cells": family_before,
                        "family_bh": family_before,
                        "raw_sig": base_fdr.get("raw_sig"),
                        "fdr_sig": base_fdr.get("fdr_sig"),
                        "q_min": base_fdr.get("q_min")},
            "baseline_samewindow": {
                "n_factors": len(pct_win), "family_cells": len(rows_all_dict),
                "family_bh": fdr_all.get("n_tests"),
                "raw_sig": fdr_all.get("raw_sig"),
                "fdr_sig": fdr_all.get("fdr_sig"),
                "q_min": fdr_all.get("q_min")},
            "after": {"n_representatives": len(medoids),
                       "family_cells": family_after_cells,
                       "family_bh": family_after,
                       "raw_sig": raw_sig_after, "fdr_sig": fdr_sig_after,
                       "q_min": q_min_after},
            "criterion": f"family_after <= {FAMILY_RATIO:.0%} x family_before",
            "criterion_ok": bool(criterion_ok),
            "cells_criterion_ok": bool(cells_ok),
        },
        "decision": decision,
    }

    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "prune.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        (OUT_DIR / "rescan.json").write_text(
            json.dumps(rescan_payload, ensure_ascii=False, indent=1), encoding="utf-8")
        _write_prune_md(payload, names)
        _write_prune_csv(payload, names, rho)
        _write_rescan_md(rescan_payload, names)
        entry = _trial_entry(payload, rescan_payload, names)
        (OUT_DIR / "trial_entry.json").write_text(
            json.dumps(entry, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"prune": payload, "rescan": rescan_payload}


def _trial_entry(prune: dict, rescan: dict, names: dict[str, str]) -> dict:
    """trial 条目：schema 对齐 data/trial_log.json 现有条目（lead 合并用）。"""
    spec = {
        "prereg_doc": "docs/research/V3_P1_cluster.md §预登记（2026-12-16T12:31+08:00 锁定）",
        "distance": "1 - signed spearman rho (factor_utils.spearman; NaN rho -> 1.0)",
        "linkage": "average",
        "rho_cut": prune["rho_cut"],
        "dist_cut": prune["dist_cut"],
        "representative": "cluster medoid (max mean signed rho to members; tie lexicographic; outcome-free)",
        "rescan": ("D1 same caliber: pct_exp x h{1,3,5,10,20,60} tail_q=0.20 favorable-tail edge "
                   "+ circular_shift p (n_boot=1200, seed=random_seed(key,horizon,'shift')) "
                   "+ within-family BH-FDR alpha=0.05; machinery=directional.directional_scan"),
        "window": [prune["start"], prune["as_of"]],
        "factor_list": prune["factor_list"],
        "factor_list_source": prune["factor_list_source"],
        "criterion": prune["family_ratio_criterion"],
        "baseline_source": prune["baseline_source"],
    }
    spec_sha1 = hashlib.sha1(
        json.dumps(spec, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:12]
    cmp = rescan["comparison"]
    sw = cmp["baseline_samewindow"]
    result = (f"20 因子带符号 Spearman ρ 聚类（average linkage，ρ≥0.85 切割）得 "
              f"{prune['n_clusters']} 簇；代表因子 {cmp['after']['n_representatives']} 个"
              f"（medoid，结果变量不参与）。D1 同口径重扫：族系 "
              f"{cmp['before']['family_cells']}→{cmp['after']['family_cells']} 格"
              f"（BH 族 {cmp['before']['family_bh']}→{cmp['after']['family_bh']}，"
              f"≤60% 判据 {'达标' if cmp['criterion_ok'] else '未达标'}）；"
              f"raw 显著 {cmp['before']['raw_sig']}→{cmp['after']['raw_sig']}，"
              f"FDR 存活 {cmp['before']['fdr_sig']}→{cmp['after']['fdr_sig']}，"
              f"q_min {cmp['before']['q_min']}→{cmp['after']['q_min']}。"
              f"同窗对照轨（D1 全 20 因子同窗重跑）：raw={sw['raw_sig']}、"
              f"fdr={sw['fdr_sig']}、q_min={sw['q_min']}（剥离窗口漂移）。"
              f"rp/erp 同簇={'是' if prune['rp_erp_same_cluster'] else '否'}"
              f"（ρ={prune['rp_erp_rho']:.6f}）。")
    ts = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    return {
        "id": "T_V3_P1",
        "ts": ts,
        "round": "V3",
        "desc": ("V3/P1 共线性聚类剪枝 + 代表因子重扫：D1 20 因子 pct_exp 轨带符号 Spearman "
                 "聚类（ρ≥0.85 average linkage）取簇 medoid 为代表，D1 同口径重扫对比剪枝前后 "
                 "BH 族系统计（预登记见 docs/research/V3_P1_cluster.md）"),
        "spec_sha1": spec_sha1,
        "spec": spec,
        "n_tests": rescan["fdr"].get("n_tests"),
        "result": result,
        "decision": rescan["decision"],
    }


def _write_prune_md(p: dict, names: dict[str, str]) -> None:
    rho = pd.DataFrame(p["rho_matrix"], dtype=float)
    lines = [
        f"# V3/P1 共线性聚类剪枝（as_of {p['as_of']}）",
        "",
        f"> 距离 = 1 − 带符号 Spearman ρ；average linkage；切割 ρ≥{p['rho_cut']:.2f}"
        f"（距离≤{p['dist_cut']:.2f}，固定不扫描）；代表 = 簇内 medoid"
        f"（与簇内成员平均带符号 ρ 最大者，平票取字典序，结果变量不参与）。",
        f"> 样本窗 {p['start']} → {p['as_of']}（{p['window_rows']} 行），"
        f"D1 因子清单程序化提取自 {p['baseline_source']}（{len(p['factor_list'])} 因子，"
        f"方向锚 efficacy_audit h=60 IC 符号非零）。",
        "",
        f"## 结论：{p['n_clusters']} 簇，代表因子 {len(p['medoids'])} 个",
        "",
        f"- rp/erp 同簇核对（D7/D0 预期同簇）："
        f"{'**同簇（与预期一致）**' if p['rp_erp_same_cluster'] else '**不同簇（结构意外，见 ρ 实测）**'}"
        f"（ρ(rp, erp_attrib)={p['rp_erp_rho']:.6f}）。",
        f"- 剪枝判据：族系 {p['family_before']}→{p['family_after_cells']} 格"
        f"（≤60% 判据 {'达标' if p['criterion_ok'] else '未达标'}）。",
        "",
        "## 簇结构表",
        "",
        "| 簇 | 成员 | medoid（代表） | 簇内平均ρ | 簇内最小ρ | 成员方向锚 |",
        "|---|---|---|---|---|---|",
    ]
    for c, members in p["clusters"].items():
        sub = rho.loc[members, members]
        if len(members) > 1:
            mean_rho = f"{float(np.nanmean(sub.values)):.3f}"
            min_rho = f"{float(np.nanmin(sub.values)):.3f}"
        else:
            mean_rho = min_rho = "—"
        medoid = p["medoids"][str(c)] if str(c) in p["medoids"] else p["medoids"].get(c)
        dirs = ",".join(f"{k}:{'多' if _dir_of(p, k) > 0 else '空'}" for k in members)
        lines.append(f"| {c} | {', '.join(members)} | {medoid} | "
                     f"{mean_rho} | {min_rho} | {dirs} |")
    if not p["clusters"]:
        lines.append("| — | — | — | — | — | — |")
    dropped = p.get("dropped_factors") or []
    lines += [
        "",
        f"被剔除因子（清单提取时丢弃）：{', '.join(dropped) if dropped else '无'}。",
        "",
        "机器：workbench/research/cluster_prune.py（纯函数）+ cluster_prune_run.py；"
        "测试 tests/research_cluster.py（确定性/对称性/medoid 唯一/PIT/族系断言）。",
        "",
    ]
    (OUT_DIR / "prune.md").write_text("\n".join(lines), encoding="utf-8")


def _dir_of(p: dict, key: str) -> int:
    return p.get("direction_map", {}).get(key, 0)


def _write_prune_csv(p: dict, names: dict[str, str], rho: pd.DataFrame) -> None:
    with (OUT_DIR / "prune.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["key", "name", "direction", "cluster_id", "is_medoid",
                    "mean_rho_to_cluster", "rho_to_medoid"])
        medoid_set = set(p["medoids"].values())
        cluster_of = p["assign"]
        med_of_cluster = {int(c): k for c, k in p["medoids"].items()}
        for k in p["factor_list"]:
            c = cluster_of.get(k)
            members = p["clusters"].get(c) or p["clusters"].get(str(c)) or []
            mr = _mean_rho(rho, k, members)
            med = med_of_cluster.get(int(c)) if c is not None else None
            rm = float(rho.loc[k, med]) if med and pd.notna(rho.loc[k, med]) else None
            w.writerow([k, names.get(k, k), p.get("direction_map", {}).get(k, ""),
                        c, k in medoid_set,
                        round(mr, 4) if pd.notna(mr) else "",
                        round(rm, 4) if rm is not None else ""])


def _write_rescan_md(p: dict, names: dict[str, str]) -> None:
    cmp = p["comparison"]
    b, a = cmp["before"], cmp["after"]
    lines = [
        f"# V3/P1 代表因子重扫（D1 同口径，as_of {p['as_of']}）",
        "",
        f"> 端点：P(hs300 未来 h 日上涨 | 有利 {int(p['tail_q']*100)}% 尾档) vs 基准；"
        f"方向锚={p['direction_source']}；h=60 含 in-sample 方向选择（同 D1）。",
        f"> 样本窗 {p['start']} → {p['as_of']}；机器复用 directional.directional_scan + "
        f"apply_directional_fdr（无第二套口径）。",
        "",
        "## 剪枝前后对比",
        "",
        "| 口径 | 因子数 | 族系格数 | raw 显著 | FDR 存活 | q_min |",
        "|---|---|---|---|---|---|",
        f"| 剪枝前（D1 全量） | {b['n_factors']} | {b['family_cells']} | "
        f"{b['raw_sig']} | {b['fdr_sig']} | {b['q_min']} |",
        f"| 剪枝前同窗复现（对照轨） | {cmp['baseline_samewindow']['n_factors']} | "
        f"{cmp['baseline_samewindow']['family_cells']} | "
        f"{cmp['baseline_samewindow']['raw_sig']} | "
        f"{cmp['baseline_samewindow']['fdr_sig']} | "
        f"{cmp['baseline_samewindow']['q_min']} |",
        f"| 剪枝后（代表因子） | {a['n_representatives']} | {a['family_cells']} | "
        f"{a['raw_sig']} | {a['fdr_sig']} | {a['q_min']} |",
        "",
        f"判据（对 D1 发布基线）：族系 ≤ 60% 原族系 → {'**达标**' if cmp['criterion_ok'] else '**未达标**'}"
        f"（BH 族 {b['family_bh']}→{a['family_bh']}）。",
        f"同窗对照轨剥离了 D1 发布基线（as_of 2026-12-11）与当前矩阵（as_of {p['as_of']}）"
        f"的窗口漂移；判据仍对预登记的 D1 发布基线执行。",
        "",
        f"## 判定：{p['decision']}",
        "",
        "## 代表因子明细（每因子 edge 衰减曲线）",
        "",
    ]
    qmap = {(r["key"], r["horizon"]): r.get("q") for r in p["rows"]}
    for key in p["representatives"]:
        c = p["decay"].get(key)
        if not c:
            continue
        d = "多" if c["direction"] > 0 else "空"
        lines.append(f"### {names.get(key, key)}（{key}，方向={d}，簇={p['representatives_cluster_of'].get(key)}）")
        lines.append("")
        lines.append("| h | P(上涨) | edge(pp) | Wilson CI | 基准 | 尾档n | n_eff | p_shift | q |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for r in c["curve"]:
            ci = "—" if r["ci"][0] is None else f"[{r['ci'][0]:.2f},{r['ci'][1]:.2f}]"
            ps = "—" if r["p_shift"] is None else f"{r['p_shift']:.3f}"
            q = qmap.get((key, r["h"]))
            qs = "—" if q is None else f"{q:.3f}"
            lines.append(f"| {r['h']} | {r['p_up']:.3f} | {r['edge_pp']:+.1f} | {ci} | "
                         f"{r['baseline']:.3f} | {r['n_signal']} | {r['n_eff']} | {ps} | {qs} |")
        lines.append("")
    raw_sig_rows = [r for r in p["rows"] if r.get("p_shift") is not None
                    and r["p_shift"] < 0.05]
    lines += [
        "## raw 显著格（p_shift<0.05，未经 BH）",
        "",
        "| 因子 | h | 方向 | edge(pp) | p_shift | q |",
        "|---|---|---|---|---|---|",
    ]
    for r in sorted(raw_sig_rows, key=lambda x: x["p_shift"]):
        d = "多" if r["direction"] > 0 else "空"
        lines.append(f"| {r['key']} | {r['horizon']} | {d} | {r['edge_pp']:+.1f} | "
                     f"{r['p_shift']:.4f} | {r.get('q')} |")
    if not raw_sig_rows:
        lines.append("| — | — | — | — | — | — |")
    lines.append("")
    (OUT_DIR / "rescan.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description="V3/P1 聚类剪枝 + 代表因子重扫")
    ap.add_argument("--dry-run", action="store_true", help="只打印不落盘")
    a = ap.parse_args()
    out = run(dry_run=a.dry_run)
    p, r = out["prune"], out["rescan"]
    print(f"[cluster] as_of={p['as_of']} window={p['start']}→{p['as_of']} "
          f"({p['window_rows']} rows) factors={len(p['factor_list'])}")
    print(f"[cluster] clusters={p['n_clusters']} medoids={sorted(p['medoids'].values())}")
    print(f"[cluster] rp/erp same_cluster={p['rp_erp_same_cluster']} rho={p['rp_erp_rho']}")
    print(f"[cluster] family {p['family_before']}→{p['family_after_cells']} cells "
          f"(BH {r['comparison']['before']['family_bh']}→{r['comparison']['after']['family_bh']}, "
          f"criterion_ok={p['criterion_ok']})")
    print(f"[cluster] raw_sig {r['comparison']['before']['raw_sig']}→{r['comparison']['after']['raw_sig']} "
          f"fdr_sig {r['comparison']['before']['fdr_sig']}→{r['comparison']['after']['fdr_sig']} "
          f"q_min {r['comparison']['before']['q_min']}→{r['comparison']['after']['q_min']}")
    print(f"[cluster] decision: {p['decision']}")
    if not a.dry_run:
        print(f"[cluster] written -> {OUT_DIR}/"
              f"{{prune,rescan}}.{{json,md}}, prune.csv, trial_entry.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
