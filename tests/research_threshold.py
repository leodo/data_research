# -*- coding: utf-8 -*-
"""C4 门槛对照契约测试：纯函数 + scipy 交叉验证 + 产物对账，零网络。

运行：python -m tests.research_threshold
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite
from workbench.research import threshold_compare as T

ROOT = Path(__file__).resolve().parents[1]


def _check_ptp(s: Suite) -> None:
    s.section("1/5 p→t 反解（对 scipy 交叉验证）")
    from scipy.stats import norm
    cases = [0.5, 0.2, 0.05, 0.01, 0.0027, 1e-4, 1e-8, 1e-20, 1e-50, 1e-100]
    worst = 0.0
    for p in cases:
        mine, ref = T._p_to_t(p), float(norm.isf(p / 2.0))
        worst = max(worst, abs(mine - ref))
    s.check("与 scipy norm.isf 一致到 1e-12", worst < 1e-12, f"worst={worst:.3e}")
    s.check("p=0.0027 对应 t≈3.0（ALPHA_HLY 是四舍五入常量，故非精确 3.0）",
            abs(T._p_to_t(0.0027) - 3.0) < 1e-4, str(T._p_to_t(0.0027)))
    s.check("用精确 alpha 时 t 精确为 3.0",
            abs(T._p_to_t(2.0 * (1.0 - 0.9986501019683699)) - 3.0) < 1e-9,
            str(T._p_to_t(2.0 * (1.0 - 0.9986501019683699))))
    s.check("p=0.05 对应 t≈1.96", abs(T._p_to_t(0.05) - 1.96) < 1e-3,
            str(T._p_to_t(0.05)))
    s.check("极小 p 仍保精度（不走 1-p 通道）",
            T._p_to_t(1e-300) is not None and T._p_to_t(1e-300) > 30,
            str(T._p_to_t(1e-300)))
    s.check("边界：None/0/负/>1 返回 None",
            all(T._p_to_t(x) is None for x in (None, 0.0, -1.0, 1.5)))
    s.check("边界：p=1 → t=0", T._p_to_t(1.0) == 0.0)
    s.check("单调：p 越小 t 越大",
            T._p_to_t(0.2) < T._p_to_t(0.05) < T._p_to_t(0.0027))


def _check_bh_fdr(s: Suite) -> None:
    s.section("2/5 BH-FDR 实现")
    s.check("全不显著→全不通过",
            not any(T._bh_fdr([0.9, 0.8, 0.7], 0.05)))
    s.check("全极显著→全通过",
            all(T._bh_fdr([1e-9, 2e-9, 3e-9], 0.05)))
    s.check("空输入→空结果", T._bh_fdr([], 0.05) == [])
    # BH 单调性：把某个 p 调小不应让原本通过的变得不通过。
    ps = [0.001, 0.002, 0.03, 0.4, 0.6]
    a = T._bh_fdr(ps, 0.05)
    smaller = [0.0005] + ps[1:]
    b = T._bh_fdr(smaller, 0.05)
    s.check("BH 单调：减小 p 不减少通过数", sum(b) >= sum(a),
            f"{sum(a)} → {sum(b)}")
    s.check("更严 alpha 不增加通过数",
            sum(T._bh_fdr(ps, 0.001)) <= sum(a))
    s.check("alpha=0 时全不通过", not any(T._bh_fdr(ps, 0.0)))


def _check_constants(s: Suite) -> None:
    s.section("3/5 预登记常量与披露")
    s.check("现行 alpha=0.05", T.ALPHA_CURRENT == 0.05)
    s.check("HLY t=3.0 且 alpha=0.0027", (T.T_HLY, T.ALPHA_HLY) == (3.0, 0.0027))
    s.check("alpha_hly ≈ 2*(1-Phi(3))",
            abs(T.ALPHA_HLY - 0.0026997960632008416) < 1e-6, str(T.ALPHA_HLY))
    s.check("比值判据 0.5/0.8", (T.RATIO_LO, T.RATIO_HI) == (0.5, 0.8))
    s.check("披露只报告不改判定", "只报告、不改判定" in T.DISCLAIMER)
    s.check("披露类比而非严格对应", "类比而非严格对应" in T.DISCLAIMER)
    s.check("五态审计源是 odds_audit.json 而非 efficacy_audit.json",
            T.ODDS_AUDIT.name == "odds_audit.json", str(T.ODDS_AUDIT))


def _check_artifact(s: Suite) -> None:
    s.section("4/5 产物结构与内部一致性")
    p = ROOT / "data" / "research" / "directional" / "threshold_compare.json"
    if not p.exists():
        print("  SKIP  无 threshold_compare.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    for k in ("as_of", "alpha_current", "t_hly", "alpha_hly", "q_fdr",
              "ratio_thresholds", "families", "a_total", "b_total", "ratio",
              "verdict", "method", "disclaimer"):
        s.check(f"产物含 {k}", k in obj)
    fams = obj["families"]
    s.check("至少含 conditional 族", "conditional" in fams)
    s.check("a_total/b_total 与逐族合计一致",
            obj["a_total"] == sum(f["a_sig"] for f in fams.values())
            and obj["b_total"] == sum(f["b_sig"] for f in fams.values()),
            f'{obj["a_total"]} {obj["b_total"]}')
    s.check("b_total <= a_total（B 是 A 的更严门槛）",
            obj["b_total"] <= obj["a_total"],
            f'{obj["b_total"]} > {obj["a_total"]}')
    s.check("ratio 计算正确",
            obj["ratio"] == (round(obj["b_total"] / obj["a_total"], 3)
                             if obj["a_total"] else None),
            str(obj["ratio"]))
    s.check("b_only 应为空（B⊂A）",
            all(not f["b_only"] for f in fams.values()),
            str({n: f["b_only"] for n, f in fams.items() if f["b_only"]}))
    s.check("逐族 a_only ⊆ a_sig 数量",
            all(len(f["a_only"]) <= f["a_sig"] for f in fams.values()))
    s.check("逐族 raw_sig >= fdr_sig（A 与 B 各自）",
            all(f.get("raw_sig_a", 0) >= f["a_sig"]
                and f.get("raw_sig_b", 0) >= f["b_sig"] for f in fams.values()))
    s.check("verdict 与 ratio 判据一致",
            _verdict_matches(obj), obj["verdict"][:80])
    # 与 C1 交叉：B 门槛下失效的格应也是 C1 里的非稳健格。
    rob = ROOT / "data" / "research" / "directional" / "robustness.json"
    if rob.exists():
        rc = json.loads(rob.read_text(encoding="utf-8"))
        a_only_keys = {x for f in fams.values() for x in f["a_only"]}
        if a_only_keys:
            nonrobust = {(f"{c['key']}|h{c['horizon']}") for c in rc["cells"]
                         if c["verdict"] != "稳健"}
            s.check("C4 淘汰格与 C1 非稳健格有交集（两法互证）",
                    bool(a_only_keys & nonrobust),
                    f"c4_only={sorted(a_only_keys)} "
                    f"c1_nonrobust_sample={sorted(nonrobust)[:3]}")


def _verdict_matches(obj: dict) -> bool:
    r = obj["ratio"]
    lo, hi = obj["ratio_thresholds"]["lo"], obj["ratio_thresholds"]["hi"]
    v = obj["verdict"]
    if r is None:
        return "无意义" in v
    if r < lo:
        return "过半" in v
    if r < hi:
        return "中度敏感" in v
    return "不敏感" in v


def _check_no_catalog_change(s: Suite) -> None:
    s.section("5/5 只报告不改判定（不变量）")
    src = (ROOT / "workbench" / "research" / "threshold_compare.py").read_text(
        encoding="utf-8")
    s.check("不 import verdict（不改 Criteria）",
            "from workbench.research.verdict" not in src
            and "Criteria(" not in src)
    # 要排除的是「披露文本常量」：DISCLAIMER/METHOD/OOF_NOTE 这类模块级
    # 字符串赋值本身就是给人看的说明，不是写入动作。用 AST 区分：
    # 只检查出现在**赋值目标之外的表达式**里的相关字符串。
    import ast
    tree = ast.parse(src)
    text_consts = set()
    # 全部 docstring（模块/函数/类/方法）——ast.get_docstring 覆盖所有情形。
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            d = ast.get_docstring(node, clean=False)
            if d is not None:
                # 定位该 docstring 节点本体加入白名单。
                for stmt in getattr(node, "body", []) or []:
                    if (isinstance(stmt, ast.Expr)
                            and isinstance(stmt.value, ast.Constant)
                            and stmt.value.value == d):
                        text_consts.add(id(stmt.value))
    # 披露文本常量赋值。
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id in
                ("METHOD", "DISCLAIMER", "OOF_NOTE") for t in node.targets):
            text_consts.add(id(node.value))
    offenders = [n for n in ast.walk(tree)
                 if isinstance(n, ast.Constant) and isinstance(n.value, str)
                 and id(n) not in text_consts
                 and ("catalog" in n.value or "SeriesSpec" in n.value)]
    s.check("披露文本常量之外不写 catalog/SeriesSpec", not offenders,
            str([o.value[:60] for o in offenders][:3]))
    s.check("METHOD/DISCLAIMER 常量确实存在（有披露可查）",
            bool(T.METHOD) and bool(T.DISCLAIMER))
    s.check("披露文本明确说明沿用不自动翻 catalog 不变量",
            "不自动翻 catalog" in T.DISCLAIMER)
    s.check("产物只落 OUT_DIR", "OUT_DIR" in src)
    s.check("零网络", "requests" not in src and "urlopen" not in src)


def main() -> int:
    s = Suite("research threshold")
    _check_ptp(s)
    _check_bh_fdr(s)
    _check_constants(s)
    _check_artifact(s)
    _check_no_catalog_change(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
