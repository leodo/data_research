# -*- coding: utf-8 -*-
"""C4 显著性门槛对照：t>3.0（Harvey-Liu-Zhu）vs 现行 alpha=0.05。

运行：
    python -m workbench.research.threshold_compare            # 对照 + 落盘
    python -m workbench.research.threshold_compare --dry-run

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 C4）：
本仓从未采用 Harvey-Liu-Zhu (2016) 的 t>3.0 门槛，一直用 alpha=0.05
（对应 t≈1.96）。他们的论据是：金融数据里同一因子被反复试过多组参数，
实际做的检验数远超宣称数，用 t=1.96 会把大量运气当发现。

本模块**只报告、不改判定**（沿用「不自动翻 catalog」不变量）：
把同一批检验在两套门槛下各判一次，列出差异格与受影响结论。

两套门槛（预登记）：
  A 现行     alpha=0.05（t≈1.96）+ BH-FDR q<0.05
  B HLY 门槛 alpha 对应 t>3.0，即 p<0.0027（双侧），叠加同样的 BH-FDR

t 的取法：由 effect_pp / (mde_group_pp) 与 n_eff 反推 t 的近似——
本仓 stats.py 已按「有效样本」折过自相关，n_eff 是折后值，
故 t ≈ z = Φ⁻¹(1 − p/2)，用现成的 p 反解，不重造检验。

判据（预登记，报告用）：
  B 下存活格数 / A 下存活格数 —— 若比值 <0.5，说明**一半以上结论只在
  宽松门槛下成立**，需要用户决定是否升格门槛；若 ≥0.8，说明门槛不敏感，
  升格与否都不影响结论，可直接采纳 B（早失效比晚失效便宜）。
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from workbench.research.cv_run import OUT_DIR
from workbench.paths import DATA

# 五态审计产物（status/p/q/n_eff/mde_group_pp 所在）。注意与
# directional_run.AUDIT（=data/efficacy_audit.json，方向锚来源、无 results 键）
# 是两个文件——第一版误用 AUDIT 导致 odds_audit 族恒为 0 行。
ODDS_AUDIT = Path(DATA) / "odds_audit.json"

TH_JSON = OUT_DIR / "threshold_compare.json"
TH_MD = OUT_DIR / "threshold_compare.md"

ALPHA_CURRENT = 0.05
T_HLY = 3.0
# t>3.0 双侧对应的 p：2*(1-Phi(3)) = 0.0026997960632008416
ALPHA_HLY = 0.0027
Q_FDR = 0.05
RATIO_LO = 0.5
RATIO_HI = 0.8

METHOD = (
    "同一批检验在两套门槛下各判一次：A=现行 alpha=0.05（t≈1.96）；"
    "B=Harvey-Liu-Zhu t>3.0，即 p<0.0027（双侧），两者都叠加 BH-FDR q<0.05。"
    "t 由现有 p 反解（z=Phi^-1(1-p/2)），沿用 stats.py 折过自相关的 n_eff，"
    "不重造检验。逐族（odds/ic/条件格）分别报告，因为族是分开设检验族的。"
)
DISCLAIMER = (
    "只报告、不改判定：本模块不动 verdict.py 的 Criteria，也不改 "
    "SeriesSpec.odds——沿用「不自动翻 catalog」不变量。是否把门槛升格到 "
    "t>3.0 由用户决定；升格的代价是部分现有结论失效（本模块列出受影响格），"
    "收益是减少「参数撞出来的发现」。"
    "另注：t>3.0 是 HLY 对**因子溢价**的建议门槛，本仓的多数检验是"
    "「条件状态下的方向命中率」，与之不完全同类，套用属类比而非严格对应。"
    "未验证 ≠ 反向。"
)


def _p_to_t(p: float | None) -> float | None:
    """由双侧 p 反解 z（≈t）。p 缺失、非正、或大于 1 返回 None。

    精度要点：p 很小时 ``1.0 - p`` 会退化成 1.0（p=1e-300 时精度全丢），
    因此走 erfc 通道——双侧 p = erfc(z/√2)，故 z = √2 · erfcinv(p)。
    """
    if p is None:
        return None
    try:
        p = float(p)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(p) or p <= 0.0 or p > 1.0:
        return None
    if p == 1.0:
        return 0.0
    return math.sqrt(2.0) * _erfcinv(p)


def _erfcinv(y: float) -> float:
    """erfc 的反函数（Newton 迭代），避免依赖 scipy 且保住小 p 精度。"""
    if y <= 0.0:
        return math.inf
    if y >= 2.0:
        return -math.inf
    a = 0.147
    ln = math.log(y)
    # 初值（Winitzki 型近似的 erfc 形式）。
    x = math.copysign(1.0, 0.5 - y) * math.sqrt(
        math.sqrt((2.0 / (math.pi * a) + ln / 2.0) ** 2 - ln / a)
        - (2.0 / (math.pi * a) + ln / 2.0))
    for _ in range(80):
        err = math.erfc(x) - y
        # d/dx erfc(x) = -2/√π · exp(-x²)
        slope = -2.0 / math.sqrt(math.pi) * math.exp(-x * x)
        if slope == 0.0:
            break
        step = err / slope
        x -= step
        if abs(step) < 1e-14:
            break
    return x


def _bh_fdr(pvals: list[float], alpha: float) -> list[bool]:
    """BH-FDR：返回逐检验的通过标记（同一 q 门槛，不同 alpha 不影响 q）。"""
    order = sorted(range(len(pvals)), key=lambda i: pvals[i])
    m = len(pvals)
    passed = [False] * m
    max_k = -1
    for rank, i in enumerate(order, start=1):
        if pvals[i] <= alpha * rank / m:
            max_k = rank
    if max_k > 0:
        for i in order[:max_k]:
            passed[i] = True
    return passed


def _family(rows: list[dict], p_key: str) -> dict:
    """一族检验在两门槛下的存活数。p_key 指定 p 值字段。"""
    recs = [r for r in rows if r.get(p_key) is not None]
    if not recs:
        # 不是 bug 的常见情形：audit 有行但 p 全为 None（status=insufficient）。
        # 显式记下总行数与 p 缺失数，避免下一个人以为读错了字段。
        return {"n": 0, "n_rows_total": len(rows),
                "n_p_missing": sum(1 for r in rows if r.get(p_key) is None),
                "note": (f"{len(rows)} 行中 {sum(1 for r in rows if r.get(p_key) is None)}"
                         f" 行 {p_key} 为 None（样本不足未出 p），无可比 p 值。"),
                "a_sig": 0, "b_sig": 0, "a_only": [], "b_only": [],
                "t_median": None, "t_max": None,
                "raw_sig_a": 0, "raw_sig_b": 0}
    ps = [float(r[p_key]) for r in recs]
    pass_a = _bh_fdr(ps, ALPHA_CURRENT)
    pass_b = _bh_fdr(ps, ALPHA_HLY)
    ts = [t for t in (_p_to_t(p) for p in ps) if t is not None]

    def _label(r: dict) -> str:
        return f"{r.get('key')}|h{r.get('h') or r.get('horizon')}"

    return {
        "n": len(recs),
        "n_rows_total": len(rows),
        "n_p_missing": len(rows) - len(recs),
        "a_sig": int(sum(pass_a)),
        "b_sig": int(sum(pass_b)),
        "a_only": [_label(r) for r, ok, okb in zip(recs, pass_a, pass_b)
                   if ok and not okb],
        "b_only": [_label(r) for r, oka, okb in zip(recs, pass_a, pass_b)
                   if okb and not oka],
        "t_median": round(float(sorted(ts)[len(ts) // 2]), 3) if ts else None,
        "t_max": round(max(ts), 3) if ts else None,
        "raw_sig_a": int(sum(1 for p in ps if p < ALPHA_CURRENT)),
        "raw_sig_b": int(sum(1 for p in ps if p < ALPHA_HLY)),
    }


def run(*, dry_run: bool = False) -> dict:
    obj = json.loads(ODDS_AUDIT.read_text(encoding="utf-8"))
    rows = obj.get("results") or []
    meta = obj.get("meta") or {}
    families: dict[str, dict] = {}
    # odds 族与 ic 族按 status 前缀分不开，这里按 p 字段统一处理：
    # audit 的每行是一个 (key, h) 检验，用 p 做族内 BH-FDR。
    families["odds_audit"] = _family(rows, "p")
    # 条件格族（若存在）
    cj = OUT_DIR / "conditional.json"
    if cj.exists():
        crows = json.loads(cj.read_text(encoding="utf-8")).get("rows") or []
        families["conditional"] = _family(crows, "p_shift")
    # 复现族
    rj = OUT_DIR / "replicate.json"
    if rj.exists():
        rrows = json.loads(rj.read_text(encoding="utf-8")).get("rows") or []
        families["replicate"] = _family(rrows, "q")

    a_total = sum(f["a_sig"] for f in families.values())
    b_total = sum(f["b_sig"] for f in families.values())
    ratio = round(b_total / a_total, 3) if a_total else None
    if ratio is None:
        verdict = "无存活格，门槛对照无意义"
    elif ratio < RATIO_LO:
        verdict = (f"B/A={ratio} < {RATIO_LO}：**过半结论只在宽松门槛下成立**，"
                   f"升格门槛需用户明确决定（列出受影响格）。")
    elif ratio < RATIO_HI:
        verdict = (f"B/A={ratio} 落在 {RATIO_LO}–{RATIO_HI}：门槛**中度敏感**，"
                   f"升格会改变部分结论，建议升格但先给用户看受影响清单。")
    else:
        verdict = (f"B/A={ratio} >= {RATIO_HI}：门槛**不敏感**，"
                   f"升格与否都不影响结论 → 建议直接采纳 t>3.0"
                   f"（早失效比晚失效便宜）。")

    payload = {
        "_schema": 1, "as_of": str(meta.get("as_of") or ""),
        "experiment": meta.get("experiment") or "",
        "alpha_current": ALPHA_CURRENT, "t_hly": T_HLY,
        "alpha_hly": ALPHA_HLY, "q_fdr": Q_FDR,
        "ratio_thresholds": {"lo": RATIO_LO, "hi": RATIO_HI},
        "families": families,
        "a_total": a_total, "b_total": b_total, "ratio": ratio,
        "verdict": verdict,
        "method": METHOD, "disclaimer": DISCLAIMER,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        TH_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                      indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
    return payload


def _write_markdown(p: dict) -> None:
    lines = [
        f"# C4 显著性门槛对照（as_of {p['as_of']}）",
        "",
        f"> A=现行 alpha={p['alpha_current']}（t≈1.96）；"
        f"B=HLY t>{p['t_hly']}（p<{p['alpha_hly']}）；两者均叠加 BH-FDR "
        f"q<{p['q_fdr']}。",
        "",
        "## 结论",
        "",
        f"- A 下存活 **{p['a_total']}** 格，B 下存活 **{p['b_total']}** 格，"
        f"比值 **{p['ratio']}**。",
        f"- {p['verdict']}",
        "",
        "## 逐族",
        "",
        "| 族 | 总行数 | 可比 p | p 缺失 | A 原始显著 | B 原始显著 | "
        "A FDR 后 | B FDR 后 | t 中位 | t 最大 |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, f in p["families"].items():
        lines.append(f"| {name} | {f.get('n_rows_total', f['n'])} | {f['n']} | "
                     f"{f.get('n_p_missing', 0)} | {f.get('raw_sig_a')} | "
                     f"{f.get('raw_sig_b')} | {f['a_sig']} | {f['b_sig']} | "
                     f"{f.get('t_median')} | {f.get('t_max')} |")
    notes = [(n, f["note"]) for n, f in p["families"].items() if f.get("note")]
    if notes:
        lines += ["", "## 族内无可比 p 值的说明", ""]
        lines += [f"- **{n}**：{note}" for n, note in notes]
    lines += ["", "## B 门槛下失效的格（A 存活但 B 不存活）", ""]
    any_a_only = False
    for name, f in p["families"].items():
        if f["a_only"]:
            any_a_only = True
            lines.append(f"- **{name}**（{len(f['a_only'])} 个）："
                         + "、".join(f["a_only"][:20]))
    if not any_a_only:
        lines.append("无——B 门槛未淘汰任何 A 存活格。")
    lines += ["", "## B 门槛下新出现的格（理论上有，用于验证实现）", ""]
    any_b_only = False
    for name, f in p["families"].items():
        if f["b_only"]:
            any_b_only = True
            lines.append(f"- **{name}**（{len(f['b_only'])} 个）："
                         + "、".join(f["b_only"][:20]))
    if not any_b_only:
        lines.append("无——符合预期：B 是 A 的更严子集，b_only 应为空。"
                     "若非空说明 BH-FDR 实现有边界问题，需要查。")
    lines += ["", p["method"], "", p["disclaimer"], ""]
    TH_MD.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    p = run(dry_run=a.dry_run)
    print(f"[c4] A={p['a_total']} B={p['b_total']} ratio={p['ratio']}")
    print(f"[c4] {p['verdict']}")
    if not a.dry_run:
        print(f"[c4] written -> {TH_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
