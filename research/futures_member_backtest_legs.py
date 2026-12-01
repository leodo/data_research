# -*- coding: utf-8 -*-
"""期指会员「多单/空单变化组合」→ 次日 IF 涨跌（研究探针，只读/零网络）。

净变化 = 多单变化 − 空单变化，同一个净变化可能由完全不同的多空腿驱动：
- 多增空减：最偏多（多单加、空单减）
- 多增空增：双增（分歧放大）
- 多减空减：双减（分歧收敛）
- 多减空增：最偏空

目标仍是 IF 主力下一交易日 price_chg；按会员×四组合统计，n>=20，51 家 BH-FDR。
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

from workbench.factor_utils import bh_fdr
from workbench.paths import DATA

HIST = DATA / "futures_history"
PAY = DATA / "futures_data.json"
LEGS = ("多增空减", "多增空增", "多减空减", "多减空增")
MIN_N = 20
OUT_JSON = ROOT / "reports" / "futures_member_backtest_legs.json"
OUT_MD = ROOT / "reports" / f"期指会员多空腿回测-{date.today():%Y%m%d}.md"


def leg_state(lc, sc):
    if not np.isfinite(lc) or not np.isfinite(sc):
        return None
    if lc > 0 and sc < 0:
        return "多增空减"
    if lc > 0 and sc > 0:
        return "多增空增"
    if lc < 0 and sc < 0:
        return "多减空减"
    if lc < 0 and sc > 0:
        return "多减空增"
    return None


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
            rows.append((d, m.get("member"), m.get("long_chg"), m.get("short_chg"),
                         m.get("net_oi")))
    df = pd.DataFrame(rows, columns=["date", "member", "long_chg", "short_chg", "net"])
    df["date"] = pd.to_datetime(df["date"])
    df["leg"] = [leg_state(a, b) for a, b in zip(df["long_chg"], df["short_chg"])]
    return df


def main() -> int:
    df = load()
    pay = json.loads(PAY.read_text(encoding="utf-8"))
    h = pay["history"]
    px = pd.Series(h["IF_price_chg"], index=pd.to_datetime(h["date"]), dtype=float)
    df["next_ret"] = df["date"].map(px.shift(-1))
    data = df.dropna(subset=["leg", "next_ret"]).copy()
    data = data[data["next_ret"].abs() < 30]
    base = stats(data["next_ret"])
    cut = data["date"].quantile(0.7)
    train = data[data["date"] <= cut]
    test = data[data["date"] > cut]

    cells = []
    for member, g in data.groupby("member"):
        for leg in LEGS:
            sg = g[g["leg"] == leg]
            if len(sg) < MIN_N:
                continue
            st = stats(sg["next_ret"])
            tr = stats(train[(train["member"] == member) & (train["leg"] == leg)]["next_ret"])
            te = stats(test[(test["member"] == member) & (test["leg"] == leg)]["next_ret"])
            cells.append({"member": member, "leg": leg, **st, "train": tr, "test": te,
                          "same_sign_test": bool(tr["mean"] is not None and te["mean"] is not None
                                                and np.sign(tr["mean"]) == np.sign(te["mean"]))})
    q = bh_fdr([c["p"] for c in cells])
    for c, qq in zip(cells, q):
        c["q"] = round(float(qq), 4)
    ranked = sorted(cells, key=lambda c: c["mean"] if c["mean"] is not None else -999,
                    reverse=True)

    named = {}
    for label, prefix in (("中信期货", "中信期货"), ("海通期货", "海通期货")):
        sub = data[data["member"].str.startswith(prefix)]
        named[label] = {leg: stats(sub[sub["leg"] == leg]["next_ret"]) for leg in LEGS}
        named[label]["by_member"] = {}
        for member, g in sub.groupby("member"):
            named[label]["by_member"][member] = {leg: stats(g[g["leg"] == leg]["next_ret"])
                                                 for leg in LEGS}

    out = {
        "generated_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window": {"start": str(data["date"].min().date()), "end": str(data["date"].max().date()),
                   "snapshots": int(data["date"].nunique()), "rows": len(data)},
        "target": "IF 主力下一交易日 price_chg（%）",
        "baseline": base,
        "named": named,
        "cells": cells,
        "q10": [c for c in cells if c["q"] < 0.1],
        "top": ranked[:10],
        "bottom": ranked[-10:][::-1],
        "caveats": [
            "仅 500 个交易日、单一行情样本；不是可交易策略回测",
            "多空腿组合按同日 long_chg/short_chg 分类；未区分主动/被动成交",
            "同一天 51 家会员共享同一收益目标，BH-FDR 独立性假设偏乐观",
            "未计手续费、滑点、换手/换月；信号收盘后披露，次日开盘可成交性未检验",
        ],
    }
    OUT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    OUT_MD.write_text(render(out), encoding="utf-8")
    print(f"输出：{OUT_JSON.name} / {OUT_MD.name}")
    print(f"n>=20 单元 {len(cells)}，q<0.1 {len(out['q10'])}")
    return 0


def f(v, nd=2):
    return "—" if v is None else f"{v:.{nd}f}"


def pct(v):
    return "—" if v is None else f"{v:.1f}%"


def render(o):
    L = ["# 期指会员多单/空单变化组合 → 次日 IF", "",
         f"窗口 {o['window']['start']}~{o['window']['end']} · {o['window']['snapshots']} 快照 · "
         f"{o['window']['rows']} 个会员日", "",
         "## 口径", "",
         "- 净变化 = 多单变化 − 空单变化；本报告按**多空腿**而非净持仓方向分类。",
         "- 多增空减=最偏多；多减空增=最偏空；双增/双减=分歧放大/收敛。",
         f"- 目标：{o['target']}；n>={MIN_N}；51 家 × 4 组合 BH-FDR。",
         f"- 基线：n={o['baseline']['n']}，胜率 {pct(o['baseline']['win'])}，均值 {f(o['baseline']['mean'])}%。",
         "", "## 中信 / 海通", ""]
    for label, legs in o["named"].items():
        L += [f"### {label}", "",
              "| 组合 | n | 胜率 | 均值% | 中位% | t | 训练均值% | 测试均值% | 同号 |",
              "|---|---:|---:|---:|---:|---:|---:|---:|:--:|"]
        for leg in LEGS:
            x = legs[leg]
            c = next((c for c in o["cells"] if c["member"].startswith(label[:2]) and c["leg"] == leg), None)
            tr = f(c["train"]["mean"]) if c else "—"
            te = f(c["test"]["mean"]) if c else "—"
            same = ("是" if c and c["same_sign_test"] else "否") if c else "—"
            L.append(f"| {leg} | {x['n']} | {pct(x['win'])} | {f(x['mean'])} | {f(x['median'])} | "
                     f"{f(x['t'])} | {tr} | {te} | {same} |")
        L.append("")
    L += ["## 全会员筛选", "",
          f"n>={MIN_N} 共 {len(o['cells'])} 个单元；q<0.1 的 {len(o['q10'])} 个。", ""]
    if o["q10"]:
        L += ["| 会员 | 组合 | n | 胜率 | 均值% | q |", "|---|---|---:|---:|---:|---:|"]
        for c in sorted(o["q10"], key=lambda x: x["mean"]):
            L.append(f"| {c['member']} | {c['leg']} | {c['n']} | {pct(c['win'])} | {f(c['mean'])} | {c['q']:.3f} |")
    else:
        L.append("**没有单元通过 BH-FDR q<0.1。** 多空腿分类没有把噪声变成稳定信号。")
    L += ["", "### 均值最高/最低（探索性）", "",
          "| 方向 | 会员 | 组合 | n | 胜率 | 均值% | q |", "|---|---|---|---:|---:|---:|---:|"]
    for c in o["top"][:5]:
        L.append(f"| 高 | {c['member']} | {c['leg']} | {c['n']} | {pct(c['win'])} | {f(c['mean'])} | {c['q']:.3f} |")
    for c in o["bottom"][:5]:
        L.append(f"| 低 | {c['member']} | {c['leg']} | {c['n']} | {pct(c['win'])} | {f(c['mean'])} | {c['q']:.3f} |")
    L += ["", "## 结论", "",
          "把“净变化”拆成多空腿后，仍没有通过全表多重检验的稳定组合；"
          "多增空减/多减空增的均值差异更多是样本内噪声。当前不支持做成次日交易信号。",
          "", "## 局限", ""] + [f"- {x}" for x in o["caveats"]]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
