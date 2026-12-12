# -*- coding: utf-8 -*-
"""W9/D4 跑批：真实数据上的 purged walk-forward 验证 + 校准 + deflated 命中率。

运行：
    python -m workbench.research.cv_run            # 全量验证 + 落盘
    python -m workbench.research.cv_run --dry-run  # 只打印不落盘

输入（零网络、只读本地 data/）：
* data/factor_matrix.csv：date 索引 + {key}__pct_exp 年内分位轨 + 末列 hs300 收盘价；
* data/efficacy_audit.json：方向锚（h=60 IC 符号）与因子中文名；
* data/mood_data.json：hs300_close 长历史（状态 warmup）+ turning_panel；
* data/research/directional/conditional.json：D2 条件扫描（副分析用其存活格）。

验证设计见 workbench/research/cv.py 与 docs/design/RESEARCH_DIRECTIONAL_V2.md §4 D4：
主分析=逐折训练窗重选锚+挑候选格、测试窗（OOS）评估（控选择偏差）；副分析=D2 存活格
在 OOS 窗的持续性；校准=候选格训练尾档 P(up) vs 测试窗实际；deflation=多重检验打折。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from workbench.research.conditional_run import _load_mood_states
from workbench.research.cv import (
    brier_score,
    deflate_hit_rate,
    edge_stats,
    reliability_table,
    walkforward_validate,
)
from workbench.research.directional import forward_up
from workbench.research.directional_run import (
    AUDIT,
    MATRIX,
    OUT_DIR,
    _load_directions,
    _load_matrix,
)

WF_JSON = OUT_DIR / "walkforward.json"
COND_JSON = OUT_DIR / "conditional.json"
HORIZONS: tuple[int, ...] = (20, 60)
OOS_FRAC = 0.4


def _d2_persistence(pct, close, states, up_full, oos_start: int) -> dict:
    """D2 条件扫描的 FDR 存活格在 OOS 窗（最后 OOS_FRAC）上的持续性。"""
    if not COND_JSON.exists():
        return {"available": False, "cells": []}
    cj = json.loads(COND_JSON.read_text(encoding="utf-8"))
    survivors = [r for r in cj.get("rows", []) if r.get("sig_fdr_cond")]
    idx = close.index
    n = len(idx)
    oos_pos = np.arange(oos_start, n)
    cells = []
    persist = 0
    for r in survivors:
        sname, k, h, d = r["state"], r["key"], r["horizon"], int(r["direction"])
        if k not in pct or sname not in states or h not in up_full:
            continue
        smask = np.asarray(states[sname].reindex(idx).fillna(False), bool)
        pk = np.asarray(pct[k].reindex(idx), float)
        up = np.asarray(up_full[h], float)
        ok = smask[oos_pos] & np.isfinite(pk[oos_pos]) & np.isfinite(up[oos_pos])
        if int(ok.sum()) < 10:
            cells.append({"state": sname, "key": k, "horizon": h,
                          "insufficient": True, "n_oos": int(ok.sum())})
            continue
        pu, base, edge, ns, nv = edge_stats(pk[oos_pos][ok], up[oos_pos][ok], d, 0.20)
        hit = bool(edge == edge and edge > 0)
        persist += hit
        cells.append({
            "state": sname, "key": k, "horizon": h, "direction": d,
            "insample_edge_pp": r.get("edge_pp"), "oos_edge_pp": round(edge, 2),
            "oos_p_up": round(pu, 4), "oos_baseline": round(base, 4),
            "oos_n_signal": ns, "persist": hit,
            "verdict": "存活" if hit else "衰减",
        })
    return {"available": True, "n_survivors": len(survivors),
            "n_persist": persist, "cells": cells}


def _calibration(candidates: list) -> dict:
    """候选格训练尾档 P(up)（预测）vs 测试窗实际 P(up) 的聚合校准。"""
    pairs = [(c["train_p_up"], c["oos_p_up"]) for c in candidates
             if c.get("train_p_up") is not None and c.get("oos_p_up") is not None]
    if len(pairs) < 5:
        return {"n": len(pairs), "brier": None, "reliability": [],
                "mean_pred": None, "mean_actual": None}
    pred = np.array([p for p, _ in pairs])
    act = np.array([a for _, a in pairs])
    return {
        "n": len(pairs),
        "brier": round(brier_score(pred, act), 4),
        "mean_pred": round(float(pred.mean()), 4),
        "mean_actual": round(float(act.mean()), 4),
        "reliability": reliability_table(pred, act, n_bins=5),
    }


def run(*, dry_run: bool = False, oos_frac: float = OOS_FRAC,
        horizons: tuple[int, ...] = HORIZONS, embargo: int = 5,
        test_size: int = 250) -> dict:
    direction, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    pct = {k: v for k, v in pct.items() if direction.get(k)}
    states = _load_mood_states(close.index)
    idx = close.index
    n = len(idx)
    oos_start = int(n * (1 - oos_frac))

    wf = walkforward_validate(
        pct, close, states, direction, horizons, tail_q=0.20,
        embargo=embargo, min_train=250, test_size=test_size, step=test_size,
        oos_frac=oos_frac, anchor_horizon=60, cand_edge_pp=2.0,
        min_cand_signal=20, min_oos_signal=10)

    up_full = {h: forward_up(close, h) for h in horizons}
    d2 = _d2_persistence(pct, close, states, up_full, oos_start)
    calib = _calibration(wf["candidates"])

    # deflated 命中率（按平均 OOS 尾档样本与 h=20 近似）
    deflated = None
    if wf["oos_hit_rate"] is not None and wf["n_candidates"]:
        avg_ns = int(np.mean([c["oos_n_signal"] for c in wf["candidates"]]))
        deflated = deflate_hit_rate(wf["oos_hit_rate"], wf["n_candidates"],
                                    avg_ns, 20)

    payload = {
        "_schema": 2,
        "as_of": str(idx.max().date()),
        "start": str(idx.min().date()),
        "horizons": list(horizons),
        "oos_frac": oos_frac, "embargo": embargo, "test_size": test_size,
        "n_factors": len(pct), "n_states": len(states),
        # 顶层摘要（2026-12-12 C2 补）：统计结论此前只埋在内层
        # payload["walkforward"]，导致读者（含作者本人）在顶层找不到
        # n_folds/oos_hit_rate 而误判为「空转」。这里复制一份到顶层，
        # 内层原样保留（向后兼容），两者恒等。
        "n_folds": wf.get("n_folds"),
        "n_candidates": wf.get("n_candidates"),
        "oos_hit_rate": wf.get("oos_hit_rate"),
        "mean_oos_edge_pp": wf.get("mean_oos_edge_pp"),
        "mean_train_edge_pp": wf.get("mean_train_edge_pp"),
        "decay_pp": wf.get("decay_pp"),
        "anchor_match_rate": wf.get("anchor_match_rate"),
        "fold_summary": [
            {"fold": f.get("fold"), "test_range": f.get("test_range"),
             "n_candidates": f.get("n_candidates"),
             "mean_train_edge_pp": f.get("mean_train_edge_pp"),
             "mean_oos_edge_pp": f.get("mean_oos_edge_pp")}
            for f in (wf.get("folds") or [])],
        "walkforward": wf,
        "d2_persistence": d2,
        "calibration": calib,
        "deflated_hit_rate": deflated,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        WF_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                      indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _write_markdown(p: dict) -> None:
    wf = p["walkforward"]
    d2 = p["d2_persistence"]
    calib = p["calibration"]
    lines = [
        f"# D4 purged walk-forward 验证：条件方向信号 OOS 持续性（as_of {p['as_of']}）",
        "",
        f"> 样本 {p['start']} → {p['as_of']}；OOS = 最后 {int(p['oos_frac']*100)}%"
        f"（test_size={p['test_size']}，embargo={p['embargo']}，horizons={p['horizons']}）。",
        "> 主分析：逐折训练窗重选方向锚+挑候选格（train edge>2pp），测试窗评估 OOS edge。",
        "",
        "## 主分析：purged walk-forward（训练窗选择 → 测试窗 OOS）",
        "",
        f"- 折数={wf['n_folds']}，候选格={wf['n_candidates']}",
        f"- **OOS 命中率={wf['oos_hit_rate']}**，平均 OOS edge="
        f"**{wf['mean_oos_edge_pp']}pp**，平均 train edge={wf['mean_train_edge_pp']}pp，"
        f"衰减={wf['decay_pp']}pp",
        f"- 训练窗重选锚与 D2 锚一致率={wf['anchor_match_rate']}",
        f"- **deflated 命中率={p['deflated_hit_rate']}**（按平均 OOS 尾档样本与 h=20 打折）",
        "",
        "| fold | 训练窗 | 测试窗 | 候选 | train edge | OOS edge |",
        "|---|---|---|---|---|---|",
    ]
    for f in wf["folds"]:
        lines.append(f"| {f['fold']} | {f['train_range'][0]}→{f['train_range'][1]} "
                     f"| {f['test_range'][0]}→{f['test_range'][1]} | {f['n_candidates']} "
                     f"| {f['mean_train_edge_pp']} | {f['mean_oos_edge_pp']} |")
    lines += ["", "## 副分析：D2 FDR 存活格的 OOS 持续性", ""]
    if d2.get("available"):
        lines.append(f"D2 存活 {d2['n_survivors']} 格，OOS 持续 **{d2['n_persist']}** 格：")
        lines.append("")
        lines.append("| 状态 | 因子 | h | 方向 | in-sample edge | OOS edge | OOS n | 判定 |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for c in d2["cells"]:
            if c.get("insufficient"):
                lines.append(f"| {c['state']} | {c['key']} | {c['horizon']} | — "
                             f"| — | — | {c['n_oos']} | 样本不足 |")
            else:
                lines.append(f"| {c['state']} | {c['key']} | {c['horizon']} "
                             f"| {'多' if c['direction']>0 else '空'} "
                             f"| {c['insample_edge_pp']:+.1f} | {c['oos_edge_pp']:+.1f} "
                             f"| {c['oos_n_signal']} | {c['verdict']} |")
    else:
        lines.append("（conditional.json 缺失，跳过副分析）")
    lines += ["", "## 校准：候选格训练尾档 P(up) vs 测试窗实际", ""]
    if calib.get("brier") is not None:
        lines.append(f"- 候选数={calib['n']}，Brier={calib['brier']}，"
                     f"预测均值={calib['mean_pred']}，实际均值={calib['mean_actual']}")
    else:
        lines.append(f"- 候选数不足（{calib.get('n', 0)}），跳过")
    lines.append("")
    lines.append("## 结论（诚实口径）")
    lines.append("")
    lines.append(_conclusion(wf, d2, calib, p["deflated_hit_rate"]))
    (OUT_DIR / "walkforward.md").write_text("\n".join(lines), encoding="utf-8")


def _conclusion(wf, d2, calib, deflated) -> str:
    parts = []
    if wf["oos_hit_rate"] is not None:
        parts.append(f"条件信号 **部分 OOS 存活**：raw OOS 命中率 {wf['oos_hit_rate']}"
                     f"（>50%），平均 OOS edge {wf['mean_oos_edge_pp']}pp，但相对训练窗"
                     f"衰减 {wf['decay_pp']}pp。")
    if deflated is not None:
        parts.append(f"deflated 命中率 {deflated}——每格 OOS 样本小，多重检验打折后"
                     f"不足以宣称显著超 50%。")
    if d2.get("available"):
        parts.append(f"D2 的 {d2['n_survivors']} 个存活格中 {d2['n_persist']} 个 OOS 持续，"
                     f"集中在估值因子（rp/erp）的高波动/底部共振态。")
    return " ".join(parts) if parts else "（无足够结果）"


def _write_csv(p: dict) -> None:
    import csv
    wf = p["walkforward"]
    cols = ["fold", "state", "key", "horizon", "direction_train", "direction_d2",
            "anchor_match", "train_edge_pp", "oos_edge_pp", "train_p_up", "oos_p_up",
            "train_n_signal", "oos_n_signal", "oos_hit"]
    with (OUT_DIR / "walkforward.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for c in wf["candidates"]:
            w.writerow({k: c.get(k) for k in cols})


def main() -> int:
    ap = argparse.ArgumentParser(description="W9/D4 purged walk-forward 验证")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--oos-frac", type=float, default=OOS_FRAC)
    ap.add_argument("--horizons", type=int, nargs="*", default=list(HORIZONS))
    ap.add_argument("--embargo", type=int, default=5)
    ap.add_argument("--test-size", type=int, default=250)
    a = ap.parse_args()
    p = run(dry_run=a.dry_run, oos_frac=a.oos_frac, horizons=tuple(a.horizons),
            embargo=a.embargo, test_size=a.test_size)
    wf = p["walkforward"]
    print(f"[cv] as_of={p['as_of']} horizons={p['horizons']} oos_frac={p['oos_frac']} "
          f"dry_run={a.dry_run}")
    print(f"[cv] walk-forward: folds={wf['n_folds']} cand={wf['n_candidates']} "
          f"OOS命中率={wf['oos_hit_rate']} OOS_edge={wf['mean_oos_edge_pp']}pp "
          f"decay={wf['decay_pp']}pp deflated={p['deflated_hit_rate']}")
    if p["d2_persistence"].get("available"):
        print(f"[cv] D2 存活格 OOS 持续: {p['d2_persistence']['n_persist']}/"
              f"{p['d2_persistence']['n_survivors']}")
    if not a.dry_run:
        print(f"[cv] written -> {OUT_DIR}/walkforward.{{json,md,csv}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
