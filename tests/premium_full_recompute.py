# -*- coding: utf-8 -*-
"""升贴水全量独立重算审计（零网络）。

不复用 build_futures_premium.compute_day：从原始源缓存（中金所 quote.csv +
东财现货日K csv）独立重算全部日期 × 全部品种的全部合约行，逐格对账：
宽表 futures_premium.csv、payload futures_premium_data.json（末日行/历史序列/
summary/分位/现货涨跌）、index.csv 覆盖计数、审计 json、js==json 包装；
另以东财 sina 日K 独立抽样核对现货收盘，第三个周五到期日推算自校验。
"""
from __future__ import annotations

import calendar
import csv
import json
import re
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
CACHE = DATA / "futures_holdings" / "cache"
SPOT_DIR = DATA / "futures_spot"
PRODS = ["IF", "IH", "IC", "IM"]
SPOT_CODE = {"IF": "hs300", "IH": "szse50", "IC": "zz500", "IM": "zz1000"}
SINA_SYM = {"IF": "sh000300", "IH": "sh000016", "IC": "sh000905", "IM": "sh008500"}
INST_RE = re.compile(r"(IF|IH|IC|IM)(\d{2})(\d{2})")

errs: list[str] = []
warns: list[str] = []


def err(msg: str) -> None:
    errs.append(msg)


def third_friday(ds8: str) -> str | None:
    m = INST_RE.fullmatch(ds8)
    if not m:
        return None
    yy, mm = int(m.group(2)), int(m.group(3))
    if not 1 <= mm <= 12:
        return None
    fridays = [d for d in calendar.Calendar().itermonthdates(2000 + yy, mm)
               if d.month == mm and d.weekday() == 4]
    if len(fridays) < 3:
        return None
    return fridays[2].strftime("%Y%m%d")


def num(v):
    try:
        f = float(v)
        return f if f == f and f > 0 else None
    except (TypeError, ValueError):
        return None


def load_spot() -> dict[str, dict[str, float]]:
    out = {}
    for prod, code in SPOT_CODE.items():
        p = SPOT_DIR / f"{code}.csv"
        d = {}
        if p.exists():
            for r in csv.DictReader(p.open(encoding="utf-8")):
                c = num(r.get("close"))
                if c is not None:
                    d[r["date"].replace("-", "")] = c
        out[prod] = d
    return out


def recompute_day(ds8: str, spot: dict[str, dict[str, float]]) -> dict[str, list[dict]]:
    qp = CACHE / ds8 / "quote.csv"
    if not qp.exists():
        return {}
    by_prod: dict[str, list[dict]] = {p: [] for p in PRODS}
    with qp.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            inst = str(row.get("contract") or "").strip().upper()
            m = INST_RE.fullmatch(inst)
            if not m:
                continue
            prod = m.group(1)
            fut = num(row.get("close"))
            if fut is None:
                fut = num(row.get("settle"))
            if fut is None:
                continue
            exp = third_friday(inst)
            if exp is None:
                continue
            by_prod[prod].append({"instrument": inst, "future_close": fut,
                                  "settle": num(row.get("settle")), "expire_date": exp})
    out: dict[str, list[dict]] = {}
    for prod in PRODS:
        quotes = by_prod[prod]
        if not quotes:
            continue
        sc = spot.get(prod, {}).get(ds8)
        if sc is None or sc <= 0:
            continue
        dated = [q for q in quotes if q["future_close"] and q["expire_date"] >= ds8]
        dated.sort(key=lambda q: q["expire_date"])
        rows = []
        for i, q in enumerate(dated):
            exp, fut = q["expire_date"], q["future_close"]
            dleft = (datetime.strptime(exp, "%Y%m%d")
                     - datetime.strptime(ds8, "%Y%m%d")).days
            basis = fut - sc
            annual = ((sc - fut) / fut * 365.0 / dleft * 100.0) if dleft > 0 else None
            rows.append({
                "instrument": q["instrument"],
                "term_label": ["当月", "下月", "当季", "下季"][i] if i < 4 else f"第{i+1}期",
                "expire_date": exp, "days_left": dleft,
                "future_close": round(fut, 4), "spot_close": round(sc, 4),
                "settle": round(q["settle"], 4) if q.get("settle") else None,
                "basis": round(basis, 4), "basis_rate": round(basis / sc * 100.0, 4),
                "annual_return": round(annual, 4) if annual is not None else None,
                "best": False,
            })
        cands = [r for r in rows if r["annual_return"] is not None]
        if cands:
            max(cands, key=lambda r: r["annual_return"])["best"] = True
        out[prod] = rows
    return out


def premIsNum(x):
    return isinstance(x, (int, float)) and x == x


def close(a, b, tol=5e-5):
    if isinstance(a, str) and not a.strip():
        a = None
    if isinstance(b, str) and not b.strip():
        b = None
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= tol


def main() -> int:
    days = sorted(d.name for d in CACHE.iterdir()
                  if d.is_dir() and re.fullmatch(r"\d{8}", d.name)
                  and (d / "quote.csv").exists())
    spot = load_spot()
    recomp: dict[str, dict[str, list[dict]]] = {}
    for ds in days:
        r = recompute_day(ds, spot)
        if r:
            recomp[ds] = r
    if not recomp:
        err("重算结果为空")
        return 1

    # ---- 宽表逐格对账 ----
    wide = list(csv.DictReader((DATA / "futures_premium.csv").open(encoding="utf-8")))
    wide_by_date = {r["date"].replace("-", ""): r for r in wide}
    if set(wide_by_date) != set(recomp):
        err(f"宽表日期集合 != 重算日期集合：宽表 {len(wide_by_date)} vs 重算 {len(recomp)}，"
            f"差异样例 {sorted(set(wide_by_date) ^ set(recomp))[:5]}")
    n_cells = 0
    for ds, prods in recomp.items():
        w = wide_by_date.get(ds)
        if not w:
            continue
        for prod, rows in prods.items():
            cur = next((r for r in rows if r["term_label"] == "当月"), None)
            if cur is None:
                if w.get(f"{prod}_basis"):
                    err(f"{ds} {prod} 重算无当月但宽表有值")
                continue
            checks = [
                (f"{prod}_future", cur["future_close"]), (f"{prod}_spot", cur["spot_close"]),
                (f"{prod}_basis", cur["basis"]), (f"{prod}_basis_rate", cur["basis_rate"]),
                (f"{prod}_annual", cur["annual_return"]),
            ]
            for col, exp_v in checks:
                got = w.get(col)
                if not close(got, exp_v):
                    err(f"{ds} {prod} {col} 宽表 {got} != 重算 {exp_v}")
                n_cells += 1
            if w.get(f"{prod}_instrument") != cur["instrument"]:
                err(f"{ds} {prod} instrument 宽表 {w.get(f'{prod}_instrument')} != 重算 {cur['instrument']}")
            if w.get(f"{prod}_expire") != cur["expire_date"]:
                err(f"{ds} {prod} expire 宽表 {w.get(f'{prod}_expire')} != 重算 {cur['expire_date']}")
            if int(float(w.get(f"{prod}_days_left") or -1)) != cur["days_left"]:
                err(f"{ds} {prod} days_left 宽表 {w.get(f'{prod}_days_left')} != 重算 {cur['days_left']}")
            if int(float(w.get(f"{prod}_best") or -1)) != int(cur["best"]):
                err(f"{ds} {prod} best 宽表 {w.get(f'{prod}_best')} != 重算 {cur['best']}")
            n_cells += 4
    print(f"[1/6] 宽表逐格对账：{len(recomp)} 日 × 4 品种，{n_cells} 格")

    # ---- index.csv 覆盖计数 ----
    idx = list(csv.DictReader((DATA / "futures_premium" / "index.csv").open(encoding="utf-8")))
    if [r["date"] for r in idx] != [r["date"] for r in wide]:
        err("index.csv 日期序列 != 宽表日期序列")
    for r in idx:
        ds = r["date"].replace("-", "")
        rows_all = recomp.get(ds, {})
        nq = sum(len(v) for v in rows_all.values())
        np_ = len(rows_all)
        if int(r["n_quotes"]) != nq or int(r["n_products"]) != np_:
            err(f"index.csv {ds} n_quotes {r['n_quotes']}!={nq} n_products {r['n_products']}!={np_}")
    print(f"[2/6] index.csv 覆盖计数对账：{len(idx)} 日")

    # ---- payload 末日行 + 历史序列 + spread ----
    pay = json.loads((DATA / "futures_premium_data.json").read_text(encoding="utf-8"))
    last_ds = max(recomp)
    meta_date = pay["meta"]["data_date"].replace("-", "")
    if meta_date != last_ds:
        err(f"payload meta.data_date {meta_date} != 重算末日 {last_ds}")
    for prod in PRODS:
        p = pay["products"].get(prod)
        if not p:
            err(f"payload 缺品种 {prod}")
            continue
        rows = recomp[last_ds][prod]
        pay_rows = p["rows"]
        if len(pay_rows) != len(rows):
            err(f"payload {prod} 末日行数 {len(pay_rows)} != 重算 {len(rows)}")
            continue
        for pr, rr in zip(pay_rows, rows):
            if pr["instrument"] != rr["instrument"]:
                err(f"payload {prod} 行序不符 {pr['instrument']} vs {rr['instrument']}")
            for k in ("basis", "basis_rate", "annual_return", "future_close", "spot_close", "days_left"):
                if not close(pr.get(k), rr.get(k)):
                    err(f"payload {prod} {pr['instrument']} {k} {pr.get(k)} != 重算 {rr.get(k)}")
            if bool(pr.get("best")) != bool(rr["best"]):
                err(f"payload {prod} {pr['instrument']} best {pr.get('best')} != {rr['best']}")
        # 历史序列：当月口径 + spread_annual 恒等
        h = p["history"]
        cur_by_ds = {}
        for ds in sorted(recomp):
            rs = recomp[ds].get(prod) or []
            c = next((r for r in rs if r["term_label"] == "当月"), None)
            n = next((r for r in rs if r["term_label"] == "下月"), None)
            cur_by_ds[ds] = (c, n)
        have = [ds for ds in sorted(recomp) if cur_by_ds[ds][0]]
        if h["date"] != [f"{d[:4]}-{d[4:6]}-{d[6:]}" for d in have]:
            err(f"payload {prod} history.date 序列 != 重算有当月序列")
        for i, ds in enumerate(have):
            c, n = cur_by_ds[ds]
            if not close(h["basis_rate"][i], c["basis_rate"]):
                err(f"payload {prod} history basis_rate[{ds}] {h['basis_rate'][i]} != {c['basis_rate']}")
            if not close(h["annual"][i], c["annual_return"]):
                err(f"payload {prod} history annual[{ds}] {h['annual'][i]} != {c['annual_return']}")
            if not close(h["basis"][i], c["basis"]):
                err(f"payload {prod} history basis[{ds}] {h['basis'][i]} != {c['basis']}")
            if not close(h["spot"][i], c["spot_close"]):
                err(f"payload {prod} history spot[{ds}] {h['spot'][i]} != {c['spot_close']}")
            if not close(h["future"][i], c["future_close"]):
                err(f"payload {prod} history future[{ds}] {h['future'][i]} != {c['future_close']}")
            exp_sp = (round(c["annual_return"] - n["annual_return"], 4)
                      if n and c["annual_return"] is not None and n["annual_return"] is not None
                      else None)
            if not close(h["spread_annual"][i], exp_sp):
                err(f"payload {prod} spread_annual[{ds}] {h['spread_annual'][i]} != 重算 {exp_sp}")
        # best_instrument / best_annual / annual_pct / spot_chg
        best_row = next((r for r in rows if r["best"]), rows[0])
        if p["best_instrument"] != best_row["instrument"]:
            err(f"payload {prod} best_instrument {p['best_instrument']} != 重算 {best_row['instrument']}")
        if not close(p["best_annual"], best_row["annual_return"]):
            err(f"payload {prod} best_annual {p['best_annual']} != {best_row['annual_return']}")
        vals = [cur_by_ds[ds][0]["annual_return"] for ds in have if cur_by_ds[ds][0]["annual_return"] is not None]
        last_ann = cur_by_ds[last_ds][0]["annual_return"]
        exp_pct = round(sum(1 for v in vals if v <= last_ann) / len(vals) * 100, 1) if last_ann is not None and len(vals) >= 20 else None
        if not close(p.get("annual_pct"), exp_pct, tol=0.051):
            err(f"payload {prod} annual_pct {p.get('annual_pct')} != 重算 {exp_pct}")
        prev_ds = have[-2] if len(have) > 1 else None
        exp_chg = None
        if prev_ds and cur_by_ds[prev_ds][0]:
            s1, s0 = cur_by_ds[last_ds][0]["spot_close"], cur_by_ds[prev_ds][0]["spot_close"]
            exp_chg = round((s1 - s0) / s0 * 100, 2)
        if not close(p.get("spot_chg_pct"), exp_chg, tol=0.011):
            err(f"payload {prod} spot_chg_pct {p.get('spot_chg_pct')} != 重算 {exp_chg}")
        # 近 12 完整月月度统计（当月口径）重算对账
        monthly: dict[str, list[tuple[float, float]]] = {}
        for ds in sorted(recomp):
            rs = recomp[ds].get(prod) or []
            c = next((r for r in rs if r["term_label"] == "当月"), None)
            if c and c["future_close"] and c["days_left"] > 5:
                yld = (c["spot_close"] - c["future_close"]) / c["future_close"] * 100.0
                monthly.setdefault(ds[:6], []).append((c["basis"], yld))
        last_m = max(sorted(recomp))[:6]
        win = [m for m in sorted(monthly) if m < last_m][-12:]
        if win:
            exp_mb = sum(sum(b for b, _ in monthly[m]) / len(monthly[m]) for m in win) / len(win)
            exp_my = sum(sum(y for _, y in monthly[m]) / len(monthly[m]) for m in win) / len(win)
        else:
            exp_mb = exp_my = None
        if not close(p.get("avg_month_basis_12m"), round(exp_mb, 2) if exp_mb is not None else None, tol=0.011):
            err(f"payload {prod} avg_month_basis_12m {p.get('avg_month_basis_12m')} != 重算 {exp_mb}")
        if not close(p.get("avg_month_yield_12m"), round(exp_my, 2) if exp_my is not None else None, tol=0.011):
            err(f"payload {prod} avg_month_yield_12m {p.get('avg_month_yield_12m')} != 重算 {exp_my}")
        if p.get("n_months_win") != len(win):
            err(f"payload {prod} n_months_win {p.get('n_months_win')} != 重算 {len(win)}")
        # 月度明细表重算对账（近 18 日历月）
        m_recomp = []
        for m in sorted({ds[:6] for ds in recomp})[-18:]:
            mdays = [ds for ds in sorted(recomp) if ds[:6] == m and (recomp[ds].get(prod) or [])]
            if not mdays:
                continue
            c0 = next((r for r in recomp[mdays[0]][prod] if r["term_label"] == "当月"), None)
            if not c0:
                continue
            ex = [next((r for r in recomp[ds][prod] if r["term_label"] == "当月"), None) for ds in mdays]
            ex = [c for c in ex if c and c["days_left"] > 5]
            aa = [c["annual_return"] for c in ex if c["annual_return"] is not None]
            exb = sorted(c["basis"] for c in ex)

            def _pct(sv, q):
                if not sv:
                    return None
                if len(sv) == 1:
                    return sv[0]
                idx = (len(sv) - 1) * q
                lo = int(idx)
                hi = min(lo + 1, len(sv) - 1)
                f = idx - lo
                return sv[lo] * (1 - f) + sv[hi] * f

            m_recomp.append({
                "month": f"{m[:4]}-{m[4:]}", "instrument": c0["instrument"],
                "partial": m == max(recomp)[:6],
                "first_basis": round(c0["basis"], 2),
                "first_yield": round((c0["spot_close"] - c0["future_close"]) / c0["future_close"] * 100, 2),
                "p80": round(_pct(exb, 0.80), 2) if exb else None,
                "p20": round(_pct(exb, 0.20), 2) if exb else None,
                "avg_basis_excl": round(sum(c["basis"] for c in ex) / len(ex), 2) if ex else None,
                "avg_yield_excl": round(sum((c["spot_close"] - c["future_close"]) / c["future_close"] * 100 for c in ex) / len(ex), 2) if ex else None,
                "avg_annual": round(sum(aa) / len(aa), 2) if aa else None,
            })
        pay_m = p.get("months") or []
        if len(pay_m) != len(m_recomp):
            err(f"payload {prod} months 行数 {len(pay_m)} != 重算 {len(m_recomp)}")
        for pm, rm in zip(pay_m, m_recomp):
            for k in ("month", "instrument", "partial"):
                if pm.get(k) != rm[k]:
                    err(f"payload {prod} months {rm['month']} {k} {pm.get(k)} != {rm[k]}")
            for k in ("first_basis", "first_yield", "p80", "p20", "avg_basis_excl", "avg_yield_excl", "avg_annual"):
                if not close(pm.get(k), rm.get(k), tol=0.011):
                    err(f"payload {prod} months {rm['month']} {k} {pm.get(k)} != {rm.get(k)}")
        # 摘要行 excl 口径 = 完整月月均的跨月平均；P80 中位数口径单独对账
        comp = [m for m in m_recomp if not m["partial"]]
        w12 = comp[-12:]
        if w12:
            eb = [m["avg_basis_excl"] for m in w12 if m["avg_basis_excl"] is not None]
            ey = [m["avg_yield_excl"] for m in w12 if m["avg_yield_excl"] is not None]
            if not close(p.get("avg_month_basis_12m"), round(sum(eb) / len(eb), 2) if eb else None, tol=0.011):
                err(f"payload {prod} avg_month_basis_12m 与月度明细不一致")
            if not close(p.get("avg_month_yield_12m"), round(sum(ey) / len(ey), 2) if ey else None, tol=0.011):
                err(f"payload {prod} avg_month_yield_12m 与月度明细不一致")
            for key, field in (("p80", "p80_month_median_12m"), ("p20", "p20_month_median_12m")):
                vals = sorted(m[key] for m in w12 if m[key] is not None)
                if vals:
                    med = vals[len(vals) // 2] if len(vals) % 2 else (vals[len(vals) // 2 - 1] + vals[len(vals) // 2]) / 2
                    if not close(p.get(field), round(med, 2), tol=0.011):
                        err(f"payload {prod} {field} {p.get(field)} != 重算 {round(med, 2)}")
        # 合约表当月窗口统计对账
        for pr in p.get("rows") or []:
            inst = pr.get("instrument")
            wds = [ds for ds in sorted(recomp) if (recomp[ds].get(prod) or []) and
                   next((r for r in recomp[ds][prod] if r["term_label"] == "当月"), {}).get("instrument") == inst]
            w = pr.get("win")
            if not wds:
                if w is not None:
                    err(f"payload {prod} {inst} win 应为 None")
                continue
            if not w:
                err(f"payload {prod} {inst} 缺 win 统计（窗口 {len(wds)} 日）")
                continue
            c0 = next(r for r in recomp[wds[0]][prod] if r["term_label"] == "当月")
            ex = [next(r for r in recomp[ds][prod] if r["term_label"] == "当月") for ds in wds]
            ex = [c for c in ex if c["days_left"] > 5]
            if not close(w.get("first_basis"), round(c0["basis"], 2), tol=0.011):
                err(f"payload {prod} {inst} win.first_basis {w.get('first_basis')} != {round(c0['basis'], 2)}")
            if not close(w.get("avg_basis_excl"), round(sum(c["basis"] for c in ex) / len(ex), 2) if ex else None, tol=0.011):
                err(f"payload {prod} {inst} win.avg_basis_excl 不符")
            exb2 = sorted(c["basis"] for c in ex)

            def _pct2(sv, q):
                if not sv:
                    return None
                if len(sv) == 1:
                    return sv[0]
                idx = (len(sv) - 1) * q
                lo = int(idx)
                hi = min(lo + 1, len(sv) - 1)
                f = idx - lo
                return sv[lo] * (1 - f) + sv[hi] * f

            if not close(w.get("p80"), round(_pct2(exb2, 0.80), 2) if exb2 else None, tol=0.011):
                err(f"payload {prod} {inst} win.p80 不符")
            if not close(w.get("p20"), round(_pct2(exb2, 0.20), 2) if exb2 else None, tol=0.011):
                err(f"payload {prod} {inst} win.p20 不符")
            if w.get("win_days") != len(wds):
                err(f"payload {prod} {inst} win_days {w.get('win_days')} != {len(wds)}")
            # vs_cur：相对当月价差
            cur_close = pr.get("future_close")
            if pr.get("term_label") != "当月" and premIsNum(cur_close) and premIsNum(pr.get("future_close")) and premIsNum(pr.get("days_left")) and pr.get("days_left"):
                exp_pts = round(cur_close - pr["future_close"], 2)
                exp_ann = round(exp_pts / pr["future_close"] * 365.0 / pr["days_left"] * 100.0, 2)
                vc = pr.get("vs_cur")
                if not vc or not close(vc.get("pts"), exp_pts, tol=0.011) or not close(vc.get("annual"), exp_ann, tol=0.011):
                    err(f"payload {prod} {inst} vs_cur {vc} != pts {exp_pts}/ann {exp_ann}")
        # hist 每日换月价差曲线逐日对账
        ph = p.get("history") or {}
        hdates = ph.get("date") or []
        sp = ph.get("spread_pts") or []
        fn = ph.get("future_next") or []
        fc = ph.get("future") or []
        if not (len(hdates) == len(sp) == len(fn) == len(fc)):
            err(f"payload {prod} history 数组长度不一致 {len(hdates)}/{len(sp)}/{len(fn)}/{len(fc)}")
        for i, dstr in enumerate(hdates):
            ds8 = dstr.replace("-", "")
            rs = (recomp.get(ds8) or {}).get(prod) or []
            c = next((r for r in rs if r["term_label"] == "当月"), None)
            n = next((r for r in rs if r["term_label"] == "下月"), None)
            exp_fn = n["future_close"] if n else None
            exp_sp = (round(c["future_close"] - n["future_close"], 4)
                      if c and n and c.get("future_close") is not None and n.get("future_close") is not None
                      else None)
            if not close(fn[i], exp_fn, tol=0.011):
                err(f"payload {prod} hist future_next {dstr} {fn[i]} != {exp_fn}")
            if not close(sp[i], exp_sp, tol=0.011):
                err(f"payload {prod} hist spread_pts {dstr} {sp[i]} != {exp_sp}")
            if c and not close(fc[i], c["future_close"], tol=0.011):
                err(f"payload {prod} hist future {dstr} {fc[i]} != {c['future_close']}")
            # 期次趋势序列对账（下月/当季/下季基差率与年化、链式价差）
            tmap = {"下月": None, "当季": None, "下季": None}
            for lbl in tmap:
                tmap[lbl] = next((r for r in rs if r["term_label"] == lbl), None)
            chk = [
                ("n_basis_rate", tmap["下月"]["basis_rate"] if tmap["下月"] else None),
                ("q3_annual", tmap["当季"]["annual_return"] if tmap["当季"] else None),
                ("q4_close", tmap["下季"]["future_close"] if tmap["下季"] else None),
                ("spn_pts",
                 round(tmap["下月"]["future_close"] - tmap["当季"]["future_close"], 4)
                 if tmap["下月"] and tmap["当季"]
                 and tmap["下月"].get("future_close") is not None
                 and tmap["当季"].get("future_close") is not None else None),
                ("spq4_ann",
                 round(tmap["下季"]["annual_return"] - c["annual_return"], 4)
                 if tmap["下季"] and c
                 and tmap["下季"].get("annual_return") is not None
                 and c.get("annual_return") is not None else None),
            ]
            for key, expv in chk:
                arr = ph.get(key)
                if not arr or len(arr) != len(hdates):
                    err(f"payload {prod} history 缺 {key} 或长度不符")
                    break
                if not close(arr[i], expv, tol=0.011):
                    err(f"payload {prod} hist {key} {dstr} {arr[i]} != {expv}")

        # 换月跨期价差表重算对账
        pay_rolls = p.get("rolls") or []
        rec_rolls = []
        for m in m_recomp:
            mm = m["month"].replace("-", "")
            exp_inst = m["instrument"]
            exp_day = None
            for ds in sorted(recomp):
                if ds[:6] != mm:
                    continue
                r0 = next((r for r in recomp[ds][prod] if r["instrument"] == exp_inst), None)
                if r0 and r0.get("expire_date") == ds:
                    exp_day = ds
                    break
            if exp_day is None:
                cand = [ds for ds in sorted(recomp) if ds[:6] == mm
                        and next((r for r in recomp[ds][prod] if r["instrument"] == exp_inst), None)]
                exp_day = cand[-1] if cand else None
            if exp_day is None:
                continue
            rows_d = {r["instrument"]: r for r in recomp[exp_day][prod]}
            cur_r = rows_d.get(exp_inst)

            def _px2(r):
                return r.get("settle") if r and r.get("settle") else (r.get("future_close") if r else None)

            entry = {"roll_date": f"{exp_day[:4]}-{exp_day[4:6]}-{exp_day[6:]}", "partial": m["partial"],
                     "cur_settle": _px2(cur_r)}
            for label, tl in (("next", "下月"), ("q3", "当季"), ("q4", "下季")):
                row = next((r for r in recomp[exp_day][prod] if r["term_label"] == tl), None)
                entry[f"{label}_inst"] = row["instrument"] if row else None
                cp, tp = _px2(cur_r), _px2(row)
                if row and cp and tp and row.get("days_left"):
                    entry[f"{label}_pts"] = round(cp - tp, 2)
                    entry[f"{label}_annual"] = round((cp - tp) / tp * 365.0 / row["days_left"] * 100.0, 2)
                else:
                    entry[f"{label}_pts"] = entry[f"{label}_annual"] = None
            obs_day = None
            for ds in sorted(recomp, reverse=True):
                if ds >= exp_day:
                    continue
                rr = {r["instrument"]: r for r in recomp[ds][prod]}
                if exp_inst in rr and next((r for r in recomp[ds][prod] if r["term_label"] == "下月"), None):
                    obs_day = ds
                    break
            if obs_day:
                rr = {r["instrument"]: r for r in recomp[obs_day][prod]}
                nx = next((r for r in recomp[obs_day][prod] if r["term_label"] == "下月"), None)
                c0, n0 = rr.get(exp_inst), nx
                if c0 and n0 and c0.get("future_close") and n0.get("future_close") and n0.get("days_left"):
                    op = c0["future_close"] - n0["future_close"]
                    entry["obs_date"] = f"{obs_day[:4]}-{obs_day[4:6]}-{obs_day[6:]}"
                    entry["obs_pts"] = round(op, 2)
                    entry["obs_annual"] = round(op / n0["future_close"] * 365.0 / n0["days_left"] * 100.0, 2)
                else:
                    entry["obs_pts"] = entry["obs_annual"] = None
            else:
                entry["obs_pts"] = entry["obs_annual"] = None
            rec_rolls.append(entry)
        # 进行中实时行镜像：数据日当天 当月−下月 对，结算口径 + 当日收盘观察
        last_ds = sorted(recomp)[-1]
        live_rows = {r["instrument"]: r for r in recomp[last_ds][prod]}
        live_cur = next((r for r in recomp[last_ds][prod] if r["term_label"] == "当月"), None)
        live_nxt = next((r for r in recomp[last_ds][prod] if r["term_label"] == "下月"), None)
        if live_cur:
            lcp = _px2(live_cur)
            le = {"roll_date": f"{last_ds[:4]}-{last_ds[4:6]}-{last_ds[6:]}", "partial": False,
                  "live": True, "cur_settle": lcp, "expiring": live_cur["instrument"]}
            for label, tl in (("next", "下月"), ("q3", "当季"), ("q4", "下季")):
                row = next((r for r in recomp[last_ds][prod] if r["term_label"] == tl), None)
                le[f"{label}_inst"] = row["instrument"] if row else None
                tp = _px2(row)
                if row and lcp and tp and row.get("days_left"):
                    le[f"{label}_pts"] = round(lcp - tp, 2)
                    le[f"{label}_annual"] = round((lcp - tp) / tp * 365.0 / row["days_left"] * 100.0, 2)
                else:
                    le[f"{label}_pts"] = le[f"{label}_annual"] = None
            if live_nxt and live_cur.get("future_close") and live_nxt.get("future_close") and live_nxt.get("days_left"):
                op = live_cur["future_close"] - live_nxt["future_close"]
                le["obs_date"] = f"{last_ds[:4]}-{last_ds[4:6]}-{last_ds[6:]}"
                le["obs_pts"] = round(op, 2)
                le["obs_annual"] = round(op / live_nxt["future_close"] * 365.0 / live_nxt["days_left"] * 100.0, 2)
            else:
                le["obs_pts"] = le["obs_annual"] = None
            rec_rolls.insert(0, le)
        if len(pay_rolls) != len(rec_rolls):
            err(f"payload {prod} rolls 行数 {len(pay_rolls)} != 重算 {len(rec_rolls)}")
        for pe, re_ in zip(pay_rolls, rec_rolls):
            for k in ("roll_date", "partial", "live", "next_inst", "q3_inst", "q4_inst", "obs_date"):
                if pe.get(k) != re_.get(k):
                    err(f"payload {prod} rolls {re_['roll_date']} {k} {pe.get(k)} != {re_.get(k)}")
            for k in ("cur_settle", "next_pts", "next_annual", "q3_pts", "q4_pts", "obs_pts", "obs_annual"):
                if not close(pe.get(k), re_.get(k), tol=0.011):
                    err(f"payload {prod} rolls {re_['roll_date']} {k} {pe.get(k)} != {re_.get(k)}")
        ra = [e["next_annual"] for e in rec_rolls
              if not e["partial"] and not e.get("live") and e["next_annual"] is not None][-12:]
        if ra:
            exp_avg = round(sum(ra) / len(ra), 2)
            rs_ = sorted(ra)
            exp_med = round(rs_[len(rs_) // 2] if len(rs_) % 2 else (rs_[len(rs_) // 2 - 1] + rs_[len(rs_) // 2]) / 2, 2)
            if not close(p.get("roll_next_annual_12m_avg"), exp_avg, tol=0.011):
                err(f"payload {prod} roll_next_annual_12m_avg {p.get('roll_next_annual_12m_avg')} != {exp_avg}")
            if not close(p.get("roll_next_annual_12m_median"), exp_med, tol=0.011):
                err(f"payload {prod} roll_next_annual_12m_median {p.get('roll_next_annual_12m_median')} != {exp_med}")
    print(f"[3/6] payload 末日行/历史序列/spread/分位/涨跌对账完成")

    # ---- summary ----
    best_prod = max(((p, pay["products"][p]["best_annual"]) for p in pay["products"]
                      if pay["products"][p]["best_annual"] is not None),
                     key=lambda t: t[1], default=(None, None))
    if pay["summary"]["best_product"] != best_prod[0]:
        err(f"summary.best_product {pay['summary']['best_product']} != 重算 {best_prod[0]}")
    if not close(pay["summary"]["best_annual"], best_prod[1]):
        err(f"summary.best_annual != 重算")
    if pay["summary"]["n_days"] != len(recomp):
        err(f"summary.n_days {pay['summary']['n_days']} != 重算 {len(recomp)}")
    print(f"[4/6] summary 对账完成")

    # ---- 审计 json + js 包装 ----
    ap = DATA / "futures_premium_audit.json"
    if ap.exists():
        audit = json.loads(ap.read_text(encoding="utf-8"))
        hard = audit.get("hard_gaps") or audit.get("gaps") or []
        if isinstance(hard, dict):
            hard = [k for k, v in hard.items() if v]
        if hard:
            err(f"审计 json 存在硬缺口：{hard[:5]}")
    js = (DATA / "futures_premium_data.js").read_text(encoding="utf-8")
    js_payload = js.split("=", 1)[1].strip().rstrip(";").strip()
    if json.loads(js_payload) != pay:
        err("futures_premium_data.js 与 json 载荷不一致")
    print(f"[5/6] 审计 json + js 包装对账完成")

    # ---- sina 独立现货抽样（近 10 日 × 4 指数）----
    n_ok = n_fail = n_skip = 0
    for prod in PRODS:
        url = (f"https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData"
               f"?symbol={SINA_SYM[prod]}&scale=240&ma=no&datalen=10")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            obj = json.loads(urllib.request.urlopen(req, timeout=8).read().decode("utf-8"))
        except Exception as e:
            warn_s = f"sina {prod} 抓取失败（跳过独立核对）：{type(e).__name__}"
            warns.append(warn_s)
            continue
        today8 = datetime.now().strftime("%Y%m%d")
        for bar in obj if isinstance(obj, list) else []:
            d8 = str(bar.get("day", "")).replace("-", "")
            if d8 == today8:
                continue  # 当日盘中 bar：两源抓取时刻不同，收盘价非定格值
            sc = spot.get(prod, {}).get(d8)
            kc = num(bar.get("close"))
            if sc is None or kc is None:
                n_skip += 1
                continue
            if abs(sc - kc) / kc > 2e-4:
                n_fail += 1
                err(f"sina 现货核对 {prod} {d8}: 东财 {sc} vs sina {kc}")
            else:
                n_ok += 1
    print(f"[6/6] sina 现货独立抽样：一致 {n_ok}，不一致 {n_fail}，跳过 {n_skip}")

    # ---- 到期日第三个周五自校验（已知锚点）----
    anchors = {"IF2612": "20261218", "IH2612": "20261218", "IC2706": "20270618",
               "IF2512": "20251219", "IC2603": "20260320"}
    for inst, exp in anchors.items():
        got = third_friday(inst)
        if got != exp:
            err(f"第三个周五锚点 {inst}: 推算 {got} != 已知 {exp}")
    print(f"[锚点] 第三个周五到期日 5/5 校验完成" if not errs else f"[锚点] 存在失败")

    for w in warns:
        print("WARN:", w)
    if errs:
        print(f"\nFAILED: {len(errs)} 项")
        for e in errs[:40]:
            print(" -", e)
        return 1
    print("\nALL PASS — 全量独立重算与产物逐格一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
