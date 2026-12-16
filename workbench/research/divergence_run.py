# -*- coding: utf-8 -*-
"""V3/P5 跑批：分歧度元信号（估值簇−情绪簇 → 未来 RV20 变化率）落盘。

运行：
    python -m workbench.research.divergence_run            # 全量检验 + 落盘
    python -m workbench.research.divergence_run --dry-run  # 只打印不落盘

输入（零网络、只读本地 data/）：
* data/factor_matrix.csv：date 索引 + {key}__pct_exp 轨 + 末列 hs300 收盘价；
* data/mood_cn_stress.csv：cn_stress 状态面板（可读时做重叠率，不可读声明跳过）。

口径全部预登记在 docs/research/V3_P5_divergence.md §预登记；纯计算在
workbench/research/divergence.py，统计原语复用 workbench.research.stats。
产物：data/research/divergence/{div.json,div.md,events.csv,trial_entry.json}。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from workbench.paths import DATA
from workbench.research import stats as S
from workbench.research.directional_run import MATRIX, _load_matrix
from workbench.research.divergence import (
    BH_ALPHA,
    EVENT_PCT_THRESHOLD,
    EXPANDING_MIN_PERIODS,
    HORIZONS,
    INSUFFICIENT_N,
    N_BOOT,
    SEN_KEYS,
    VAL_KEYS,
    circular_spearman_p,
    compute_cluster,
    compute_div,
    compute_fwd_rv_change,
    compute_rv20,
    event_cell,
    event_mask,
    expanding_pct,
    sign_decomposition,
)

OUT_DIR = Path(DATA) / "research" / "divergence"
CN_STRESS = Path(DATA) / "mood_cn_stress.csv"
PRE_REG_DOC = Path(DATA).parent / "docs" / "research" / "V3_P5_divergence.md"
CN_HIGH_STATES = ("stress", "capitulation")


def _sha1(path: Path) -> str | None:
    if not path.exists():
        return None
    return hashlib.sha1(path.read_bytes()).hexdigest()


def _cn_stress_overlap(div: pd.Series, ev_mask: pd.Series, fwd: dict[int, pd.Series]):
    """cn_stress 重叠率（描述层）：事件日中 state∈{stress,capitulation} 比例 vs 同窗基线。"""
    if not CN_STRESS.exists():
        return {"available": False, "reason": "data/mood_cn_stress.csv 不可读，跳过重叠率"}
    cs = pd.read_csv(CN_STRESS, parse_dates=["date"]).set_index("date").sort_index()
    if "state" not in cs.columns:
        return {"available": False, "reason": "mood_cn_stress.csv 无 state 列，跳过"}
    cs_state = cs["state"].reindex(div.index)
    covered = cs_state.notna()
    ev_cov = ev_mask & covered
    base_cov = covered
    n_ev = int(ev_cov.sum())
    overlap = {"available": True,
               "cn_start": str(cs.index.min().date()),
               "event_days_covered": n_ev,
               "coverage_gap_days": int((ev_mask & ~covered).sum())}
    if n_ev >= 5:
        k = int(cs_state[ev_cov].isin(CN_HIGH_STATES).sum())
        overlap["overlap_rate"] = k / n_ev
        base_n = int(base_cov.sum())
        overlap["baseline_rate"] = (float(cs_state[base_cov].isin(CN_HIGH_STATES).mean())
                                    if base_n else None)
        overlap["lift"] = (overlap["overlap_rate"] / overlap["baseline_rate"]
                           if overlap.get("baseline_rate") else None)
        overlap["n_high_state_events"] = k
    # 描述性 Spearman：div vs cn_stress level（联合有限窗内）。
    if "level" in cs.columns:
        lvl = cs["level"].reindex(div.index)
        overlap["spearman_div_level"] = S.spearman(div.to_numpy(float), lvl.to_numpy(float))
    for h, f in fwd.items():
        overlap[f"spearman_div_fwd{h}"] = S.spearman(div.to_numpy(float), f.to_numpy(float))
    return overlap


def _verdict(cells: list[dict], sign: dict) -> dict:
    """预登记判据：事件轨显著+趋势轨同号 → 候选卡；全灭 → 负面结论合并 cn_stress 观察。

    near_miss = raw p<0.05 但 BH q≥alpha 的格（披露不翻案：判据以 q 为准）。
    """
    sig = [c for c in cells if c["q"] is not None and c["q"] < BH_ALPHA]
    near = [c for c in cells if c["p"] is not None and c["p"] < 0.05
            and (c["q"] is None or c["q"] >= BH_ALPHA)]
    ev_sig = [c for c in sig if c["track"] == "event"]
    tr_sig = [c for c in sig if c["track"] == "trend"]
    out = {"significant_cells": [c["cell_id"] for c in sig],
           "near_miss_cells": [{"cell_id": c["cell_id"], "p": c["p"], "q": c["q"],
                                "edge_or_rho": c.get("edge") if c["track"] == "event"
                                else c.get("rho")} for c in near],
           "event_significant": bool(ev_sig), "trend_significant": bool(tr_sig)}
    if ev_sig and tr_sig:
        ev_dir = np.sign(sum(c["edge"] for c in ev_sig if c["edge"] is not None))
        tr_dir = np.sign(sum(c["rho"] for c in tr_sig if c.get("rho") is not None))
        same = bool(ev_dir != 0 and tr_dir != 0 and ev_dir == tr_dir)
        out["same_sign"] = same
        out["verdict"] = ("候选卡：分歧度是波动领先指标（避险/仓位压缩触发器，非方向）"
                          if same else
                          "事件轨显著但趋势轨异号/无号：分歧度与波动关系不稳定，降级观察")
    elif not sig:
        out["verdict"] = "全灭：分歧度对未来波动无领先证据，负面结论进 backlog，与 cn_stress 线合并观察"
    else:
        out["verdict"] = "仅单轨显著：候选降级为监控假设，附复活条件（新数据 holdout）"
    return out


def run(*, dry_run: bool = False) -> dict:
    pct, close = _load_matrix(MATRIX)
    missing = {k: int(pct[k].isna().sum()) for k in VAL_KEYS + SEN_KEYS}
    val = compute_cluster(pct, VAL_KEYS)
    sen = compute_cluster(pct, SEN_KEYS)
    div = compute_div(val, sen)
    absp = expanding_pct(div.abs())
    ev = event_mask(div)
    # close 对齐 div 日历（实测 hs300 全覆盖无缺失；reindex 是防御性的）。
    close = close.reindex(div.index)
    rv20 = compute_rv20(close)
    fwd = {h: compute_fwd_rv_change(rv20, h) for h in HORIZONS}

    cells = []
    for h in HORIZONS:
        ec = event_cell(fwd[h], ev, n_boot=N_BOOT,
                        seed=S.random_seed("v3_p5", "event", h))
        cells.append({"cell_id": f"event_h{h}", "track": "event", "h": h,
                      "n": ec.get("n"), "observed": ec.get("observed"),
                      "null_mean": ec.get("null_mean"), "null_ci": ec.get("null_ci"),
                      "edge": ec.get("edge"), "p": ec.get("p"),
                      "p_floor": ec.get("p_floor"), "insufficient": ec.get("insufficient"),
                      "seed": S.random_seed("v3_p5", "event", h)})
        tc = circular_spearman_p(div, fwd[h], n_boot=N_BOOT,
                                 seed=S.random_seed("v3_p5", "trend", h))
        cells.append({"cell_id": f"trend_h{h}", "track": "trend", "h": h,
                      "n": tc.get("n"), "rho": tc.get("observed"),
                      "null_mean": tc.get("null_mean"), "null_ci": tc.get("null_ci"),
                      "p": tc.get("p"), "p_floor": tc.get("p_floor"),
                      "insufficient": int(tc.get("n") or 0) < INSUFFICIENT_N,
                      "seed": S.random_seed("v3_p5", "trend", h)})

    ps = [c["p"] for c in cells if c["p"] is not None]
    qs = S.bh_fdr(ps) if ps else np.array([])
    qi = 0
    for c in cells:
        c["q"] = float(qs[qi]) if c["p"] is not None and qi < len(qs) else None
        if c["p"] is not None:
            qi += 1

    sign = {h: sign_decomposition(div, fwd[h], ev, seed_base="v3_p5") for h in HORIZONS}
    overlap = _cn_stress_overlap(div, ev, fwd)
    verdict = _verdict(cells, sign)

    disclosure = {
        "n_days": len(div),
        "cluster_missing_days": {k: missing[k] for k in missing},
        "div_nan_days": int(div.isna().sum()),
        "expanding_pct_nan_days": int(absp.isna().sum()),
        "event_days": int(ev.sum()),
        "event_days_target_missing": {
            h: int((ev & fwd[h].isna()).sum()) for h in HORIZONS},
        "fwd_target_missing_days": {h: int(fwd[h].isna().sum()) for h in HORIZONS},
        "rv20_warmup_nan_days": int(rv20.isna().sum()),
        "rp_erp_start_note": ("5 簇成员 pct_exp 实测 2655/2655 全覆盖、首日均 2016-01-11，"
                              "无起点差异；照用矩阵口径不扩展"),
    }

    payload = {
        "_schema": 1,
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "clusters": {"val_keys": list(VAL_KEYS), "sen_keys": list(SEN_KEYS),
                     "sign_convention": "div>0 = 估值高分位高/情绪低分位低 = 定价分裂"},
        "thresholds": {"event_pct": EVENT_PCT_THRESHOLD,
                       "expanding_min_periods": EXPANDING_MIN_PERIODS,
                       "rv_window": 20, "bh_alpha": BH_ALPHA, "n_boot": N_BOOT},
        "horizons": list(HORIZONS),
        "cells": cells,
        "sign_decomposition": sign,
        "cn_stress_overlap": overlap,
        "missing_disclosure": disclosure,
        "verdict": verdict,
        "contamination": "2019–2026 已被 D4/Tier2/严格切分看过；本阶段无 holdout，全部样本内",
    }

    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        _write_artifacts(payload, div, absp, val, sen, ev, fwd, overlap, close)
    return payload


def _write_artifacts(payload, div, absp, val, sen, ev, fwd, overlap, close):
    (OUT_DIR / "div.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    # events.csv：全部事件日 + div 值 + 后续 RV20 变化 + cn_stress 状态（可读时）。
    ev_df = pd.DataFrame({
        "date": div.index[ev.to_numpy(bool)],
        "div": div[ev].round(4).to_numpy(),
        "abs_div_exp_pct": absp[ev].round(4).to_numpy(),
        "val_pct": val[ev].round(4).to_numpy(),
        "sen_pct": sen[ev].round(4).to_numpy(),
        "fwd_rv5": fwd[5][ev].round(6).to_numpy(),
        "fwd_rv20": fwd[20][ev].round(6).to_numpy(),
    })
    if overlap.get("available"):
        cs = pd.read_csv(CN_STRESS, parse_dates=["date"]).set_index("date").sort_index()
        ev_df["cn_state"] = cs["state"].reindex(ev_df["date"]).to_numpy()
        if "level" in cs.columns:
            ev_df["cn_level"] = cs["level"].reindex(ev_df["date"]).to_numpy()
    ev_df.to_csv(OUT_DIR / "events.csv", index=False)

    md = _render_md(payload, ev_df, overlap)
    (OUT_DIR / "div.md").write_text(md, encoding="utf-8")

    trial = {
        "id": "T_V3_P5",
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V3",
        "desc": "P5 分歧度元信号：估值簇(rp,erp_attrib,magic)−情绪簇(qschsl,margin_participation) "
                "→ 未来 RV20 变化率；事件轨 |div| expanding 分位≥0.80 + 趋势轨 div Spearman，"
                "族系 h{5,20}×{事件,趋势}=4 格 BH q<0.05，null=circular_shift(n_boot=1200)",
        "spec_sha1": _sha1(PRE_REG_DOC),
        "spec": {
            "pre_reg_doc": "docs/research/V3_P5_divergence.md §预登记",
            "clusters": {"val": list(VAL_KEYS), "sen": list(SEN_KEYS)},
            "event_threshold": EVENT_PCT_THRESHOLD,
            "expanding_min_periods": EXPANDING_MIN_PERIODS,
            "rv_definition": "states.py 口径：close.pct_change().rolling(20).std()",
            "target": "fwd_h = rv20.shift(-h)/rv20 - 1, h in {5,20}",
            "family": "4 格 BH q<0.05",
            "null": "circular_shift n_boot=1200 seed=stats.random_seed(v3_p5,track,h)",
            "sign_decomp": "事件日 div 符号分解，对照轨不进主族",
            "cn_stress_overlap": overlap.get("available", False),
        },
        "n_tests": len(payload["cells"]),
        "result": _verdict_text(payload),
        "decision": payload["verdict"]["verdict"],
    }
    (OUT_DIR / "trial_entry.json").write_text(
        json.dumps(trial, ensure_ascii=False, indent=1), encoding="utf-8")


def _fmt(x, nd=4):
    return "—" if x is None else (f"{x:.{nd}f}" if isinstance(x, (int, float)) else str(x))


def _render_md(payload, ev_df, overlap) -> str:
    cells = payload["cells"]
    lines = ["# V3/P5 分歧度元信号结果", "",
             f"- 样本窗：{payload['start']} → {payload['as_of']}（{payload['missing_disclosure']['n_days']} 日）",
             f"- 事件阈值：|div| expanding 分位 ≥ {payload['thresholds']['event_pct']}"
             f"（min_periods={payload['thresholds']['expanding_min_periods']}，与 states.py rvpct 对齐）",
             f"- 目标：未来 h 日 RV20 变化率（rv20=close.pct_change().rolling(20).std()，states.py 口径）",
             f"- null：circular_shift n_boot={payload['thresholds']['n_boot']}，seed=random_seed(v3_p5,轨,h)",
             "", "## 4 格结果表（族系 BH q<0.05）", "",
             "| 格 | 轨 | h | n | edge/rho | null CI | circular p | BH q | insufficient |",
             "|---|---|---|---|---|---|---|---|---|"]
    for c in cells:
        edge_rho = _fmt(c.get("edge")) if c["track"] == "event" else _fmt(c.get("rho"))
        ci = c.get("null_ci") or [None, None]
        lines.append(f"| {c['cell_id']} | {c['track']} | {c['h']} | {c['n']} "
                     f"| {edge_rho} | [{_fmt(ci[0])}, {_fmt(ci[1])}] "
                     f"| {_fmt(c.get('p'))} | {_fmt(c.get('q'))} | {'是' if c.get('insufficient') else '否'} |")
    lines += ["", "## 符号分解（对照轨，不进主族 BH）", "",
              "| 符号 | h | 事件数 | mean fwd | circular p |", "|---|---|---|---|---|"]
    for h in payload["horizons"]:
        for label, name in (("pos", "div>0 估值高情绪低"), ("neg", "div<0 反向")):
            r = payload["sign_decomposition"][h][label]
            lines.append(f"| {name} | {h} | {r['n_events']} | {_fmt(r.get('mean_fwd'), 6)} "
                         f"| {_fmt(r.get('p'))} |")
    pos_n = payload["sign_decomposition"][payload["horizons"][0]]["pos"]["n_events"]
    neg_n = payload["sign_decomposition"][payload["horizons"][0]]["neg"]["n_events"]
    if neg_n == 0 and pos_n > 0:
        lines += ["", f"- **符号单边性披露**：全部 {pos_n} 个事件日均为 div>0（估值高分位高/情绪低分位低），"
                  "div<0 侧事件数为 0——|div| 极端值由估值侧主导，符号分解对照轨退化为单侧检验。"]
    nm = payload["verdict"].get("near_miss_cells") or []
    if nm:
        lines += ["", "## near-miss 披露（raw p<0.05 但 BH q≥0.05，不翻案）", ""]
        for c in nm:
            lines.append(f"- {c['cell_id']}: raw p={_fmt(c['p'])}, q={_fmt(c['q'])}, "
                         f"edge/rho={_fmt(c['edge_or_rho'])}")
    lines += ["", "## cn_stress 重叠率（描述层）", ""]
    if overlap.get("available"):
        lift = overlap.get("lift")
        interp = ("轻度重叠：分歧度与 cn_stress 同属压力族语义，支持合并观察"
                  if lift is not None and lift > 1.2 else
                  "重叠不显著：分歧度信息独立于 cn_stress 状态面板")
        lines += [f"- cn_stress 覆盖起点：{overlap['cn_start']}；事件日中 state∈{CN_HIGH_STATES} "
                  f"重叠率 = {_fmt(overlap.get('overlap_rate'), 4)}"
                  f"（同窗基线 {_fmt(overlap.get('baseline_rate'), 4)}，lift {_fmt(lift, 2)}）",
                  f"- 解释：{interp}（描述层，不设显著性门槛）",
                  f"- div vs cn_stress level Spearman = {_fmt(overlap.get('spearman_div_level'))}",
                  f"- div vs fwd 变化率 Spearman：h5 = {_fmt(overlap.get('spearman_div_fwd5'))}，"
                  f"h20 = {_fmt(overlap.get('spearman_div_fwd20'))}"]
    else:
        lines.append(f"- 跳过：{overlap.get('reason')}")
    lines += ["", "## 缺失披露", ""]
    md = payload["missing_disclosure"]
    lines.append(f"- 簇成员缺失日：{md['cluster_missing_days']}；div NaN 日：{md['div_nan_days']}；"
                 f"expanding 分位 NaN 日（warmup）：{md['expanding_pct_nan_days']}")
    lines.append(f"- 事件日 {md['event_days']}，其中目标缺失剔除：{md['event_days_target_missing']}；"
                 f"fwd 目标缺失日：{md['fwd_target_missing_days']}")
    lines.append(f"- rp/erp 起点：{md['rp_erp_start_note']}")
    lines += ["", f"## 判定", "", payload["verdict"]["verdict"],
              f"- 显著格：{payload['verdict']['significant_cells'] or '无'}", ""]
    lines += [f"## |div| ≥ 0.80 事件清单（{len(ev_df)} 日）", "",
              "| 日期 | div | |div| expanding 分位 | fwd RV20 h5 | fwd RV20 h20 | cn_stress state |",
              "|---|---|---|---|---|---|"]
    for _, r in ev_df.iterrows():
        state = r.get("cn_state")
        state_txt = "—" if (state is None or (isinstance(state, float) and pd.isna(state))
                            or not str(state).strip()) else str(state)
        lines.append(f"| {r['date'].date()} | {r['div']} | {r['abs_div_exp_pct']} "
                     f"| {_fmt(r['fwd_rv5'], 6)} | {_fmt(r['fwd_rv20'], 6)} | {state_txt} |")
    return "\n".join(lines) + "\n"


def _verdict_text(payload: dict) -> str:
    v = payload["verdict"]
    parts = []
    for c in payload["cells"]:
        edge_rho = c.get("edge") if c["track"] == "event" else c.get("rho")
        parts.append(f"{c['cell_id']}: edge/rho={_fmt(edge_rho)}, p={_fmt(c.get('p'))}, "
                     f"q={_fmt(c.get('q'))}")
    nm = v.get("near_miss_cells") or []
    nm_txt = ("near-miss: " + "; ".join(f"{c['cell_id']} raw p={_fmt(c['p'])}/q={_fmt(c['q'])}"
                                        for c in nm)) if nm else "无 near-miss"
    ov = payload.get("cn_stress_overlap", {})
    ov_txt = (f"cn_stress 重叠率={_fmt(ov.get('overlap_rate'))}"
              f"（基线{_fmt(ov.get('baseline_rate'))}，lift {_fmt(ov.get('lift'), 2)}）"
              if ov.get("available") else "cn_stress 跳过")
    return f"{v['verdict']}。{'; '.join(parts)}。{nm_txt}。{ov_txt}。"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    payload = run(dry_run=args.dry_run)
    print(json.dumps(payload["verdict"], ensure_ascii=False, indent=1))
    for c in payload["cells"]:
        print(f"{c['cell_id']}: p={c['p']}, q={c.get('q')}, edge/rho="
              f"{c.get('edge') if c['track'] == 'event' else c.get('rho')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())