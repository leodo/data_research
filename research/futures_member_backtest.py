# -*- coding: utf-8 -*-
"""期指会员净多空「增减 → 次日涨跌」回测（研究探针，只读 / 零网络）。

口径
----
- 信号日 t 的会员净持仓来自 data/futures_history/<t>.json（前20会员逐合约加总）；
- 目标为 IF 主力下一交易日收益：futures_data.history.IF_price_chg[t+1]（%）；
- 净变化 = 会员净持仓(t) − 净持仓(t−1)，只在 t 及以前计算；
- 四态 = 净空/净多 × 扩大/收窄（净空=净持仓<0，扩大=净变化<0；净多相反）；
- 仅统计 n>=20 的会员×状态；对全部会员×状态做 BH-FDR，避免 51 家多重比较；
- 另做 70%/30% 时间切分的样本内/样本外检查，以及 CITIC/海通单列。

输出
----
reports/futures_member_backtest.json
reports/期指会员净变化回测-YYYYMMDD.md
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
OUT_JSON = ROOT / "reports" / "futures_member_backtest.json"
OUT_MD = ROOT / "reports" / f"期指会员净变化回测-{date.today():%Y%m%d}.md"
STATES = ("净空扩大", "净空收窄", "净多扩大", "净多收窄")
MIN_N = 20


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
        return {"n": 0, "win": None, "mean": None, "median": None, "std": None, "t": None, "p": None}
    mean = float(x.mean())
    std = float(x.std(ddof=1)) if n > 1 else 0.0
    t = mean / (std / math.sqrt(n)) if std > 0 else 0.0
    p = math.erfc(abs(t) / math.sqrt(2)) if std > 0 else 1.0
    return {"n": n, "win": round(float((x > 0).mean() * 100), 1),
            "mean": round(mean, 3), "median": round(float(np.median(x)), 3),
            "std": round(std, 3), "t": round(t, 2), "p": round(p, 4)}


def load():
    files = sorted(HIST.glob("*.json"))
    rows = []
    for p in files:
        obj = json.loads(p.read_text(encoding="utf-8"))
        d = obj.get("date")
        for m in obj.get("members") or []:
            if not m.get("member"):
                continue
            rows.append((d, m["member"], m.get("net_oi"), m.get("long_oi"), m.get("short_oi")))
    df = pd.DataFrame(rows, columns=["date", "member", "net", "long", "short"])
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values(["member", "date"])
    df["chg"] = df.groupby("member")["net"].diff()
    df["state"] = [state_of(a, b) for a, b in zip(df["net"], df["chg"])]
    return df


def main() -> int:
    df = load()
    pay = json.loads(PAY.read_text(encoding="utf-8"))
    h = pay["history"]
    px = pd.Series(h["IF_price_chg"], index=pd.to_datetime(h["date"]), dtype=float)
    nxt = px.shift(-1)  # t 收盘 → t+1 收盘
    df["next_ret"] = df["date"].map(nxt)
    data = df.dropna(subset=["state", "next_ret"]).copy()
    data = data[data["next_ret"].abs() < 30]  # 防拆股/换月异常；期货日涨跌远小于 30%
    all_ret = data["next_ret"].to_numpy(float)
    base = stats(all_ret)
    cut = data["date"].quantile(0.7)
    train = data[data["date"] <= cut]
    test = data[data["date"] > cut]

    cells = []
    for member, g in data.groupby("member"):
        for state in STATES:
            sg = g[g["state"] == state]
            if len(sg) < MIN_N:
                continue
            st = stats(sg["next_ret"])
            tr = stats(train[(train["member"] == member) & (train["state"] == state)]["next_ret"])
            te = stats(test[(test["member"] == member) & (test["state"] == state)]["next_ret"])
            cells.append({"member": member, "state": state, **st,
                          "train": tr, "test": te,
                          "same_sign_test": bool(tr["mean"] is not None and te["mean"] is not None
                                                and np.sign(tr["mean"]) == np.sign(te["mean"]))})
    q = bh_fdr([c["p"] for c in cells])
    for c, qq in zip(cells, q):
        c["q"] = round(float(qq), 4)

    named = {}
    for label, prefix in (("中信期货", "中信期货"), ("海通期货", "海通期货")):
        sub = data[data["member"].str.startswith(prefix)]
        named[label] = {"member": sorted(sub["member"].unique().tolist()), "states": {}}
        for state in STATES:
            sg = sub[sub["state"] == state]
            named[label]["states"][state] = {
                "full": stats(sg["next_ret"]),
                "train": stats(train[(train["member"].str.startswith(prefix)) & (train["state"] == state)]["next_ret"]),
                "test": stats(test[(test["member"].str.startswith(prefix)) & (test["state"] == state)]["next_ret"]),
            }

    # 每个会员的“大变化”子样本：|净变化| 的 expanding 分位 >=80%，仅命名会员，避免全表过拟合
    for label, prefix in (("中信期货", "中信期货"), ("海通期货", "海通期货")):
        sub = df[df["member"].str.startswith(prefix)].dropna(subset=["next_ret"]).copy()
        sub["abs_pct"] = sub.groupby("member")["chg"].transform(
            lambda s: s.abs().expanding(min_periods=60).rank(pct=True) * 100)
        big = sub[sub["abs_pct"] >= 80]
        named[label]["large_change"] = {
            state: stats(big[(big["state"] == state)]["next_ret"]) for state in STATES}

    sig = [c for c in cells if c["q"] < 0.1]
    ranked = sorted(cells, key=lambda c: c["mean"] if c["mean"] is not None else -999,
                    reverse=True)
    out = {
        "generated_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window": {"start": str(data["date"].min().date()), "end": str(data["date"].max().date()),
                   "snapshots": int(data["date"].nunique()), "rows": len(data)},
        "target": "IF 主力下一交易日收益（%）",
        "baseline": base,
        "named": named,
        "cells": cells,
        "significant_q10": sig,
        "top": ranked[:10],
        "bottom": ranked[-10:][::-1],
        "caveats": [
            "仅 500 个交易日、单一行情样本；不是可交易策略回测",
            "同一天 51 家会员的收益目标完全相同，BH-FDR 按独立样本计算会偏乐观；有效样本远小于 25,285",
            "会员净持仓是四品种加总，目标用 IF 单品种，存在口径错配",
            "仅“代客”席位；未计手续费、滑点、涨跌停、合约换月",
            "51 家 × 4 态多重比较，已做 BH-FDR，但仍属探索性",
            "信号日收盘后才披露，次日开盘未必可成交；未做开盘/收盘可执行性检验",
        ],
    }
    OUT_JSON.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    OUT_MD.write_text(render(out), encoding="utf-8")
    print(f"输出：{OUT_JSON.name} / {OUT_MD.name}")
    print(f"CITIC/海通四态、全会员 {len(cells)} 个 n>=20 单元，q<0.1 {len(sig)} 个")
    return 0


def f(v, nd=2):
    return "—" if v is None else f"{v:.{nd}f}"


def pct(v):
    return "—" if v is None else f"{v:.1f}%"


def render(o):
    L = [f"# 期指会员净多空「增减 → 次日涨跌」回测", "",
         f"生成：{o['generated_at']} · 窗口 {o['window']['start']}~{o['window']['end']} · "
         f"{o['window']['snapshots']} 个快照 · {o['window']['rows']} 个会员日", "",
         "## 口径", "",
         f"- 目标：{o['target']}；信号日 t 收盘后披露，收益从 t 收盘算到 t+1 收盘。",
         "- 净变化 = 会员净持仓(t) − 净持仓(t−1)，只使用 t 及以前数据。",
         "- 四态：净空扩大/净空收窄/净多扩大/净多收窄；净变化=0 剔除。",
         f"- 仅统计 n>={MIN_N} 的会员×状态；51 家 × 4 态做 BH-FDR。",
         f"- 基线（全部会员日）：n={o['baseline']['n']}，胜率 {pct(o['baseline']['win'])}，"
         f"均值 {f(o['baseline']['mean'])}%，中位 {f(o['baseline']['median'])}%。", "",
         "## 中信 / 海通", ""]
    for label, d in o["named"].items():
        L += [f"### {label}（{', '.join(d['member'])}）", "",
              "| 状态 | n | 次日胜率 | 次日均值% | 中位% | t | 训练均值% | 测试均值% | 同号 |",
              "|---|---:|---:|---:|---:|---:|---:|---:|:--:|"]
        for state in STATES:
            x = d["states"][state]
            L.append(f"| {state} | {x['full']['n']} | {pct(x['full']['win'])} | {f(x['full']['mean'])} | "
                     f"{f(x['full']['median'])} | {f(x['full']['t'])} | {f(x['train']['mean'])} | "
                     f"{f(x['test']['mean'])} | {'是' if x['train']['mean'] is not None and x['test']['mean'] is not None and np.sign(x['train']['mean']) == np.sign(x['test']['mean']) else '否'} |")
        L += ["", "大变化子样本（|净变化| expanding 分位 ≥80%）：", "",
              "| 状态 | n | 次日胜率 | 次日均值% |", "|---|---:|---:|---:|"]
        for state in STATES:
            x = d["large_change"][state]
            L.append(f"| {state} | {x['n']} | {pct(x['win'])} | {f(x['mean'])} |")
        L.append("")
    L += ["## 全会员筛选", "",
          f"n>={MIN_N} 的会员×状态共 {len(o['cells'])} 个；q<0.1 的 {len(o['significant_q10'])} 个。", ""]
    if o["significant_q10"]:
        L += ["| 会员 | 状态 | n | 胜率 | 均值% | q |", "|---|---|---:|---:|---:|---:|"]
        for c in sorted(o["significant_q10"], key=lambda x: x["mean"]):
            L.append(f"| {c['member']} | {c['state']} | {c['n']} | {pct(c['win'])} | {f(c['mean'])} | {c['q']:.3f} |")
    else:
        L.append("**没有单元通过 BH-FDR q<0.1。** 在 500 日样本、51 家 × 4 态的多重比较下，"
                 "按均值排序的“最佳会员”很可能只是噪声。")
    L += ["", "### 均值最高/最低（探索性，未校正显著性）", "",
          "| 方向 | 会员 | 状态 | n | 胜率 | 均值% | q |", "|---|---|---|---:|---:|---:|---:|"]
    for c in o["top"][:5]:
        L.append(f"| 高 | {c['member']} | {c['state']} | {c['n']} | {pct(c['win'])} | {f(c['mean'])} | {c['q']:.3f} |")
    for c in o["bottom"][:5]:
        L.append(f"| 低 | {c['member']} | {c['state']} | {c['n']} | {pct(c['win'])} | {f(c['mean'])} | {c['q']:.3f} |")
    L += ["", "## 设计说明（按现有回测框架）", "",
          "1. **PIT**：信号只用 t 及以前，收益用 t+1，避免未来数据。",
          "2. **不重叠**：目标是次日收益，不存在 20/60 日重叠样本；因此不需要 `thin(gap=20)`。",
          "3. **样本门槛**：n>=20；CITIC/海通单列，不把它们从全表摘掉。",
          "4. **多重检验**：51 家 × 4 态统一 BH-FDR，避免“挑最好的一家”。",
          "5. **稳定性**：70%/30% 时间切分；同号只作弱证据，不替代样本外。",
          "6. **量级**：另看 |净变化| expanding 分位 ≥80% 的大变化子样本。",
          "", "## 局限", ""]
    L += [f"- {x}" for x in o["caveats"]]
    L += ["", "## 结论", "",
          "这套回测能回答“会员净多空变化与次日 IF 涨跌是否同向”，但当前 500 日样本下，"
          "先看 CITIC/海通四态是否稳定、再谈其他家；不建议直接把均值最高的会员做成交易信号。"]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
