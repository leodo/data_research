# -*- coding: utf-8 -*-
"""S1 成本层：交易成本后条件 edge 还剩多少（解析式，不造回测引擎）。

运行：
    python -m workbench.research.cost_layer    # 计算 + 落盘
    python -m workbench.research.cost_layer --dry-run

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 S1）：
现有条件格的 edge 是**毛收益**（未扣交易成本）。若成本吃掉大部分 edge，
则「显著」结论在可交易口径下不成立。

**为什么是解析式而不是回测引擎（预登记的设计决定）**：
先做了量级预研（runtime/s1_precheck.py，已记入 trial_log）：
  conditional.json 320 格，|edge| 中位数 **6.30pp**、均值 8.65pp；
  12 个 FDR 显著格的 |edge| 中位数 **26.25pp**。
  而 10bp 往返成本 = 0.10pp ⇒ 成本占中位 edge 的 **1.6%**。
  98.8% 的格 |edge| 已超 10bp。
⇒ 成本层对**本仓现有格**几乎不改变结论（低频长持有 h=20/60，
  一次往返摊到 20–60 日上）。故造一个完整回测引擎的边际信息量很低，
  改用解析式：edge_net = edge_gross − 成本，并给出**成本临界值**
  （成本多大时该格结论会翻转）。这个临界值才是有信息量的量——
  它回答「这个结论有多脆弱」，而不只是「扣完成本还剩多少」。

成本档位（预登记）：
  C5   = 5bp  往返（ETF  maker/low-fee）
  C10  = 10bp 往返（ETF 典型）        ← 计划建议的基准
  C20  = 20bp 往返（含冲击成本）
  C50  = 50bp 往返（小盘/低流动性）
  C100 = 100bp 往返（压力测试）

判据（预登记）：
  稳健 = 在 C100（最严档）下 edge 仍 > 0 且 > 该格 MDE 的 20%
  脆弱 = 在 C10 下 edge 已 <= 0（成本一档就吃掉）
  临界值 breakeven_bp = edge_gross_pp × 100（即成本多少 bp 时 edge 归零）

局限（披露）：解析式假设**每次信号一次往返**且成本线性扣减，
不考虑再平衡频率、不考虑持仓重叠、不含滑点非线性；
真实成本取决于交易方式（ETF/期货/个股）与流动性，本仓无成交数据，
故这是**上界敏感性分析**而非精确成本核算。
"""
from __future__ import annotations

import argparse
import json

import numpy as np

from workbench.research.cv_run import AUDIT, MATRIX, OUT_DIR

CL_JSON = OUT_DIR / "cost_layer.json"
CL_MD = OUT_DIR / "cost_layer.md"
CL_CSV = OUT_DIR / "cost_layer.csv"

# 预登记的档位（bp 往返）。
COST_BANDS_BP: tuple[int, ...] = (5, 10, 20, 50, 100)
BASELINE_BP = 10                 # 计划建议的基准档
MDE_SHARE_ROBUST = 0.20          # 稳健所需的 MDE 占比
COST_SENSITIVE_SHARE = 0.20      # 「成本敏感」所需的 |edge| 削弱幅度门槛

METHOD = (
    "读 conditional.json 的 320 个条件格（**直接读产物**，不重算检验——"
    "conditional_run 只暴露 run() 而无行加载器，且本层本就该复用既有检验结果），"
    "对每格在 5 个成本档位（5/10/20/50/100bp 往返）下计算 "
    "edge_net = edge_gross − cost_pp（cost_pp = bp/100）。"
    "另算 breakeven_bp = |edge_gross_pp| × 100（成本多少 bp 时 edge 归零）"
    "与 mde_share = |edge_net| / mde_pp。"
    "分档判稳健/脆弱。"
)
DISCLAIMER = (
    "① 解析式假设每次信号一次往返、成本线性扣减——不考虑再平衡频率、"
    "持仓重叠、滑点非线性；② 真实成本取决于交易方式（ETF/期货/个股）"
    "与流动性，本仓无成交数据，故这是**上界敏感性分析**而非精确成本核算；"
    "③ edge 是 h=20/60 的**累计**收益差（百分点），成本只扣一次往返，"
    "故对长持有格成本占比很低——这正是本层信息量有限的根源，"
    "已用「成本临界值 breakeven_bp」替代性地回答脆弱性；"
    "④ 未验证 ≠ 反向。"
)


def _classify(edge_gross: float, mde: float, nets: dict[int, float]) -> str:
    """分档判稳健/脆弱（判据见模块 docstring）。

    2026-12-12 修了两个自己写的判据 bug：
    ① 第一版用 `base <= 0` 判「吃掉」，但 edge 可以是**负向显著**
       （如 breadth_ma200 毛 −28.53pp，C10 后 −28.63pp 反而更强）
       ⇒ 一律比 |edge|，与符号无关。
    ② 第二版把「C10 削弱 |edge|」直接判为「成本敏感」，结果 201/320 格
       触发——因为 C10 只削 0.10pp，任何非零 edge 都会被削 ⇒ 无区分度。
       加削弱幅度门槛：削弱 >= 20% 才算成本敏感。
    """
    if edge_gross is None:
        return "无可比格"
    gross = abs(float(edge_gross))
    if gross <= 0.0:
        return "无可比格"
    base = nets.get(BASELINE_BP)
    if base is not None:
        if abs(base) <= 0.0 or (base * float(edge_gross)) <= 0.0:
            return "脆弱（基准档 C10 已翻转符号）"
        if (gross - abs(base)) / gross >= COST_SENSITIVE_SHARE:
            return "成本敏感（C10 削弱 >=20% |edge|）"
    strict = nets.get(max(COST_BANDS_BP))
    if (strict is not None and mde and mde > 0
            and abs(strict) / mde >= MDE_SHARE_ROBUST
            and abs(strict) > 0.0):
        return "稳健（C100 下仍 > 20% MDE）"
    return "成本不敏感（C10 削弱 <20% |edge|）"


def run(*, dry_run: bool = False) -> dict:
    # 直接读既有产物（零重算）：conditional.json 由 conditional_run 落盘。
    cj = OUT_DIR / "conditional.json"
    if not cj.exists():
        raise SystemExit(f"缺 {cj}：先跑 python -m workbench.research.conditional")
    doc = json.loads(cj.read_text(encoding="utf-8"))
    rows = doc["rows"]
    out = []
    for r in rows:
        eg = r.get("edge_pp")
        mde = float(r.get("mde_pp") or 0.0)
        if eg is None:
            continue
        nets = {bp: round(float(eg) - bp / 100.0, 4) for bp in COST_BANDS_BP}
        be = round(abs(float(eg)) * 100.0, 2)
        out.append({
            "key": r["key"], "state": r.get("state"),
            "horizon": r.get("horizon"),
            "n_signal": r.get("n_signal"),
            "edge_gross_pp": eg, "mde_pp": r.get("mde_pp"),
            "q_cond": r.get("q_cond"),
            "sig_fdr_cond": r.get("sig_fdr_cond"),
            "edge_net_pp": {str(k): v for k, v in nets.items()},
            "breakeven_bp": be,
            "mde_share_at_base": (round(abs(nets[BASELINE_BP]) / mde, 4)
                                  if mde > 0 else None),
            "verdict": _classify(float(eg), mde, nets),
        })
    counts: dict[str, int] = {}
    for r in out:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    sig = [r for r in out if r["sig_fdr_cond"]]
    sig_verdicts: dict[str, int] = {}
    for r in sig:
        sig_verdicts[r["verdict"]] = sig_verdicts.get(r["verdict"], 0) + 1
    bes = sorted(r["breakeven_bp"] for r in out)
    payload = {
        "_schema": 1,
        "as_of": str(doc.get("as_of", "")),
        "source": str(cj),
        "cost_bands_bp": list(COST_BANDS_BP), "baseline_bp": BASELINE_BP,
        "mde_share_robust": MDE_SHARE_ROBUST,
        "n_cells": len(out), "n_fdr_sig": len(sig),
        "counts": counts, "counts_fdr_sig": sig_verdicts,
        "breakeven_bp_percentiles": {
            "min": bes[0] if bes else None,
            "p25": bes[len(bes) // 4] if bes else None,
            "median": bes[len(bes) // 2] if bes else None,
            "p75": bes[(3 * len(bes)) // 4] if bes else None,
            "max": bes[-1] if bes else None,
        },
        "method": METHOD, "disclaimer": DISCLAIMER, "rows": out,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        CL_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                      indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _write_markdown(p: dict) -> None:
    bp = p["breakeven_bp_percentiles"]
    lines = [
        f"# S1 成本层（解析式，{p['n_cells']} 个条件格）",
        "",
        f"> 成本档位 {p['cost_bands_bp']} bp 往返；基准 C{p['baseline_bp']}；"
        f"稳健门槛 = C100 下仍 > {p['mde_share_robust']:.0%} MDE。",
        "",
        "## 为什么是解析式（量级预研结论）",
        "",
        "conditional.json 320 格的 |edge| 中位数 6.30pp、12 个显著格中位 "
        "26.25pp；10bp 往返 = 0.10pp ⇒ 成本占中位 edge 的 **1.6%**。"
        "故造完整回测引擎的边际信息量低，改用**成本临界值**回答脆弱性。",
        "",
        "## 分档判定",
        "",
        "| 判定 | 全部格 | 其中 FDR 显著格 |",
        "|---|---|---|",
    ]
    for k in sorted(set(p["counts"]) | set(p["counts_fdr_sig"])):
        lines.append(f"| {k} | {p['counts'].get(k, 0)} | "
                     f"{p['counts_fdr_sig'].get(k, 0)} |")
    lines += [
        "",
        "## 成本临界值 breakeven_bp（成本多少 bp 时 edge 归零）",
        "",
        "| min | p25 | 中位 | p75 | max |",
        "|---|---|---|---|---|",
        f"| {bp['min']} | {bp['p25']} | {bp['median']} | "
        f"{bp['p75']} | {bp['max']} |",
        "",
        f"共 {p['n_cells']} 格，其中 FDR 显著 {p['n_fdr_sig']} 格。",
        "",
        "## 12 个 FDR 显著格的成本敏感性",
        "",
        "| 序列 | 状态 | h | 毛 edge(pp) | " +
        " | ".join(f"C{b}(pp)" for b in p["cost_bands_bp"]) +
        " | 临界(bp) | 判定 |",
        "|---|---|---|---|" + "---|" * (len(p["cost_bands_bp"]) + 2),
    ]
    for r in sorted((x for x in p["rows"] if x["sig_fdr_cond"]),
                    key=lambda x: -abs(x["edge_gross_pp"] or 0)):
        cells = " | ".join(str(r["edge_net_pp"][str(b)])
                           for b in p["cost_bands_bp"])
        lines.append(f"| {r['key']} | {r['state']} | {r['horizon']} | "
                     f"{r['edge_gross_pp']} | {cells} | "
                     f"{r['breakeven_bp']} | {r['verdict']} |")
    lines += ["", p["method"], "", p["disclaimer"], ""]
    CL_MD.write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    with CL_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["key", "state", "horizon", "n_signal", "edge_gross_pp",
                    "mde_pp", "q_cond", "sig_fdr_cond", "breakeven_bp",
                    "mde_share_at_base", "verdict"]
                   + [f"edge_net_C{b}_pp" for b in p["cost_bands_bp"]])
        for r in p["rows"]:
            w.writerow([r["key"], r["state"], r["horizon"], r["n_signal"],
                        r["edge_gross_pp"], r["mde_pp"], r["q_cond"],
                        r["sig_fdr_cond"], r["breakeven_bp"],
                        r["mde_share_at_base"], r["verdict"]]
                       + [r["edge_net_pp"][str(b)] for b in p["cost_bands_bp"]])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    p = run(dry_run=a.dry_run)
    print(f"[s1] cells={p['n_cells']} fdr_sig={p['n_fdr_sig']} "
          f"counts={p['counts']}")
    print(f"[s1] breakeven 中位 {p['breakeven_bp_percentiles']['median']}bp")
    if not a.dry_run:
        print(f"[s1] written -> {CL_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
