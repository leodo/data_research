# -*- coding: utf-8 -*-
"""S2 组合层检验：多信号联合在扣成本后是否仍优于最优单信号。

运行：
    python -m workbench.research.portfolio_layer    # 计算 + 落盘
    python -m workbench.research.portfolio_layer --dry-run

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 S2）：
「对 `joint.py` 已有的联合检验做扩展：多信号联合是否在**扣成本后**
仍优于最优单信号。依赖 S1。」

S1 已完成（cf5b072），给出关键量级事实：
  320 个条件格 |edge| 中位 6.30pp；10bp 往返 = 0.10pp（占 1.6%）；
  breakeven_bp 中位 **644bp**（成本要 6.44% 才吃掉 edge）。

**本路径的设计决定（预登记）**：S1 已证明成本对本仓 edge 量级不敏感，
故 S2 **不重做成本核算**，只回答一个 S1 没回答的问题——
**联合相对最优单信号的增益，是否大于成本能带来的扰动量级**。
具体做法：
  对每个 h，取 composite.json 的各合成轨 edge 与
  joint.json 的 best_single_baseline（h 对应的最优单信号 edge），
  计算 **联合增益 = edge_composite − edge_best_single**（pp）。
  再与 S1 的成本标尺比：
    增益 > breakeven 中位（644bp = 6.44pp）→ 联合增益**大于**成本扰动，
      即「扣成本后仍优于单信号」这一结论对成本假设不敏感；
    增益 < 0 → 联合**不如**单信号，成本讨论无意义。

判据（预登记）：
  联合胜出 = 存在某 h 使某合成轨的 edge 绝对值 > 最优单信号的绝对值，
             且差值 >= 0.50pp（大于 50bp，远超 S1 的 10bp 基准档）
  联合不胜出 = 所有 h 上合成轨 |edge| 均 <= 最优单信号
  关键披露：若联合增益本身 < 1pp，则「扣成本后仍优于」这个问法
            在本仓是**伪问题**——成本与增益同量级，讨论先后无意义。

局限（披露）：composite 与 best_single 的 n_signal 不同（合成轨需多因子
同时有值），故两者不是同一样本上的严格对照；本路径只比 edge 的**量级**，
不做配对显著性检验。未验证 ≠ 反向。
"""
from __future__ import annotations

import argparse
import json

from workbench.research.cv_run import OUT_DIR

PL_JSON = OUT_DIR / "portfolio_layer.json"
PL_MD = OUT_DIR / "portfolio_layer.md"
PL_CSV = OUT_DIR / "portfolio_layer.csv"

GAIN_THRESHOLD_PP = 0.50     # 联合胜出所需的增益门槛（50bp）
PSEUDO_QUESTION_PP = 1.00    # 低于此值则「扣成本后仍优于」是伪问题
COST_BREAKEVEN_MEDIAN_BP = 644.0   # S1 实测的 breakeven 中位（bp）

METHOD = (
    "读 composite.json 的 rows（各合成轨 edge）与 joint.json 的 "
    "best_single_baseline（各 h 的最优单信号 edge），逐 h 计算 "
    "joint_gain_pp = |edge_composite| − |edge_best_single|。"
    "再与 S1 的成本标尺（breakeven 中位 644bp = 6.44pp）比：增益是否"
    "大于成本扰动量级。不重做成本核算——S1 已证明 10bp 成本对本仓 "
    "edge 量级不敏感（占中位 1.6%）。"
)
DISCLAIMER = (
    "① composite 与 best_single 的 n_signal 不同（合成轨需多因子同时有值），"
    "故两者**不是同一样本上的严格对照**，本路径只比 edge 的量级，"
    "不做配对显著性检验；② S1 已证明成本对本仓 edge 不敏感"
    "（breakeven 中位 644bp），故本层不重做成本核算，只比「联合增益 vs "
    "成本扰动量级」；③ 若联合增益本身 < 1pp，则「扣成本后仍优于单信号」"
    "这个问法在本仓是**伪问题**——成本与增益同量级，讨论先后无意义；"
    "④ 未验证 ≠ 反向。"
)


def _abs_edge(r):
    e = r.get("edge_pp")
    return None if e is None else abs(float(e))


def run(*, dry_run: bool = False) -> dict:
    cj = OUT_DIR / "composite.json"
    jj = OUT_DIR / "joint.json"
    if not (cj.exists() and jj.exists()):
        raise SystemExit(f"缺 {cj} 或 {jj}：先跑 composite 与 joint")
    comp = json.loads(cj.read_text(encoding="utf-8"))
    joint = json.loads(jj.read_text(encoding="utf-8"))

    best = joint.get("best_single_baseline") or {}
    rows_by_h: dict[str, list] = {}
    for r in comp.get("rows") or []:
        rows_by_h.setdefault(str(r.get("horizon")), []).append(r)

    out = []
    for h in sorted(rows_by_h):
        bs = best.get(h) or (best.get(int(h)) if isinstance(best, dict) else None)
        if isinstance(bs, dict) is False and not bs:
            # best 的键可能是 int。
            bs = next((v for k, v in best.items() if str(k) == h), None)
        e_bs = _abs_edge(bs) if bs else None
        for r in rows_by_h[h]:
            e_c = _abs_edge(r)
            gain = (round(e_c - e_bs, 4) if (e_c is not None and e_bs is not None)
                    else None)
            out.append({
                "horizon": h, "composite": r.get("key"),
                "n_signal_composite": r.get("n_signal"),
                "edge_composite_pp": r.get("edge_pp"),
                "best_single": (bs or {}).get("key"),
                "n_signal_single": (bs or {}).get("n_signal"),
                "edge_best_single_pp": (bs or {}).get("edge_pp"),
                "joint_gain_pp": gain,
                "gain_vs_cost_scale": (
                    None if gain is None else
                    ("增益 > 成本标尺(6.44pp)" if gain > COST_BREAKEVEN_MEDIAN_BP / 100.0
                     else ("增益 < 成本标尺" if gain >= 0
                           else "联合不如单信号"))),
                "joint_wins": bool(gain is not None
                                   and gain >= GAIN_THRESHOLD_PP),
            })
    n_win = sum(1 for r in out if r["joint_wins"])
    gains = [r["joint_gain_pp"] for r in out if r["joint_gain_pp"] is not None]
    n_cmp = len(gains)
    if n_cmp == 0:
        verdict = "无可比格（合成轨或最优单信号缺 edge）"
    elif n_win == 0:
        worst = min(gains)
        verdict = (f"**联合不胜出**：{n_cmp} 个可比格中"
                   f"**没有任何一格**的合成轨 |edge| 超过最优单信号 "
                   f"{GAIN_THRESHOLD_PP}pp 以上（最大增益 {max(gains):+.2f}pp、"
                   f"最小 {worst:+.2f}pp）。多信号联合在本仓"
                   "**不优于**最优单信号——「扣成本后仍优于」这个问题"
                   "在联合本身不占优时无意义。")
    elif all(g < PSEUDO_QUESTION_PP for g in gains):
        verdict = (f"联合在 {n_win}/{n_cmp} 格胜出，但**全部增益 < "
                   f"{PSEUDO_QUESTION_PP}pp**（最大 {max(gains):+.2f}pp）"
                   f"⇒ 「扣成本后仍优于单信号」在本仓是**伪问题**："
                   f"增益与成本同量级，讨论先后无意义。")
    else:
        verdict = (f"联合在 {n_win}/{n_cmp} 格胜出且增益 >= "
                   f"{GAIN_THRESHOLD_PP}pp（最大 {max(gains):+.2f}pp）。"
                   + ("其中增益超过 S1 成本标尺（6.44pp）的格数 "
                      f"{sum(1 for g in gains if g > COST_BREAKEVEN_MEDIAN_BP/100.0)}"
                      " ⇒ 该结论对成本假设不敏感。"
                      if any(g > COST_BREAKEVEN_MEDIAN_BP / 100.0 for g in gains)
                      else "但**没有任何一格的增益超过 S1 成本标尺（6.44pp）**"
                           " ⇒ 成本扰动与增益同量级，"
                           "「扣成本后仍优于」对成本假设**敏感**。"))
    payload = {
        "_schema": 1,
        "as_of": str(comp.get("as_of", "")),
        "gain_threshold_pp": GAIN_THRESHOLD_PP,
        "pseudo_question_pp": PSEUDO_QUESTION_PP,
        "cost_breakeven_median_bp": COST_BREAKEVEN_MEDIAN_BP,
        "n_cells": len(out), "n_joint_wins": n_win, "n_comparable": n_cmp,
        "verdict": verdict,
        "method": METHOD, "disclaimer": DISCLAIMER, "rows": out,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        PL_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                      indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _write_markdown(p: dict) -> None:
    lines = [
        f"# S2 组合层检验（{p['as_of']}）",
        "",
        f"> 增益门槛 {p['gain_threshold_pp']}pp（50bp）；"
        f"伪问题门槛 {p['pseudo_question_pp']}pp；"
        f"S1 成本标尺 breakeven 中位 {p['cost_breakeven_median_bp']}bp。",
        "",
        "## 结论",
        "",
        p["verdict"], "",
        f"可比格 {p['n_comparable']}；联合胜出 {p['n_joint_wins']} 格。",
        "",
        "## 逐格",
        "",
        "| h | 合成轨 | edge(pp) | 最优单信号 | edge(pp) | 联合增益(pp) | vs 成本标尺 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in p["rows"]:
        lines.append(f"| {r['horizon']} | {r['composite']} | "
                     f"{r['edge_composite_pp']} | {r['best_single']} | "
                     f"{r['edge_best_single_pp']} | {r['joint_gain_pp']} | "
                     f"{r['gain_vs_cost_scale']} |")
    lines += ["", p["method"], "", p["disclaimer"], ""]
    PL_MD.write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    with PL_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["horizon", "composite", "n_signal_composite",
                    "edge_composite_pp", "best_single", "n_signal_single",
                    "edge_best_single_pp", "joint_gain_pp",
                    "gain_vs_cost_scale", "joint_wins"])
        for r in p["rows"]:
            w.writerow([r["horizon"], r["composite"],
                        r["n_signal_composite"], r["edge_composite_pp"],
                        r["best_single"], r["n_signal_single"],
                        r["edge_best_single_pp"], r["joint_gain_pp"],
                        r["gain_vs_cost_scale"], r["joint_wins"]])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    p = run(dry_run=a.dry_run)
    print(f"[s2] cells={p['n_cells']} 可比={p['n_comparable']} "
          f"联合胜出={p['n_joint_wins']}")
    print(f"[s2] {p['verdict']}")
    if not a.dry_run:
        print(f"[s2] written -> {PL_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
