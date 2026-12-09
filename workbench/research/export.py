# -*- coding: utf-8 -*-
"""研究层 -> 策略层的信号导出：只导出 PIT 分位与示例阈值位置，不算 PnL。

设计边界（docs/RESEARCH_ENGINE_DESIGN.md §15 策略层）：
* 研究层不决定仓位/成本/执行；`positions.csv` 只是把"sign × 70/30 阈值"
  写成 -1/0/+1 的**示例**，用于对接 backtest-tool，不是已验证策略。
* 不能拿策略 PnL 反挑指标；指标判定仍以 odds_audit 的五态为准。
* 每个 key 用其 hypothesis 声明的 transform（主 spec=`pct_exp`，alt=`pct_r250`），
  同一 key 的多个 horizon 必须同向同口径，否则拒绝导出单列信号。
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import experiment as X, registry as R, universe
from workbench.research.panel import Panel


def _key_plan(spec: X.ExperimentSpec) -> dict[str, tuple[int, str]]:
    """key -> (方向, 变换)。同一序列的多个 horizon 必须同向同口径，否则不能压成一列信号。"""
    plan: dict[str, tuple[int, str]] = {}
    for h in spec.hypotheses:
        prev = plan.get(h.key)
        if prev is not None and prev != (h.sign, h.transform):
            raise SystemExit(f"{h.key}: spec 内 sign/transform 不一致（{prev} vs "
                             f"{(h.sign, h.transform)}），无法导出单列信号")
        plan[h.key] = (h.sign, h.transform)
    return plan


def build_frames(spec: X.ExperimentSpec) -> tuple[pd.DataFrame, pd.DataFrame]:
    plan = _key_plan(spec)
    panel = Panel.load(spec.series, as_of=spec.as_of)
    if panel.missing:
        raise SystemExit(f"缺少序列：{list(panel.missing)}")
    hs = universe.load_benchmark(spec.benchmark, as_of=spec.as_of)
    if hs.empty:
        raise SystemExit(f"缺少基准：{spec.benchmark}")
    panel = panel.align(pd.DatetimeIndex(hs.index))
    pct_cols: dict[str, pd.Series] = {}
    for tf in sorted({tf for _, tf in plan.values()}):
        pct = panel.transform(tf)
        for key, (_sg, ktf) in plan.items():
            if ktf != tf:
                continue
            if key not in pct.columns:
                raise SystemExit(f"transform={tf} 无法生成 {key}")
            pct_cols[key] = pct[key]
    rows, pos = [], []
    for key, (sg, _tf) in plan.items():
        spec_key = R.BY_KEY.get(key)
        group = spec_key.group if spec_key else "?"
        s = pct_cols[key].dropna()
        sg = int(sg)
        for d, v in s.items():
            fv = float(v)
            rows.append({"date": d.date().isoformat(), "key": key, "group": group,
                         "pct": round(fv, 2), "sign": sg})
            p = sg if fv >= 70 else (-sg if fv <= 30 else 0)
            pos.append({"date": d.date().isoformat(), "key": key, "position": int(p)})
    return (pd.DataFrame(rows, columns=["date", "key", "group", "pct", "sign"]),
            pd.DataFrame(pos, columns=["date", "key", "position"]))


def export(spec: X.ExperimentSpec, out="data/signal_panel.csv",
           positions_out: str | None = None) -> dict:
    sig, pos = build_frames(spec)
    out_path = Path(out)
    core.atomic_write_text(out_path, sig.to_csv(index=False))
    res = {"signal": str(out_path), "rows": int(len(sig))}
    if positions_out:
        p = Path(positions_out)
        core.atomic_write_text(p, pos.to_csv(index=False))
        res["positions"] = str(p)
        res["position_rows"] = int(len(pos))
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="导出研究信号（不产生 PnL）")
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", default=str(Path(DATA) / "signal_panel.csv"))
    ap.add_argument("--positions", default="")
    args = ap.parse_args(argv)
    spec = X.ExperimentSpec.from_json(args.spec)
    res = export(spec, out=args.out, positions_out=args.positions or None)
    print(f"signal rows={res['rows']} -> {res['signal']}")
    if res.get("positions"):
        print(f"positions rows={res['position_rows']} -> {res['positions']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
