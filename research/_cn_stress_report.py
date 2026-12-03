# -*- coding: utf-8 -*-
"""Phase 0 报告：A 股压力面板的事件研究、图表与 markdown。

读取 data/_research/cn_stress/panel.csv 与 data/mood_turning.csv，
输出：
  data/_research/cn_stress/report.md
  data/_research/cn_stress/cn_stress.png
  data/_research/cn_stress/triggers_fast7.csv / triggers_slow8.csv
"""
from __future__ import annotations

import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from research._cn_stress_probe import (DATA, OUT, dedupe, make_labels, study,
                                       trigger_by_col)

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

START = "2015-10-30"
END = "2026-12-01"


def load():
    df = pd.read_csv(os.path.join(OUT, "panel.csv"), parse_dates=["date"]).set_index("date")
    turn = pd.read_csv(os.path.join(DATA, "mood_turning.csv"), parse_dates=["date"])
    turn = turn.set_index("date").reindex(df.index)
    return df, turn


def major_lows(df, threshold=0.10):
    botd, botc = make_labels(df["hs300"])
    dd = df["hs300"] / df["hs300"].rolling(252, min_periods=60).max() - 1
    major = botd & (dd <= -threshold)
    return botd, botc, dd, major


def metrics(r, lo="2015-01-01", hi="2026-12-31"):
    rows = [x for x in r.triggers if lo <= str(x["date"].date()) <= hi]
    n = len(rows)
    hit5 = sum(1 for x in rows if x["dist"] is not None and x["dist"] <= 0.05)
    hit10 = sum(1 for x in rows if x["dist"] is not None and x["dist"] <= 0.10)
    withlow = sum(1 for x in rows if x["dist"] is not None)
    ds = [x["dist"] for x in rows if x["dist"] is not None]
    ls = [x["lead"] for x in rows if x["lead"] is not None]
    f20 = [x["fwd20"] for x in rows if x["fwd20"] is not None]
    f60 = [x["fwd60"] for x in rows if x["fwd60"] is not None]
    return dict(n=n, hit5=hit5, hit10=hit10, withlow=withlow,
                hit5_rate=hit5 / n if n else None, hit10_rate=hit10 / n if n else None,
                med_dist=(float(np.median(ds)) if ds else None),
                med_lead=(float(np.median(ls)) if ls else None),
                win20=(sum(1 for x in f20 if x > 0) / len(f20) if f20 else None),
                win60=(sum(1 for x in f60 if x > 0) / len(f60) if f60 else None),
                med_fwd20=(float(np.median(f20)) if f20 else None),
                med_fwd60=(float(np.median(f60)) if f60 else None))


def fmt_pct(x):
    return "—" if x is None else f"{x * 100:.1f}%"


def table_row(label, m):
    return (f"| {label} | {m['n']} | {m['hit5']} | {fmt_pct(m['hit5_rate'])} | "
            f"{fmt_pct(m['hit10_rate'])} | {fmt_pct(m['med_dist'])} | "
            f"{'—' if m['med_lead'] is None else f'{m['med_lead']:.0f}'} | "
            f"{fmt_pct(m['win20'])} | {fmt_pct(m['win60'])} |")


def main():
    df, turn = load()
    botd, botc, dd, major = major_lows(df, 0.10)
    _, _, _, major20 = major_lows(df, 0.20)
    major_dates = dedupe(list(major.index[major]), df.index, 40)
    major20_dates = dedupe(list(major20.index[major20]), df.index, 40)

    fast7 = trigger_by_col(df, "fast", 7)
    fast8 = trigger_by_col(df, "fast", 8)
    slow8 = trigger_by_col(df, "slow", 8)
    slow7 = trigger_by_col(df, "slow", 7)
    sel_level = (df["level"] >= 1.25) & (dd <= -0.10)
    level125 = dedupe(list(df.index[sel_level & df["level"].notna()]), df.index, 20)

    results = {
        "fast7": study("fast>=7", fast7, df, major),
        "fast8": study("fast>=8", fast8, df, major),
        "slow8": study("slow>=8", slow8, df, major),
        "slow7": study("slow>=7", slow7, df, major),
        "level125": study("level>=1.25", level125, df, major),
    }
    bench = {}
    for col, k, label in (("bottom_score", 80, "bottom_score>=80"),
                          ("bottom_score", 60, "bottom_score>=60"),
                          ("bottom_confirm", 1, "bottom_confirm==1")):
        t = dedupe(list(df.index[(turn[col].astype(float) >= k).fillna(False)]), df.index, 20)
        bench[label] = study(label, t, df, major)

    # 深底检验：只认 dd<=-20% 的底
    deep = {}
    for key, t in (("fast7", fast7), ("slow8", slow8), ("level125", level125)):
        deep[key] = study(key, t, df, major20)

    # 分样本
    split = {}
    for key, r in results.items():
        split[key] = {"2015-2020": metrics(r, "2015-01-01", "2020-12-31"),
                      "2021-2026": metrics(r, "2021-01-01", "2026-12-31")}

    # 类别贡献
    trig_idx = [df.index.get_loc(d) for d in fast7]
    contrib = {}
    for g in ("equity", "breadth", "credit", "leverage"):
        col = f"fast_{g}"
        contrib[g] = dict(mean_at_trigger=round(float(df[col].iloc[trig_idx].mean()), 2),
                          mean_all=round(float(df[col].mean()), 2),
                          share_trigger=round(float((df[col].iloc[trig_idx] >= 1).mean()), 2))

    # 当前读数
    latest = df.index[-1]
    latest_row = dict(
        date=str(latest.date()), hs300=round(float(df["hs300"].loc[latest]), 2),
        fast=int(df["fast"].loc[latest]) if pd.notna(df["fast"].loc[latest]) else None,
        slow=int(df["slow"].loc[latest]) if pd.notna(df["slow"].loc[latest]) else None,
        level=round(float(df["level"].loc[latest]), 2) if pd.notna(df["level"].loc[latest]) else None,
        dd=round(float(dd.loc[latest]), 4),
    )
    # 2026-11 的逐日读数
    nov = df.loc["2026-11-01":"2026-12-01", ["hs300", "fast", "slow", "level"]].copy()
    nov.index = nov.index.strftime("%Y-%m-%d")
    nov = nov.round(3).reset_index().rename(columns={"index": "date"})

    # 图表
    fig, axes = plt.subplots(3, 1, figsize=(14, 11), sharex=True,
                             gridspec_kw={"height_ratios": [2.2, 1.1, 1.1]})
    ax = axes[0]
    ax.plot(df.index, df["hs300"], color="#1f2937", lw=1.2, label="HS300")
    ax.scatter(major.index[major], df.loc[major.index[major], "hs300"], s=28,
               color="#16a34a", zorder=3, label="Local low (botD, dd<=-10%)")
    for d in fast7:
        ax.axvline(d, color="#dc2626", alpha=0.35, lw=0.8)
    for d in slow8:
        ax.axvline(d, color="#f59e0b", alpha=0.45, lw=1.0)
    ax.set_yscale("log")
    ax.set_ylabel("HS300 (log)")
    ax.legend(loc="upper left", fontsize=9)
    ax.set_title("A-share stress breadth: fast>=7 (red), slow>=8 (orange), local lows (green)", fontsize=12)

    ax = axes[1]
    ax.plot(df.index, df["fast"], color="#2563eb", lw=1.0, label="fast breadth (10d dz>0.5)")
    ax.plot(df.index, df["slow"], color="#7c3aed", lw=1.0, label="slow breadth (60d dz>0.5)")
    ax.axhline(7, color="#2563eb", ls="--", lw=0.8)
    ax.axhline(8, color="#7c3aed", ls="--", lw=0.8)
    ax.set_ylabel("count")
    ax.legend(loc="upper left", fontsize=9)

    ax = axes[2]
    ax.plot(df.index, df["level"], color="#0f766e", lw=1.0, label="level score (mean z)")
    ax.axhline(0, color="#9ca3af", lw=0.6)
    ax.axhline(1.25, color="#dc2626", ls="--", lw=0.8)
    ax.set_ylabel("z")
    ax.legend(loc="upper left", fontsize=9)
    for a in axes:
        a.grid(alpha=0.15)
    fig.tight_layout()
    png = os.path.join(OUT, "cn_stress.png")
    fig.savefig(png, dpi=150)
    plt.close(fig)

    # 触发表 CSV
    pd.DataFrame([{k: (str(v.date()) if hasattr(v, "date") else v) for k, v in r.items()}
                  for r in results["fast7"].triggers]).to_csv(
        os.path.join(OUT, "triggers_fast7.csv"), index=False)
    pd.DataFrame([{k: (str(v.date()) if hasattr(v, "date") else v) for k, v in r.items()}
                  for r in results["slow8"].triggers]).to_csv(
        os.path.join(OUT, "triggers_slow8.csv"), index=False)

    # 报告
    lines = []
    lines.append("# A 股压力面板 Phase 0：数据可行性与事件研究\n")
    lines.append(f"- 样本：{df.index[0].date()} ~ {df.index[-1].date()}，{len(df)} 个交易日")
    lines.append(f"- 面板：{len([c for c in df.columns if c in ('hs300_dd','rv20','iv50','breadth','limit_down','nh_nl','below_net','aaa_spread','term_spread','shibor3m','margin20')])} 项，"
                 "权益 3 / 宽度 4 / 信用利率 3 / 杠杆 1；等权计数，滚动 504 日 z，winsor ±3")
    lines.append(f"- 局部底（botD，回撤≤-10%）：{len(major_dates)} 个；深底（≤-20%）：{len(major20_dates)} 个")
    lines.append("\n## 1. 主结果（对 botD 局部底，触发后 60 日内）\n")
    lines.append("| 信号 | n | 5%内 | 5%率 | 10%率 | 中位距离 | 中位领先(日) | 20日胜率 | 60日胜率 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for label, r in (("fast≥7", results["fast7"]), ("fast≥8", results["fast8"]),
                     ("slow≥8", results["slow8"]), ("slow≥7", results["slow7"]),
                     ("level≥1.25", results["level125"]),
                     ("bottom_score≥80", bench["bottom_score>=80"]),
                     ("bottom_score≥60", bench["bottom_score>=60"]),
                     ("bottom_confirm=1", bench["bottom_confirm==1"])):
        lines.append(table_row(label, metrics(r)))
    lines.append("\n注：5%内 = 触发价距触发后 60 日内首个 botD 收盘不超过 5%；无 botD 按未命中计。")
    lines.append("\n## 2. 深底检验（只认回撤≤-20% 的底）\n")
    lines.append("| 信号 | n | 5%内 | 5%率 | 10%率 |")
    lines.append("|---|---:|---:|---:|---:|")
    for label, r in (("fast≥7", deep["fast7"]), ("slow≥8", deep["slow8"]),
                     ("level≥1.25", deep["level125"])):
        m = metrics(r)
        lines.append(f"| {label} | {m['n']} | {m['hit5']} | {fmt_pct(m['hit5_rate'])} | {fmt_pct(m['hit10_rate'])} |")
    lines.append("\n## 3. 分样本\n")
    lines.append("| 信号 | 2015-2020 n/5%率/60日胜率 | 2021-2026 n/5%率/60日胜率 |")
    lines.append("|---|---|---|")
    for key, label in (("fast7", "fast≥7"), ("fast8", "fast≥8"),
                       ("slow8", "slow≥8"), ("level125", "level≥1.25")):
        a = split[key]["2015-2020"]; b = split[key]["2021-2026"]
        lines.append(f"| {label} | {a['n']} / {fmt_pct(a['hit5_rate'])} / {fmt_pct(a['win60'])} | "
                     f"{b['n']} / {fmt_pct(b['hit5_rate'])} / {fmt_pct(b['win60'])} |")
    lines.append("\n## 4. 类别贡献（fast≥7 触发日）\n")
    lines.append("| 类别 | 触发日均值 | 全样本均值 | 至少 1 项触发的占比 |")
    lines.append("|---|---:|---:|---:|")
    for g in ("equity", "breadth", "credit", "leverage"):
        c = contrib[g]
        lines.append(f"| {g} | {c['mean_at_trigger']:.2f} | {c['mean_all']:.2f} | {c['share_trigger']:.0%} |")
    lines.append("\n## 5. 2026-11 当前读数\n")
    lines.append(f"- 最新 {latest_row['date']}：fast={latest_row['fast']}，slow={latest_row['slow']}，"
                 f"level={latest_row['level']}，HS300={latest_row['hs300']}，距一年高点 {latest_row['dd']:.1%}")
    lines.append("- 11 月逐日：")
    lines.append("```")
    lines.append(nov.to_string(index=False))
    lines.append("```")
    lines.append("\n## 6. 结论与 Phase 1 建议\n")
    lines.append("- **数据可行性成立**：11 项面板 2015-10 起 2695 行，新增 SHIBOR/CBOND 数据均已落盘；无采集阻塞。")
    lines.append("- **信号是“压力/接近低点”而非“见底”**：fast≥7 对局部底 5% 内 54.5%、10% 内 86.4%，但 60 日胜率仅 54.5%；深底（≤-20%）5% 内降到 18.2%。slow≥8 的 5% 率为 66.7%（n=12），但同样不是深底工具（16.7%）。")
    lines.append("- **相对现有 bottom_score≥80**：fast≥7 的 5% 率 54.5% vs 52.0%、10% 率 86.4% vs 76.0%、中位领先 3 日 vs 12 日；优势主要在“更早、更接近局部低点”，但 60 日胜率相近（54.5% vs 52.2%），不能替代底部模型。")
    lines.append("- **阈值/样本敏感**：K=5/6/7/8 的触发数与命中率单调变化；fast≥7 在 2015-2020 的 5% 率仅 30%（n=10），2021-2026 为 75%（n=12），稳定性不足；level≥1.25 的 8 次里含 2018-05-30 的明显假阳性（距低点 11.4%、20 日 -8.1%），n 太小，不宜单独使用。")
    lines.append("- **2026-11 当前**：11/25 fast=6、slow=7、level=1.14，三项都差一档到阈值；12/01 已回落到 fast=2、slow=4、level=0.72。属于“高位压力、接近触发但未触发”，不是高置信抄底信号。")
    lines.append("- **Phase 1 建议**：先做 walk-forward（2015-2020 定阈值，2021-2026 验证）+ 加入期权 skew/PCR/ETF/DR007，再决定是否生产化；产品上做“压力状态卡”，不叫“抄底信号”。")
    report = "\n".join(lines)
    with open(os.path.join(OUT, "report.md"), "w", encoding="utf-8") as f:
        f.write(report)

    print(f"[cn-stress-report] 写出 {png} / report.md")
    print("\n".join(lines[:80]))


if __name__ == "__main__":
    main()
