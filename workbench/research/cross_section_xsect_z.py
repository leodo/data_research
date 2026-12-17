# -*- coding: utf-8 -*-
"""P2c 跨截面标准化对照实验（N21 method_artifact 复活条件①触发）。

动机：T_V3_P2C 行业估值方向假设 0/2 不符（预期负实测正），失败归因 method_artifact——
当前 pe_factor_pct 用行业内时序 expanding(250) 分位（「相对自己历史高不高」），
非跨行业当日 z-score（「相对今天其他行业贵不贵」）。两种语义未对照即判负。

本实验在同一窗口/严格切分/BH 口径下，对 industry_pe_pct_exp 跑两条标准化轨对照：
  轨 A（生产口径）：行业内时序 expanding(250).rank(pct=True).shift(lag=1)
  轨 B（跨行业当日 z-score）：对轨 A 的逐日横截面做 z-score（每行业当日相对 31 行业均值/标准差），
      同样 shift(lag=1) 发布对齐。语义=「今天该行业估值相对其他行业贵不贵」。
  轨 C（敏感性）：raw PE 跨行业当日 z-score（不做行业内时序分位预处理），语义纯横截面贵贱。

输出 data/research/cross_section/panel_v3_xsect_zscore.json + .md：
  3 轨 × h{20,60} = 6 格 mean bootstrap + BH（族内 q）+ 严格切分 train/holdout；
  与 panel_v3.json 生产轨 A 格逐格对照 sign/p/mean_ic 差异。
若轨 B/C 符号或显著性与轨 A 不同 → method_artifact 成立，换口径重测原假设；
若三轨一致符号且均不显著 → 降级 true_null 候选（标准化口径非混杂源）。

零网络；只读 data/ 生产缓存；幂等（同月重跑不重复追加 trial_log）。

用法：
    python -m workbench.research.cross_section_xsect_z
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import cross_section as cs
from workbench.research.stats import bh_fdr, mde_ic, n_eff

HORIZONS = (20, 60)
OUT_DIR = Path(DATA) / "research" / "cross_section"


def _xsect_zscore(pct_wide: pd.DataFrame) -> pd.DataFrame:
    """轨 B：对行业内时序 expanding 分位做逐日跨行业 z-score（每行均值/标准差归一）。"""
    mu = pct_wide.mean(axis=1)
    sd = pct_wide.std(axis=1)
    z = pct_wide.sub(mu, axis=0).div(sd.replace(0, np.nan), axis=0)
    return z


def _xsect_zscore_raw(pe_wide: pd.DataFrame) -> pd.DataFrame:
    """轨 C：raw PE 逐日跨行业 z-score（纯横截面贵贱，无行业内时序预处理）。"""
    mu = pe_wide.mean(axis=1)
    sd = pe_wide.std(axis=1)
    return pe_wide.sub(mu, axis=0).div(sd.replace(0, np.nan), axis=0)


def build(now: date | None = None, data_dir=DATA) -> dict:
    root = Path(data_dir)
    ind_close_full = cs.load_industry_closes(root)
    if ind_close_full.empty:
        raise SystemExit("sw_industries 无可用行业指数")
    industries = sorted(ind_close_full.columns)
    hs_full = cs.load_hs300(root)
    cal = pd.DatetimeIndex(hs_full.index)
    window = cal[cal >= pd.Timestamp(cs.WINDOW_START)]
    ind_close = ind_close_full.reindex(window)
    hs = hs_full.reindex(window)

    pe_wide = cs.load_industry_pe_wide(root)
    if pe_wide.empty:
        raise SystemExit("行业 PE 缓存缺失：先跑 workbench.pipeline.build_industry_pe")
    pe_wide = pe_wide.reindex(window)

    # 轨 A：生产口径（行业内时序 expanding pct + lag=1）
    track_a = cs.pe_factor_pct(pe_wide, window, lag=cs.PE_PUB_LAG)
    # 轨 B：对轨 A 逐日跨行业 z-score（lag 已在轨 A 内对齐）
    track_b = _xsect_zscore(track_a)
    # 轨 C：raw PE 跨行业当日 z-score + lag=1
    track_c = _xsect_zscore_raw(pe_wide).shift(cs.PE_PUB_LAG)

    rel = {h: cs.forward_relative(ind_close, hs, h) for h in HORIZONS}
    train_dates, holdout_dates = cs.strict_split(window)

    tracks = {"A_within_industry_pct": track_a, "B_xsect_zscore_of_pct": track_b,
              "C_xsect_zscore_raw": track_c}
    cells = []
    for tname, tw in tracks.items():
        for h in HORIZONS:
            s = cs.daily_ic(tw, rel[h])
            b = cs.cell_bootstrap(s, tname, h, tag="mean")
            tb = cs.cell_bootstrap(s, tname, h, dates=train_dates, tag="train")
            hb = cs.cell_bootstrap(s, tname, h, dates=holdout_dates, tag="holdout")
            n_days = int(np.isfinite(s.to_numpy()).sum())
            ne = n_eff(max(n_days, 1), h)
            tm, hm = tb.get("observed"), hb.get("observed")
            cells.append({
                "track": tname, "h": h,
                "mean_ic": b.get("observed"), "p": b.get("p"),
                "ci_lo": b.get("lo"), "ci_hi": b.get("hi"),
                "n_days": n_days, "n_eff": round(ne, 1),
                "train_mean_ic": tm, "train_p": tb.get("p"),
                "holdout_mean_ic": hm, "holdout_p": hb.get("p"),
                "holdout_same_sign": bool(tm is not None and hm is not None
                                          and tm != 0 and hm != 0
                                          and np.sign(tm) == np.sign(hm)),
                "seed": b["seed"],
            })
    # BH：每轨内 2 格族系 q（与生产 16 格族系分开报，避免跨语义混族）
    for tname in tracks:
        tc = [c for c in cells if c["track"] == tname]
        ps = [c["p"] if c["p"] is not None else 1.0 for c in tc]
        qs = bh_fdr(ps)
        for c, q in zip(tc, qs):
            c["q"] = float(q)
            c["sig_q05"] = bool(q < 0.05)

    # 与 panel_v3.json 生产轨对照
    panel_v3_path = OUT_DIR / "panel_v3.json"
    prod_compare = None
    if panel_v3_path.exists():
        pv3 = json.loads(panel_v3_path.read_text(encoding="utf-8"))
        prod_cells = {(c["factor"], c["h"]): c for c in pv3.get("cells", [])
                      if c["factor"] == cs.P2C_FACTOR}
        prod_a = {c["h"]: c for c in cells if c["track"] == "A_within_industry_pct"}
        prod_compare = []
        for h in HORIZONS:
            pc = prod_cells.get((cs.P2C_FACTOR, h))
            ac = prod_a.get(h)
            if pc is None or ac is None:
                continue
            prod_compare.append({
                "h": h,
                "prod_mean_ic": pc.get("mean_ic"), "prod_p": pc.get("p"), "prod_q": pc.get("q"),
                "trackA_mean_ic": ac.get("mean_ic"), "trackA_p": ac.get("p"), "trackA_q": ac.get("q"),
                "trackB_mean_ic": next(c.get("mean_ic") for c in cells
                                       if c["track"] == "B_xsect_zscore_of_pct" and c["h"] == h),
                "trackB_p": next(c.get("p") for c in cells
                                 if c["track"] == "B_xsect_zscore_of_pct" and c["h"] == h),
                "trackC_mean_ic": next(c.get("mean_ic") for c in cells
                                       if c["track"] == "C_xsect_zscore_raw" and c["h"] == h),
                "trackC_p": next(c.get("p") for c in cells
                                 if c["track"] == "C_xsect_zscore_raw" and c["h"] == h),
                "sign_A_vs_B": bool(np.sign(pc.get("mean_ic") or 0) == np.sign(
                    next(c.get("mean_ic") for c in cells if c["track"] == "B_xsect_zscore_of_pct" and c["h"] == h) or 0)),
            })

    # method_artifact 判定
    artifact_confirmed = False
    verdict_detail = []
    for h in HORIZONS:
        a = next(c for c in cells if c["track"] == "A_within_industry_pct" and c["h"] == h)
        b = next(c for c in cells if c["track"] == "B_xsect_zscore_of_pct" and c["h"] == h)
        c_ = next(c for c in cells if c["track"] == "C_xsect_zscore_raw" and c["h"] == h)
        sign_flip = (np.sign(a.get("mean_ic") or 0) != np.sign(b.get("mean_ic") or 0)
                     or np.sign(a.get("mean_ic") or 0) != np.sign(c_.get("mean_ic") or 0))
        sig_change = (a.get("sig_q05") != b.get("sig_q05"))
        if sign_flip or sig_change:
            artifact_confirmed = True
            verdict_detail.append(f"h{h}: sign_flip={sign_flip} sig_change={sig_change} "
                                  f"A_ic={a.get('mean_ic'):+.4f} B_ic={b.get('mean_ic'):+.4f} C_ic={c_.get('mean_ic'):+.4f}")
        else:
            verdict_detail.append(f"h{h}: 三轨一致 sign={np.sign(a.get('mean_ic') or 0):+.0f} "
                                  f"均不显著 q_A={a.get('q'):.3f} q_B={b.get('q'):.3f} q_C={c_.get('q'):.3f}")

    return {
        "experiment": "P2c_xsect_zscore_contrast",
        "now": str(now or date.today()),
        "window_start": str(window.min()), "window_end": str(window.max()),
        "n_industries": len(industries), "horizons": list(HORIZONS),
        "tracks": {"A": "行业内时序 expanding(250) pct + lag=1（生产口径）",
                   "B": "轨 A 逐日跨行业 z-score + lag=1（相对今天其他行业贵贱）",
                   "C": "raw PE 逐日跨行业 z-score + lag=1（纯横截面贵贱敏感性）"},
        "cells": cells, "prod_compare": prod_compare,
        "method_artifact_confirmed": bool(artifact_confirmed),
        "verdict_detail": verdict_detail,
        "prereg_direction": -1,
        "prereg_match": sum(1 for c in cells if c["track"] == "A_within_industry_pct"
                            and c.get("mean_ic") is not None and c["mean_ic"] != 0
                            and np.sign(c["mean_ic"]) == -1),
    }


def _md(payload: dict) -> str:
    lines = [f"# P2c 跨截面标准化对照实验（{payload['now']}；窗口 {payload['window_start']}→{payload['window_end']}；{payload['n_industries']} 行业）", "",
             "## 三轨语义", ""]
    for k, v in payload["tracks"].items():
        lines.append(f"- **轨 {k}**：{v}")
    lines += ["", "## 6 格结果（每轨内 BH q，族系独立于生产 16 格）", "",
              "| 轨 | h | mean IC | p | q | train p | holdout p | 同号 |", "|---|---:|---:|---:|---:|---:|---:|---|"]
    for c in payload["cells"]:
        lines.append(f"| {c['track']} | {c['h']} | {c['mean_ic']:+.4f} | {c['p']:.4f} | "
                     f"{c['q']:.4f} | {c['train_p']:.4f} | {c['holdout_p']:.4f} | "
                     f"{'是' if c['holdout_same_sign'] else '否'} |")
    lines += ["", "## method_artifact 判定", ""]
    for v in payload["verdict_detail"]:
        lines.append(f"- {v}")
    lines += ["", f"**结论**：method_artifact {'成立——换口径重测原假设（N21 复活条件①触发）' if payload['method_artifact_confirmed'] else '未成立——三轨一致符号且均不显著，降级 true_null 候选（标准化口径非混杂源）'}。",
              f"预登记方向（反转 IC 负）生产轨 A 匹配 {payload['prereg_match']}/2。", ""]
    if payload.get("prod_compare"):
        lines += ["## 与 panel_v3.json 生产轨对照", "",
                  "| h | 生产 mean IC | 生产 p | 生产 q | 轨B mean IC | 轨B p | 轨C mean IC | 轨C p | A/B 同号 |",
                  "|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
        for r in payload["prod_compare"]:
            lines.append(f"| {r['h']} | {r['prod_mean_ic']:+.4f} | {r['prod_p']:.4f} | {r['prod_q']:.4f} | "
                         f"{r['trackB_mean_ic']:+.4f} | {r['trackB_p']:.4f} | "
                         f"{r['trackC_mean_ic']:+.4f} | {r['trackC_p']:.4f} | {'是' if r['sign_A_vs_B'] else '否'} |")
        lines.append("")
    lines.append("*研究层产物，append-only；不构成投资建议。*")
    return "\n".join(lines) + "\n"


def _append_trial(payload: dict, data_dir=DATA) -> bool:
    trial_p = Path(data_dir) / "trial_log.json"
    entry_id = f"T_V3_P2C_XSECT_Z-{payload['now'][:7]}"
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
        "round": "V3-FOLLOWUP",
        "desc": f"P2c 跨截面标准化对照实验：轨A行业内时序pct vs 轨B跨行业当日z-score vs 轨C raw跨行业z-score，h{{20,60}}=6格；N21 method_artifact 复活条件①触发",
        "spec": {"window": f"{payload['window_start']}→{payload['window_end']}",
                 "n_industries": payload["n_industries"], "horizons": payload["horizons"],
                 "tracks": list(payload["tracks"].keys())},
        "n_tests": len(payload["cells"]),
        "result": f"method_artifact_confirmed={payload['method_artifact_confirmed']}；"
                  f"预登记方向生产轨匹配 {payload['prereg_match']}/2；" + "; ".join(payload["verdict_detail"]),
        "decision": ("换跨行业 z-score 口径重测原假设（N21①）" if payload["method_artifact_confirmed"]
                     else "降级 true_null 候选（标准化非混杂源）"),
        "failure_mode": "method_artifact" if payload["method_artifact_confirmed"] else "true_null",
        "confounder_detail": "行业内时序 expanding pct vs 跨行业当日 z-score 两种标准化语义对照",
    })
    core.atomic_write_text(trial_p, json.dumps(obj, ensure_ascii=False, indent=1))
    return True


def run(now: date | None = None, data_dir=DATA, force: bool = False) -> dict:
    root = Path(data_dir)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = build(now=now, data_dir=data_dir)
    month = payload["now"][:7]
    jf = OUT_DIR / "panel_v3_xsect_zscore.json"
    mf = OUT_DIR / "panel_v3_xsect_zscore.md"
    if jf.exists() and not force:
        return {"month": month, "written": False, "json": str(jf), "md": str(mf)}
    core.atomic_write_text(jf, json.dumps(payload, ensure_ascii=False, indent=1))
    core.atomic_write_text(mf, _md(payload))
    appended = _append_trial(payload, data_dir=data_dir)
    return {"month": month, "written": True, "json": str(jf), "md": str(mf),
            "trial_appended": appended,
            "method_artifact_confirmed": payload["method_artifact_confirmed"]}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="P2c 跨截面标准化对照实验")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--data-dir", default=str(DATA))
    ap.add_argument("--now", default="")
    args = ap.parse_args(argv)
    now = date.fromisoformat(args.now) if args.now else None
    out = run(now=now, data_dir=args.data_dir, force=args.force)
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())