# -*- coding: utf-8 -*-
"""前瞻采集：尾盘 20 分钟快照（研究用，不入 DAG）。

为什么需要它：期指/现货分钟线只能回溯 21~128 个交易日，期权隐波没有可用的分钟历史；
要研究「14:40→15:00 贴水扩大 + 隐波上升」，只能从今天起每天在 14:40 与 15:00 各落一次快照。

用法（交易日 14:40 与 15:00 各跑一次；任务计划程序/手动均可）：
    python research/_tail_snapshot.py
    python research/_tail_snapshot.py --tag 1440
输出：
    research/_tail_snapshots.csv   逐次追加：ts/tag/contract/fut/spot/basis_bp/iv_atm/...
口径：
    期指=新浪 nf_<合约> 最新价；现货=新浪 sh000905/sh000852 最新价；
    IV=中金所 MO（中证1000）/IO（沪深300）期权 ATM 附近 BS 反推（r=2%），
       走 workbench.option_core 的采集与定价函数（不另建一套）。
"""
from __future__ import annotations

import argparse
import csv
import re
from datetime import datetime
from pathlib import Path

import pandas as pd

from workbench import option_core as oc
from workbench.core import throttle

RES = Path(__file__).resolve().parent
OUT = RES / "_tail_snapshots.csv"
FIELDS = ["ts", "tag", "product", "contract", "fut", "spot", "basis_bp", "iv_atm", "iv_n", "note"]
HDR = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"}


def sina_quotes(codes: list[str]) -> dict[str, list[str]]:
    import requests
    throttle()
    r = requests.get("https://hq.sinajs.cn/list=" + ",".join(codes), headers=HDR, timeout=10)
    r.encoding = "gbk"
    out = {}
    for line in r.text.strip().splitlines():
        m = re.match(r'var hq_str_([^=]+)="(.*)";', line.strip())
        if m:
            out[m.group(1)] = m.group(2).split(",") if m.group(2) else []
    return out


def latest_contracts() -> dict[str, str]:
    p = pd.read_csv(RES / "_tail_panel.csv", parse_dates=["date"])
    last = p.sort_values("date").groupby("product").tail(1)
    return {r["product"]: r["contract"] for _, r in last.iterrows()}


def atm_iv(prefix: str, spot: float, today: datetime) -> tuple[float | None, int]:
    """中金所股指期权 ATM 隐波（%）：取最近到期月、最靠近现价的 2 个行权价、C/P 共 4 个报价的中位数。"""
    rows = oc.em_cffex_snapshot()
    cand = []
    for q in rows:
        m = re.match(rf"^{prefix}(\d{{4}})-([CP])-(\d+)$", str(q.get("dm", "")).strip())
        if not m:
            continue
        yy, mm = 2000 + int(m.group(1)[:2]), int(m.group(1)[2:])
        exp = oc.third_friday(yy, mm)
        T = oc._T(exp, today.strftime("%Y-%m-%d"))
        if T <= 0:
            continue
        K = float(m.group(3))
        if abs(K / spot - 1) > 0.05:
            continue
        p = q.get("p")
        vol = q.get("vol") or 0
        if not isinstance(p, (int, float)) or p <= 0 or vol <= 0:
            continue
        iv = oc.bs_iv(p, spot, K, T, m.group(2) == "C")
        if iv:
            cand.append((exp, T, K, iv))
    if not cand:
        return None, 0
    near = min(exp for exp, _, _, _ in cand)          # 最近到期月
    sub = [(abs(K / spot - 1), iv) for exp, _, K, iv in cand if exp == near]
    sub.sort()
    ivs = [v for _, v in sub[:4]]
    return float(pd.Series(ivs).median() * 100), len(ivs)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="", help="可选标签，如 1440/1500")
    a = ap.parse_args()
    now = datetime.now()
    tag = a.tag or now.strftime("%H%M")
    contracts = latest_contracts()
    fut_codes = {p: f"nf_{c}" for p, c in contracts.items()}
    codes = list(fut_codes.values()) + ["sh000905", "sh000852", "sh000300"]
    q = sina_quotes(codes)
    rows = []
    idx = {"IC": "sh000905", "IM": "sh000852"}
    for prod, c in contracts.items():
        f = q.get(fut_codes[prod]) or []
        s = q.get(idx[prod]) or []
        if len(f) < 4 or len(s) < 4:
            rows.append(dict(ts=now.strftime("%Y-%m-%d %H:%M:%S"), tag=tag, product=prod,
                             contract=c, fut=None, spot=None, basis_bp=None,
                             iv_atm=None, iv_n=0, note="quote_missing"))
            continue
        fut, spot = float(f[3]), float(s[3])
        basis = (fut / spot - 1) * 1e4 if spot else None
        iv, n = (None, 0)
        try:
            if prod == "IM":
                iv, n = atm_iv("MO", spot, now)
            elif prod == "IC":
                iv, n = (None, 0)   # 500ETF 期权快照走 push2，当前网络不可达；留空
        except Exception as e:  # noqa: BLE001
            iv, n = None, 0
        rows.append(dict(ts=now.strftime("%Y-%m-%d %H:%M:%S"), tag=tag, product=prod,
                         contract=c, fut=fut, spot=spot, basis_bp=basis,
                         iv_atm=iv, iv_n=n, note=""))
    new = not OUT.exists()
    with open(OUT, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        if new:
            w.writeheader()
        w.writerows(rows)
    for r in rows:
        print(r)


if __name__ == "__main__":
    main()
