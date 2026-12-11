# -*- coding: utf-8 -*-
"""W9/D1 跑批：真实数据上的「指标 × horizon → P(上涨) / edge / 衰减曲线」。

运行：
    python -m workbench.research.directional_run            # 全量扫描 + 落盘
    python -m workbench.research.directional_run --dry-run  # 只打印不落盘

输入（零网络、只读本地 data/）：
* data/factor_matrix.csv：date 索引 + {key}__pct_exp 年内分位轨 + 末列 hs300 收盘价；
* data/efficacy_audit.json：方向锚（h=60 IC 符号）与因子中文名。

端点与纪律见 workbench/research/directional.py 与
docs/design/RESEARCH_DIRECTIONAL_V2.md §4 D1。方向锚沿用仓库惯例（审计 h=60 IC
符号），故 h=60 格子含 in-sample 方向选择，短 horizon（1/3/5/10）更干净。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from workbench.paths import DATA
from workbench.research.directional import (
    DEFAULT_HORIZONS,
    DEFAULT_TAIL_Q,
    apply_directional_fdr,
    decay_curve,
    directional_scan,
    row_to_dict,
)

MATRIX = Path(DATA) / "factor_matrix.csv"
AUDIT = Path(DATA) / "efficacy_audit.json"
OUT_DIR = Path(DATA) / "research" / "directional"


def _load_directions(audit_path: Path) -> tuple[dict[str, int], dict[str, str]]:
    """从常驻审计 h=60 单因子检验取方向锚（IC 符号）与因子名。"""
    d = json.loads(audit_path.read_text(encoding="utf-8"))
    direction: dict[str, int] = {}
    names: dict[str, str] = {}
    for x in d.get("single", []):
        if int(x.get("h") or 0) != 60:
            continue
        k, ic = x.get("key"), x.get("ic")
        if not k or ic is None:
            continue
        names[k] = x.get("name") or k
        direction[k] = 1 if float(ic) > 0 else (-1 if float(ic) < 0 else 0)
    return direction, names


def _load_matrix(matrix_path: Path) -> tuple[dict[str, pd.Series], pd.Series]:
    """读因子矩阵：返回 {key: pct_exp 年内分位轨} 与 hs300 收盘价序列。"""
    df = pd.read_csv(matrix_path, parse_dates=["date"]).set_index("date").sort_index()
    close = df["hs300"].astype(float)
    close = close[close.notna() & (close > 0)]
    pct: dict[str, pd.Series] = {}
    for col in df.columns:
        if col.endswith("__pct_exp"):
            key = col[: -len("__pct_exp")]
            pct[key] = df[col].astype(float)
    return pct, close


def run(*, dry_run: bool = False, n_boot: int = 1200,
        horizons: tuple[int, ...] = DEFAULT_HORIZONS,
        tail_q: float = DEFAULT_TAIL_Q) -> dict:
    direction, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    # 只保留矩阵里有、且方向锚非零的因子。
    pct = {k: v for k, v in pct.items() if direction.get(k)}
    rows = directional_scan(pct, close, direction_map=direction, names=names,
                            horizons=horizons, tail_q=tail_q, n_boot=n_boot)
    rows_dict = [row_to_dict(r) for r in rows]
    fdr = apply_directional_fdr(rows_dict)
    payload = {
        "_schema": 1,
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "horizons": list(horizons),
        "tail_q": tail_q,
        "n_boot": n_boot,
        "direction_source": "efficacy_audit.json h=60 IC sign",
        "endpoint": "P(hs300 up over next h days | favorable pct_exp tail) vs baseline",
        "n_factors": len(pct),
        "rows": rows_dict,
        "fdr": fdr,
        "decay": decay_curve(rows),
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / "scan.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _write_markdown(payload: dict) -> None:
    fdr = payload.get("fdr") or {}
    qmap = {(r["key"], r["horizon"]): r.get("q") for r in payload.get("rows", [])}
    lines = [
        f"# 方向性扫描：指标 × horizon → P(上涨) / edge（as_of {payload['as_of']}）",
        "",
        f"> 端点：P(hs300 未来 h 日上涨 | 有利 {int(payload['tail_q']*100)}% 尾档) vs 基准；"
        f"方向锚={payload['direction_source']}；h=60 含 in-sample 方向选择。",
        f"> 样本 {payload['start']} → {payload['as_of']}，{payload['n_factors']} 因子，"
        f"horizons {payload['horizons']}。p_shift=循环平移抗自相关 p；q=BH-FDR（单因子族）。",
        "",
    ]
    if fdr:
        lines.append("## 多重检验校正（BH-FDR，单因子族）")
        lines.append("")
        lines.append(f"> 族={fdr.get('family_desc', '')}，n={fdr.get('n_tests')}，"
                     f"raw p<{fdr.get('alpha')} = {fdr.get('raw_sig')}，"
                     f"FDR 后 = {fdr.get('fdr_sig')}，q_min={fdr.get('q_min')}。")
        sig = [r for r in payload.get("rows", []) if r.get("sig_fdr")]
        if sig:
            lines.append("")
            lines.append("| 因子 | h | 方向 | edge(pp) | p_shift | q |")
            lines.append("|---|---|---|---|---|---|")
            for r in sorted(sig, key=lambda x: x.get("q") or 1.0):
                d = "多" if r["direction"] > 0 else "空"
                lines.append(f"| {r['key']} | {r['horizon']} | {d} | {r['edge_pp']:+.1f} | "
                             f"{r['p_shift']:.4f} | {r['q']:.4f} |")
        else:
            lines.append("")
            lines.append(f"**结论：BH-FDR 校正后 {fdr.get('fdr_sig')}/{fdr.get('n_tests')} 格存活"
                         f"（q_min={fdr.get('q_min')}）——单因子方向性信号经不起多重检验；"
                         f"raw 显著格 ≈ 全 null 期望。信号需在条件层与合成层寻找（D2/D3）。**")
        lines.append("")
    for key, c in payload["decay"].items():
        d = "多" if c["direction"] > 0 else "空"
        lines.append(f"## {c['name']}（{key}，方向={d}）")
        lines.append("")
        lines.append("| h | P(上涨) | edge(pp) | Wilson CI | 基准 | 尾档n | n_eff | p_shift | q |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for r in c["curve"]:
            ci = "—" if r["ci"][0] is None else f"[{r['ci'][0]:.2f},{r['ci'][1]:.2f}]"
            ps = "—" if r["p_shift"] is None else f"{r['p_shift']:.3f}"
            q = qmap.get((key, r["h"]))
            qs = "—" if q is None else f"{q:.3f}"
            lines.append(f"| {r['h']} | {r['p_up']:.3f} | {r['edge_pp']:+.1f} | {ci} | "
                         f"{r['baseline']:.3f} | {r['n_signal']} | {r['n_eff']} | {ps} | {qs} |")
        lines.append("")
    (OUT_DIR / "scan.md").write_text("\n".join(lines), encoding="utf-8")


def _write_csv(payload: dict) -> None:
    import csv
    cols = ["key", "name", "direction", "horizon", "p_up", "ci_lo", "ci_hi",
            "baseline", "edge_pp", "n_signal", "n_eff", "mde_pp", "p_shift",
            "q", "sig_fdr"]
    with (OUT_DIR / "scan.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in payload["rows"]:
            w.writerow({c: r.get(c) for c in cols})


def main() -> int:
    ap = argparse.ArgumentParser(description="W9/D1 方向性扫描")
    ap.add_argument("--dry-run", action="store_true", help="只打印不落盘")
    ap.add_argument("--n-boot", type=int, default=1200)
    ap.add_argument("--horizons", type=int, nargs="*", default=list(DEFAULT_HORIZONS))
    ap.add_argument("--tail-q", type=float, default=DEFAULT_TAIL_Q)
    a = ap.parse_args()
    payload = run(dry_run=a.dry_run, n_boot=a.n_boot,
                  horizons=tuple(a.horizons), tail_q=a.tail_q)
    print(f"[directional] factors={payload['n_factors']} horizons={payload['horizons']} "
          f"as_of={payload['as_of']} dry_run={a.dry_run}")
    fdr = payload.get("fdr") or {}
    if fdr:
        print(f"[directional] BH-FDR 单因子族: n={fdr.get('n_tests')} "
              f"raw_sig={fdr.get('raw_sig')} fdr_sig={fdr.get('fdr_sig')} "
              f"q_min={fdr.get('q_min')}")
    # 汇总：各 horizon 上 edge>0 且 p_shift<0.05 的因子数。
    from collections import defaultdict
    by_h: dict[int, list] = defaultdict(list)
    for r in payload["rows"]:
        by_h[r["horizon"]].append(r)
    for h in payload["horizons"]:
        rs = by_h.get(h, [])
        sig = [r for r in rs if r["p_shift"] is not None and r["p_shift"] < 0.05
               and r["edge_pp"] > 0]
        pos = [r for r in rs if r["edge_pp"] > 0]
        print(f"  h={h:>2}: n={len(rs):>2}  edge>0={len(pos):>2}  "
              f"edge>0且p_shift<0.05={len(sig):>2}"
              + (f"  [{', '.join(r['key'] for r in sig)}]" if sig else ""))
    if not a.dry_run:
        print(f"[directional] written -> {OUT_DIR}/scan.{{json,md,csv}}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
