# -*- coding: utf-8 -*-
"""P11 触发器登记册与冗余矩阵：5 类极值触发器统一日频面板 + 条件重叠 lift。

触发器（用户二分法·极值类）：
  1. cn_stress        — mood_cn_stress.csv state != calm（压力态触发）
  2. divergence_h20   — divergence/events.csv 事件日（分歧度触发，P5 event_h20）
  3. lefttail_hv_margin — RV20 expanding pct>=70 且 margin balance_ratio expanding pct>=90（左尾过热，N18 asym=4.90 格）
  4. industry_ret_dispersion — 31 个申万行业指数日收益的横截面标准差 expanding(250) pct>=90
     （review 修订：初版误命名为 dist_high250 并称 P2 轨；P2 的 dist_high250 是
     ind_close / rolling(250).max() − 1 的行业距离高点因子，与本触发器不是同一变量）
  5. iv_inversion     — eod 链算 slope_pp<0（近月 IV − 近30日 IV 倒挂，P7 预登记恐慌反弹语义）

面板日历：mood_hs300.csv date >= 2016-01-11（审计起点）。
冗余矩阵：两两 lift P(A∩B)/(P(A)P(B))（=P(A|B)/P(A)=P(B|A)/P(B)，对称；重叠覆盖窗内计算）；
最强触发器识别 + 残余 lift。
基线锚：P5 已披露 cn_stress×event_h20 lift=1.68。

判据（P11 预登记）：条件于最强触发器后残余 lift <1.2 → 降级单一复合触发器；
>=1.5 → 保留独立分别验收；中间地带 → 披露不结论。

零网络；只读 data/ 生产缓存；幂等（同月重跑不重复追加 trial_log）。

用法：
    python -m workbench.research.trigger_registry
    python -m workbench.research.trigger_registry --force
"""
from __future__ import annotations

import gzip
import json
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import cross_section as cs
from workbench.research.iv_term import slope_from_rows

OUT_DIR = Path(DATA) / "research" / "trigger_registry"
PANEL_START = "2016-01-11"
IV_START = "2019-12-23"          # 000300 ≥3 档位首日起（audit.json per_underlying）
EXPANDING_MIN = 250
RV20_THRESHOLD = 0.70
MARGIN_THRESHOLD = 0.90
DISP_THRESHOLD = 0.90
STATE_RANK = {"calm": 0, "watch": 1, "stress": 2, "capitulation": 3}


def _load_panel_calendar(root: Path) -> pd.DatetimeIndex:
    hs = pd.read_csv(root / "mood_hs300.csv")
    hs["date"] = pd.to_datetime(hs["date"])
    cal = pd.DatetimeIndex(hs["date"].sort_values().unique())
    return cal[cal >= pd.Timestamp(PANEL_START)]


def _build_cn_stress(root: Path, cal: pd.DatetimeIndex) -> pd.DataFrame:
    df = pd.read_csv(root / "mood_cn_stress.csv")
    df["date"] = pd.to_datetime(df["date"])
    df = df.set_index("date").reindex(cal)
    fired = df["state"].notna() & (df["state"] != "calm")
    intensity = df["state"].map(STATE_RANK).fillna(0).astype(int)
    return pd.DataFrame({"fired": fired, "intensity": intensity,
                         "coverage": df["state"].notna()})


def _build_divergence(root: Path, cal: pd.DatetimeIndex) -> pd.DataFrame:
    ev = pd.read_csv(root / "research" / "divergence" / "events.csv")
    ev["date"] = pd.to_datetime(ev["date"])
    ev_dates = set(ev["date"].dt.normalize())
    fired = pd.Series([d.normalize() in ev_dates for d in cal], index=cal)
    cov_start = ev["date"].min() if len(ev) else None
    return pd.DataFrame({"fired": fired,
                         "coverage": pd.Series([d >= cov_start for d in cal], index=cal)
                         if cov_start is not None else pd.Series(True, index=cal)})


def _build_lefttail(root: Path, cal: pd.DatetimeIndex) -> pd.DataFrame:
    hs = pd.read_csv(root / "mood_hs300.csv")
    hs["date"] = pd.to_datetime(hs["date"])
    hs = hs.set_index("date").reindex(cal)["hs300"]
    rv20 = hs.rolling(20).std()
    rv20_pct = rv20.expanding(min_periods=EXPANDING_MIN).apply(
        lambda x: (x <= x.iloc[-1]).mean() if len(x) >= EXPANDING_MIN else np.nan, raw=False)
    margin = pd.read_csv(root / "mood_margin.csv")
    margin["date"] = pd.to_datetime(margin["date"])
    margin = margin.set_index("date").reindex(cal)["balance_ratio"]
    margin_pct = margin.expanding(min_periods=EXPANDING_MIN).apply(
        lambda x: (x <= x.iloc[-1]).mean() if len(x) >= EXPANDING_MIN else np.nan, raw=False)
    fired = (rv20_pct >= RV20_THRESHOLD) & (margin_pct >= MARGIN_THRESHOLD)
    cov = rv20_pct.notna() & margin_pct.notna()
    return pd.DataFrame({"fired": fired.fillna(False), "coverage": cov.fillna(False)})


def _build_industry_dispersion(root: Path, cal: pd.DatetimeIndex) -> pd.DataFrame:
    ind_close = cs.load_industry_closes(root)
    if ind_close.empty:
        return pd.DataFrame({"fired": pd.Series(False, index=cal),
                             "coverage": pd.Series(False, index=cal)})
    ind_close = ind_close.reindex(cal)
    rets = ind_close.pct_change(fill_method=None)
    disp = rets.std(axis=1)
    disp_pct = disp.expanding(min_periods=EXPANDING_MIN).apply(
        lambda x: (x <= x.iloc[-1]).mean() if len(x) >= EXPANDING_MIN else np.nan, raw=False)
    fired = disp_pct >= DISP_THRESHOLD
    return pd.DataFrame({"fired": fired.fillna(False),
                         "coverage": disp_pct.notna()})


def _build_iv_inversion(root: Path, cal: pd.DatetimeIndex) -> pd.DataFrame:
    eod_dir = root / "option_chain" / "cache" / "eod"
    hs = pd.read_csv(root / "mood_hs300.csv")
    hs["date"] = pd.to_datetime(hs["date"])
    hs_map = dict(zip(hs["date"].dt.strftime("%Y-%m-%d"), hs["hs300"]))
    slope_pp = pd.Series(index=cal, dtype=float)
    if eod_dir.exists():
        for p in sorted(eod_dir.glob("*.json.gz")):
            stem = p.stem.split(".")[0]  # YYYY-MM-DD（stem 去掉 .gz 后仍带 .json）
            if stem < IV_START:
                continue
            d = pd.Timestamp(stem)
            if d not in cal:
                continue
            try:
                obj = json.loads(gzip.decompress(p.read_bytes()))
                rows = obj.get("rows") or []
                rows_300 = [r for r in rows if str(r.get("underlying")) == "000300"]
                S = hs_map.get(stem)
                res = slope_from_rows(rows_300, stem, "000300", S)
                if res is not None and res.get("slope_pp") is not None:
                    slope_pp.loc[d] = res["slope_pp"]
            except (OSError, ValueError, json.JSONDecodeError) as e:
                print(f"[trigger_registry] {d} 斜率源读取跳过: {type(e).__name__}")
                continue
    fired = slope_pp < 0
    cov = slope_pp.notna()
    return pd.DataFrame({"fired": fired.fillna(False), "coverage": cov})


def build(root=DATA) -> dict:
    root = Path(root)
    cal = _load_panel_calendar(root)
    triggers = {
        "cn_stress": _build_cn_stress(root, cal),
        "divergence_h20": _build_divergence(root, cal),
        "lefttail_hv_margin": _build_lefttail(root, cal),
        "industry_ret_dispersion": _build_industry_dispersion(root, cal),
        "iv_inversion": _build_iv_inversion(root, cal),
    }
    n_days = len(cal)
    per_trig = {}
    for name, df in triggers.items():
        fired_mask = df["fired"] & df["coverage"]
        n_fired = int(fired_mask.sum())
        n_cov = int(df["coverage"].sum())
        cov_days = cal[df["coverage"]]
        per_trig[name] = {
            "coverage_start": str(cov_days.min().date()) if len(cov_days) else None,
            "coverage_end": str(cov_days.max().date()) if len(cov_days) else None,
            "n_covered_days": n_cov,
            "n_fired": n_fired,
            "base_rate": round(n_fired / max(n_cov, 1), 4),
        }

    # 冗余矩阵：两两条件 lift P(A|B)/P(A)，仅重叠覆盖窗内计算
    names = list(triggers.keys())
    redundancy = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            da, db = triggers[a], triggers[b]
            overlap = da["coverage"] & db["coverage"]
            n_ov = int(overlap.sum())
            if n_ov < 30:
                redundancy.append({"a": a, "b": b, "n_overlap": n_ov,
                                   "lift": None, "note": "重叠覆盖不足30天"})
                continue
            fa = (da["fired"] & overlap)
            fb = (db["fired"] & overlap)
            p_a = fa.sum() / n_ov
            p_b = fb.sum() / n_ov
            p_ab = (fa & fb).sum() / n_ov
            # lift = P(A∩B)/(P(A)P(B))；对称量，P(A|B)/P(A) 与 P(B|A)/P(B) 同值
            lift_ab = p_ab / (p_a * p_b) if (p_a > 0 and p_b > 0) else None
            lift_ba = lift_ab
            redundancy.append({"a": a, "b": b, "n_overlap": n_ov,
                               "p_a": round(p_a, 4), "p_b": round(p_b, 4),
                               "p_ab": round(p_ab, 4),
                               "lift_a_given_b": round(lift_ab, 3) if lift_ab else None,
                               "lift_b_given_a": round(lift_ba, 3) if lift_ba else None})

    # 最强触发器识别：base_rate 最高者（覆盖归一后）
    strongest = max(per_trig, key=lambda k: per_trig[k]["base_rate"])
    # 残余 lift：条件于最强触发器后各触发器残余 fire rate / 无条件 fire rate
    residual = {}
    for name in names:
        if name == strongest:
            residual[name] = None
            continue
        ds = triggers[strongest]
        dn = triggers[name]
        overlap = ds["coverage"] & dn["coverage"]
        if overlap.sum() < 30:
            residual[name] = None
            continue
        fn = dn["fired"] & overlap
        fs = ds["fired"] & overlap
        p_n = fn.sum() / overlap.sum()
        p_n_given_s = (fn & fs).sum() / max(fs.sum(), 1)
        residual[name] = round(p_n_given_s / p_n, 3) if p_n > 0 else None

    verdict_detail = []
    for name in names:
        r = residual.get(name)
        if r is None:
            verdict_detail.append(f"{name}: 残余 lift 不可算（重叠不足或自身为最强）")
        elif r < 1.2:
            verdict_detail.append(f"{name}: 残余 lift={r} <1.2 → 降级单一复合触发器候选")
        elif r >= 1.5:
            verdict_detail.append(f"{name}: 残余 lift={r} >=1.5 → 保留独立验收")
        else:
            verdict_detail.append(f"{name}: 残余 lift={r} 中间地带，披露不结论")

    return {
        "experiment": "P11_trigger_registry",
        "panel_start": str(cal.min().date()), "panel_end": str(cal.max().date()),
        "n_days": n_days,
        "thresholds": {"rv20": RV20_THRESHOLD, "margin": MARGIN_THRESHOLD,
                       "disp": DISP_THRESHOLD, "expanding_min": EXPANDING_MIN,
                       "iv_start": IV_START},
        "triggers": per_trig,
        "strongest_trigger": strongest,
        "redundancy_matrix": redundancy,
        "residual_lift_conditional_on_strongest": residual,
        "verdict_detail": verdict_detail,
        "baseline_anchor": "P5 已披露 cn_stress×event_h20 lift=1.68",
        "coverage_disclosure": {
            "cn_stress": "mood_cn_stress.csv 起 2016-07-21，面板起点 2016-01-11 前无覆盖",
            "divergence_h20": "events.csv 起 2017-06-02",
            "lefttail_hv_margin": f"RV20 expanding min_periods={EXPANDING_MIN} 暖机约至 2017-01；margin balance_ratio 2012+ 无额外约束",
            "industry_ret_dispersion": f"31 行业指数日收益横截面 std 的 expanding pct（min_periods={EXPANDING_MIN}），暖机约至 2017-01；非 P2 dist_high250 因子",
            "iv_inversion": f"eod 链算 000300 ≥3 档位自 {IV_START}；2016-2019 无覆盖",
        },
    }


def _md(payload: dict) -> str:
    lines = [f"# P11 触发器登记册与冗余矩阵（面板 {payload['panel_start']}→{payload['panel_end']}，{payload['n_days']} 交易日）", "",
             "## 触发器覆盖与基础率", "",
             "| 触发器 | 覆盖起 | 覆盖止 | 覆盖天数 | 触发天数 | 基础率 |", "|---|---|---|---:|---:|---:|"]
    for name, t in payload["triggers"].items():
        lines.append(f"| {name} | {t['coverage_start']} | {t['coverage_end']} | "
                     f"{t['n_covered_days']} | {t['n_fired']} | {t['base_rate']:.4f} |")
    lines += ["", f"**最强触发器（基础率最高）**：{payload['strongest_trigger']}", "",
              "## 冗余矩阵（lift = P(A∩B)/(P(A)P(B))，对称，=P(A|B)/P(A)=P(B|A)/P(B)；重叠窗内）", "",
              "| A | B | 重叠天数 | P(A) | P(B) | lift(A|B)/P(A) | lift(B|A)/P(B) |", "|---|---|---:|---:|---:|---:|---:|"]
    for r in payload["redundancy_matrix"]:
        if r.get("lift") is None and r.get("lift_a_given_b") is None:
            lines.append(f"| {r['a']} | {r['b']} | {r['n_overlap']} | — | — | {r.get('note','')} | — |")
        else:
            lines.append(f"| {r['a']} | {r['b']} | {r['n_overlap']} | {r.get('p_a','—')} | "
                         f"{r.get('p_b','—')} | {r.get('lift_a_given_b','—')} | {r.get('lift_b_given_a','—')} |")
    lines += ["", "## 残余 lift（条件于最强触发器后）", ""]
    for name, r in payload["residual_lift_conditional_on_strongest"].items():
        if r is None:
            lines.append(f"- {name}: 自身为最强触发器或重叠不足")
        else:
            lines.append(f"- {name}: 残余 lift = {r}")
    lines += ["", "## 判定明细（P11 预登记判据：<1.2 降级复合 / >=1.5 保留独立）", ""]
    for v in payload["verdict_detail"]:
        lines.append(f"- {v}")
    lines += ["", "## 覆盖披露", ""]
    for k, v in payload["coverage_disclosure"].items():
        lines.append(f"- **{k}**: {v}")
    lines += ["", f"基线锚：{payload['baseline_anchor']}", "",
              "*研究层产物，append-only；不构成投资建议。*"]
    return "\n".join(lines) + "\n"


def _append_trial(payload: dict, root=DATA) -> bool:
    trial_p = Path(root) / "trial_log.json"
    entry_id = f"T_V4_P11-{payload['panel_end'][:7]}-R1"
    obj = {"note": "append-only；改动口径必须新增条目，不得就地修改历史条目", "entries": []}
    if trial_p.exists():
        try:
            old = json.loads(trial_p.read_text(encoding="utf-8"))
            if isinstance(old, dict) and isinstance(old.get("entries"), list):
                obj["entries"] = old["entries"]
        except (OSError, ValueError):
            obj["entries"] = []
    if any(e.get("id") == entry_id for e in obj["entries"]):
        return False
    obj["entries"].append({
        "id": entry_id,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V4",
        "desc": f"P11 触发器登记册与冗余矩阵 R1（修订版，supersedes T_V4_P11-{payload['panel_end'][:7]}）：5 类极值触发器统一日频面板（{payload['panel_start']}→{payload['panel_end']}），两两 lift 修正为 P(AB)/(P(A)P(B)) + 残余 lift（条件于最强触发器 {payload['strongest_trigger']}）",
        "spec": {"panel_start": payload["panel_start"], "panel_end": payload["panel_end"],
                 "n_days": payload["n_days"], "thresholds": payload["thresholds"],
                 "strongest": payload["strongest_trigger"]},
        "n_tests": len(payload["redundancy_matrix"]),
        "result": "; ".join(payload["verdict_detail"]),
        "decision": f"最强触发器={payload['strongest_trigger']}；残余 lift 判据详见 verdict_detail",
        "failure_mode": "not_applicable",
        "confounder_detail": "触发器冗余矩阵为登记册基础设施，非信号失败检验",
    })
    core.atomic_write_text(trial_p, json.dumps(obj, ensure_ascii=False, indent=1))
    return True


def run(root=DATA, force: bool = False) -> dict:
    root = Path(root)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = build(root=root)
    month = payload["panel_end"][:7]
    jf = OUT_DIR / "registry.json"
    mf = OUT_DIR / "registry.md"
    if jf.exists() and not force:
        return {"month": month, "written": False, "json": str(jf), "md": str(mf)}
    core.atomic_write_text(jf, json.dumps(payload, ensure_ascii=False, indent=1))
    core.atomic_write_text(mf, _md(payload))
    appended = _append_trial(payload, root=root)
    return {"month": month, "written": True, "json": str(jf), "md": str(mf),
            "trial_appended": appended, "strongest": payload["strongest_trigger"]}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="P11 触发器登记册与冗余矩阵")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--data-dir", default=str(DATA))
    args = ap.parse_args(argv)
    out = run(root=args.data_dir, force=args.force)
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
