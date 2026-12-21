# -*- coding: utf-8 -*-
"""期指持仓回看数据门禁（零网络，读本地产物）。

检查：
  1. futures_net.csv 与 futures_history/index.csv 日期覆盖一致；
  2. 每个回看快照的 total/citic/gtja/other 与 futures_net.csv 同日值一致；
  3. 每个品种的会员净持仓之和 = 品种净持仓；跨品种会员净持仓之和 = 总净持仓；
  4. 最新回看快照与 futures_data.json 的最新截面一致；
  5. 抽样核对 PIT 历史分位（只用截至回看日的数据，不看未来）。

运行：python -m tests.futures_history_gate
"""
from __future__ import annotations

import csv
import json
import random
import sys
from pathlib import Path

from workbench.paths import DATA
from workbench.pipeline.build_futures import PRODUCTS as BF_PRODUCTS
from tests._harness import Suite

HIST = DATA / "futures_history"
NET = DATA / "futures_net.csv"
PAY = DATA / "futures_data.json"
PRODS = ("IF", "IH", "IC", "IM")


def _listed(d: str, prod: str) -> bool:
    """品种在该日是否已上市（全窗口回填后 2015-04 前无 IH/IC、2022-07 前无 IM）。"""
    return d >= BF_PRODUCTS[prod]["start"]


def pct(vals, cur):
    vals = [v for v in vals if v is not None]
    if not vals or cur is None:
        return None
    return round(sum(1 for v in vals if v <= cur) / len(vals) * 100, 1)


def main() -> int:
    suite = Suite("futures history gate")
    check = suite.check

    if not (PAY.exists() and NET.exists() and (HIST / "index.csv").exists()):
        print("  SKIP  缺少期指产物（先运行 python -m workbench.pipeline.build_futures）")
        return 0
    pay = json.loads(PAY.read_text(encoding="utf-8"))
    rows = list(csv.DictReader(NET.open(encoding="utf-8")))
    idx = list(csv.DictReader((HIST / "index.csv").open(encoding="utf-8")))
    check("快照索引与净持仓表日期数一致", len(rows) == len(idx), f"{len(rows)} vs {len(idx)}")
    check("日期序列一致", [r["date"] for r in rows] == [r["date"] for r in idx])

    errs = []
    for r in rows:
        d = r["date"]
        p = HIST / f"{d}.json"
        if not p.exists():
            errs.append(f"{d} 缺快照")
            continue
        s = json.loads(p.read_text(encoding="utf-8"))
        if s["date"] != d:
            errs.append(f"{d} 日期不符")
        su = s["summary"]
        for k, v in (("TOTAL", su["total_net"]), ("CITIC", su["citic_net"]),
                     ("GTJA", su["gtja_net"]), ("OTHER", su["other_net"])):
            if int(float(r[k])) != int(v):
                errs.append(f"{d} {k} {r[k]}≠{v}")
        for prod in PRODS:
            if not _listed(d, prod):
                continue
            x = s["products"].get(prod)
            if not x:
                errs.append(f"{d} 缺 {prod}")
                continue
            if int(float(r[prod])) != int(x["net_oi"]):
                errs.append(f"{d} {prod} 净持仓不符")
            if sum(m["net_oi"] for m in x["members"]) != x["net_oi"]:
                errs.append(f"{d} {prod} 会员和≠品种净持仓")
        if sum(m["net_oi"] for m in s["members"]) != su["total_net"]:
            errs.append(f"{d} 跨品种会员和≠总净持仓")
        if len({m["member"] for m in s["members"]}) != len(s["members"]):
            errs.append(f"{d} 会员重复")
    check(f"{len(rows)} 日快照截面/会员加总", not errs, "；".join(errs[:5]))

    latest = json.loads((HIST / f"{pay['meta']['date']}.json").read_text(encoding="utf-8"))
    check("最新快照 summary == 页面 payload", latest["summary"] == pay["summary"])
    check("最新快照 members == 页面 payload", latest["members"] == pay["members"])
    check("最新快照品种净持仓 == payload",
          all(latest["products"][p]["net_oi"] == pay["products"][p]["net_oi"] for p in PRODS))

    # PIT 分位抽样：只用截至回看日的数据重算；短夹具不做分位（生产 500 日仍强制）。
    dates = pay["history"]["date"]
    if len(dates) < 20:
        print("  SKIP  PIT 分位（夹具历史 <20 日；生产数据必须 ≥20）")
        return suite.finish()
    bad = []
    for i in random.Random(20261130).sample(range(len(dates)), min(12, len(dates))):
        d = dates[i]
        s = json.loads((HIST / f"{d}.json").read_text(encoding="utf-8"))
        exp = pct(pay["history"]["total_net"][:i + 1], s["summary"]["total_net"])
        if abs((exp or 0) - (s["summary"]["net_pct"] or 0)) > 0.11:
            bad.append(f"{d} total {exp}≠{s['summary']['net_pct']}")
        for prod in PRODS:
            if not _listed(d, prod) or prod not in s["products"]:
                continue
            exp = pct(pay["products"][prod]["history"]["net"][:i + 1],
                      s["products"][prod]["net_oi"])
            if abs((exp or 0) - (s["products"][prod]["net_pct"] or 0)) > 0.11:
                bad.append(f"{d} {prod} {exp}≠{s['products'][prod]['net_pct']}")
    check("PIT 历史分位抽样", not bad, "；".join(bad[:5]))

    print()
    return suite.finish()


if __name__ == "__main__":
    sys.exit(main())
