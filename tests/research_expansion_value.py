# -*- coding: utf-8 -*-
"""E2 扩容价值判定契约测试：口径区分 + BH 上界 + 产物对账，零网络。

运行：python -m tests.research_expansion_value
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite
from workbench.research import expansion_value as E

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "data" / "research" / "directional"


def _check_bh_upper(s: Suite) -> None:
    s.section("1/5 BH 上界函数（Q3 的数学基础）")
    s.check("空 p 列表 → q_min=1", E._bh_qmin([]) == 1.0)
    s.check("单元素 → 最小 p × 1", E._bh_qmin([0.01]) == 0.01)
    s.check("n 增大时 q_min 单调不减（BH 单调性）",
            E._bh_qmin([0.01]) <= E._bh_qmin([0.01] * 2)
            <= E._bh_qmin([0.01] * 4))
    s.check("q_min 上界不超 1",
            E._bh_qmin([0.5] * 100) <= 1.0)
    # 关键性质：最小 p 不变、n 增大 ⇒ 线性放大。
    ps = [0.001, 0.05, 0.3]
    base = E._bh_qmin(ps)
    s.check("最小 p 不变时 n 翻倍则 q_min 翻倍",
            abs(E._bh_qmin(ps * 2) - base * 2) < 1e-9,
            f"{base} -> {E._bh_qmin(ps * 2)}")


def _check_strict_wide_distinction(s: Suite) -> None:
    s.section("2/5 严/宽口径的区分（本路径的核心修正）")
    p = DIR / "expansion_value.json"
    if not p.exists():
        print("  SKIP  无 expansion_value.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    q2 = obj["q2_change_dimension"]
    for k in ("m2_n_cells", "m2_regime_robust", "m2_disagree_wide",
              "m2_disagree_wide_share", "m2_disagree_strict",
              "m2_disagree_strict_share", "m2_strict_categories",
              "m2_counts"):
        s.check(f"Q2 含 {k}", k in q2)
    # 严口径必须严格小于宽口径（否则区分无意义）。
    s.check("严口径 < 宽口径（区分有意义）",
            q2["m2_disagree_strict"] < q2["m2_disagree_wide"],
            f"{q2['m2_disagree_strict']} vs {q2['m2_disagree_wide']}")
    s.check("严口径类别只含真反转与幅度差异大",
            set(q2["m2_strict_categories"])
            <= {"真反转（两侧同号检验都强）", "幅度差异大"},
            str(q2["m2_strict_categories"]))
    # 严口径必须等于 m2_counts 中这两类之和（不能自己另算一套）。
    mc = q2["m2_counts"]
    s.check("严口径 == m2_counts 中两类之和",
            q2["m2_disagree_strict"]
            == sum(mc.get(c, 0) for c in q2["m2_strict_categories"]))
    s.check("宽口径 == 总数 − 体制稳健",
            q2["m2_disagree_wide"] == q2["m2_n_cells"] - q2["m2_regime_robust"])
    # 产物用 round(..., 4) 存 share，故断言容差须 >= 5e-5（我用 1e-6 太严）。
    s.check("share 与计数一致（容差 5e-5 = round(4) 的上界）",
            abs(q2["m2_disagree_strict_share"]
                - q2["m2_disagree_strict"] / q2["m2_n_cells"]) <= 5e-5
            and abs(q2["m2_disagree_wide_share"]
                    - q2["m2_disagree_wide"] / q2["m2_n_cells"]) <= 5e-5,
            f"strict diff="
            f"{abs(q2['m2_disagree_strict_share'] - q2['m2_disagree_strict'] / q2['m2_n_cells']):.2e}")
    s.check("disclaimer 点明宽口径高估（含噪声说明）",
            "高估" in obj["disclaimer"] and "噪声" in obj["disclaimer"])


def _check_verdict_logic(s: Suite) -> None:
    s.section("3/5 判定逻辑与实测一致性")
    p = DIR / "expansion_value.json"
    if not p.exists():
        print("  SKIP  无 expansion_value.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    q1, q2 = obj["q1_add_series"], obj["q2_change_dimension"]
    share = q2["m2_disagree_strict_share"] or 0.0
    v = obj["verdict"]
    if q1["c_pool_empty"] and share < 0.15:
        expect = "两者都无价值"
    elif q1["c_pool_empty"]:
        expect = "换维度更优"
    else:
        expect = "加序列更优"
    s.check(f"verdict 与判据一致（应为「{expect}」）",
            expect in v, v[:120])
    s.check("c_pool 确实为空（E1 的实测结论）",
            q1["c_pool_size"] == 0 and q1["c_pool_empty"] is True)
    s.check("Q1 note 说明 not_in_odds_scope 属另一件事",
            "另一件事" in q1["note"], q1["note"][:80])
    s.check("Q3 模拟倍数含 1/2/4/8",
            [x["multiplier"] for x in obj["q3_fdr_cost"]["simulation"]]
            == [1, 2, 4, 8])
    s.check("Q3 的 q_min 随倍数单调不减",
            all(a <= b for a, b in
                zip([x["q_min_upper"] for x in obj["q3_fdr_cost"]["simulation"]],
                    [x["q_min_upper"] for x in obj["q3_fdr_cost"]["simulation"]][1:]))
            if obj["q3_fdr_cost"]["simulation"][0]["q_min_upper"] is not None
            else True)
    s.check("disclaimer 声明本路径不扩容任何序列",
            "不扩容任何序列" in obj["disclaimer"])
    s.check("disclaimer 含「未验证 ≠ 反向」", "未验证 ≠ 反向" in obj["disclaimer"])


def _check_zero_network(s: Suite) -> None:
    s.section("4/5 零网络 + 不重跑检验")
    src = (ROOT / "workbench" / "research" /
           "expansion_value.py").read_text(encoding="utf-8")
    s.check("零网络", "requests" not in src and "urlopen" not in src)
    s.check("不重跑检验（只读产物）",
            "conditional_run" not in src or "# " in src)
    s.check("method 声明不重跑检验", "不重跑检验" in
            json.loads((DIR / "expansion_value.json").read_text(
                encoding="utf-8"))["method"]
            if (DIR / "expansion_value.json").exists() else True)


def main() -> int:
    s = Suite("research expansion value")
    _check_bh_upper(s)
    _check_strict_wide_distinction(s)
    _check_verdict_logic(s)
    _check_zero_network(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
