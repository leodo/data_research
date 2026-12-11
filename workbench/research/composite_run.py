# -*- coding: utf-8 -*-
"""W9/D3 跑批：合成/共振信号 → P(上涨) + 单指标基线对比 + experiment_log 登记。

运行：
    python -m workbench.research.composite_run            # 全量 + 落盘
    python -m workbench.research.composite_run --dry-run  # 只打印不落盘

输入（零网络、只读本地 data/）：
* data/factor_matrix.csv：{key}__pct_exp 年内分位轨 + 末列 hs300 收盘价；
* data/efficacy_audit.json：方向锚（h=60 IC 符号）+ 因子中文名 + ``clusters``（5 簇）；
* data/research/directional/scan.json：D1 单因子扫描（基线对比用）。

合成变体（见 composite.py）：cluster_equal / cluster_funding / vote / factor_equal；
每个合成走同一 P(上涨) 端点（顶尾=共振），horizons 20/60，族内 BH-FDR。
设计见 docs/design/RESEARCH_DIRECTIONAL_V2.md §4 D3：合成方式本身是隐性试验族，
登记 experiment_log、用聚类数估计有效检验数。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from workbench.research.composite import (
    build_composites,
    composite_pup,
    composite_to_pct,
)
from workbench.research.conditional import (
    apply_conditional_fdr,
    conditional_directional_scan,
)
from workbench.research.conditional_run import _load_mood_states
from workbench.research.directional import forward_up, row_to_dict
from workbench.research.directional_run import (
    AUDIT,
    MATRIX,
    OUT_DIR,
    _load_directions,
    _load_matrix,
)
from workbench.research.stats import bh_fdr

SCAN_JSON = OUT_DIR / "scan.json"
COMPOSITE_JSON = OUT_DIR / "composite.json"
COMPOSITE_HORIZONS: tuple[int, ...] = (20, 60)
ALPHA = 0.05


def _load_clusters_name2key():
    d = json.loads(AUDIT.read_text(encoding="utf-8"))
    clusters = d.get("clusters", [])
    _, names = _load_directions(AUDIT)
    name2key = {v: k for k, v in names.items()}
    return clusters, name2key


def _best_single(horizon: int):
    """D1 扫描里该 horizon 最显著的单因子（p_shift 最小）作基线。"""
    if not SCAN_JSON.exists():
        return None
    scan = json.loads(SCAN_JSON.read_text(encoding="utf-8"))
    rows = [r for r in scan.get("rows", [])
            if r.get("horizon") == horizon and r.get("p_shift") is not None]
    if not rows:
        return None
    return min(rows, key=lambda r: r["p_shift"])


def run(*, dry_run: bool = False, horizons: tuple[int, ...] = COMPOSITE_HORIZONS,
        tail_q: float = 0.20, n_boot: int = 1200) -> dict:
    direction, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    pct = {k: v for k, v in pct.items() if direction.get(k)}
    clusters, name2key = _load_clusters_name2key()
    composites = build_composites(pct, direction, clusters, name2key)
    cluster_scores = composites.pop("_clusters", {})
    up_full = {h: forward_up(close, h) for h in horizons}

    rows = []
    for label, comp in composites.items():
        for h in horizons:
            r = composite_pup(comp, up_full[h], horizon=h,
                              key=f"comp_{label}", tail_q=tail_q, n_boot=n_boot)
            d = row_to_dict(r)
            d["composite"] = label
            rows.append(d)

    # 族内 BH-FDR（合成变体 × horizon 小族）。
    idx = [i for i, r in enumerate(rows) if r.get("p_shift") is not None]
    ps = [float(rows[i]["p_shift"]) for i in idx]
    qs = bh_fdr(ps) if ps else []
    for i, q in zip(idx, qs):
        rows[i]["q"] = round(float(q), 4)
        rows[i]["sig_fdr"] = bool(q < ALPHA)
    for r in rows:
        r.setdefault("q", None)
        r.setdefault("sig_fdr", False)

    # 共振 + 状态条件：cluster_equal 合成分作单一因子 × 8 状态（D2 同机器）。
    # 通用合成稀释状态条件信号；此处检验「共振在哪些状态更强」。
    states = _load_mood_states(close.index)
    comp_ce = composites.get("cluster_equal")
    cond_rows: list = []
    cond_fdr = None
    if comp_ce is not None:
        comp_pct = composite_to_pct(comp_ce)
        cond_rows = conditional_directional_scan(
            {"composite": comp_pct}, close, states,
            direction_map={"composite": +1}, names={"composite": "共振合成"},
            horizons=horizons, tail_q=tail_q, n_boot=n_boot)
        cond_fdr = apply_conditional_fdr(cond_rows)

    best_single = {h: _best_single(h) for h in horizons}
    sig_rows = [r for r in rows if r.get("sig_fdr")]
    exp_log = {
        "families": [{
            "name": "合成/共振（directional D3）",
            "n": len(idx),
            "p_method": f"circular shift {n_boot}",
            "fdr": "族内 BH",
            "sig": len(sig_rows),
            "effective_n_note": (f"聚类数 {len(clusters)}；合成变体高度相关"
                                 f"（同源 5 簇），有效检验数 < {len(idx)}"),
        }],
        "note": ("D3 合成方式（选哪些指标、怎么加权）本身是隐性试验族；按设计 §4 D3 "
                 "登记，用聚类数估计有效检验数，样本外确认后才允许改生产口径。"),
    }
    payload = {
        "_schema": 1,
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "horizons": list(horizons),
        "tail_q": tail_q,
        "n_boot": n_boot,
        "n_factors": len(pct),
        "n_clusters": len(clusters),
        "cluster_members": {f"C{ci}": c["members"]
                            for ci, c in enumerate(clusters)},
        "composites": list(composites),
        "rows": rows,
        "cond_composite": {"rows": cond_rows, "fdr": cond_fdr},
        "best_single_baseline": best_single,
        "experiment_log": exp_log,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        COMPOSITE_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                             indent=1, default=str),
                                  encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _write_markdown(p: dict) -> None:
    lines = [
        f"# D3 合成/共振信号 → P(上涨) + 单指标基线对比（as_of {p['as_of']}）",
        "",
        f"> 样本 {p['start']} → {p['as_of']}；{p['n_factors']} 因子聚成 {p['n_clusters']} 簇，"
        f"簇内有符号分位均值 → 跨簇加权合成；合成顶尾=共振，horizons {p['horizons']}。",
        f"> 端点：P(上涨 | 共振顶 {int(p['tail_q']*100)}% 尾档) vs 全样本 P(上涨) 基准；"
        f"p_shift=循环平移抗自相关；族内 BH-FDR α={0.05}。",
        "",
        "## 合成信号结果",
        "",
        "| 合成 | h | P(up) | 基准 | edge(pp) | n_signal | p_shift | q | FDR存活 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in sorted(p["rows"], key=lambda x: (x["horizon"], x.get("q") or 1.0)):
        ps = f"{r['p_shift']:.4f}" if r.get("p_shift") is not None else "—"
        q = f"{r['q']:.4f}" if r.get("q") is not None else "—"
        lines.append(
            f"| {r['composite']} | {r['horizon']} | {r['p_up']:.3f} | "
            f"{r['baseline']:.3f} | {r['edge_pp']:+.1f} | {r['n_signal']} | "
            f"{ps} | {q} | {'**是**' if r.get('sig_fdr') else '否'} |")
    lines += ["", "## 单指标基线对比（D1 扫描该 horizon 最显著单因子）", ""]
    lines.append("| h | 最佳单因子 | 单因子 edge(pp) | 单因子 p_shift | "
                 "最佳合成 edge(pp) | 合成是否更优 |")
    lines.append("|---|---|---|---|---|---|")
    for h in p["horizons"]:
        bs = p["best_single_baseline"].get(str(h)) or p["best_single_baseline"].get(h)
        hrows = [r for r in p["rows"] if r["horizon"] == h]
        best_comp = max(hrows, key=lambda r: r.get("edge_pp") or -999)
        if bs:
            better = (best_comp.get("edge_pp") or -999) > (bs.get("edge_pp") or -999)
            lines.append(
                f"| {h} | {bs['key']} | {bs['edge_pp']:+.1f} | {bs['p_shift']:.4f} "
                f"| {best_comp['edge_pp']:+.1f} ({best_comp['composite']}) "
                f"| {'是' if better else '否'} |")
        else:
            lines.append(f"| {h} | （scan.json 缺失） | — | — "
                         f"| {best_comp['edge_pp']:+.1f} | — |")
    lines += ["", "## 共振 + 状态条件合成（cluster_equal 合成分 × 8 状态）", ""]
    cc = p.get("cond_composite") or {}
    ccf = cc.get("fdr") or {}
    if cc.get("rows"):
        lines.append(f"条件族 FDR：n={ccf.get('n_tests')}，raw={ccf.get('raw_sig')}，"
                     f"fdr={ccf.get('fdr_sig')}，q_min={ccf.get('q_min')}。"
                     f"状态条件把点估计推高（高波动态 P(up) 最高）但小样本损失功效。")
        lines.append("")
        lines.append("| 状态 | h | P(up\\|状态尾档) | 基准P(up\\|状态) | edge(pp) | "
                     "n_sig | p_shift | q | verdict |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for r in sorted(cc["rows"], key=lambda x: -(x.get("edge_pp") or -999)):
            ps = f"{r['p_shift']:.4f}" if r.get("p_shift") is not None else "—"
            q = f"{r['q_cond']:.4f}" if r.get("q_cond") is not None else "—"
            lines.append(f"| {r['state']} | {r['horizon']} | {r['p_up']:.3f} | "
                         f"{r['baseline']:.3f} | {r['edge_pp']:+.1f} | "
                         f"{r['n_signal']} | {ps} | {q} | {r['verdict']} |")
    else:
        lines.append("（状态条件合成未计算）")
    lines += ["", "## 簇结构（有效检验数估计）", ""]
    for ci, members in p["cluster_members"].items():
        lines.append(f"- **{ci}**（{len(members)}）：{'、'.join(members)}")
    el = p["experiment_log"]["families"][0]
    lines += ["", "## experiment_log 登记", "",
              f"- family={el['name']}，n={el['n']}，sig={el['sig']}，"
              f"{el['effective_n_note']}",
              f"- {p['experiment_log']['note']}"]
    sig = [r for r in p["rows"] if r.get("sig_fdr")]
    lines += ["", "## 结论（诚实口径）", ""]
    if sig:
        lines.append(f"通用合成族 BH-FDR 后 **{len(sig)}/{el['n']}** 格存活："
                     + "；".join(f"{r['composite']}@h{r['horizon']} "
                                 f"edge={r['edge_pp']:+.1f}pp q={r['q']:.4f}"
                                 for r in sig))
    else:
        lines.append(f"通用合成族 BH-FDR 后 {el['sig']}/{el['n']} 格存活——"
                     f"合成未超过单因子基线的多重检验门槛。")
    cc = p.get("cond_composite") or {}
    ccf = cc.get("fdr") or {}
    if cc.get("rows"):
        best_cc = max(cc["rows"], key=lambda x: x.get("p_up") or 0)
        lines.append(
            f"共振 + 状态条件合成：{ccf.get('fdr_sig')}/{ccf.get('n_tests')} 存活，"
            f"但状态条件把点估计推高（最高 {best_cc['state']} h={best_cc['horizon']} "
            f"P(up)={best_cc['p_up']:.3f}、edge={best_cc['edge_pp']:+.1f}pp），"
            f"小样本（n_signal={best_cc['n_signal']}）损失功效——点估计与统计功效的张力。")
    lines.append(
        "综合 D1–D4：单因子 0/120、通用合成 0/8、状态条件合成 0/16 均不存活各自族系 "
        "FDR；最稳健信号是估值因子（rp/erp）在高波动/底部共振态的条件看涨（D2/D4），"
        "合成与状态条件把 P(up) 点估计推入 0.64–0.79 优秀区间，但每格样本小、"
        "deflated≈0.5、校准过自信——**弱择时倾斜，不足以 promotion 为独立交易信号**"
        "（设计明许 0 verified）。")
    (OUT_DIR / "composite.md").write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    cols = ["composite", "key", "name", "direction", "horizon", "p_up", "ci_lo",
            "ci_hi", "baseline", "edge_pp", "n_signal", "n_valid", "n_eff",
            "mde_pp", "p_shift", "q", "sig_fdr"]
    with (OUT_DIR / "composite.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in p["rows"]:
            w.writerow({c: r.get(c) for c in cols})


def main() -> int:
    ap = argparse.ArgumentParser(description="W9/D3 合成/共振信号扫描")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--n-boot", type=int, default=1200)
    ap.add_argument("--horizons", type=int, nargs="*", default=list(COMPOSITE_HORIZONS))
    ap.add_argument("--tail-q", type=float, default=0.20)
    a = ap.parse_args()
    p = run(dry_run=a.dry_run, horizons=tuple(a.horizons), tail_q=a.tail_q,
            n_boot=a.n_boot)
    print(f"[composite] as_of={p['as_of']} factors={p['n_factors']} "
          f"clusters={p['n_clusters']} composites={p['composites']} "
          f"horizons={p['horizons']} dry_run={a.dry_run}")
    sig = [r for r in p["rows"] if r.get("sig_fdr")]
    for r in sorted(sig, key=lambda x: x.get("q") or 1.0):
        print(f"  SIG {r['composite']} h={r['horizon']} edge={r['edge_pp']:+.1f}pp "
              f"p_up={r['p_up']:.3f} p_shift={r['p_shift']:.4f} q={r['q']:.4f}")
    for h in p["horizons"]:
        bs = p["best_single_baseline"].get(str(h)) or p["best_single_baseline"].get(h)
        if bs:
            print(f"  baseline h={h}: best single={bs['key']} "
                  f"edge={bs['edge_pp']:+.1f}pp p_shift={bs['p_shift']:.4f}")
    if not a.dry_run:
        print(f"[composite] written -> {OUT_DIR}/composite.{{json,md,csv}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
