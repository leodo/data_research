# -*- coding: utf-8 -*-
"""S1 成本层契约测试：判据函数 + 自造 bug 的回归锁定 + 产物对账，零网络。

运行：python -m tests.research_cost_layer
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from tests._harness import Suite
from workbench.research import cost_layer as C

ROOT = Path(__file__).resolve().parents[1]


def _check_classify(s: Suite) -> None:
    s.section("1/5 判据函数（含两个已修 bug 的回归锁定）")
    # bug① 回归锁定：负向显著格不得被判「吃掉」。
    # breadth_ma200 毛 −28.53pp，C10 后 −28.63pp（更强），旧版会判脆弱。
    nets_neg = {bp: round(-28.53 - bp / 100.0, 4) for bp in C.COST_BANDS_BP}
    v = C._classify(-28.53, 50.0, nets_neg)
    s.check("负向显著格不因 base<=0 被判脆弱（bug① 回归）",
            not v.startswith("脆弱"), v)
    s.check("负向显著格在 C100 下仍 > 20% MDE → 稳健",
            v.startswith("稳健"), v)
    # bug② 回归锁定：C10 只削 0.10pp 时不得判「成本敏感」。
    nets_small = {bp: round(20.0 - bp / 100.0, 4) for bp in C.COST_BANDS_BP}
    v2 = C._classify(20.0, 5.0, nets_small)
    s.check("削削弱化 <20% 不判成本敏感（bug② 回归）",
            "成本敏感" not in v2, v2)
    # 真脆弱：毛 edge 0.05pp，C10 后 −0.05（翻转符号）。
    nets_flip = {bp: round(0.05 - bp / 100.0, 4) for bp in C.COST_BANDS_BP}
    s.check("毛 0.05pp 在 C10 下翻转符号 → 脆弱",
            C._classify(0.05, 8.0, nets_flip).startswith("脆弱"))
    # 真成本敏感：毛 0.40pp，C10 削 25%。
    # 注意两个边界坑（2026-12-12 实测踩到）：
    #   ① 毛 0.50pp 时 C10 削的恰是 20.00%，浮点比较卡在 >= 边界上不稳，
    #      故用 0.40pp（削 25%）留足余量；
    #   ② MDE 取 0.10pp 会让 C100 的 |net|/mde = 5.0 触发「稳健」，
    #      掩盖成本敏感——MDE 须与 gross 同量级（用 3.0）。
    nets_sens = {bp: round(0.40 - bp / 100.0, 4) for bp in C.COST_BANDS_BP}
    v3 = C._classify(0.40, 3.0, nets_sens)
    s.check("毛 0.40pp 被 C10 削 25% → 成本敏感",
            v3.startswith("成本敏感"), v3)
    s.check("edge=0 → 无可比格", C._classify(0.0, 5.0, nets_flip) == "无可比格")
    s.check("edge=None → 无可比格", C._classify(None, 5.0, nets_flip) == "无可比格")


def _check_cost_math(s: Suite) -> None:
    s.section("2/5 成本数学（bp ↔ pp 换算与临界值）")
    # 10bp = 0.10pp。
    s.check("COST_BANDS_BP 含基准档", C.BASELINE_BP in C.COST_BANDS_BP)
    s.check("档位单调递增",
            all(a < b for a, b in zip(C.COST_BANDS_BP, C.COST_BANDS_BP[1:])))
    s.check("基准档是 10bp（计划建议值）", C.BASELINE_BP == 10)
    s.check("成本敏感门槛 20%", C.COST_SENSITIVE_SHARE == 0.20)
    s.check("稳健 MDE 门槛 20%", C.MDE_SHARE_ROBUST == 0.20)


def _check_artifact(s: Suite) -> None:
    s.section("3/5 产物结构与内部一致性")
    p = ROOT / "data" / "research" / "directional" / "cost_layer.json"
    if not p.exists():
        print("  SKIP  无 cost_layer.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    for k in ("as_of", "source", "cost_bands_bp", "baseline_bp",
              "mde_share_robust", "n_cells", "n_fdr_sig", "counts",
              "counts_fdr_sig", "breakeven_bp_percentiles", "method",
              "disclaimer", "rows"):
        s.check(f"产物含 {k}", k in obj)
    rows = obj["rows"]
    s.check("rows 数 = n_cells", len(rows) == obj["n_cells"],
            f"{len(rows)} vs {obj['n_cells']}")
    s.check("counts 合计 = n_cells", sum(obj["counts"].values()) == obj["n_cells"])
    s.check("counts 与 rows 逐类一致",
            all(obj["counts"].get(v, 0) ==
                sum(1 for r in rows if r["verdict"] == v)
                for v in obj["counts"]))
    s.check("counts_fdr_sig 合计 = n_fdr_sig",
            sum(obj["counts_fdr_sig"].values()) == obj["n_fdr_sig"])
    s.check("n_fdr_sig 与 rows 中显著数一致",
            obj["n_fdr_sig"] == sum(1 for r in rows if r["sig_fdr_cond"]))
    # 成本数学逐行复核：edge_net = edge_gross − bp/100。
    bad = []
    for r in rows:
        eg = float(r["edge_gross_pp"])
        for b in obj["cost_bands_bp"]:
            exp = round(eg - b / 100.0, 4)
            got = r["edge_net_pp"][str(b)]
            if abs(exp - got) > 1e-6:
                bad.append((r["key"], b, exp, got))
    s.check("每格每档 edge_net = edge_gross − bp/100（逐行复核）",
            not bad, str(bad[:3]))
    # breakeven_bp = |edge_gross| × 100。
    s.check("breakeven_bp = |edge_gross_pp| × 100（逐行复核）",
            all(abs(r["breakeven_bp"] - abs(float(r["edge_gross_pp"])) * 100.0)
                <= 0.02 for r in rows))
    # 分位单调。
    q = obj["breakeven_bp_percentiles"]
    s.check("breakeven 分位单调（min<=p25<=median<=p75<=max）",
            q["min"] <= q["p25"] <= q["median"] <= q["p75"] <= q["max"],
            str(q))
    s.check("disclaimer 点明是上界敏感性分析", "上界敏感性分析" in obj["disclaimer"])
    s.check("disclaimer 含「未验证 ≠ 反向」", "未验证 ≠ 反向" in obj["disclaimer"])


def _check_design_disclosure(s: Suite) -> None:
    s.section("4/5 设计决定披露（为什么是解析式）")
    _pj = ROOT / "data" / "research" / "directional" / "cost_layer.json"
    if not _pj.exists():
        print("  SKIP  无 cost_layer.json（CI 正常），设计披露产物检查跳过")
        return
    obj = json.loads(_pj.read_text(encoding="utf-8"))
    s.check("method 说明直接读产物不重算检验", "直接读产物" in obj["method"])
    src = (ROOT / "workbench" / "research" / "cost_layer.py").read_text(
        encoding="utf-8")
    s.check("docstring 披露量级预研数字（中位 6.30pp）",
            "6.30" in src)
    s.check("docstring 披露两个已修 bug", src.count("bug") >= 2
            or ("①" in src and "②" in src))
    s.check("零网络", "requests" not in src and "urlopen" not in src)


def _check_csv(s: Suite) -> None:
    s.section("5/5 CSV 一致")
    pj = ROOT / "data" / "research" / "directional" / "cost_layer.json"
    pc = ROOT / "data" / "research" / "directional" / "cost_layer.csv"
    if not (pj.exists() and pc.exists()):
        print("  SKIP  无 cost_layer.csv（CI 正常）")
        return
    obj = json.loads(pj.read_text(encoding="utf-8"))
    with pc.open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    s.check("CSV 行数 = JSON rows 数", len(rows) == len(obj["rows"]),
            f"{len(rows)} vs {len(obj['rows'])}")
    key = lambda r: (str(r["key"]), str(r["state"]), str(r["horizon"]))  # noqa: E731
    cr, cj = sorted(rows, key=key), sorted(obj["rows"], key=key)
    s.check("CSV 与 JSON 逐格 verdict 一致",
            all(a["verdict"] == b["verdict"] for a, b in zip(cr, cj)))
    s.check("CSV 含全部成本档列",
            bool(rows) and all(f"edge_net_C{b}_pp" in rows[0]
                               for b in obj["cost_bands_bp"]))


def main() -> int:
    s = Suite("research cost layer")
    _check_classify(s)
    _check_cost_math(s)
    _check_artifact(s)
    _check_design_disclosure(s)
    _check_csv(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
