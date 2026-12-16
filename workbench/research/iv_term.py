# -*- coding: utf-8 -*-
"""V3 P7：IV 期限结构（斜率 + ΔIV20）→ 次日/5 日 hs300 收益。深度门槛制。

预登记规格锁死于 docs/research/V3_P7_iv_term.md §预登记（跑数前锁定，跑完不改口径）。

口径要点（与共享层单一来源对齐）：
* 覆盖审计：option_chain/cache/eod/ 逐日 gz，option_core.iter_day_files 排序轴；
  hs300 标的候选 = 000300（CFFEX IO）/ 510300（SSE ETF）/ 159919（SZSE ETF），
  实际存在性以缓存为准；门槛 = 最长连续 ≥3 到期日档位天数 ≥500。
* 斜率：每到期日档位腿口径逐字复用 option_core.aggregate_30d（T∈[5/365,1.2]、
  money∈[0.90,1.10]、OTM 优先前 5 档、1/(1+(dist/0.01)²) 加权）；
  slope_pp = IV(最近到期) − IV(最接近 30 日的到期)，百分点。
* ΔIV20 = own_iv/hs300.csv iv 列 20 交易日变化率（pct_change(20)）。
* 状态：高波动态 = rv20 expanding(250) rank pct ≥70，rv20 与 states.py 同公式。
* 机器：tests.odds.odds_test 70/30 尾部 + block boot(block=h) + shift_null 循环平移 p；
  族系 8 格 BH q<0.05（verdict.finalize，alpha=0.05）。
* 方向预登记：slope 与 ΔIV20 均 sign=+1（恐慌峰值→反弹语义），跑完对账。

纪律：零网络（纯本地 gz/csv/json 读）；随机性由显式 seed 派生（stats.random_seed）。
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from workbench import option_core as oc
from workbench.paths import DATA
from workbench.research import stats as R
from workbench.research.states import compute_states
from workbench.research.tests import odds as O

HS300_CODES = ("000300", "510300", "159919")
MIN_TIERS = 3
MIN_CONTINUOUS = 500
HORIZONS = (1, 5)
D_IV_LAG = 20
RV_MIN_PERIODS = 250
RV_QUANTILE = 70.0
TAIL_Q_HI, TAIL_Q_LO = 70.0, 30.0  # odds 层 70/30
N_BOOT = 4000
OUT_DIR = Path(DATA) / "research" / "iv_term"
MOOD = Path(DATA) / "mood_data.json"
OWN_IV_CSV = Path(DATA) / "own_iv" / "hs300.csv"


# ---------------------------------------------------------------- 覆盖审计
def _read_day_file(p: Path):
    """option_core.read_json_any 期望无 .gz 后缀路径；这里归一后走共享读取器。"""
    base = p.with_name(p.name[:-3]) if p.name.endswith(".gz") else p
    return oc.read_json_any(base)


def audit_eod(codes=HS300_CODES) -> dict:
    """逐日 gz 全量扫描：每标的 distinct expiry 数、≥3 档位天数、最长连续窗。"""
    days = oc.iter_day_files(oc.EOD)  # [(stem, path)] 已按日期排序
    per = {c: {"first_date": None, "last_date": None, "days_with_rows": 0,
               "days_ge3": 0, "tiers_hist": Counter(), "src_rows": Counter()}
           for c in codes}
    ge3_set = {c: set() for c in codes}
    parse_fail = []
    for stem, p in days:
        try:
            obj = _read_day_file(p)
        except Exception as e:
            parse_fail.append(stem)
            continue
        rows = obj.get("rows") or []
        by_c: dict[str, set] = {}
        for r in rows:
            u = r.get("underlying")
            if u in per:
                e = r.get("expiry")
                if e:
                    by_c.setdefault(u, set()).add(str(e))
                per[u]["src_rows"][str(r.get("src") or "?")] += 1
        for c in codes:
            exps = by_c.get(c) or set()
            n = len(exps)
            per[c]["tiers_hist"][n] += 1
            if n:
                per[c]["days_with_rows"] += 1
                if per[c]["first_date"] is None:
                    per[c]["first_date"] = stem
                per[c]["last_date"] = stem
            if n >= MIN_TIERS:
                per[c]["days_ge3"] += 1
                ge3_set[c].add(stem)
    all_dates = [s for s, _ in days]
    run_info = {}
    for c in codes:
        best = cur = 0
        best_s = best_e = None
        cur_s = None
        for d in all_dates:
            if d in ge3_set[c]:
                if cur == 0:
                    cur_s = d
                cur += 1
                if cur > best:
                    best, best_s, best_e = cur, cur_s, d
            else:
                cur = 0
        run_info[c] = {"max_consecutive_ge3": best,
                        "run_window": [best_s, best_e] if best else None}
    out = {
        "meta": {
            "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00"),
            "eod_dir": str(oc.EOD),
            "n_files": len(days),
            "date_range": [all_dates[0], all_dates[-1]] if all_dates else None,
            "codes_audited": list(codes),
            "parse_fail": parse_fail,
        },
        "threshold_spec": {"min_tiers": MIN_TIERS, "min_continuous": MIN_CONTINUOUS},
        "per_underlying": {c: {**per[c], "tiers_hist": dict(sorted(per[c]["tiers_hist"].items())),
                               "src_rows": dict(per[c]["src_rows"]), **run_info[c]}
                           for c in codes},
    }
    # 门槛判定 + 主标的选择：最长连续窗优先；平局取首见更早者；再平局取官方 IV 源行数多者
    def _earlier_key(d):
        return d or "9999-99-99"

    ranked = sorted(codes, key=lambda c: (-run_info[c]["max_consecutive_ge3"],
                                          _earlier_key(per[c]["first_date"]),
                                          -sum(v for k, v in per[c]["src_rows"].items()
                                                if k in ("sse", "cffex"))))
    primary = ranked[0]
    passed = run_info[primary]["max_consecutive_ge3"] >= MIN_CONTINUOUS
    out["threshold"] = {
        "primary_underlying": primary,
        "ranking": ranked,
        "passed": passed,
        "reason": (f"主标的 {primary} 最长连续 ≥{MIN_TIERS} 档位天数 "
                   f"{run_info[primary]['max_consecutive_ge3']} "
                   f"{'≥' if passed else '<'} {MIN_CONTINUOUS}"),
    }
    return out


def decide_threshold(max_run: int, days_ge3: int) -> tuple[bool, str]:
    """门槛判定纯函数（单测三边界用）：连续窗达标即过；档位天数仅披露。"""
    if days_ge3 == 0:
        return False, f"档位不足：≥{MIN_TIERS} 档位天数为 0"
    if max_run >= MIN_CONTINUOUS:
        return True, f"最长连续 {max_run} 天 ≥ {MIN_CONTINUOUS}"
    return False, f"连续窗不足：最长连续 {max_run} 天 < {MIN_CONTINUOUS}"


def sample_days(audit: dict, codes=HS300_CODES, n: int = 5) -> dict:
    """审计抽样对照用：首/中/末 ≥3 档位日 + 2 个固定 seed 随机日（含非档位日）。"""
    days = oc.iter_day_files(oc.EOD)
    all_dates = [s for s, _ in days]
    # 固定 seed 抽样：首/中/末日 + 2 随机日；独立重算 distinct 数供测试对照
    import random as _random
    rng = _random.Random(20261216)
    cand = list(all_dates)
    picks = [cand[0], cand[len(cand) // 2], cand[-1]]
    picks += rng.sample([d for d in cand if d not in picks], 2)
    out = {}
    for stem in picks:
        p = dict(days)[stem]
        obj = _read_day_file(p)
        rows = obj.get("rows") or []
        per_c = {}
        for c in codes:
            per_c[c] = len({str(r["expiry"]) for r in rows
                            if r.get("underlying") == c and r.get("expiry")})
        out[stem] = per_c
    return out


# ---------------------------------------------------------------- 斜率（链算）
def slope_from_rows(rows: list[dict], date_s: str, code: str, S) -> dict | None:
    """单日单标的：逐到期日档位加权 IV（aggregate_30d 同口径）→ 近月−近30日斜率。"""
    if not rows or S is None or S <= 0:
        return None
    df = pd.DataFrame([r for r in rows if r.get("underlying") == code])
    if df.empty:
        return None
    df["iv"] = pd.to_numeric(df["iv"], errors="coerce") / 100.0
    df["T"] = (pd.to_datetime(df["expiry"]) - pd.Timestamp(date_s)).dt.days / 365.0
    df = df[(df["T"] >= 5 / 365) & (df["T"] <= 1.2)]
    df["money"] = df["strike"] / S
    df = df[(df["money"] >= 0.90) & (df["money"] <= 1.10)]
    df = df[df["iv"].notna() & df["iv"].between(0.01, 2.0)]
    if df.empty:
        return None
    legs: dict[str, dict] = {}
    for exp, g in df.groupby("expiry"):
        g = g.copy()
        g["dist"] = (g["money"] - 1).abs()
        g = g.sort_values("dist").head(12)
        otm = g[((g["cp"] == "C") & (g["money"] >= 1)) | ((g["cp"] == "P") & (g["money"] <= 1))]
        if len(otm) < 3:
            otm = g
        otm = otm.sort_values("dist").head(5)
        w = 1.0 / (1.0 + (otm["dist"] / 0.01) ** 2)
        legs[str(exp)] = {"T": float(otm["T"].iloc[0]),
                          "iv": float((otm["iv"] * w).sum() / w.sum()),
                          "n": int(len(otm))}
    if not legs:
        return None
    items = sorted(legs.items(), key=lambda kv: kv[1]["T"])
    e_near, v_near = items[0]
    e_30, v_30 = min(items, key=lambda kv: abs(kv[1]["T"] - 30 / 365))
    return {
        "expiry_near": e_near, "iv_near": v_near["iv"], "T_near": v_near["T"],
        "expiry_30": e_30, "iv_30": v_30["iv"], "T_30": v_30["T"],
        "slope_pp": (v_near["iv"] - v_30["iv"]) * 100.0,
        "n_expiries": len(items),
        "near_is_30": e_near == e_30,
    }


# ---------------------------------------------------------------- 主检验数据组装
def _load_mood():
    m = json.loads(MOOD.read_text(encoding="utf-8"))
    hs = pd.Series({pd.Timestamp(d): float(v) for d, v in m["hs300_close"]
                     if v is not None}).sort_index()
    hs = hs[~hs.index.duplicated(keep="last")]
    turn = pd.DataFrame(m["turning_panel"]["history"])
    return hs, turn


def _load_own_iv() -> pd.Series:
    df = pd.read_csv(OWN_IV_CSV, parse_dates=["date"]).set_index("date")
    return pd.to_numeric(df["iv"], errors="coerce").sort_index()


def build_frame(primary: str) -> dict:
    """逐日扫 eod 链 → slope / chain_iv30 序列；对齐 mood hs300 长历史与 own_iv。"""
    hs, turn = _load_mood()
    states = compute_states(hs, turn)
    hv = states["高波动(RV20分位>=70)"]
    own = _load_own_iv()
    div20 = own.pct_change(D_IV_LAG)

    slope_rows, chain30_rows, px_missing = [], [], []
    for stem, p in oc.iter_day_files(oc.EOD):
        obj = _read_day_file(p)
        rows = obj.get("rows") or []
        S = (obj.get("px") or {}).get(primary)
        if S is None:
            px_missing.append(stem)
        s = slope_from_rows(rows, stem, primary, S)
        if s:
            slope_rows.append({"date": stem, **s})
        df = pd.DataFrame([r for r in rows if r.get("underlying") == primary])
        if not df.empty and S is not None:
            iv30 = oc.aggregate_30d(df, float(S), stem)
            if iv30 is not None:
                chain30_rows.append({"date": stem, "iv30": float(iv30)})
    slope = pd.Series({r["date"]: r["slope_pp"] for r in slope_rows}).sort_index()
    slope.index = pd.to_datetime(slope.index)
    chain30 = pd.Series({r["date"]: r["iv30"] for r in chain30_rows}).sort_index()
    chain30.index = pd.to_datetime(chain30.index)

    close = hs.reindex(hs.index)  # mood hs300_close 与 conditional_run 同源
    frame = pd.DataFrame(index=close.index)
    frame["close"] = close
    frame["slope_pp"] = slope.reindex(frame.index)
    frame["iv30_chain"] = chain30.reindex(frame.index)
    frame["iv_own"] = own.reindex(frame.index)
    frame["div20"] = div20.reindex(frame.index)
    frame["hv"] = hv.reindex(frame.index).fillna(False).astype(bool)
    return {"frame": frame, "px_missing": px_missing, "hv_states": states}


def pct_expanding(s: pd.Series) -> pd.Series:
    """runner 同口径：expanding(250) rank pct ×100。"""
    return s.expanding(min_periods=RV_MIN_PERIODS).rank(pct=True) * 100.0


def run_main(audit: dict) -> dict:
    primary = audit["threshold"]["primary_underlying"]
    bf = build_frame(primary)
    f = bf["frame"]
    ok = f["slope_pp"].notna() & f["div20"].notna() & f["close"].notna()
    f_ok = f[ok]
    factors = {"slope_pp": f_ok["slope_pp"], "div20": f_ok["div20"]}
    cells_obj = []
    for state_name, mask in (("无条件", pd.Series(True, index=f_ok.index)),
                              ("高波动(RV20分位>=70)", f_ok["hv"])):
        sub = f_ok[mask.reindex(f_ok.index).fillna(False)]
        for fkey, fser in factors.items():
            pct = pct_expanding(fser)
            for h in HORIZONS:
                y = sub["close"].shift(-h) / sub["close"] - 1.0
                pser = pct.reindex(sub.index)
                cell = O.odds_test(
                    pser.to_numpy(float), y.to_numpy(float),
                    key=f"{fkey}|{state_name}|h{h}", sign=1, horizon=h,
                    hi=TAIL_Q_HI, lo=TAIL_Q_LO, n_boot=N_BOOT,
                    seed=R.random_seed("iv_term_p7", fkey, state_name, h, "odds"),
                    dates=sub.index.strftime("%Y-%m-%d").to_numpy())
                cells_obj.append((cell, fkey, state_name))
    fam = O.finalize([c for c, _, _ in cells_obj])  # BH alpha=0.05 + 五态判定
    results = []
    for cell, fkey, state_name in cells_obj:
        d = cell.as_dict()
        d.update({"factor": fkey, "state": state_name,
                  "sig_q05": bool(cell.q is not None) and bool(cell.q < 0.05)})
        results.append(d)

    # own_iv 单点 IV vs 链算 30D IV 一致性（重叠日抽样对照）
    cons = None
    both = f_ok[["iv_own", "iv30_chain"]].dropna()
    if len(both) >= 30:
        cons = {
            "n_overlap": int(len(both)),
            "pearson": round(float(both["iv_own"].corr(both["iv30_chain"])), 4),
            "spearman": round(float(both["iv_own"].corr(both["iv30_chain"], method="spearman")), 4),
            "mean_diff_pp": round(float((both["iv_own"] - both["iv30_chain"]).mean()), 3),
            "note": ("own_iv=CFFEX IO 现货锚 BS 反推优先、SSE 510300 官方 IV 兜底；"
                     "链算 iv30_chain=同链行经 aggregate_30d 口径（cffex 行已按远期 rebase）。"
                     "口径冲突以链为准，差异见 mean_diff_pp。"),
        }

    # 假设对账：预登记 sign=+1（恐慌峰值→反弹），报实际 effect 符号
    recon = []
    for r in results:
        eff = r.get("effect_pp")
        esign = int(np.sign(eff)) if eff is not None and eff == eff else 0
        recon.append({"factor": r["factor"], "state": r["state"], "h": r["h"],
                      "sign_prereg": 1, "effect_pp": eff, "effect_sign": esign,
                      "matches": bool(esign == 1)})

    return {
        "meta": {
            "generated_at": datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00"),
            "primary_underlying": primary,
            "slope_caliber": ("slope_pp = IV(最近到期档位) − IV(最接近30日档位)，"
                              "逐档 aggregate_30d 口径（T∈[5/365,1.2]、money∈[0.90,1.10]、"
                              "OTM 优先前5档、1/(1+(dist/0.01)²) 加权），百分点"),
            "div20_caliber": f"own_iv/hs300.csv iv 列 pct_change({D_IV_LAG})",
            "close_source": "mood_data.json hs300_close（与 conditional_run 同源）",
            "state_caliber": "states.py 高波动掩码（rv20 expanding(250) rank pct ≥70）",
            "pct_transform": f"expanding({RV_MIN_PERIODS}) rank pct ×100（runner 同口径）",
            "machinery": f"tests.odds.odds_test 70/30 尾部 + block boot(block=h, n_boot={N_BOOT}) + shift_null 循环平移 p；BH alpha=0.05",
            "direction_prereg": "slope 与 div20 均 sign=+1：近月 IV 溢价/IV 急升 = 恐慌峰值 → 看涨反弹",
            "window": [str(f_ok.index.min().date()), str(f_ok.index.max().date())],
            "n_window_days": int(len(f_ok)),
            "px_missing_days": len(bf["px_missing"]),
        },
        "cells": results,
        "family": fam,
        "consistency_own_vs_chain": cons,
        "hypothesis_reconciliation": recon,
    }


# ---------------------------------------------------------------- CLI
def main() -> int:
    import sys
    audit_only = "--audit-only" in sys.argv
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    audit = audit_eod()
    audit["sample_days"] = sample_days(audit)
    (OUT_DIR / "audit.json").write_text(
        json.dumps(audit, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[iv_term] audit: primary={audit['threshold']['primary_underlying']} "
          f"passed={audit['threshold']['passed']} | {audit['threshold']['reason']}")
    for c, v in audit["per_underlying"].items():
        print(f"[iv_term]   {c}: rows_days={v['days_with_rows']} ge3={v['days_ge3']} "
              f"max_run={v['max_consecutive_ge3']} run={v['run_window']}")
    if audit_only:
        return 0
    if not audit["threshold"]["passed"]:
        print("[iv_term] 门槛未过：降级 backlog，主检验跳过")
        return 0
    payload = run_main(audit)
    (OUT_DIR / "termslope.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[iv_term] main: window={payload['meta']['window']} "
          f"n={payload['meta']['n_window_days']} family={payload['family']}")
    for r in payload["cells"]:
        print(f"[iv_term]   {r['factor']}|{r['state']}|h{r['h']}: "
              f"eff={r.get('effect_pp')}pp q={r.get('q')} p={r.get('p')} "
              f"p_shift={r.get('p_shift')} status={r.get('status')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
