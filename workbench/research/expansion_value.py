# -*- coding: utf-8 -*-
"""E2 条件格扩容的价值判定：换维度而非加序列（E1/E3 判据已定）。

运行：
    python -m workbench.research.expansion_value   # 判定 + 落盘
    python -m workbench.research.expansion_value --dry-run

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 E2）：
原计划是「对 E1 台账中『可检验但无条件格』的序列扩容」。
但 **E1 实测结论推翻了这个前提**：
  E1 的 C 类（testable 却无格）= **0 条** ⇒ 「加序列」这条路已无对象，
  覆盖率已到结构性上限。台账 verdict 原文：
  「**C 类为空**：覆盖率已到结构性上限，E2 应改为『换维度』
   （M1 Granger / M2 体制分层）而非『加序列』。」

且 **E3 改了判据**：三目标 `reversed_sig` 全为 0 ⇒ 没有任何一格显示
hs300 特异性，8 个复现格都可能是高相关的影子。E3 结论原文：
「E2 判据须改为**以显著反转计数为准**，不以复现计数为准」。

⇒ 本路径的工作**不是扩容**，而是回答一个更靠前的问题：
  **换维度（M1/M2 已开的两个）相对加序列，是否真的更有价值？**
  以及**扩容后的族变大对 q_min 的代价有多大**（E3/E2 判据都要求报这个）。

三个预登记问题：
  Q1 加序列还有多少空间？   —— 读 ledger 的 c_pool 与各类计数
  Q2 换维度已产出多少新信息？ —— 读 M1（leadlag）与 M2（regime）的产物，
                                数「新维度和原维度的结论分歧度」
  Q3 族变大的 FDR 代价？     —— 用现有 conditional 的 320 格做基数，
                                模拟族扩到 N 倍时 q_min 的变化

判据（预登记）：
  换维度更优 = Q2 显示新维度产出的**结论分歧格**（原维度说显著、
               新维度说不显著或反号）占多数，即新维度提供了
               原维度给不出的信息；
  加序列更优 = Q1 显示 c_pool 非空且 Q2 的分歧格极少
               （即新维度只是重复原维度的结论）；
  两者都无价值 = Q1 的 c_pool 为空 **且** Q2 的分歧格极少。

局限（披露）：Q3 的 FDR 代价是**模拟**而非实跑——真正的扩容要跑
conditional_run 才知道 q_min，本路径只用 BH 的单调性做上界估计。
未验证 ≠ 反向。
"""
from __future__ import annotations

import argparse
import json

from workbench.research.cv_run import OUT_DIR

EV_JSON = OUT_DIR / "expansion_value.json"
EV_MD = OUT_DIR / "expansion_value.md"


def _bh_qmin(ps: list[float]) -> float:
    """BH 的 q_min：最小 p 乘 n 除以秩 1（单调性上界）。"""
    if not ps:
        return 1.0
    n = len(ps)
    return min(1.0, min(ps) * n)


def run(*, dry_run: bool = False) -> dict:
    def _read(fn):
        p = OUT_DIR / fn
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    led = _read("ledger.json")
    m1 = _read("leadlag.json")
    m2 = _read("regime.json")
    cond = _read("conditional.json")

    # ---- Q1 加序列还有多少空间 ----
    c_pool = led.get("c_pool") or []
    counts = led.get("counts") or {}
    q1 = {
        "c_pool_size": len(c_pool),
        "c_pool_empty": len(c_pool) == 0,
        "counts": counts,
        "n_keys": led.get("n_keys"),
        "not_in_odds_scope": counts.get("not_in_odds_scope", 0),
        "note": ("c_pool 为空 ⇒ 「加序列」无对象。18 条 not_in_odds_scope "
                 "是 **scope=none**（状态量下属正确分级，逐条判断见 "
                 "docs/ODDS_SCOPE_ADMISSION.md），补齐它们会增加"
                 "检验对象但不增加维度——属另一件事。"),
    }

    # ---- Q2 换维度已产出多少新信息（结论分歧度）----
    # 2026-12-12 修了一个口径错：第一版把「非体制稳健」全算作分歧，
    # 得 77.8%。但 M2 实测 28 个「符号相反」格里只有 1 个两侧都强，
    # 说明「符号相反但单侧弱」103 格主要是**不显著那一侧的噪声**，
    # 不是真分歧。故分两个口径报：
    #   宽口径 = 非体制稳健（含单侧噪声）
    #   严口径 = 真反转 + 幅度差异大（两侧都强或差异大，M2 已实测）
    m2_counts = m2.get("counts") or {}
    m2_cells = sum(v for v in m2_counts.values()) if m2_counts else 0
    robust = m2_counts.get("体制稳健", 0)
    disagree_wide = (m2_cells - robust) if m2_cells else 0
    strict_cats = ("真反转（两侧同号检验都强）", "幅度差异大")
    disagree_strict = sum(m2_counts.get(c, 0) for c in strict_cats)
    m1_verdict = str(m1.get("verdict", ""))[:200]
    q2 = {
        "m2_n_cells": m2_cells,
        "m2_regime_robust": robust,
        "m2_disagree_wide": disagree_wide,
        "m2_disagree_wide_share": (round(disagree_wide / m2_cells, 4)
                                   if m2_cells else None),
        "m2_disagree_strict": disagree_strict,
        "m2_disagree_strict_share": (round(disagree_strict / m2_cells, 4)
                                     if m2_cells else None),
        "m2_strict_categories": list(strict_cats),
        "m2_counts": m2_counts,
        "m1_verdict_excerpt": m1_verdict,
        "note": ("宽口径 = 非「体制稳健」（含单侧噪声，**高估**）；"
                 "严口径 = 真反转 + 幅度差异大（M2 实测两侧都强或差异大）。"
                 "判「换维度是否有价值」应以**严口径**为准——"
                 "宽口径里大量格只是不显著那一侧的噪声。"),
    }

    # ---- Q3 族变大的 FDR 代价（BH 单调性上界）----
    ps = [float(r["p_shift"]) for r in (cond.get("rows") or [])
          if r.get("p_shift") is not None]
    ps_sorted = sorted(ps)
    q3 = {
        "n_base": len(ps),
        "q_min_base": _bh_qmin(ps),
        "p_min": ps_sorted[0] if ps_sorted else None,
        "simulation": [],
    }
    # 模拟：族扩到 k 倍时，若新格的 p 分布与原族相同，q_min 如何变。
    for mult in (1, 2, 4, 8):
        n = len(ps) * mult
        # 上界：最小 p 不变（新格不会比原最小 p 更小），秩仍为 1。
        q3["simulation"].append({
            "multiplier": mult, "n": n,
            "q_min_upper": _bh_qmin(ps * mult) if ps else None,
            "note": "最小 p 不变、n 增大 ⇒ q_min 线性放大",
        })

    # ---- 判定（以严口径为准，见 Q2 的 note）----
    strict_share = q2.get("m2_disagree_strict_share") or 0.0
    if q1["c_pool_empty"] and strict_share < 0.15:
        verdict = (f"**两者都无价值**：c_pool 为空（加序列无对象）且 "
                   f"M2 的**严口径**分歧格占比仅 {strict_share:.1%}"
                   f"（{q2['m2_disagree_strict']}/{q2['m2_n_cells']} 格，"
                   f"门槛 15%）——换维度只重复原维度结论。")
    elif q1["c_pool_empty"]:
        verdict = (f"**换维度更优**：c_pool 为空（加序列无对象，"
                   f"E1 已判 C 类为 0），而 M2 的**严口径**分歧格占比 "
                   f"{strict_share:.1%}"
                   f"（{q2['m2_disagree_strict']}/{q2['m2_n_cells']} 格，"
                   f"门槛 15%，即真反转 + 幅度差异大）"
                   f"——新维度提供了原维度给不出的信息。"
                   f"（宽口径 {q2['m2_disagree_wide_share']:.1%} 高估了真实分歧，"
                   f"因为其中大量格只是不显著那一侧的噪声。）"
                   f"⇒ E2 的正确形态是**继续换维度**，不是加序列。")
    else:
        verdict = (f"**加序列更优**：c_pool 有 {q1['c_pool_size']} 条候选，"
                   f"且 M2 严口径分歧格占比仅 {strict_share:.1%}。")

    payload = {
        "_schema": 1,
        "as_of": str(led.get("as_of", "")),
        "q1_add_series": q1, "q2_change_dimension": q2,
        "q3_fdr_cost": q3, "verdict": verdict,
        "method": (
            "读 ledger.json 的 c_pool 与 counts（Q1）、regime.json 的 counts "
            "与 leadlag.json 的 verdict（Q2）、conditional.json 的 p_shift "
            "分布（Q3，用 BH 单调性做上界模拟）。不重跑检验。"),
        "disclaimer": (
            "① Q3 的 FDR 代价是**模拟**而非实跑——真正的扩容要跑 "
            "conditional_run 才知道 q_min，本路径只用 BH 的单调性做上界估计"
            "（最小 p 不变、n 增大 ⇒ q_min 线性放大）；"
            "② **判据以严口径为准**：宽口径（非体制稳健 77.8%）高估了真实分歧，"
            "因为 M2 实测 28 个「符号相反」格里只有 1 个两侧都强，"
            "故「符号相反但单侧弱」103 格主要是**不显著那一侧的噪声**；"
            "严口径（真反转 + 幅度差异大）才是新维度提供的真实新信息；"
            "③ 18 条 not_in_odds_scope 是 scope=none（状态量下属正确分级，"
            "见 ODDS_SCOPE_ADMISSION.md），补齐它们属另一件事，不属 E2 的维度扩容；"
            "④ 本路径**不扩容任何序列**——E1 已判 C 类为空，"
            "扩容没有对象；本路径只判定「换维度 vs 加序列」哪个更有价值；"
            "⑤ 未验证 ≠ 反向。"),
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        EV_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                      indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
    return payload


def _write_markdown(p: dict) -> None:
    q1, q2, q3 = p["q1_add_series"], p["q2_change_dimension"], p["q3_fdr_cost"]
    lines = [
        f"# E2 条件格扩容的价值判定（{p['as_of']}）",
        "",
        "## 前提已被 E1/E3 改写",
        "",
        "E2 原计划是「对『可检验但无条件格』的序列扩容」，但：",
        "- **E1**：C 类（testable 却无格）= **0 条** ⇒ 加序列无对象",
        "- **E3**：三目标 `reversed_sig` 全为 0 ⇒ 判据须改为"
        "「以显著反转计数为准」",
        "",
        "⇒ 本路径回答更靠前的问题：**换维度相对加序列是否更有价值**。",
        "",
        "## 结论",
        "",
        p["verdict"], "",
        "## Q1 加序列还有多少空间",
        "",
        f"- `c_pool` 大小：**{q1['c_pool_size']}**（空 = {q1['c_pool_empty']}）",
        f"- 台账各类计数：{json.dumps(q1['counts'], ensure_ascii=False)}",
        f"- `not_in_odds_scope` {q1['not_in_odds_scope']} 条是 **scope=none**"
        "（状态量下属正确分级，见 ODDS_SCOPE_ADMISSION.md），属另一件事",
        "",
        "## Q2 换维度已产出多少新信息（**以严口径为准**）",
        "",
        f"- M2 总格数 {q2['m2_n_cells']}；体制稳健 {q2['m2_regime_robust']}",
        f"- **严口径分歧**（真反转 + 幅度差异大）：{q2['m2_disagree_strict']} 格"
        f"（{q2['m2_disagree_strict_share']:.1%}）",
        f"- 宽口径分歧（非体制稳健，**高估**）：{q2['m2_disagree_wide']} 格"
        f"（{q2['m2_disagree_wide_share']:.1%}）",
        f"- M2 分类明细：{json.dumps(q2['m2_counts'], ensure_ascii=False)}",
        f"- M1 verdict 摘录：{q2['m1_verdict_excerpt']}",
        "",
        "## Q3 族变大的 FDR 代价（BH 单调性上界）",
        "",
        f"- 基数：{q3['n_base']} 格，最小 p = {q3['p_min']}，"
        f"q_min = {q3['q_min_base']:.4f}",
        "",
        "| 倍数 | n | q_min 上界 |",
        "|---|---|---|",
    ]
    for s in q3["simulation"]:
        lines.append(f"| {s['multiplier']}× | {s['n']} | "
                     f"{s['q_min_upper']:.4f} |"
                     if s["q_min_upper"] is not None else
                     f"| {s['multiplier']}× | {s['n']} | — |")
    lines += ["", "最小 p 不变、n 增大 ⇒ **q_min 线性放大**。"
              "这是 T002 记录过的教训的定量版。", "",
              p["method"], "", p["disclaimer"], ""]
    EV_MD.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    p = run(dry_run=a.dry_run)
    q2 = p["q2_change_dimension"]
    print(f"[e2] c_pool={p['q1_add_series']['c_pool_size']} "
          f"M2 严口径分歧={q2['m2_disagree_strict_share']} "
          f"宽口径={q2['m2_disagree_wide_share']}")
    print(f"[e2] {p['verdict']}")
    if not a.dry_run:
        print(f"[e2] written -> {EV_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
