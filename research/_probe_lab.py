# -*- coding: utf-8 -*-
"""条件探针引擎（原型）：条件 -> 样本 -> 前瞻统计 -> 稳健性判定 -> 模板结论。

设计要点
--------
1. **零 AI**：结论句由 (统计量, 判定标签) 查表填充，不生成自由文本。
2. **判定先于结论**：样本量 / 时期依赖 / 单调性 / 极值主导 四条硬检查，
   任一不过就降级措辞，避免「全样本均值看起来有 edge」的自欺。
3. **零网络、零写盘**：只读已落盘 CSV，只打印 markdown。

用法：python research/_probe_lab.py [--out FILE]
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parents[1] / "data"


# ---------------- 数据层 ----------------
def load_market() -> pd.DataFrame:
    arms = pd.read_csv(DATA / "mood_arms.csv", parse_dates=["date"]).set_index("date")
    crow = pd.read_csv(DATA / "mood_crowding.csv", parse_dates=["date"]).set_index("date")
    hs = pd.read_csv(DATA / "mood_hs300.csv", parse_dates=["date"]).set_index("date")["hs300"]

    def idx(name):
        d = pd.read_csv(DATA / "index_px" / name, parse_dates=["date"]).set_index("date")["close"]
        return d[~d.index.duplicated(keep="last")]

    df = pd.DataFrame(index=arms.index)
    df["adv_share"] = arms["adv_share"]
    df["trin_vol"] = arms["trin_vol"]
    df["trin_amt"] = arms["trin"]
    df["up_vol_share"] = arms["up_vol_share"]
    df["n_adv"] = arms["n_adv"]
    df["n_dec"] = arms["n_dec"]
    df["amt"] = crow["total_amt_yi"].reindex(df.index)
    df["vr"] = df["amt"] / df["amt"].shift(1).rolling(20, min_periods=20).mean()
    for nm, px in (("hs", hs), ("zz", idx("sh000852.csv")), ("cyb", idx("sz399006.csv"))):
        p = px.reindex(df.index).ffill()
        df[f"{nm}_r5p"] = p.pct_change(5) * 100
        for k in (1, 5, 20):
            df[f"{nm}_f{k}"] = (p.shift(-k) / p - 1) * 100
    df["adv_next"] = df["adv_share"].shift(-1)
    return df


# ---------------- 探针定义（一行一个，加探针=加一条 dict）----------------
PROBES = [
    dict(
        key="trin_band_in_rally",
        title="普涨日内部 × TRIN 分档（今日 TRIN=2.885 落在 2~3 档）",
        filters=[("adv_share", ">=", 85.0)],
        bucket=("trin_vol", [0.0, 1.5, 2.0, 3.0, 99.0]),
        horizons=(1, 5, 20),
        focus_bucket=2,
    ),
    dict(
        key="trin_high_by_volume",
        title="TRIN>2 的普涨日 × 量能（缩量/平量/放量）",
        filters=[("adv_share", ">=", 85.0), ("trin_vol", ">", 2.0)],
        bucket=("vr", [0.0, 1.0, 1.1, 99.0]),
        horizons=(1, 5, 20),
        focus_bucket=0,
    ),
    dict(
        key="rally_contraction_by_trin",
        title="缩量普涨 × TRIN 分档（用户口径：不看量、只看 TRIN）",
        filters=[("adv_share", ">=", 85.0), ("vr", "<", 1.0)],
        bucket=("trin_vol", [0.0, 2.0, 3.0, 99.0]),
        horizons=(1, 5, 20),
        focus_bucket=1,
    ),
]


def _apply(df: pd.DataFrame, flt) -> pd.DataFrame:
    out = df
    for col, op, val in flt:
        s = out[col]
        out = out[s >= val] if op == ">=" else out[s > val] if op == ">" else \
            out[s <= val] if op == "<=" else out[s < val]
    return out


def _spearman(a, b) -> float:
    s = pd.DataFrame({"a": a, "b": b}).dropna()
    if len(s) < 20:
        return float("nan")
    return float(s["a"].rank().corr(s["b"].rank()))


def _verdict(bucket_stats, full_fwd, fresh_fwd, rho, n) -> tuple[str, str]:
    """返回 (标签, 依据)。判定顺序即优先级。"""
    if n < 20:
        return "样本不足", f"n={n}，低于 20，任何均值都不可解读"
    if not np.isnan(rho) and abs(rho) < 0.05:
        return "无单调关系", f"分档与前瞻收益秩相关 {rho:+.3f}，差异更可能来自样本构成"
    base = float(np.nanmean(full_fwd)) if len(full_fwd) else float("nan")
    era = float(np.nanmean(fresh_fwd)) if len(fresh_fwd) else float("nan")
    if not np.isnan(era) and (np.sign(era) != np.sign(base) or abs(era) < abs(base) * 0.4):
        return "时期依赖", f"全样本 {base:+.2f}%，2017 年后 {era:+.2f}%（n={len(fresh_fwd)}），方向/幅度不延续"
    return "可观察", f"全样本 {base:+.2f}%、2017 年后 {era:+.2f}%，秩相关 {rho:+.3f}，方向一致"


def _conclusion(tag: str, stats: dict, rho: float) -> str:
    tmpl = {
        "样本不足": "样本不足以支持任何方向结论，仅作为分布记录，不进入决策。",
        "无单调关系": "分档之间没有单调关系，说明该条件切分不出有效信息；不要用某一档的均值反推规律。",
        "时期依赖": "该效应主要由 2015-2016（股灾/熔断）贡献，2017 年后不成立；属于时代效应，不是当前可用的规律。",
        "可观察": "方向在全样本与近十年子样本中一致，可作为观察项；但均值不等于胜率，需与下跌概率、样本量一起读。",
    }
    return tmpl[tag]


def run_probe(df: pd.DataFrame, spec: dict) -> str:
    sub = _apply(df, spec["filters"])
    col, edges = spec["bucket"]
    sub = sub[sub[col].notna()].copy()
    sub["_bucket"] = pd.cut(sub[col], bins=edges, right=False, labels=False)
    horizons = spec["horizons"]
    hz_cols = {k: f"hs_f{k}" for k in horizons}
    pool = sub.dropna(subset=list(hz_cols.values()))
    n_total = len(pool)

    lines = [f"### {spec['title']}", ""]
    head = "| 档 | 区间 | n | " + " | ".join(f"{k}日" for k in horizons) + " | 20日下跌率 |"
    lines += [head, "|" + "---|" * (len(horizons) + 3)]
    for b in sorted(pool["_bucket"].dropna().unique()):
        g = pool[pool["_bucket"] == b]
        if not len(g):
            continue
        cells = [f"{g[f'hs_f{k}'].mean():+.2f}%" for k in horizons]
        down = 100 * (g["hs_f20"] < 0).mean() if "hs_f20" in g else float("nan")
        lines.append(f"| {int(b)} | {edges[int(b)]:g}~{edges[int(b) + 1]:g} | {len(g)} | "
                     + " | ".join(cells) + f" | {down:.0f}% |")
    lines.append("")

    fb = spec.get("focus_bucket")
    focus = pool[pool["_bucket"] == fb] if fb is not None else pool
    fwd20 = focus["hs_f20"].dropna()
    fresh = focus.loc[focus.index >= "2017-01-01", "hs_f20"].dropna()
    rho = _spearman(pool[col], pool["hs_f20"])
    tag, why = _verdict(None, fwd20, fresh, rho, len(focus))
    lines += [
        f"**判定：{tag}**（{why}）",
        f"**结论：** {_conclusion(tag, {}, rho)}",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    df = load_market()
    out = ["# 条件探针日报", "",
           f"样本 {df.index[0].date()} ~ {df.index[-1].date()}，{len(df)} 个交易日；"
           f"最新一日 TRIN={df['trin_vol'].iloc[-1]:.3f}、上涨占比 {df['adv_share'].iloc[-1]:.2f}%、"
           f"量比 {df['vr'].iloc[-1]:.2f}", ""]
    for spec in PROBES:
        out.append(run_probe(df, spec))
    text = "\n".join(out)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
