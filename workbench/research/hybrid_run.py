# -*- coding: utf-8 -*-
"""W10/D7 跑批：状态条件联立共振（D2×D6 混合）。

运行：
    python -m workbench.research.hybrid_run            # 全量跑批 + 落盘
    python -m workbench.research.hybrid_run --dry-run  # 只打印不落盘

输入（零网络、只读本地 data/）：
* data/factor_matrix.csv：date 索引 + {key}__pct_exp 年内分位轨 + 末列 hs300；
* data/efficacy_audit.json：方向锚（h=60 IC 符号）与因子中文名；
* data/mood_data.json：hs300 长历史 + turning_panel（状态计算，同 D2）。
基线对比：D2 conditional.json 核心因子最佳单因子条件格 + D6 joint.json
无条件高共振格（存在才比）。

端点与纪律见 workbench/research/hybrid.py：预登记状态（高波动/底部共振>=60）
× 预登记核心（rp/erp_attrib/dgz）× 预登记 k>=2 多数共振格；折间一致性用
D4 口径 purged walk-forward。状态/因子锚是 D2/D4 样本内选择——D7 为选定族
内 confirmatory，真正判定待未来新 OOS 样本。
"""
from __future__ import annotations

import argparse
import json

import numpy as np

from workbench.research.conditional_run import _load_mood_states
from workbench.research.directional_run import (
    AUDIT,
    MATRIX,
    OUT_DIR,
    _load_directions,
    _load_matrix,
)
from workbench.research.hybrid import (
    DEFAULT_CORE_KEYS,
    HYBRID_HORIZONS,
    K_MIN,
    ROBUST_STATES,
    apply_hybrid_fdr,
    state_resonance_scan,
)

HYBRID_JSON = OUT_DIR / "hybrid.json"
COND_JSON = OUT_DIR / "conditional.json"
JOINT_JSON = OUT_DIR / "joint.json"
ALPHA = 0.05


def _core_direction() -> tuple[dict[str, int], dict[str, str]]:
    """审计 h=60 IC 符号 ∩ 预登记核心键；缺键即规格违约，报错退出。"""
    direction, names = _load_directions(AUDIT)
    core = {k: int(direction[k]) for k in DEFAULT_CORE_KEYS
            if direction.get(k)}
    missing = [k for k in DEFAULT_CORE_KEYS if k not in core]
    if missing:
        raise SystemExit(f"[hybrid] core keys missing/zero-direction: {missing}")
    return core, {k: names.get(k, k) for k in core}


def _d2_baseline(core: dict[str, int], states, horizons):
    """D2 条件扫描里核心因子在同 (状态, horizon) 的最佳单因子格（p 最小）。"""
    if not COND_JSON.exists():
        return {}
    cond = json.loads(COND_JSON.read_text(encoding="utf-8"))
    out: dict[str, dict] = {}
    for r in cond.get("rows", []):
        if (r.get("key") in core and r.get("state") in states
                and r.get("horizon") in horizons
                and r.get("p_shift") is not None):
            kk = f"{r['state']}|{r['horizon']}"
            cur = out.get(kk)
            if cur is None or r["p_shift"] < cur["p_shift"]:
                out[kk] = r
    return out


def _d6_baseline(horizons):
    """D6 无条件高共振格（joint.json dose_high 行，存在才比）。"""
    if not JOINT_JSON.exists():
        return {}
    joint = json.loads(JOINT_JSON.read_text(encoding="utf-8"))
    out = {}
    for r in joint.get("rows", []):
        if r.get("method") == "dose_high" and r.get("horizon") in horizons:
            out[int(r["horizon"])] = r
    return out


def run(*, dry_run: bool = False,
        horizons: tuple[int, ...] = HYBRID_HORIZONS,
        n_boot: int = 1200,
        state_names: tuple[str, ...] = ROBUST_STATES) -> dict:
    core, names = _core_direction()
    pct, close = _load_matrix(MATRIX)
    states = _load_mood_states(close.index)
    rows = state_resonance_scan(
        pct, close, states, direction_map=core, horizons=horizons,
        state_names=state_names, n_boot=n_boot)
    fdr = apply_hybrid_fdr(rows)
    d2b = _d2_baseline(core, set(state_names), set(horizons))
    d6b = _d6_baseline(horizons)
    sig_rows = [r for r in rows if r.get("sig_cell") or r.get("sig_trend")]
    exp_log = {
        "families": [{
            "name": "状态条件联立共振（directional D7）",
            "n": fdr["n_tests"],
            "p_method": f"circular shift {n_boot}（状态日内）",
            "fdr": "族内 BH",
            "sig": len(sig_rows),
            "effective_n_note": (
                "状态 × horizon × {k>=2 格, 趋势}；状态/因子锚为 D2/D4 "
                "样本内选择——D7 是选定族内 confirmatory，锚选择本身是"
                "隐性试验族（按 §4 D3 惯例登记）；有效检验数 < n"),
        }],
        "note": (
            "D7 = D2×D6 混合：预登记状态（高波动/底部共振>=60）× 预登记核心"
            "（rp/erp_attrib/dgz，方向锚=审计 h=60 IC 符号，样本内选向）× "
            "预登记 k>=2 多数共振格（无阈值挑选）；折间一致性用 D4 口径 "
            "purged walk-forward（回应 D4 最后一折转负）。等权优先于拟合"
            "权重（D6 发现）。样本外确认后才允许改生产口径。"),
    }
    payload = {
        "_schema": 1,
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "horizons": list(horizons),
        "states": list(state_names),
        "core_keys": list(core),
        "core_direction": core,
        "core_names": names,
        "k_min": K_MIN,
        "n_boot": n_boot,
        "direction_source": "efficacy_audit.json h=60 IC sign",
        "selection_note": ("状态与核心因子锚为 D2/D4 样本内选择；D7 为选定族内 "
                           "confirmatory，真正判定待未来新 OOS 样本"),
        "endpoint": ("P(hs300 up | 状态 & 核心共振 k>=2) vs P(up | 状态) "
                     "基线；趋势=状态内 Spearman(k,up)；折间一致性=D4 口径"),
        "rows": rows,
        "fdr": fdr,
        "d2_baseline": d2b,
        "d6_baseline": {str(h): v for h, v in d6b.items()},
        "experiment_log": exp_log,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        HYBRID_JSON.write_text(json.dumps(payload, ensure_ascii=False,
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
        f"# D7 状态条件联立共振（as_of {p['as_of']}）",
        "",
        f"> 样本 {p['start']} → {p['as_of']}；状态 {p['states']}，"
        f"核心 {p['core_keys']}（方向 {p['core_direction']}），"
        f"k>={p['k_min']} 多数共振，horizons {p['horizons']}。",
        f"> {p['selection_note']}。",
        "> 端点：P(up|状态&k≥2) vs P(up|状态)；趋势=状态内 Spearman(k,up)；"
        "折间一致性=D4 口径 purged walk-forward。",
        f"> 族内 BH-FDR α={ALPHA}；p_shift=状态日内循环平移（抗自相关）。",
        "",
        "## 多重检验校正（BH-FDR，D7 族）",
        "",
        f"> n={fdr.get('n_tests')}，raw p<{ALPHA} = {fdr.get('raw_sig')}，"
        f"FDR 后 = {fdr.get('fdr_sig')}，q_min={fdr.get('q_min')}。",
        "",
        "| 状态 | h | P(up\\|状态&k≥2) | 基线(状态) | edge(pp) | n | p_shift | q | FDR | 趋势ρ | 趋势p | q |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in sorted(p["rows"],
                    key=lambda x: (x["horizon"], x["state"],
                                   x.get("q_cell") or 1.0)):
        c = r.get("cell") or {}
        t = r.get("trend") or {}
        q = "—" if r.get("q_cell") is None else f"{r['q_cell']:.4f}"
        qt = "—" if r.get("q_trend") is None else f"{r['q_trend']:.4f}"
        sig = "✓" if (r.get("sig_cell") or r.get("sig_trend")) else ""
        lines.append(
            f"| {r['state']} | {r['horizon']} | {_fmt(c.get('p_up'))} | "
            f"{_fmt(r.get('baseline'))} | {_edge(c.get('edge_pp'))} | "
            f"{_fmt(c.get('n_signal'), 'd')} | {_fmt(c.get('p_shift'))} | "
            f"{q} | {sig} | {_fmt(t.get('spearman'))} | "
            f"{_fmt(t.get('p_shift'))} | {qt} |")
    lines += ["", "## 逐格详情（k 表 + 折间一致性）", ""]
    for r in p["rows"]:
        fc = r.get("fold_consistency") or {}
        lines.append(
            f"### {r['state']} × h={r['horizon']}"
            f"（verdict={r.get('verdict')}）")
        lines.append("")
        lines.append("| k | n | P(up) |")
        lines.append("|---|---|---|")
        for t in r.get("k_table", []):
            lines.append(f"| {t['k']} | {t['n']} | {t['p_up']:.3f} |")
        lines.append("")
        lines.append(
            f"折间一致性：{fc.get('same_sign')}/{fc.get('n_folds_with_cell')} "
            f"折同号（全同号={fc.get('all_positive')}），其中 "
            f"{fc.get('n_zero_edge')} 折 edge=0（格≈状态、端点退化——"
            f"核心因子在状态内高度共线时 k≥2 覆盖几乎全部状态日），"
            f"最后一折（至 {fc.get('last_test_end')}）edge="
            f"{_edge(fc.get('last_edge_pp'))}pp。")
        lines.append("")
        lines.append("| 折 | 状态日 | k≥2 格 | 基线(折) | P(up) | edge(pp) |")
        lines.append("|---|---|---|---|---|---|")
        for f in r.get("folds", []):
            lines.append(
                f"| {f['test_start']}→{f['test_end']} | "
                f"{_fmt(f['n_state'], 'd')} | {_fmt(f['n_cell'], 'd')} | "
                f"{_fmt(f['baseline_fold'])} | {_fmt(f['p_up'])} | "
                f"{_edge(f['edge_pp'])} |")
        lines.append("")
    lines += ["## 基线对比（同 状态×horizon）", "",
              "| 状态 | h | D7 共振 k≥2 | D2 核心最佳单因子 | D6 无条件高共振 |",
              "|---|---|---|---|---|"]
    for r in p["rows"]:
        c = r.get("cell") or {}
        d7 = (f"{_edge(c.get('edge_pp'))}pp "
              + ("—" if r.get("q_cell") is None else f"q={r['q_cell']:.3f}")
              + ("✓" if r.get("sig_cell") else ""))
        d2r = p["d2_baseline"].get(f"{r['state']}|{r['horizon']}")
        if d2r:
            d2 = (f"{d2r.get('key')} h={d2r['horizon']} "
                  f"{_edge(d2r.get('edge_pp'))}pp "
                  + ("—" if d2r.get("q_cond") is None
                     else f"q={d2r['q_cond']:.3f}")
                  + ("✓" if d2r.get("sig_fdr_cond") else ""))
        else:
            d2 = "—"
        d6r = p["d6_baseline"].get(str(r["horizon"]))
        if d6r:
            d6 = (f"{_edge(d6r.get('edge_pp'))}pp "
                  + ("—" if d6r.get("q") is None else f"q={d6r['q']:.3f}")
                  + ("✓" if d6r.get("sig_fdr") else ""))
        else:
            d6 = "—"
        lines.append(f"| {r['state']} | {r['horizon']} | {d7} | {d2} | {d6} |")
    el = p["experiment_log"]["families"][0]
    lines += ["", "## experiment_log 登记", "",
              f"- 族：{el['name']}，n={el['n']}，sig={el['sig']}，"
              f"p={el['p_method']}，{el['fdr']}",
              f"- 有效检验数说明：{el['effective_n_note']}",
              f"- {p['experiment_log']['note']}"]
    (OUT_DIR / "hybrid.md").write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    cols = ["state", "horizon", "baseline", "p_up", "edge_pp", "n_signal",
            "p_shift", "q_cell", "sig_cell", "trend_spearman",
            "trend_p_shift", "q_trend", "sig_trend", "fold_same_sign",
            "fold_n_with_cell", "fold_all_positive", "fold_last_edge_pp",
            "verdict"]
    with (OUT_DIR / "hybrid.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in p["rows"]:
            c = r.get("cell") or {}
            t = r.get("trend") or {}
            fc = r.get("fold_consistency") or {}
            w.writerow([
                r["state"], r["horizon"], r.get("baseline"),
                c.get("p_up"), c.get("edge_pp"), c.get("n_signal"),
                c.get("p_shift"), r.get("q_cell"), r.get("sig_cell"),
                t.get("spearman"), t.get("p_shift"), r.get("q_trend"),
                r.get("sig_trend"), fc.get("same_sign"),
                fc.get("n_folds_with_cell"), fc.get("all_positive"),
                fc.get("last_edge_pp"), r.get("verdict"),
            ])


def main() -> int:
    ap = argparse.ArgumentParser(description="W10/D7 状态条件联立共振")
    ap.add_argument("--dry-run", action="store_true", help="只打印不落盘")
    ap.add_argument("--n-boot", type=int, default=1200)
    ap.add_argument("--horizons", type=int, nargs="*",
                    default=list(HYBRID_HORIZONS))
    ap.add_argument("--states", nargs="*", default=list(ROBUST_STATES))
    a = ap.parse_args()
    payload = run(dry_run=a.dry_run, horizons=tuple(a.horizons),
                  n_boot=a.n_boot, state_names=tuple(a.states))
    fdr = payload.get("fdr") or {}
    print(f"[hybrid] core={payload['core_keys']} dir={payload['core_direction']}"
          f" k>={payload['k_min']} states={payload['states']} "
          f"horizons={payload['horizons']} as_of={payload['as_of']} "
          f"dry_run={a.dry_run}")
    print(f"[hybrid] BH-FDR D7 族: n={fdr.get('n_tests')} "
          f"raw_sig={fdr.get('raw_sig')} fdr_sig={fdr.get('fdr_sig')} "
          f"q_min={fdr.get('q_min')}")
    for r in payload["rows"]:
        c = r.get("cell") or {}
        t = r.get("trend") or {}
        fc = r.get("fold_consistency") or {}
        mark = "SIG" if (r.get("sig_cell") or r.get("sig_trend")) else "   "
        print(f"  {mark} [{r['state']}] h={r['horizon']:>2}: "
              f"cell p_up={_fmt(c.get('p_up'))} edge="
              f"{_edge(c.get('edge_pp'))} n={_fmt(c.get('n_signal'), 'd')} "
              f"p={_fmt(c.get('p_shift'))} q={_fmt(r.get('q_cell'))} | "
              f"trend ρ={_fmt(t.get('spearman'))} p={_fmt(t.get('p_shift'))} | "
              f"folds {fc.get('same_sign')}/{fc.get('n_folds_with_cell')} "
              f"last={_edge(fc.get('last_edge_pp'))} | {r.get('verdict')}")
    if not a.dry_run:
        print(f"[hybrid] written -> {OUT_DIR}/hybrid.{{json,md,csv}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
