# -*- coding: utf-8 -*-
"""期权专栏收盘管线：逐日合约链落地 + 页面产物 + 与 own_iv 互验门禁。

用法：
    python -m workbench.pipeline.build_option_chain            # 增量（最近 N 个交易日）
    python -m workbench.pipeline.build_option_chain --backfill # 追加 CFFEX + 商品三所全历史链
    python -m workbench.pipeline.build_option_chain --force    # 重建窗口内全部日期

设计基线：docs/OPTION_SECTION_DESIGN.md。口径与源解析统一在 workbench.option_core。
"""
from __future__ import annotations

import copy
import csv
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import pandas as pd

from workbench import option_core as oc
from workbench.config import OPTION_EOD_RETAIN
from workbench.core import (today_tag, atomic_write_text, audit_daily_continuity,
                            stamp_manifest, trade_dates)
from workbench.factor_utils import DATA, write_json_js
from workbench.paths import ROOT


def trade_days():
    d = pd.read_csv(DATA / "mood_hs300.csv")
    col = "date" if "date" in d.columns else d.columns[0]
    ds = pd.to_datetime(d[col], errors="coerce").dropna().dt.strftime("%Y-%m-%d")
    return sorted(x for x in ds if x >= "2015-02-09")


def _build_day(ds, px, force=False):
    if not force and oc.read_eod(ds) is not None:
        return ds, "cached"
    rows, fwd = oc.eod_chain(ds, px)
    if not rows:
        return ds, "empty"
    oc.write_eod(ds, rows, px, fwd)
    return ds, f"{len(rows)} rows"


def _backfill_cffex(dates, px):
    """CFFEX zip 已缓存，全历史链只含 IO/MO/HO（ETF 历史持仓源不给，不回填）。"""
    done = 0
    for ds in dates:
        if ds < "2019-12-01":
            continue
        existing = oc.read_eod(ds)
        if existing and any(r["src"] == "cffex" for r in existing["rows"]):
            continue
        rows = oc.cffex_rows(ds, px)
        if not rows:
            continue
        fwd_new = oc.apply_forwards(rows, px, ds)
        if existing:
            keep = [r for r in existing["rows"] if r["src"] != "cffex"]
            rows = keep + rows
        fwd = {**(existing or {}).get("fwd", {}), **fwd_new}
        oc.write_eod(ds, rows, px, fwd)
        done += 1
    return done


def _backfill_commodity(dates):
    """三所官方日档历史回填（DCE 无历史源，不回填）。起点为各所存档边界。

    逐日推进、日内三所并发抓取（各所整文件独立），每日单次合并写盘避免读改写竞态。
    """
    specs = [("czce", oc.czce_rows, "2017-04-19"),
             ("shfe", oc.shfe_rows, "2023-01-03"),
             ("gfex", oc.gfex_rows, "2022-12-26")]
    done = 0
    with ThreadPoolExecutor(max_workers=3) as ex:
        for ds in dates:
            jobs = [(src, fn) for src, fn, start in specs if ds >= start]
            if not jobs:
                continue
            existing = oc.read_eod(ds)
            have = {r["src"] for r in (existing or {}).get("rows", [])}
            jobs = [(src, fn) for src, fn in jobs if src not in have]
            if not jobs:
                continue
            futs = [ex.submit(fn, ds) for _, fn in jobs]
            new = []
            for f in futs:
                try:
                    new += [r for r in f.result() if r["underlying"] in oc.DEEP_HIST]
                except Exception:
                    continue
            if not new:
                continue
            fwd_new = oc.apply_forwards(new, {}, ds)
            drop = {src for src, _ in jobs}
            rows = [r for r in (existing or {}).get("rows", []) if r["src"] not in drop] + new
            fwd = {**(existing or {}).get("fwd", {}), **fwd_new}
            oc.write_eod(ds, rows, (existing or {}).get("px", {}), fwd)
            done += 1
            if done % 100 == 0:
                oc.log(f"  商品回填 {done} 天（{ds}）")
    return done


def _supplement_dce(latest_ds, dates):
    """DCE 官方接口被拦：sina 当前快照补最新日 m/c/i 链；oi_chg 靠逐日快照差分。

    会话日守卫用完整交易日历：上游 csv 陈旧时不会把新会话快照误标到旧日期。
    """
    if oc.session_date() != latest_ds:
        return 0
    obj = oc.read_eod(latest_ds)
    if not obj:
        return 0
    try:
        rows = oc.dce_rows(latest_ds)
    except Exception as e:
        oc.log(f"DCE 快照补充跳过：{type(e).__name__}: {str(e)[:80]}")
        return 0
    if not rows:
        return 0
    dce_n = len(rows)
    fwd_new = oc.apply_forwards(rows, {}, latest_ds)
    rows = [r for r in obj["rows"] if r["src"] != "dce"] + rows
    fwd = {**obj.get("fwd", {}), **fwd_new}
    oc.write_eod(latest_ds, rows, obj.get("px", {}), fwd)
    return dce_n


def _prune(dates):
    """ETF 链只保留最近 OPTION_EOD_RETAIN 个交易日；含股指/代表品种商品的历史文件保留。

    非代表品种（分层历史的窗口层）随窗口滚动清理，避免全品种历史撑爆磁盘。
    """
    keep_src = {"cffex", "czce", "shfe", "gfex", "dce"}
    if len(dates) <= OPTION_EOD_RETAIN:
        return 0
    cutoff = dates[-OPTION_EOD_RETAIN]
    n = 0
    for stem, p in oc.iter_day_files(oc.EOD):
        if stem >= cutoff:
            continue
        try:
            obj = oc.read_json_any(p)
        except Exception:
            continue
        if any(r["src"] in keep_src and (r["src"] == "cffex" or r["underlying"] in oc.DEEP_HIST)
               for r in obj.get("rows", [])):
            continue
        p.unlink()
        n += 1
    return n


def _em_session_date(dates):
    """东财快照所属会话日：交易时段内=当日，否则=最近一个已收盘交易日。"""
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    if today in dates and now.hour * 60 + now.minute >= 9 * 60 + 15:
        return today
    prior = [d for d in dates if d < today]
    return prior[-1] if prior else None


def _supplement_oi(latest_ds, dates):
    """ETF 官方收盘源无逐合约持仓；用东财 push2 快照补 oi/oi_chg/volume（仅最新日）。

    信任锚按标的：push2 逐合约持仓求和须等于官方每日汇总未平仓（SSE/SZSE stats），
    匹配才回灌该标的；不匹配（周末陈旧等）拒绝并清除该标的旧注入。IV 仍官方口径。
    东财仅保留最近会话快照，历史不回填。
    """
    em_date = _em_session_date(dates)
    if em_date != latest_ds:
        return 0
    obj = oc.read_eod(latest_ds)
    if not obj:
        return 0
    try:
        snap = oc.em_etf_snapshot()
        reg = oc.contract_registry()
        stats = oc.official_oi_stats(latest_ds)
    except Exception as e:
        oc.log(f"东财持仓补充跳过：{type(e).__name__}: {str(e)[:80]}")
        return 0
    sums = {}
    mp = {}
    for q in snap:
        info = reg.get(str(q.get("f12")))
        if not info or info["underlying"] not in oc.TARGETS:
            continue
        code = info["underlying"]
        oi = oc._num(q.get("f108"))
        if oi is None:
            continue
        s = sums.setdefault(code, [0, 0, 0])
        s[0] += oi
        s[1 if info["cp"] == "C" else 2] += oi
        mp[(code, info["expiry"], info["cp"], round(float(q.get("f161") or info["strike"]), 4))] = (
            oi, oc._num(q.get("f163")), oc._num(q.get("f5")))
    trusted = set()
    for code, s in sums.items():
        ref = stats.get(code)
        if ref and ref[0] and abs(s[0] - ref[0]) <= max(2, 0.005 * ref[0]):
            trusted.add(code)
        else:
            oc.log(f"东财 {code} 周末/快照持仓 {s[0]} vs 官方 {ref[0] if ref else None}，不信任")
    n = healed = 0
    for r in obj["rows"]:
        if r.get("src") not in ("sse", "szse"):
            continue
        code = r["underlying"]
        if code in trusted:
            hit = mp.get((code, r["expiry"], r["cp"], round(r["strike"], 4)))
            if hit:
                r["oi"], r["oi_chg"], r["volume"] = hit
                r["oi_src"] = "em"
                n += 1
        elif r.get("oi_src") == "em":
            r["oi"] = r["oi_chg"] = r["volume"] = None
            r.pop("oi_src", None)
            healed += 1
    if n or healed:
        oc.write_eod(latest_ds, obj["rows"], obj.get("px", {}), obj.get("fwd"))
    if healed:
        oc.log(f"清除不可信持仓注入 {healed} 行")
    return n


def _gate(latest_obj, own):
    """链按 own_iv 同口径重算 30 日 IV，逐标的互验；差 >0.5pp 记 warning。

    own_iv 上游仍为现货反推（迁移属 P2 决策），故门禁对 BS 反推源先用链收盘价
    按现货重算 IV，保证同口径比同口径；展示口径（远期）不参与门禁。
    """
    warnings = []
    if not latest_obj:
        return warnings
    ds = latest_obj["date"]
    px = latest_obj.get("px", {})
    ivs = []
    for r in latest_obj["rows"]:
        if r["src"] in ("cffex", "em"):
            v = oc.bs_iv(r.get("close"), px.get(r["underlying"]), r["strike"],
                         oc._T(r["expiry"], ds), r["cp"] == "C")
            ivs.append(v * 100 if v is not None else None)
        else:
            ivs.append(r["iv"])
    df = pd.DataFrame(latest_obj["rows"])
    df["iv"] = ivs
    own_series = own.get("series", {})
    target2own = {"000300": "hs300", "000852": "zz1000", "510050": "50",
                  "510500": "zz500"}
    for code, meta in oc.TARGETS.items():
        g = df[df["underlying"] == code]
        if g.empty:
            continue
        S = latest_obj["px"].get(code)
        iv = oc.aggregate_30d(g, S, ds)
        if iv is None:
            continue
        key = target2own.get(code)
        ref = None
        if key and key in own_series:
            hit = [x for x in own_series[key] if x["date"] == ds]
            if hit:
                ref = hit[0]["iv"]
        if ref is not None and abs(iv - ref) > 0.5:
            warnings.append({"target": code, "date": ds, "chain_iv": round(iv, 2),
                             "own_iv": ref, "diff": round(iv - ref, 2)})
    return warnings


def _write_index(name, col, rows):
    with open(oc.CHAIN / name, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", col])
        w.writerows(rows)


def _write_indexes():
    """逐日 JSON 缓存 → 日期覆盖索引 CSV，供 CSV 型校验器对期权缓存做 L1/L2。"""
    eod = []
    for d in oc.eod_dates():
        obj = oc.read_eod(d)
        eod.append((d, len(obj["rows"]) if obj else 0))
    _write_index("index_eod.csv", "n_rows", eod)
    for ex in ("czce", "shfe", "gfex", "sse", "dce"):
        recs = []
        for stem, p in oc.iter_day_files(oc.CHAIN / "cache" / ex):
            ds = f"{stem[:4]}-{stem[4:6]}-{stem[6:]}"
            try:
                obj = oc.read_json_any(p)
                n = len(obj) if isinstance(obj, (list, dict)) else 0
            except Exception:
                n = 0
            recs.append((ds, n))
        _write_index(f"index_src_{ex}.csv", "n_records", recs)


def _pre_window_hard_gaps(window0, cal=None):
    """窗口前历史日期覆盖的硬缺口数（>7 交易日断段）。供 repair 闭环自愈触发：
    老用户窗口前历史存在但中段硬缺口时，重跑 option_chain 也自动回填，缺口不会永久留存。"""
    eod = [d for d in oc.eod_dates() if d < window0]
    if not eod:
        return 0
    if cal is None:
        try:
            cal = trade_dates("20170419", window0.replace("-", ""))
        except Exception:
            return 0
    expected = [d for d in cal if d < window0.replace("-", "")]
    if not expected:
        return 0
    pres = pd.Series(1.0, index=pd.to_datetime(eod), name="option_eod_pre")
    _, rep = audit_daily_continuity(pres, expected, max_gap=7, label="option_eod_pre",
                                    expected_start=expected[0], raise_on_hard=False)
    return len(rep.get("hard_gaps", []))


def _audit_eod():
    """eod 日链日期覆盖对照官方交易日历；硬缺口不抛出、登记 audit json 供 build_plan 判脏。"""
    dates = oc.eod_dates()
    if not dates:
        return None
    pres = pd.Series(1.0, index=pd.to_datetime(dates), name="option_eod")
    try:
        cal = trade_dates("20170419", today_tag())
    except Exception:
        cal = None
    if cal:
        _, rep = audit_daily_continuity(pres, cal, max_gap=7, label="option_eod",
                                        expected_start="2017-04-19", raise_on_hard=False)
    else:
        rep = {"label": "option_eod", "start": dates[0], "end": dates[-1],
               "n_calendar": len(dates), "n_present": len(dates),
               "interpolated": [], "hard_gaps": [], "note": "无官方日历缓存，跳过对照"}
    rep["generated_at"] = datetime.now().isoformat(timespec="seconds")
    atomic_write_text(DATA / "option_eod_audit.json",
                      json.dumps(rep, ensure_ascii=False, indent=1))
    return rep


def _stamp_indexes(rep):
    """给索引产物补出处章（start=索引首日；eod 附审计文件名；freq 与 REGISTRY 一致）。"""
    specs = [("option_eod", "index_eod.csv", "四所官方日档+交易所官方IV 派生日链覆盖索引", "D"),
             ("option_src_czce", "index_src_czce.csv", "czce OptionDataDaily.txt 官方日档覆盖索引", "D"),
             ("option_src_shfe", "index_src_shfe.csv", "shfe dailydata/kx 官方日档覆盖索引", "D"),
             ("option_src_gfex", "index_src_gfex.csv", "gfex loadList 官方日档覆盖索引", "D"),
             ("option_src_sse", "index_src_sse.csv", "sse option_risk_indicator_sse 覆盖索引（窗口层）", "D"),
             ("option_src_dce", "index_src_dce.csv", "sina 快照持仓状态缓存覆盖索引（事件驱动）", "E")]
    for key, fn, src, freq in specs:
        p = oc.CHAIN / fn
        if not p.exists():
            continue
        idx = pd.read_csv(p)
        extra = {"audit": "option_eod_audit.json"} if key == "option_eod" and rep else {}
        stamp_manifest(key, source=src, collector="workbench.pipeline.build_option_chain.main",
                       freq=freq, start=str(idx["date"].min()), **extra)


def main():
    t0 = time.time()
    argv = sys.argv[1:]
    force = "--force" in argv
    backfill = "--backfill" in argv

    dates = trade_days()
    if not dates:
        raise RuntimeError("没有交易日")
    px = oc.load_all_px()
    oc.log(f"交易日 {len(dates)} 个，标的 {len(px)} 个")

    window = dates[-OPTION_EOD_RETAIN:]
    todo = [d for d in window if force or oc.read_eod(d) is None]
    oc.log(f"窗口 {len(window)} 天，需构建 {len(todo)} 天（并发 6）")
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(_build_day, ds, px, force): ds for ds in todo}
        done = 0
        for f in as_completed(futs):
            ds, note = f.result()
            done += 1
            if done % 20 == 0 or done == len(futs):
                oc.log(f"  完成 {done}/{len(futs)}（{ds} {note}）")

    auto_hist = not any(d < window[0] for d in oc.eod_dates())
    hist_gap = 0 if auto_hist else _pre_window_hard_gaps(window[0])
    if backfill or auto_hist or hist_gap:
        if auto_hist and not backfill:
            oc.log("clone 首跑：无窗口前历史，自动回填 CFFEX+商品代表品种全历史")
        elif hist_gap and not backfill:
            oc.log(f"窗口前历史硬缺口 {hist_gap} 段，自动回填自愈（repair 闭环）")
        n = _backfill_cffex(dates, px)
        oc.log(f"CFFEX 历史回填 {n} 天")
        n = _backfill_commodity(dates)
        oc.log(f"商品三所历史回填 {n} 天")

    # 旧口径（现货反推）缓存离线 rebase 为远期口径：只用已落盘收盘价，不重抓源
    if not (oc.CHAIN / "cache" / "czce_first_seen.json").exists():
        oc.log(f"郑商所首见登记自缓存播种 {oc.czce_seed_registry()} 合约")
    rebased = fixed = 0
    for ds in oc.eod_dates():
        obj = oc.read_eod(ds)
        if not obj:
            continue
        stale = obj.get("iv_basis") != "forward" or (
            not obj.get("fwd") and any(r["src"] in ("cffex", "em", "shfe", "gfex", "dce")
                                       for r in obj["rows"]))
        # 郑商所 2026-11-06 修订：新挂牌合约到期日改前月第 13 个交易日，离线 remap 旧缓存
        remap = {}
        for r in obj["rows"]:
            if r["src"] != "czce":
                continue
            e = r["expiry"]
            y, m = int(e[:4]), int(e[5:7])
            dy, dm = (y + 1, 1) if m == 12 else (y, m + 1)
            first = oc.czce_first_seen(oc.czce_seen_key(r["underlying"] + f"{dy % 10}{dm:02d}", dy))
            if first and first >= oc.CZCE_RULE2_DATE:
                ne = oc.czce_expiry_new(dy, dm)
                if ne and ne != e:
                    remap.setdefault(r["underlying"], {})[e] = ne
                    r["expiry"] = ne
        for code, mp in remap.items():
            f = obj.get("fwd", {}).get(code)
            if f:
                obj["fwd"][code] = {mp.get(k, k): v for k, v in f.items()}
        if stale:
            fwd = oc.apply_forwards(obj["rows"], obj.get("px", {}), ds)
            oc.write_eod(ds, obj["rows"], obj.get("px", {}), fwd)
            rebased += 1
        elif remap:
            oc.write_eod(ds, obj["rows"], obj.get("px", {}), obj.get("fwd"))
            fixed += 1
    if rebased:
        oc.log(f"离线 rebase 远期口径 {rebased} 天")
    if fixed:
        oc.log(f"郑商所新规则到期日 remap {fixed} 天")

    all_dates = oc.eod_dates()
    if not all_dates:
        raise RuntimeError("没有任何合约链产物")
    pruned = _prune(all_dates)
    if pruned:
        oc.log(f"清理过期 ETF 链 {pruned} 天")
        all_dates = oc.eod_dates()

    # 窗口内现货 px 自愈：eod 的 px 在构建时一次性写入，缓存滞后收盘日时每天整体
    # 错一天（2026-12-22 链：12-22 标 12-21 收盘、12-21 标 12-18 收盘，页面"昨日"
    # 连锁错位）。用刷新后的 px 序列对窗口逐日比对重写并复算 fwd。
    healed_days = 0
    for ds in all_dates:
        obj = oc.read_eod(ds)
        if not obj:
            continue
        new_px = {}
        for code in (obj.get("px") or {}):
            s = px.get(code)
            v = oc.px_at(s, ds) if s is not None else None
            if v is not None:
                new_px[code] = v
        old_px = obj.get("px") or {}
        changed = {c: (old_px.get(c), new_px[c]) for c in new_px if new_px[c] != old_px.get(c)}
        if changed:
            fwd = oc.apply_forwards(obj["rows"], new_px, ds)
            oc.write_eod(ds, obj["rows"], new_px, fwd)
            healed_days += 1
            if ds >= all_dates[-2]:
                oc.log(f"现货 px 自愈 -> {ds}: "
                       + ", ".join(f"{c} {o}->{n}" for c, (o, n) in changed.items()))
    if healed_days:
        oc.log(f"现货 px 自愈共 {healed_days} 天（窗口 {len(window)}）")

    oi_n = _supplement_oi(all_dates[-1], dates)
    if oi_n:
        oc.log(f"东财收盘持仓补充 ETF {oi_n} 行（{all_dates[-1]}）")
    dce_n = _supplement_dce(all_dates[-1], dates)
    if dce_n:
        oc.log(f"DCE sina 快照补充 {dce_n} 行（{all_dates[-1]}）")

    latest = oc.read_eod(all_dates[-1])
    prev = oc.read_eod(all_dates[-2]) if len(all_dates) >= 2 else None
    try:
        own = json.loads((DATA / "own_iv.json").read_text(encoding="utf-8"))
    except Exception:
        own = {}
    warnings = _gate(latest, own)
    for w in warnings:
        oc.log(f"门禁偏差 {w['target']} {w['date']}：链 {w['chain_iv']} vs own {w['own_iv']}")

    _write_indexes()
    rep = _audit_eod()
    _stamp_indexes(rep)
    if rep and rep.get("hard_gaps"):
        oc.log(f"eod 连续性审计硬缺口 {len(rep['hard_gaps'])} 个（build_plan 将判脏重采）")

    out = {
        "schema_version": 1,
        "meta": {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "data_date": all_dates[-1],
            "dates": all_dates,
            "targets": oc.TARGETS,
            "target_order": list(oc.TARGETS),
            "retain": OPTION_EOD_RETAIN,
            "deep_hist": sorted(oc.DEEP_HIST),
            "eod_audit": {"hard_gaps": len(rep.get("hard_gaps", [])) if rep else None,
                          "interpolated": len(rep.get("interpolated", [])) if rep else None},
            "warnings": warnings,
            "method": "收盘官方源（SSE 官方IV / SZSE Delta反推 / CFFEX BS反推 / 郑商所官方IV / "
                      "上期所·广期所 BS反推 / 大商所 sina 快照）；r=2%，q=0；"
                      "BS 反推按每到期月 parity 合成远期（近ATM中位数；商品无现货用全档 parity bootstrap），"
                      "消除现货锚 ATM 断崖；商品美式期权按欧式近似"
                      + (f"；ETF 持仓柱=东财收盘快照（{oi_n} 行）" if oi_n
                         else "；ETF 该日无逐合约持仓源"),
        },
        "chains": {d: oc.read_eod(d) for d in all_dates[-2:]},
    }
    n1, n2 = write_json_js("option_chain", out, "OPTION_CHAIN")

    # 首屏 summary：只保留最新一天，逐行去掉重复 date/src 之外可推导的字段；
    # 选历史日时 option.js 会按需 fetch cache/eod/<date>.json（完整件）。
    summary = copy.deepcopy(out)
    last = out["meta"]["data_date"]
    summary["chains"] = {last: out["chains"][last]}
    for r in summary["chains"][last].get("rows", []):
        for k in ("date", "mode", "volume"):
            r.pop(k, None)
    summary["payload"] = "summary"
    summary["summary"] = {"rows": len(summary["chains"][last].get("rows", [])),
                          "full_file": "option_chain.js"}
    n3, n4 = write_json_js("option_summary", summary, "OPTION_CHAIN")
    oc.log(f"[summary] option_summary.js {n3}B / {n4}B")
    oc.log(f"完成 {out['meta']['data_date']}：{len(all_dates)} 天可用，"
           f"json {n1}B / js {n2}B，门禁偏差 {len(warnings)} 项，用时 {time.time()-t0:.0f}s")


if __name__ == "__main__":
    main()
