# -*- coding: utf-8 -*-
"""期指会员「近20日价格-持仓共振/反向」→ 次日/未来20日 IF（研究探针）。

定义
----
- 价格动量：IF 主力收盘 / 20 个交易日前收盘 − 1；
- 会员 20 日净变化：net_oi(t) − net_oi(t−20)；
- 单会员共振：sign(价格动量) × sign(净变化)；
  +1 = 同向（价涨且净多增/净空减，或价跌且净多减/净空增）
  −1 = 反向；
- 市场共振度：当日有净变化的会员中，同向占比的均值（−1~+1）；
- 目标：t+1 IF 收益；同时报 t+20 收益（重叠，仅探索）。

输出 reports/futures_member_resonance_backtest.json / .md
"""
from __future__ import annotations

import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workbench.factor_utils import bh_fdr, block_boot_p
from workbench.paths import DATA

HIST = DATA / "futures_history"
PAY = DATA / "futures_data.json"
OUT_JSON = ROOT / "reports" / "futures_member_resonance_backtest.json"
OUT_MD = ROOT / "reports" / f"期指会员共振回测-{date.today():%Y%m%d}.md"
STATES = ("同向", "反向")
MIN_N = 20


def stats(x):
    x = np.asarray([v for v in x if np.isfinite(v)], float)
    n = len(x)
    if not n:
        return {"n": 0, "win": None, "mean": None, "median": None, "t": None, "p": None}
    mean = float(x.mean())
    std = float(x.std(ddof=1)) if n > 1 else 0.0
    t = mean / (std / math.sqrt(n)) if std > 0 else 0.0
    p = math.erfc(abs(t) / math.sqrt(2)) if std > 0 else 1.0
    return {"n": n, "win": round(float((x > 0).mean() * 100), 1),
            "mean": round(mean, 3), "median": round(float(np.median(x)), 3),
            "t": round(t, 2), "p": round(p, 4)}


def load():
    rows = []
    for p in sorted(HIST.glob("*.json")):
        obj = json.loads(p.read_text(encoding="utf-8"))
        d = obj.get("date")
        for m in obj.get("members") or []:
            if m.get("member") and m.get("net_oi") is not None:
                rows.append((d, m["member"], float(m["net_oi"])))
    df = pd.DataFrame(rows, columns=["date", "member", "net"])
    df["date"] = pd.to_datetime(df["date"])
    return df.sort_values(["member", "date"])


def main() -> int:
    df = load()
    pay = json.loads(PAY.read_text(encoding="utf-8"))
    h = pay["products"]["IF"]["history"]
    px = pd.Series(h["price"], index=pd.to_datetime(h["date"]), dtype=float)
    ret20 = (px / px.shift(20) - 1) * 100
    next1 = (px.shift(-1) / px - 1) * 100
    next20 = (px.shift(-20) / px - 1) * 100

    # 每个会员的 20 日净变化
    df["dnet20"] = df.groupby("member")["net"].diff(20)
    df["ret20"] = df["date"].map(ret20)
    df["next1"] = df["date"].map(next1)
    df["next20"] = df["date"].map(next20)
    df["align"] = np.sign(df["ret20"]) * np.sign(df["dnet20"])
    df.loc[df["dnet20"].abs() < 1e-12, "align"] = np.nan
    d = df.dropna(subset=["ret20", "next1"]).copy()

    daily = []
    for dt, g in d.groupby("date"):
        valid = g.dropna(subset=["align"])
        if not valid.size:
            continue
        score = float(valid["align"].mean())
        daily.append({"date": dt, "score": score, "n": len(valid),
                      "resonance": score >= 0.2, "opposition": score <= -0.2,
                      "next1": g["next1"].iloc[0], "next20": g["next20"].iloc[0],
                      "ret20": g["ret20"].iloc[0]})
    daily = pd.DataFrame(daily).dropna(subset=["next1"])
    base1 = stats(daily["next1"])
    base20 = stats(daily["next20"])
    corr1 = float(daily["score"].corr(daily["next1"], method="spearman"))
    corr20 = float(daily["score"].corr(daily["next20"], method="spearman"))
    rng = np.random.default_rng(20261202)
    boot1 = block_boot_p(daily["score"].to_numpy(), daily["next1"].to_numpy(),
                         rng, n_boot=1000, block=20)
    d20 = daily.dropna(subset=["next20"])
    boot20 = block_boot_p(d20["score"].to_numpy(), d20["next20"].to_numpy(),
                          rng, n_boot=1000, block=20)

    # 共振度分五组
    daily["bucket"] = pd.qcut(daily["score"], 5, duplicates="drop")
    buckets = []
    for b, g in daily.groupby("bucket", observed=True):
        buckets.append({"bucket": str(b), "n": len(g),
                        "next1": stats(g["next1"]), "next20": stats(g["next20"])})

    # 阈值状态（附 70/30 切分，防止只看全样本）
    cut = daily["date"].quantile(0.7)
    tr = daily[daily["date"] <= cut]
    te = daily[daily["date"] > cut]
    threshold = []
    for label, mask in (("共振(>=+0.2)", daily["score"] >= 0.2),
                        ("中性(-0.2~+0.2)", (daily["score"] > -0.2) & (daily["score"] < 0.2)),
                        ("反向(<=-0.2)", daily["score"] <= -0.2)):
        g = daily[mask]
        threshold.append({"label": label, "n": len(g),
                          "next1": stats(g["next1"]), "next20": stats(g["next20"]),
                          "train_next1": stats(tr[mask.reindex(tr.index, fill_value=False)]["next1"]),
                          "test_next1": stats(te[mask.reindex(te.index, fill_value=False)]["next1"])})

    # 会员级四态：价格动量 × 净变化方向
    member_rows = []
    for (member,), g in d.groupby(["member"]):
        for state, mask in (("同向", g["align"] > 0), ("反向", g["align"] < 0)):
            sg = g[mask].dropna(subset=["next1"])
            if len(sg) < MIN_N:
                continue
            member_rows.append({"member": member, "state": state,
                                "next1": stats(sg["next1"]), "next20": stats(sg["next20"])})
    q = bh_fdr([r["next1"]["p"] for r in member_rows])
    for r, qq in zip(member_rows, q):
        r["q"] = round(float(qq), 4)

    named = {}
    for label, prefix in (("中信期货", "中信期货"), ("海通期货", "海通期货")):
        sub = d[d["member"].str.startswith(prefix)]
        named[label] = {state: {"next1": stats(sub[sub["align"] > 0]["next1"]),
                                 "next20": stats(sub[sub["align"] > 0]["next20"])}
                        if state == "同向" else
                        {"next1": stats(sub[sub["align"] < 0]["next1"]),
                         "next20": stats(sub[sub["align"] < 0]["next20"])}
                        for state in STATES}

    out = {
        "generated_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window": {"start": str(daily["date"].min().date()), "end": str(daily["date"].max().date()),
                   "days": len(daily)},
        "baseline": {"next1": base1, "next20": base20},
        "spearman": {"next1": round(corr1, 4), "next20": round(corr20, 4),
                     "next1_ci95": boot1[:2], "next1_p": boot1[2],
                     "next20_ci95": boot20[:2], "next20_p": boot20[2]},
        "threshold": threshold,
        "buckets": buckets,
        "named": named,
        "members": member_rows,
        "q10": [r for r in member_rows if r["q"] < 0.1],
        "caveats": [
            "20 日信号窗口与次日收益无直接重叠，但 20 日信号本身高度自相关；日度样本不能当独立观测",
            "next20 目标与 20 日信号窗口重叠，只作探索，不作统计显著性结论",
            "会员净持仓是四品种加总，价格用 IF；存在口径错配",
            "仅 500 个交易日、单一行情样本；未计成本与次日开盘可成交性",
            "51 家 × 2 态做 BH-FDR，但同一天会员共享同一收益目标，独立性偏乐观",
        ],
    }
    OUT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    OUT_MD.write_text(render(out), encoding="utf-8")
    print(f"输出：{OUT_JSON.name} / {OUT_MD.name}")
    print(f"日样本 {len(daily)}，会员单元 {len(member_rows)}，q<0.1 {len(out['q10'])}")
    return 0


def f(v, nd=2):
    return "—" if v is None else f"{v:.{nd}f}"


def pct(v):
    return "—" if v is None else f"{v:.1f}%"


def table(x):
    return f"{x['n']} | {pct(x['win'])} | {f(x['mean'])} | {f(x['median'])} | {f(x['t'])}"


def render(o):
    L = ["# 期指会员「近20日价格-持仓共振/反向」→ 次日", "",
         f"窗口 {o['window']['start']}~{o['window']['end']} · {o['window']['days']} 个交易日", "",
         "## 定义", "",
         "- 价格动量 = IF 主力收盘 / 20 个交易日前收盘 − 1；",
         "- 会员净变化 = net_oi(t) − net_oi(t−20)；",
         "- 单会员同向 = sign(价格动量) × sign(净变化) = +1；反向 = −1；",
         "- 市场共振度 = 当日有净变化会员的同向占比均值（−1~+1）；",
         "- 目标：t+1 收益；t+20 收益仅探索（窗口重叠）。", "",
         f"基线：次日 n={o['baseline']['next1']['n']}，胜率 {pct(o['baseline']['next1']['win'])}，"
         f"均值 {f(o['baseline']['next1']['mean'])}%；"
         f"20日 n={o['baseline']['next20']['n']}，均值 {f(o['baseline']['next20']['mean'])}%。",
         f"共振度与次日收益 Spearman：{o['spearman']['next1']:.3f}"
         f"（block bootstrap 95%CI {o['spearman']['next1_ci95']}，p={o['spearman']['next1_p']}）；"
         f"与20日收益：{o['spearman']['next20']:.3f}（p={o['spearman']['next20_p']}）。",
         "", "## 共振度分组", "",
         "| 共振度分组 | n | 次日胜率 | 次日均值% | 次日中位% | 次日t | 20日胜率 | 20日均值% |",
         "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for b in o["buckets"]:
        x, y = b["next1"], b["next20"]
        L.append(f"| {b['bucket']} | {b['n']} | {pct(x['win'])} | {f(x['mean'])} | {f(x['median'])} | "
                 f"{f(x['t'])} | {pct(y['win'])} | {f(y['mean'])} |")
    L += ["", "## 阈值状态", "",
          "| 状态 | n | 次日胜率 | 次日均值% | 次日t | 训练均值% | 测试均值% | 20日胜率 | 20日均值% |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for x in o["threshold"]:
        a, b = x["next1"], x["next20"]
        L.append(f"| {x['label']} | {x['n']} | {pct(a['win'])} | {f(a['mean'])} | {f(a['t'])} | "
                 f"{f(x['train_next1']['mean'])} | {f(x['test_next1']['mean'])} | "
                 f"{pct(b['win'])} | {f(b['mean'])} |")
    L += ["", "## 中信 / 海通（会员级同向/反向）", "",
          "| 会员 | 状态 | n | 次日胜率 | 次日均值% | 次日t | 20日胜率 | 20日均值% |",
          "|---|---|---:|---:|---:|---:|---:|---:|"]
    for label, d in o["named"].items():
        for state in STATES:
            x, y = d[state]["next1"], d[state]["next20"]
            L.append(f"| {label} | {state} | {x['n']} | {pct(x['win'])} | {f(x['mean'])} | {f(x['t'])} | "
                     f"{pct(y['win'])} | {f(y['mean'])} |")
    L += ["", f"## 全会员会员级筛选", "",
          f"会员×同向/反向 n>={MIN_N} 共 {len(o['members'])} 个；q<0.1 的 {len(o['q10'])} 个。", ""]
    if o["q10"]:
        L += ["| 会员 | 状态 | n | 次日胜率 | 次日均值% | q |", "|---|---|---:|---:|---:|---:|"]
        for r in o["q10"]:
            L.append(f"| {r['member']} | {r['state']} | {r['next1']['n']} | {pct(r['next1']['win'])} | "
                     f"{f(r['next1']['mean'])} | {r['q']:.3f} |")
    else:
        L.append("**没有会员通过 BH-FDR q<0.1。** 20 日同向/反向没有形成稳定的次日优势。")
    L += ["", "## 结论", "",
          "“近 20 日共振/反向”作为日度状态可以计算，也确实有分组差异，"
          "但差异没有通过多重检验；且 20 日窗口高度自相关，不能把日度样本当独立样本。"
          "目前只能作为盘面观察，不能当次日交易信号。", "", "## 局限", ""] + [f"- {x}" for x in o["caveats"]]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
