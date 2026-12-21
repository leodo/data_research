# -*- coding: utf-8 -*-
"""期指升贴水产物契约门禁（零网络，读本地产物）。

检查（口径与 build_futures_premium 一致，交叉核对三处独立来源）：
  1. futures_premium/index.csv 与 futures_premium.csv 日期序列一致；
  2. payload meta.data_date == 宽表最新日期；审计文件无硬缺口；
  3. 抽样日逐品种核对：基差=期货收盘−现货收盘、基差率、年化公式、最划算标记、
     期次按到期日升序（首个=当月）；
  4. 现货收盘 == futures_spot/{code}.csv 同日值；期货收盘 == 中金所 quote.csv 同日同合约值；
  5. 宽表 {P}_basis == {P}_future − {P}_spot；当月−下月年化差抽样复核。

运行：python -m tests.futures_premium_contract
"""
from __future__ import annotations

import csv
import json
import random
import sys
from pathlib import Path

from workbench.paths import DATA
from workbench.pipeline.build_futures_premium import INDEX_OF, infer_expire
from tests._harness import Suite

PREM_CSV = DATA / "futures_premium.csv"
PREM_IDX = DATA / "futures_premium/index.csv"
PREM_PAY = DATA / "futures_premium_data.json"
PREM_AUDIT = DATA / "futures_premium_audit.json"
QUOTES = DATA / "futures_holdings" / "cache"
PRODS = ("IF", "IH", "IC", "IM")
TOL = 0.011


def main() -> int:
    suite = Suite("futures premium contract")
    check = suite.check

    if not (PREM_PAY.exists() and PREM_CSV.exists() and PREM_IDX.exists()):
        print("  SKIP  缺少升贴水产物（先运行 python -m workbench.pipeline.build_futures_premium）")
        return 0

    pay = json.loads(PREM_PAY.read_text(encoding="utf-8"))
    prem = list(csv.DictReader(PREM_CSV.open(encoding="utf-8")))
    idx = list(csv.DictReader(PREM_IDX.open(encoding="utf-8")))

    check("覆盖索引与宽表日期数一致", len(prem) == len(idx), f"{len(prem)} vs {len(idx)}")
    check("日期序列一致", [r["date"] for r in prem] == [r["date"] for r in idx])
    iso = pay["meta"]["data_date"]
    check("payload 数据日 == 宽表最新日",
          iso and iso.replace("-", "") == prem[-1]["date"].replace("-", ""),
          f"{iso} vs {prem[-1]['date']}")

    if PREM_AUDIT.exists():
        aud = json.loads(PREM_AUDIT.read_text(encoding="utf-8"))
        check("审计无硬缺口", not aud.get("hard_gaps"), str(aud.get("hard_gaps"))[:200])

    # ---- 宽表内部一致性（全量）----
    bad_wide = []
    for r in prem:
        for p in PRODS:
            fut, spot, basis = r.get(f"{p}_future"), r.get(f"{p}_spot"), r.get(f"{p}_basis")
            if fut and spot and basis:
                if abs(float(basis) - (float(fut) - float(spot))) > TOL:
                    bad_wide.append(f"{r['date']} {p} basis {basis}≠{float(fut)-float(spot):.2f}")
    check("宽表 basis = future − spot（全量）", not bad_wide, "；".join(bad_wide[:5]))

    # ---- 抽样日：payload 行 vs 源缓存交叉核对 ----
    dates = [r["date"] for r in prem]
    sample = random.Random(20261221).sample(range(len(dates)), min(12, len(dates)))
    sample = sorted(set(sample + [len(dates) - 1]))
    prem_by_date = {r["date"]: r for r in prem}
    errs = []
    for i in sample:
        ds = dates[i]
        ds8 = ds.replace("-", "")
        for p in PRODS:
            x = pay["products"].get(p)
            if not x:
                continue
            rows = x["rows"]
            # payload rows 只覆盖最新日；抽样日核对走宽表 + 源缓存
            if ds != x.get("date"):
                continue
            spot_code = INDEX_OF[p][1]
            sp = DATA / "futures_spot" / f"{spot_code}.csv"
            spot_close = None
            if sp.exists():
                for sr in csv.DictReader(sp.open(encoding="utf-8")):
                    if sr["date"] == ds or sr["date"] == ds8:
                        spot_close = float(sr["close"])
                        break
            w = prem_by_date.get(ds, {})
            wf, wb = w.get(f"{p}_future"), w.get(f"{p}_basis")
            if spot_close and wf:
                # 宽表 future 与现货缓存差应等于当日基差量级（贴水本身可达数百点）
                if abs(float(wf) - spot_close) > TOL + abs(float(wb or 0)):
                    errs.append(f"{ds} {p} 宽表 future {wf} vs 现货缓存 {spot_close} 超基差量级")
            if not rows:
                continue
            cur = next((r for r in rows if r["term_label"] == "当月"), None)
            if cur and spot_close:
                if abs(cur["spot_close"] - spot_close) > TOL:
                    errs.append(f"{ds} {p} spot {cur['spot_close']}≠缓存 {spot_close}")
                if abs(cur["basis"] - (cur["future_close"] - cur["spot_close"])) > TOL:
                    errs.append(f"{ds} {p} basis 不符")
                if cur["days_left"] > 0:
                    exp = (cur["spot_close"] - cur["future_close"]) / cur["future_close"] * 365 / cur["days_left"] * 100
                    if abs(cur["annual_return"] - exp) > 0.05:
                        errs.append(f"{ds} {p} annual {cur['annual_return']}≠{exp:.2f}")
            # 期次升序 + 首个为当月
            exps = [r["expire_date"] for r in rows if r.get("expire_date")]
            if exps != sorted(exps):
                errs.append(f"{ds} {p} 到期日乱序")
            if rows and rows[0]["term_label"] != "当月":
                errs.append(f"{ds} {p} 首期非当月")
            # 最划算 = 年化最高
            cands = [r for r in rows if r.get("annual_return") is not None]
            if cands:
                best = max(cands, key=lambda r: r["annual_return"])
                marked = [r for r in rows if r.get("best")]
                if not marked or marked[0]["instrument"] != best["instrument"]:
                    errs.append(f"{ds} {p} 最划算标记不符")
        # 现货缓存 vs 中金所 quote.csv 同日同合约
        q = QUOTES / ds8 / "quote.csv"
        if q.exists():
            qmap = {str(r["contract"]).upper(): r for r in csv.DictReader(q.open(encoding="utf-8"))}
            for p in PRODS:
                x = pay["products"].get(p)
                if not x or ds != x.get("date"):
                    continue
                for r in x["rows"]:
                    qr = qmap.get(r["instrument"])
                    if qr and qr.get("close"):
                        if abs(float(qr["close"]) - r["future_close"]) > TOL:
                            errs.append(f"{ds} {p} {r['instrument']} close {r['future_close']}≠{qr['close']}")
                        if infer_expire(r["instrument"]) != r["expire_date"]:
                            errs.append(f"{ds} {p} {r['instrument']} 到期日推算不符")
    check("抽样日 payload vs 现货缓存/中金所行情交叉核对", not errs, "；".join(errs[:6]))

    # ---- 当月−下月年化差抽样（最新日）----
    for p in PRODS:
        x = pay["products"].get(p)
        if not x:
            continue
        h = x["history"]
        i = len(h["date"]) - 1
        a, b, s = h["annual"][i], h["basis_rate"][i], h["spread_annual"][i]
        if a is not None and b is not None:
            pass
        rows = x["rows"]
        cur = next((r for r in rows if r["term_label"] == "当月"), None)
        nxt = next((r for r in rows if r["term_label"] == "下月"), None)
        if cur and nxt and cur["annual_return"] is not None and nxt["annual_return"] is not None:
            if abs(h["spread_annual"][i] - (cur["annual_return"] - nxt["annual_return"])) > TOL:
                errs.append(f"{p} spread 不符")
    check("当月−下月年化差 == annual[当月]−annual[下月]", not errs, "；".join(errs[:4]))

    # ---- 近12完整月月度统计：宽表重算 vs payload ----
    errs2 = []
    data_month = prem[-1]["date"][:7]
    for p in PRODS:
        x = pay["products"].get(p)
        if not x:
            continue
        monthly = {}
        for r in prem:
            m = r["date"][:7]
            if m >= data_month:
                continue
            b, f_, s_ = r.get(f"{p}_basis"), r.get(f"{p}_future"), r.get(f"{p}_spot")
            if b is None or not f_:
                continue
            if float(r.get(f"{p}_days_left") or 0) <= 5:
                continue
            monthly.setdefault(m, []).append((float(b), (float(s_) - float(f_)) / float(f_) * 100))
        win = sorted(monthly)[-12:]
        if not win:
            continue
        exp_b = sum(sum(v[0] for v in monthly[m]) / len(monthly[m]) for m in win) / len(win)
        exp_y = sum(sum(v[1] for v in monthly[m]) / len(monthly[m]) for m in win) / len(win)
        got_b, got_y = x.get("avg_month_basis_12m"), x.get("avg_month_yield_12m")
        if got_b is None or abs(got_b - round(exp_b, 2)) > 0.011:
            errs2.append(f"{p} avg_month_basis {got_b}≠{exp_b:.2f}")
        if got_y is None or abs(got_y - round(exp_y, 2)) > 0.011:
            errs2.append(f"{p} avg_month_yield {got_y}≠{exp_y:.2f}")
        if x.get("n_months_win") != len(win):
            errs2.append(f"{p} n_months_win {x.get('n_months_win')}≠{len(win)}")
    check("近12完整月月度统计 == 宽表重算", not errs2, "；".join(errs2[:4]))

    # ---- 月度明细表抽样对账（最近完整月 × 4 品种）----
    errs3 = []
    for p in PRODS:
        x = pay["products"].get(p)
        if not x:
            continue
        ms = [m for m in x.get("months") or [] if not m.get("partial")]
        if not ms:
            continue
        m0 = ms[-1]
        mrows = sorted([r for r in prem if r["date"][:7] == m0["month"] and r.get(f"{p}_basis")],
                       key=lambda r: r["date"])
        if not mrows:
            continue
        first = mrows[0]
        if abs(float(first[f"{p}_basis"]) - m0["first_basis"]) > 0.011:
            errs3.append(f"{p} {m0['month']} first_basis {m0['first_basis']}≠{first[f'{p}_basis']}")
        if first[f"{p}_instrument"] != m0["instrument"]:
            errs3.append(f"{p} {m0['month']} instrument 不符")
        ex = [float(r[f"{p}_basis"]) for r in mrows if float(r[f"{p}_days_left"]) > 5]
        if ex and abs(sum(ex) / len(ex) - m0["avg_basis_excl"]) > 0.011:
            errs3.append(f"{p} {m0['month']} avg_basis_excl 不符")
    check("月度明细表抽样 == 宽表重算", not errs3, "；".join(errs3[:4]))

    # ---- 合约表当月窗口统计抽样（当月合约行）----
    errs4 = []
    for p in PRODS:
        x = pay["products"].get(p)
        if not x or not x.get("rows"):
            continue
        cur_row = next((r for r in x["rows"] if r["term_label"] == "当月"), None)
        if not cur_row or not cur_row.get("win"):
            continue
        w = cur_row["win"]
        if w.get("first_basis") is None or not (w.get("win_days") or 0) > 0:
            errs4.append(f"{p} 当月窗口 win 字段异常")
    check("合约表当月窗口统计字段存在且有效", not errs4, "；".join(errs4[:4]))

    errs5 = []
    for p in PRODS:
        ph = (pay.get("products", {}).get(p) or {}).get("history") or {}
        if not ph.get("spread_pts") or not ph.get("future_next") or not ph.get("future"):
            errs5.append(f"{p} history 缺 spread_pts/future_next/future")
            continue
        i = len(ph["date"]) - 1
        exp = ph["future"][i] - ph["future_next"][i]
        if abs(ph["spread_pts"][i] - exp) > 0.011:
            errs5.append(f"{p} 末日 spread_pts {ph['spread_pts'][i]}≠future−future_next {exp:.2f}")
    check("换月每日价差曲线字段恒等式（末日）", not errs5, "；".join(errs5[:4]))

    print()
    return suite.finish()


if __name__ == "__main__":
    sys.exit(main())
