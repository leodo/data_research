# -*- coding: utf-8 -*-
"""期指会员净多空「分品种」四态 → 该品种次日涨跌（研究探针，只读/零网络）。

相比 futures_member_backtest.py 的改进：
- 不再把 IF/IH/IC/IM 四品种净持仓加总去解释 IF 收益；
- 按会员在各自品种的 net_oi 变化，对应品种下一交易日 price_chg；
- 51 家 × 4 品种 × 4 态统一 BH-FDR，避免多重比较。

输出：reports/futures_member_backtest_by_product.json / .md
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
PRODUCTS = ("IF", "IH", "IC", "IM")
STATES = ("净空扩大", "净空收窄", "净多扩大", "净多收窄")
MIN_N = 20
OUT_JSON = ROOT / "reports" / "futures_member_backtest_by_product.json"
OUT_MD = ROOT / "reports" / f"期指会员分品种回测-{date.today():%Y%m%d}.md"


def state_of(net, chg):
    if not np.isfinite(net) or not np.isfinite(chg) or chg == 0:
        return None
    if net < 0:
        return "净空扩大" if chg < 0 else "净空收窄"
    if net > 0:
        return "净多扩大" if chg > 0 else "净多收窄"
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
            for prod, net in (m.get("by_product") or {}).items():
                if prod in PRODUCTS and net is not None:
                    rows.append((d, m.get("member"), prod, float(net)))
    df = pd.DataFrame(rows, columns=["date", "member", "product", "net"])
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values(["member", "product", "date"])
    df["chg"] = df.groupby(["member", "product"])["net"].diff()
    df["state"] = [state_of(a, b) for a, b in zip(df["net"], df["chg"])]
    return df


def main() -> int:
    df = load()
    pay = json.loads(PAY.read_text(encoding="utf-8"))
    frames = []
    for prod in PRODUCTS:
        h = pay["products"][prod]["history"]
        s = pd.Series(h["price_chg"], index=pd.to_datetime(h["date"]), dtype=float)
        nxt = s.shift(-1)
        sub = df[df["product"] == prod].copy()
        sub["next_ret"] = sub["date"].map(nxt)
        frames.append(sub)
    data = pd.concat(frames, ignore_index=True).dropna(subset=["state", "next_ret"])
    data = data[data["next_ret"].abs() < 30]
    base = stats(data["next_ret"])
    cut = data["date"].quantile(0.7)
    train = data[data["date"] <= cut]
    test = data[data["date"] > cut]

    cells = []
    for (member, prod), g in data.groupby(["member", "product"]):
        for state in STATES:
            sg = g[g["state"] == state]
            if len(sg) < MIN_N:
                continue
            st = stats(sg["next_ret"])
            tr = stats(train[(train["member"] == member) & (train["product"] == prod)
                             & (train["state"] == state)]["next_ret"])
            te = stats(test[(test["member"] == member) & (test["product"] == prod)
                            & (test["state"] == state)]["next_ret"])
            cells.append({"member": member, "product": prod, "state": state, **st,
                          "train": tr, "test": te,
                          "same_sign_test": bool(tr["mean"] is not None and te["mean"] is not None
                                                and np.sign(tr["mean"]) == np.sign(te["mean"]))})
    q = bh_fdr([c["p"] for c in cells])
    for c, qq in zip(cells, q):
        c["q"] = round(float(qq), 4)
    ranked = sorted(cells, key=lambda c: c["mean"] if c["mean"] is not None else -999,
                    reverse=True)

    named = {}
    for label, prefix in (("中信期货", "中信期货"), ("海通期货", "海通期货")):
        named[label] = {}
        for prod in PRODUCTS:
            sg = data[data["member"].str.startswith(prefix) & (data["product"] == prod)]
            named[label][prod] = {state: stats(sg[sg["state"] == state]["next_ret"])
                                  for state in STATES}

    # 分品种的大变化子样本（仅命名会员）
    large = {}
    for label, prefix in (("中信期货", "中信期货"), ("海通期货", "海通期货")):
        large[label] = {}
        for prod in PRODUCTS:
            sg = df[df["member"].str.startswith(prefix) & (df["product"] == prod)].copy()
            sg["abs_pct"] = sg.groupby(["member", "product"])["chg"].transform(
                lambda s: s.abs().expanding(min_periods=60).rank(pct=True) * 100)
            sg = sg.dropna(subset=["next_ret"]) if "next_ret" in sg else sg
            sg["next_ret"] = sg["date"].map(
                pd.Series(pay["products"][prod]["history"]["price_chg"],
                          index=pd.to_datetime(pay["products"][prod]["history"]["date"])).shift(-1))
            big = sg[sg["abs_pct"] >= 80]
            large[label][prod] = {state: stats(big[big["state"] == state]["next_ret"])
                                  for state in STATES}

    out = {
        "generated_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window": {"start": str(data["date"].min().date()), "end": str(data["date"].max().date()),
                   "snapshots": int(data["date"].nunique()), "rows": len(data)},
        "target": "对应品种下一交易日 price_chg（%）",
        "baseline": base,
        "named": named,
        "large": large,
        "cells": cells,
        "q10": [c for c in cells if c["q"] < 0.1],
        "top": ranked[:10],
        "bottom": ranked[-10:][::-1],
        "caveats": [
            "仅 500 个交易日、单一行情样本；不是可交易策略回测",
            "同一天 51 家会员共享同一收益目标，BH-FDR 独立性假设偏乐观",
            "会员 net_oi 为多单−空单；无法区分主动加空/减多",
            "未计手续费、滑点、涨跌停、换月；信号收盘后披露，次日开盘可成交性未检验",
            "51 家 × 4 品种 × 4 态统一 BH-FDR，但品种间收益高度相关",
        ],
    }
    OUT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    OUT_MD.write_text(render(out), encoding="utf-8")
    print(f"输出：{OUT_JSON.name} / {OUT_MD.name}")
    print(f"分品种 n>=20 单元 {len(cells)}，q<0.1 {len(out['q10'])}")
    return 0


def f(v, nd=2):
    return "—" if v is None else f"{v:.{nd}f}"


def pct(v):
    return "—" if v is None else f"{v:.1f}%"


def render(o):
    L = ["# 期指会员净多空「分品种」四态 → 次日涨跌", "",
         f"窗口 {o['window']['start']}~{o['window']['end']} · {o['window']['snapshots']} 快照 · "
         f"{o['window']['rows']} 个会员-品种日", "",
         "## 口径", "",
         f"- 目标：{o['target']}；信号 t 收盘后，收益 t→t+1。",
         "- 会员净持仓取 `by_product`，按会员×品种做差分；四态同前。",
         f"- n>={MIN_N}；51 家 × 4 品种 × 4 态 BH-FDR。",
         f"- 基线：n={o['baseline']['n']}，胜率 {pct(o['baseline']['win'])}，均值 {f(o['baseline']['mean'])}%。",
         "", "## 中信 / 海通（分品种）", ""]
    for label, prods in o["named"].items():
        L += [f"### {label}", "",
              "| 品种 | 状态 | n | 胜率 | 均值% | 中位% | t |", "|---|---|---:|---:|---:|---:|---:|"]
        for prod in PRODUCTS:
            for state in STATES:
                x = prods[prod][state]
                if x["n"] == 0:
                    continue
                L.append(f"| {prod} | {state} | {x['n']} | {pct(x['win'])} | {f(x['mean'])} | "
                         f"{f(x['median'])} | {f(x['t'])} |")
        L.append("")
        L += ["大变化子样本（|净变化| expanding 分位 ≥80%）：", "",
              "| 品种 | 状态 | n | 胜率 | 均值% |", "|---|---|---:|---:|---:|"]
        for prod in PRODUCTS:
            for state in STATES:
                x = o["large"][label][prod][state]
                if x["n"]:
                    L.append(f"| {prod} | {state} | {x['n']} | {pct(x['win'])} | {f(x['mean'])} |")
        L.append("")
    L += ["## 全会员筛选", "",
          f"n>={MIN_N} 共 {len(o['cells'])} 个单元；q<0.1 的 {len(o['q10'])} 个。", ""]
    if o["q10"]:
        L += ["| 会员 | 品种 | 状态 | n | 胜率 | 均值% | q |", "|---|---|---|---:|---:|---:|---:|"]
        for c in sorted(o["q10"], key=lambda x: x["mean"]):
            L.append(f"| {c['member']} | {c['product']} | {c['state']} | {c['n']} | "
                     f"{pct(c['win'])} | {f(c['mean'])} | {c['q']:.3f} |")
    else:
        L.append("**没有单元通过 BH-FDR q<0.1。** 分品种后样本进一步切碎，"
                 "全表最高/最低均值只能作为探索，不足以产品化。")
    L += ["", "### 均值最高/最低（探索性）", "",
          "| 方向 | 会员 | 品种 | 状态 | n | 胜率 | 均值% | q |",
          "|---|---|---|---|---:|---:|---:|---:|"]
    for c in o["top"][:5]:
        L.append(f"| 高 | {c['member']} | {c['product']} | {c['state']} | {c['n']} | "
                 f"{pct(c['win'])} | {f(c['mean'])} | {c['q']:.3f} |")
    for c in o["bottom"][:5]:
        L.append(f"| 低 | {c['member']} | {c['product']} | {c['state']} | {c['n']} | "
                 f"{pct(c['win'])} | {f(c['mean'])} | {c['q']:.3f} |")
    L += ["", "## 结论", "",
          "分品种对齐消除了“四品种净持仓 → IF 收益”的口径错配，但样本被切成 51×4×4，"
          "统计功效更低。当前结果仍不支持把任一会员/品种组合做成次日交易信号；"
          "下一步应扩历史、做开盘可成交检验，并优先看 CITIC/海通在 IF 上的大变化子样本。",
          "", "## 局限", ""] + [f"- {x}" for x in o["caveats"]]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
