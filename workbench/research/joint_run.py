# -*- coding: utf-8 -*-
"""W9/D6 跑批：多指标联立——共振剂量-反应 + 岭 logistic 联立模型。

运行：
    python -m workbench.research.joint_run            # 全量跑批 + 落盘
    python -m workbench.research.joint_run --dry-run  # 只打印不落盘

输入（零网络、只读本地 data/）：
* data/factor_matrix.csv：date 索引 + {key}__pct_exp 年内分位轨 + 末列 hs300 收盘价；
* data/efficacy_audit.json：方向锚（h=60 IC 符号）与因子中文名。
基线对比：D1 scan.json 最佳单因子 + D3 composite.json cluster_equal（存在才比）。

端点与纪律见 workbench/research/joint.py：
* A 剂量-反应：P(up|共振度 k) 表 + Spearman 趋势（循环平移 p，不挑阈值）
  + 高共振顶尾档格（与 D1/D3 同端点）。
* B 岭 logistic：purged walk-forward OOS（log-loss/Brier/AUC/方向准确率
  vs 朴素基准）+ call(p≥0.5)/high(顶尾档) 两个可比尾档格。
统一 D6 族 BH-FDR（α=0.05）；方向锚沿用审计 h=60 IC 符号（h=60 含样本内选向）。
"""
from __future__ import annotations

import argparse
import json

from workbench.paths import DATA
from workbench.research.directional import (
    DEFAULT_HORIZONS,
    DEFAULT_TAIL_Q,
    forward_up,
)
from workbench.research.directional_run import (
    AUDIT,
    MATRIX,
    OUT_DIR,
    _load_directions,
    _load_matrix,
)
from workbench.research.joint import (
    LAM_GRID,
    dose_response,
    joint_walkforward,
    resonance_count,
)
from workbench.research.stats import bh_fdr
import numpy as np
from pathlib import Path

JOINT_JSON = OUT_DIR / "joint.json"
SCAN_JSON = OUT_DIR / "scan.json"
COMPOSITE_JSON = OUT_DIR / "composite.json"
JOINT_HORIZONS: tuple[int, ...] = DEFAULT_HORIZONS
ALPHA = 0.05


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


def _composite_ce(horizons):
    """D3 cluster_equal 合成行（存在才比），按 horizon 取。"""
    if not COMPOSITE_JSON.exists():
        return {}
    comp = json.loads(COMPOSITE_JSON.read_text(encoding="utf-8"))
    out = {}
    for r in comp.get("rows", []):
        if r.get("composite") == "cluster_equal" and r.get("horizon") in horizons:
            out[int(r["horizon"])] = r
    return out


def _apply_joint_fdr(rows: list[dict]) -> dict:
    """D6 联立族 BH-FDR：全部 p_shift 非 None 的格（方法 × horizon）。"""
    for r in rows:
        r["q"] = None
        r["sig_fdr"] = False
    idx = [i for i, r in enumerate(rows) if r.get("p_shift") is not None]
    ps = [float(rows[i]["p_shift"]) for i in idx]
    qs = bh_fdr(ps) if ps else np.array([])
    for i, q in zip(idx, qs):
        rows[i]["q"] = round(float(q), 4)
        rows[i]["sig_fdr"] = bool(q < ALPHA)
    return {
        "method": "BH-FDR",
        "family": "directional_joint_d6",
        "family_desc": "dose trend/high + logit call/high x horizons, p_shift non-None",
        "n_tests": len(ps),
        "alpha": ALPHA,
        "raw_sig": int(sum(1 for p in ps if p < ALPHA)),
        "fdr_sig": int(sum(1 for q in qs if q < ALPHA)),
        "q_min": (round(float(min(qs)), 4) if len(qs) else None),
    }


def run(*, dry_run: bool = False, horizons: tuple[int, ...] = JOINT_HORIZONS,
        tail_q: float = DEFAULT_TAIL_Q, n_boot: int = 1200) -> dict:
    direction, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    pct = {k: v for k, v in pct.items() if direction.get(k)}
    keys = sorted(pct)
    k_series = resonance_count(pct, direction)

    rows: list[dict] = []
    dose: dict[str, dict] = {}
    logit: dict[str, dict] = {}
    for h in horizons:
        up = forward_up(close, h)
        dr = dose_response(k_series, up, horizon=h, n_factors=len(pct),
                           tail_q=tail_q, n_boot=n_boot)
        dose[str(h)] = dr
        jr = joint_walkforward(pct, close, horizon=h, keys=keys,
                               tail_q=tail_q, n_boot=n_boot)
        logit[str(h)] = jr
        rows.append({
            "method": "dose_trend", "key": "resonance_trend", "horizon": h,
            "name": "共振剂量-反应趋势", "stat": dr["trend_spearman"],
            "p_up": None, "baseline": dr["baseline"], "edge_pp": None,
            "n_signal": dr["n_valid"], "ci": None,
            "p_shift": dr["trend_p_shift"],
        })
        hc = dr.get("high_cell") or {}
        rows.append({
            "method": "dose_high", "key": "resonance_high", "horizon": h,
            "name": "高共振顶尾档", "stat": None,
            "p_up": hc.get("p_up"), "baseline": hc.get("baseline"),
            "edge_pp": hc.get("edge_pp"), "n_signal": hc.get("n_signal"),
            "ci": hc.get("ci"), "p_shift": hc.get("p_shift"),
        })
        for cname, method_name in (("call", "联立模型判涨(p≥0.5)"),
                                   ("high", "联立模型顶尾档")):
            c = (jr.get("cells") or {}).get(cname) or {}
            rows.append({
                "method": f"logit_{cname}", "key": f"joint_{cname}",
                "horizon": h, "name": method_name, "stat": None,
                "p_up": c.get("p_up"), "baseline": c.get("baseline"),
                "edge_pp": c.get("edge_pp"), "n_signal": c.get("n_signal"),
                "ci": c.get("ci"), "p_shift": c.get("p_shift"),
            })

    fdr = _apply_joint_fdr(rows)
    best_single = {h: _best_single(h) for h in horizons}
    comp_ce = _composite_ce(horizons)
    sig_rows = [r for r in rows if r.get("sig_fdr")]
    exp_log = {
        "families": [{
            "name": "多指标联立（directional D6）",
            "n": fdr["n_tests"],
            "p_method": f"circular shift {n_boot}",
            "fdr": "族内 BH",
            "sig": len(sig_rows),
            "effective_n_note": ("剂量-反应趋势/高档 + logistic call/high × horizon；"
                                 "方法选择本身是隐性试验族（按 §4 D3 惯例登记）；"
                                 "同 horizon 各格高度相关，有效检验数 < n"),
        }],
        "note": ("D6 联立方法（剂量-反应/岭 logistic）为预登记端点定义；"
                 "方向锚沿用审计 h=60 IC 符号（样本内选向）；"
                 "样本外确认后才允许改生产口径。N7/N8 教训：不样本内挑阈值、"
                 "真 OOS、事件数门槛 n_signal≥20。"),
    }
    payload = {
        "_schema": 1,
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "horizons": list(horizons),
        "tail_q": tail_q,
        "n_boot": n_boot,
        "n_factors": len(pct),
        "lam_grid": list(LAM_GRID),
        "direction_source": "efficacy_audit.json h=60 IC sign",
        "endpoint": ("A: P(up|共振度k) 趋势+顶尾档；"
                     "B: 岭logistic purged walk-forward OOS + call/high 尾档"),
        "rows": rows,
        "fdr": fdr,
        "dose": dose,
        "logit": logit,
        "best_single_baseline": {str(h): v for h, v in best_single.items()},
        "composite_ce_baseline": {str(h): v for h, v in comp_ce.items()},
        "experiment_log": exp_log,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        JOINT_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                         indent=1, default=str),
                              encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _fmt(v, spec=".3f", dash="—"):
    return dash if v is None else format(v, spec)


def _write_markdown(p: dict) -> None:
    fdr = p.get("fdr") or {}
    lines = [
        f"# D6 多指标联立：共振剂量-反应 + 岭 logistic 联立模型（as_of {p['as_of']}）",
        "",
        f"> 样本 {p['start']} → {p['as_of']}；{p['n_factors']} 因子，"
        f"horizons {p['horizons']}，尾档 {int(p['tail_q']*100)}%。",
        "> A 剂量-反应：共振度 k=有利侧指标数；趋势=Spearman(k,up)+循环平移 p"
        "（不挑阈值，N7 教训）；高档=k 顶尾档 P(up)。",
        "> B 岭 logistic：λ 内层 purged CV 选；外层 purged walk-forward；"
        "OOS log-loss/Brier/AUC vs 朴素基准 + call(p≥0.5)/high 顶尾档。",
        f"> 族内 BH-FDR α={ALPHA}；p_shift=循环平移抗自相关。",
        "",
        "## 多重检验校正（BH-FDR，D6 联立族）",
        "",
        f"> n={fdr.get('n_tests')}，raw p<{ALPHA} = {fdr.get('raw_sig')}，"
        f"FDR 后 = {fdr.get('fdr_sig')}，q_min={fdr.get('q_min')}。",
        "",
        "| 方法 | h | P(up) | 基准 | edge(pp) | n_signal | p_shift | q | FDR存活 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in sorted(p["rows"], key=lambda x: (x["horizon"], x.get("q") or 1.0)):
        q = "—" if r["q"] is None else f"{r['q']:.4f}"
        lines.append(
            f"| {r['name']} | {r['horizon']} | {_fmt(r['p_up'])} | "
            f"{_fmt(r['baseline'])} | "
            f"{('—' if r['edge_pp'] is None else format(r['edge_pp'], '+.1f'))} | "
            f"{_fmt(r['n_signal'], 'd')} | {_fmt(r['p_shift'])} | {q} | "
            f"{'✓' if r['sig_fdr'] else ''} |")
    lines += ["", "## 剂量-反应表（P(up|k)）", ""]
    for h in p["horizons"]:
        d = p["dose"].get(str(h)) or {}
        lines.append(f"### h={h}（趋势 Spearman={_fmt(d.get('trend_spearman'))}"
                     f"，p_shift={_fmt(d.get('trend_p_shift'))}）")
        lines.append("")
        lines.append("| k | n | P(up) |")
        lines.append("|---|---|---|")
        for t in d.get("table", []):
            lines.append(f"| {t['k']} | {t['n']} | {t['p_up']:.3f} |")
        lines.append("")
    lines += ["## 岭 logistic OOS（walk-forward）", ""]
    lines.append("| h | n_oos | log-loss | 朴素(OOS基率) | 改进 | 朴素(折训练基率) | 改进(折) | Brier | AUC | 判涨acc | λ(折) |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for h in p["horizons"]:
        j = p["logit"].get(str(h)) or {}
        m = j.get("metrics") or {}
        lams = ",".join(str(x) for x in j.get("lams", []))
        lines.append(
            f"| {h} | {_fmt(m.get('n_oos'), 'd')} | {_fmt(m.get('logloss'))} | "
            f"{_fmt(m.get('logloss_naive'))} | "
            f"{_fmt(m.get('logloss_improve'), '+.4f')} | "
            f"{_fmt(m.get('logloss_naive_train'))} | "
            f"{_fmt(m.get('logloss_improve_train'), '+.4f')} | "
            f"{_fmt(m.get('brier'))} | {_fmt(m.get('auc'))} | "
            f"{_fmt(m.get('call_acc'))} | {lams or '—'} |")
    lines += ["", "## 基线对比（同 horizon）", "",
              "| h | D1最佳单因子 | D3合成cluster_equal | D6高共振 | D6联立call | D6联立high |",
              "|---|---|---|---|---|---|"]
    for h in p["horizons"]:
        bs = p["best_single_baseline"].get(str(h))
        cc = p["composite_ce_baseline"].get(str(h))
        dh = _row(p, "dose_high", h)
        lc = _row(p, "logit_call", h)
        lh = _row(p, "logit_high", h)
        def cell(r):
            if not r:
                return "—"
            e = "—" if r.get("edge_pp") is None else f"{r['edge_pp']:+.1f}pp"
            q = "—" if r.get("q") is None else f"q={r['q']:.3f}"
            return f"{e} {q}" + ("✓" if r.get("sig_fdr") else "")
        lines.append(f"| {h} | {cell(bs)} | {cell(cc)} | {cell(dh)} | "
                     f"{cell(lc)} | {cell(lh)} |")
    el = p["experiment_log"]["families"][0]
    lines += ["", "## experiment_log 登记", "",
              f"- 族：{el['name']}，n={el['n']}，sig={el['sig']}，"
              f"p={el['p_method']}，{el['fdr']}",
              f"- 有效检验数说明：{el['effective_n_note']}",
              f"- {p['experiment_log']['note']}"]
    (OUT_DIR / "joint.md").write_text("\n".join(lines), encoding="utf-8")


def _row(p: dict, method: str, h: int):
    for r in p["rows"]:
        if r["method"] == method and r["horizon"] == h:
            return r
    return None


def _write_csv(p: dict) -> None:
    import csv
    cols = ["method", "key", "name", "horizon", "stat", "p_up", "baseline",
            "edge_pp", "n_signal", "p_shift", "q", "sig_fdr"]
    with (OUT_DIR / "joint.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in p["rows"]:
            w.writerow({c: r.get(c) for c in cols})


def main() -> int:
    ap = argparse.ArgumentParser(description="W9/D6 多指标联立")
    ap.add_argument("--dry-run", action="store_true", help="只打印不落盘")
    ap.add_argument("--n-boot", type=int, default=1200)
    ap.add_argument("--horizons", type=int, nargs="*", default=list(JOINT_HORIZONS))
    ap.add_argument("--tail-q", type=float, default=DEFAULT_TAIL_Q)
    a = ap.parse_args()
    payload = run(dry_run=a.dry_run, horizons=tuple(a.horizons),
                  tail_q=a.tail_q, n_boot=a.n_boot)
    fdr = payload.get("fdr") or {}
    print(f"[joint] factors={payload['n_factors']} horizons={payload['horizons']} "
          f"as_of={payload['as_of']} dry_run={a.dry_run}")
    print(f"[joint] BH-FDR D6 族: n={fdr.get('n_tests')} "
          f"raw_sig={fdr.get('raw_sig')} fdr_sig={fdr.get('fdr_sig')} "
          f"q_min={fdr.get('q_min')}")
    for h in payload["horizons"]:
        d = payload["dose"].get(str(h)) or {}
        j = payload["logit"].get(str(h)) or {}
        m = j.get("metrics") or {}
        hc = d.get("high_cell") or {}
        lc = (j.get("cells") or {}).get("call") or {}
        lh = (j.get("cells") or {}).get("high") or {}
        print(f"  h={h:>2}: dose trend ρ={_fmt(d.get('trend_spearman'))} "
              f"p={_fmt(d.get('trend_p_shift'))} | high edge="
              f"{_fmt(hc.get('edge_pp'), '+.1f')} p={_fmt(hc.get('p_shift'))} | "
              f"logit auc={_fmt(m.get('auc'))} ll_impr="
              f"{_fmt(m.get('logloss_improve'), '+.4f')} "
              f"ll_impr_tr={_fmt(m.get('logloss_improve_train'), '+.4f')} | "
              f"call edge={_fmt(lc.get('edge_pp'), '+.1f')} "
              f"p={_fmt(lc.get('p_shift'))} | high edge="
              f"{_fmt(lh.get('edge_pp'), '+.1f')} p={_fmt(lh.get('p_shift'))}")
    if not a.dry_run:
        print(f"[joint] written -> {OUT_DIR}/joint.{{json,md,csv}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
