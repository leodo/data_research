# -*- coding: utf-8 -*-
"""S2 组合层检验契约测试：判据 + 产物对账 + 与 S1/M3 的一致性，零网络。

运行：python -m tests.research_portfolio_layer
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from tests._harness import Suite
from workbench.research import portfolio_layer as P

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / "data" / "research" / "directional"


def _check_constants(s: Suite) -> None:
    s.section("1/5 预登记常量")
    s.check("增益门槛 50bp = 0.50pp", P.GAIN_THRESHOLD_PP == 0.50)
    s.check("伪问题门槛 1.00pp", P.PSEUDO_QUESTION_PP == 1.00)
    s.check("成本标尺取自 S1 实测（644bp）",
            P.COST_BREAKEVEN_MEDIAN_BP == 644.0)
    s.check("门槛关系：增益门槛 < 伪问题门槛 < 成本标尺",
            P.GAIN_THRESHOLD_PP < P.PSEUDO_QUESTION_PP
            < P.COST_BREAKEVEN_MEDIAN_BP / 100.0)


def _check_abs_edge(s: Suite) -> None:
    s.section("2/5 纯函数 _abs_edge（负向 edge 取绝对值）")
    s.check("正 edge 取本身", P._abs_edge({"edge_pp": 10.0}) == 10.0)
    s.check("负 edge 取绝对值（关键：负向显著也要比量级）",
            P._abs_edge({"edge_pp": -24.11}) == 24.11)
    s.check("缺 edge → None", P._abs_edge({}) is None)
    s.check("edge 为 None → None", P._abs_edge({"edge_pp": None}) is None)


def _check_artifact(s: Suite) -> None:
    s.section("3/5 产物结构与内部一致性")
    pj = DIR / "portfolio_layer.json"
    if not pj.exists():
        print("  SKIP  无 portfolio_layer.json（CI 正常）")
        return
    obj = json.loads(pj.read_text(encoding="utf-8"))
    for k in ("as_of", "gain_threshold_pp", "pseudo_question_pp",
              "cost_breakeven_median_bp", "n_cells", "n_joint_wins",
              "n_comparable", "verdict", "method", "disclaimer", "rows"):
        s.check(f"产物含 {k}", k in obj)
    rows = obj["rows"]
    s.check("rows 数 = n_cells", len(rows) == obj["n_cells"])
    s.check("n_comparable 与 joint_gain 非 None 的行数一致",
            obj["n_comparable"] == sum(
                1 for r in rows if r["joint_gain_pp"] is not None))
    s.check("n_joint_wins 与 joint_wins 计数一致",
            obj["n_joint_wins"] == sum(1 for r in rows if r["joint_wins"]))
    # 逐行复核增益算术。
    bad = []
    for r in rows:
        if r["joint_gain_pp"] is None:
            continue
        ec, es = r["edge_composite_pp"], r["edge_best_single_pp"]
        if ec is None or es is None:
            continue
        if abs((abs(float(ec)) - abs(float(es))) - r["joint_gain_pp"]) > 1e-6:
            bad.append((r["horizon"], r["composite"], r["joint_gain_pp"]))
    s.check("joint_gain = |edge_composite| − |edge_best_single|（逐行复核）",
            not bad, str(bad[:3]))
    # 增益分类与标尺一致。
    s.check("gain_vs_cost_scale 与增益符号/标尺一致",
            all(
                (r["gain_vs_cost_scale"] is None)
                or (r["joint_gain_pp"] is not None
                    and (
                        (r["joint_gain_pp"] > P.COST_BREAKEVEN_MEDIAN_BP / 100.0
                         and r["gain_vs_cost_scale"].startswith("增益 >"))
                        or (0.0 <= r["joint_gain_pp"]
                            <= P.COST_BREAKEVEN_MEDIAN_BP / 100.0
                            and r["gain_vs_cost_scale"] == "增益 < 成本标尺")
                        or (r["joint_gain_pp"] < 0.0
                            and r["gain_vs_cost_scale"] == "联合不如单信号")
                    ))
                for r in rows),
            str([(r["joint_gain_pp"], r["gain_vs_cost_scale"])
                 for r in rows[:3]]))
    s.check("verdict 与实际胜负一致",
            (obj["n_joint_wins"] == 0) == obj["verdict"].startswith("**联合不胜出**")
            or obj["n_joint_wins"] > 0)
    s.check("disclaimer 披露样本不同源", "不是同一样本上的严格对照" in obj["disclaimer"])
    s.check("disclaimer 含「未验证 ≠ 反向」", "未验证 ≠ 反向" in obj["disclaimer"])
    s.check("disclaimer 点明伪问题风险", "伪问题" in obj["disclaimer"])


def _check_cross_path_consistency(s: Suite) -> None:
    s.section("4/5 与 S1/M3 的跨路径一致性")
    pj, sj = DIR / "portfolio_layer.json", DIR / "cost_layer.json"
    mj = DIR / "weight_compare.json"
    if not (pj.exists() and sj.exists() and mj.exists()):
        print("  SKIP  缺产物（CI 正常）")
        return
    pl = json.loads(pj.read_text(encoding="utf-8"))
    cl = json.loads(sj.read_text(encoding="utf-8"))
    wc = json.loads(mj.read_text(encoding="utf-8"))
    # S2 的成本标尺必须真的等于 S1 实测的 breakeven 中位（不能硬写错）。
    s.check("S2 的成本标尺 == S1 实测 breakeven 中位",
            P.COST_BREAKEVEN_MEDIAN_BP
            == float(cl["breakeven_bp_percentiles"]["median"]),
            f"{P.COST_BREAKEVEN_MEDIAN_BP} vs "
            f"{cl['breakeven_bp_percentiles']['median']}")
    # S2 的「联合不胜出」结论应与 M3 的「拟合权重大半是样本内自证」同向：
    # 两者都指向「合成不优于单/简单方案」。
    s.check("S2 verdict 与 M3 的样本内自证结论同向（都非「合成大胜」）",
            pl["n_joint_wins"] == 0
            or wc["n_advantage_survives"] < len(wc["horizons"]),
            f"S2 wins={pl['n_joint_wins']} M3 survives="
            f"{wc['n_advantage_survives']}/{len(wc['horizons'])}")
    # S1 已证成本不敏感 ⇒ S2 不重做成本核算，只比量级。
    s.check("S2 method 声明不重做成本核算（依赖 S1）",
            "不重做成本核算" in pl["method"])


def _check_csv(s: Suite) -> None:
    s.section("5/5 CSV 一致")
    pj, pc = DIR / "portfolio_layer.json", DIR / "portfolio_layer.csv"
    if not (pj.exists() and pc.exists()):
        print("  SKIP  无 portfolio_layer.csv（CI 正常）")
        return
    obj = json.loads(pj.read_text(encoding="utf-8"))
    with pc.open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    s.check("CSV 行数 = JSON rows 数", len(rows) == len(obj["rows"]))
    key = lambda r: (str(r["horizon"]), str(r["composite"]))  # noqa: E731
    cr, cj = sorted(rows, key=key), sorted(obj["rows"], key=key)
    s.check("CSV 与 JSON 逐格 joint_gain 一致",
            all(abs(float(a["joint_gain_pp"]) - float(b["joint_gain_pp"])) < 1e-9
                for a, b in zip(cr, cj)
                if a["joint_gain_pp"] and b["joint_gain_pp"] is not None))


def main() -> int:
    s = Suite("research portfolio layer")
    _check_constants(s)
    _check_abs_edge(s)
    _check_artifact(s)
    _check_cross_path_consistency(s)
    _check_csv(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
