# -*- coding: utf-8 -*-
"""尾盘信号研究配图。"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib import font_manager

RES = Path(__file__).resolve().parent

for name in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Source Han Sans SC"):
    if any(f.name == name for f in font_manager.fontManager.ttflist):
        plt.rcParams["font.sans-serif"] = [name]
        break
plt.rcParams["axes.unicode_minus"] = False

panel = pd.read_csv(RES / "_tail_panel.csv", parse_dates=["date"])
stats = json.loads((RES / "_tail_stats.json").read_text(encoding="utf-8"))
intra = pd.read_csv(RES / "_tail_intraday_30.csv", parse_dates=["date"])

fig = plt.figure(figsize=(13.5, 8.6), dpi=150)
gs = fig.add_gridspec(2, 2, hspace=0.34, wspace=0.24)

# A 基差走势
ax = fig.add_subplot(gs[0, 0])
for prod, c in (("IC", "#8b5cf6"), ("IM", "#0ea5e9")):
    g = panel[panel["product"] == prod]
    ax.plot(g["date"], g["basis_bp"], lw=1.0, color=c, label=prod)
ax.axhline(0, color="#999", lw=0.8, ls="--")
ax.set_title("A. 主力合约基差（收盘，bp）：负值=贴水", fontsize=11)
ax.legend(fontsize=9, loc="lower left")
ax.grid(alpha=0.25)

# B 日频 2x2
ax = fig.add_subplot(gs[0, 1])
labels = ["贴水扩大\n隐波升", "贴水扩大\n隐波降", "贴水收窄\n隐波升", "贴水收窄\n隐波降"]
keys = ["贴水扩大|隐波升", "贴水扩大|隐波降", "贴水收窄|隐波升", "贴水收窄|隐波降"]
x = np.arange(len(labels))
w = 0.36
for i, (prod, c) in enumerate((("IC", "#8b5cf6"), ("IM", "#0ea5e9"))):
    vals = [stats["sign_2x2"][prod]["cells"][k]["mean"] for k in keys]
    errs = []
    for k in keys:
        s = stats["sign_2x2"][prod]["cells"][k]
        errs.append(1.96 * s["sd"] / np.sqrt(s["n"]))
    ax.bar(x + (i - 0.5) * w, vals, w, yerr=errs, capsize=3, color=c, alpha=0.85, label=prod)
    for xi, v, k in zip(x + (i - 0.5) * w, vals, keys):
        ax.text(xi, v + (0.03 if v >= 0 else -0.06), f"{v:+.2f}",
                ha="center", fontsize=8)
ax.axhline(0, color="#333", lw=0.9)
ax.set_xticks(x)
ax.set_xticklabels(labels, fontsize=9)
ax.set_ylabel("次日收益均值（%）")
ax.set_title("B. 日频条件均值：四格差异都在 ±0.15% 内（误差棒=95%CI）", fontsize=11)
ax.legend(fontsize=9)
ax.grid(axis="y", alpha=0.25)

# C 30 分钟尾盘散点
ax = fig.add_subplot(gs[1, 0])
for prod, c in (("IC", "#8b5cf6"), ("IM", "#0ea5e9")):
    g = intra[intra["product"] == prod].dropna(subset=["tail_basis_bp", "r_next"])
    ax.scatter(g["tail_basis_bp"], g["r_next"], s=14, alpha=0.6, color=c, label=prod)
    b = np.polyfit(g["tail_basis_bp"], g["r_next"], 1)
    xs = np.linspace(g["tail_basis_bp"].min(), g["tail_basis_bp"].max(), 50)
    ax.plot(xs, np.polyval(b, xs), color=c, lw=1.6)
ax.axhline(0, color="#999", lw=0.8, ls="--")
ax.axvline(0, color="#999", lw=0.8, ls="--")
ax.set_xlabel("尾盘 30 分钟基差变化（bp，负=贴水扩大）")
ax.set_ylabel("次日收益（%）")
ax.set_title("C. 30 分钟尾盘口径（2026-05~12，n=124/品种）：斜率正=尾盘走弱后次日偏弱", fontsize=11)
ax.legend(fontsize=9)
ax.grid(alpha=0.25)

# D 年度 both 组
ax = fig.add_subplot(gs[1, 1])
years = sorted({int(y) for p in stats["yearly"].values() for y in p})
w = 0.38
for i, (prod, c) in enumerate((("IC", "#8b5cf6"), ("IM", "#0ea5e9"))):
    vals = [stats["yearly"][prod].get(str(y), {}).get("mean_both", np.nan) for y in years]
    ax.bar(np.arange(len(years)) + (i - 0.5) * w, vals, w, color=c, alpha=0.85, label=prod)
ax.axhline(0, color="#333", lw=0.9)
ax.set_xticks(np.arange(len(years)))
ax.set_xticklabels(years, fontsize=9)
ax.set_ylabel("次日收益均值（%）")
ax.set_title("D. 「贴水扩大+隐波升」分年度均值：方向随年份翻转", fontsize=11)
ax.legend(fontsize=9)
ax.grid(axis="y", alpha=0.25)

fig.suptitle("尾盘贴水扩大 + 隐波上升 → 次日涨跌？日频与 30 分钟尾盘口径（IC/IM）",
             fontsize=13, y=0.98)
fig.savefig(RES / "tail_signal_study.png", bbox_inches="tight")
print("saved", RES / "tail_signal_study.png")
