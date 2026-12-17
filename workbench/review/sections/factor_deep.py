# -*- coding: utf-8 -*-
"""因子深化章节：把 V5 因子有效性研究产物搬上复盘页。

只读派生层 data/research/v5_factor_deep/*.json：不跑检验、不写数据、缺产物时显式降级。
展示三条离散触发器结果 + 状态分层关键发现 + 冗余矩阵残余 IC 排名。
"""
from __future__ import annotations

import json
from pathlib import Path

from workbench.review import analytics as A

TITLE = "因子深化"


def _load_json(root: Path, name: str) -> dict:
    p = root / "research" / "v5_factor_deep" / name
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def build(ctx) -> dict:
    root = Path(ctx.frame.index.name and "data" or "data")  # ctx 无 data_dir，用约定路径
    # 尝试从 ctx.raw 取已加载的产物
    v5 = ctx.payload("v5_factor_deep") or {}
    v5t = ctx.payload("v5_triggers") or {}
    v5s = ctx.payload("v5_step3456") or {}

    triggers = v5t.get("results") or {}
    factor_deep = v5.get("results") or {}
    step3_data = v5s.get("results", {}).get("step3_redundancy", {})

    if not triggers and not factor_deep and not step3_data:
        return {
            "title": TITLE,
            "available": False,
            "reason": "data/research/v5_factor_deep/ 产物缺失；先跑 python -m workbench.research.v5_triggers + v5_factor_deep_step3456",
        }

    rows = []
    # 触发器表
    trig_order = ("trigger_a_crowding_watch_reversal",
                   "trigger_b_dist_stress_rebound",
                   "trigger_c_disp_stress_long")
    for key in trig_order:
        r = triggers.get(key)
        if not r:
            continue
        p = r.get("diff_bootstrap_p") or r.get("boot_p_h20")
        sig = bool(p is not None and p < 0.05)
        rows.append({
            "trigger": key.replace("trigger_", "").replace("_", " "),
            "definition": r.get("definition", ""),
            "n_days": r.get("n_days_fired"),
            "base_rate": A.fnum(r.get("base_rate_industry") or r.get("base_rate"), 4),
            "fwd_mean": A.fnum(r.get("mean_fired_rel_h20") or r.get("mean_fwd_h20_fired"), 4),
            "baseline": A.fnum(r.get("mean_all_rel_h20") or r.get("mean_fwd_h20_base"), 4),
            "boot_p": A.fnum(p, 4),
            "significant": sig,
            "lift_vs_stress": A.fnum(r.get("lift_vs_cn_stress"), 3),
        })

    # 状态分层关键发现
    state_findings = []
    for f_key in ("dist_high250|h60_state", "crowding_share|h20_state"):
        sr = factor_deep.get(f_key)
        if not sr:
            continue
        for st_row in sr.get("per_state", []):
            if st_row.get("boot_p") is not None and st_row["boot_p"] < 0.10:
                state_findings.append({
                    "factor": f_key.split("|")[0],
                    "state": st_row["state"],
                    "mean_ic": A.fnum(st_row.get("mean_ic"), 4),
                    "boot_p": A.fnum(st_row.get("boot_p"), 4),
                    "n_days": st_row.get("n_days"),
                })

    # 残余 IC 排名（step3）
    residual = []
    for r in step3_data.get("residual_ic_after_cn_stress", []):
        ric = r.get("residual_ic")
        if ric is not None and abs(ric) >= 0.01:
            residual.append({
                "factor": r["factor"],
                "h": r["h"],
                "residual_ic": A.fnum(ric, 4),
                "raw_ic": A.fnum(r.get("raw_ic_mean"), 4),
            })
    residual.sort(key=lambda x: -abs(x["residual_ic"] or 0))

    return {
        "title": TITLE,
        "available": True,
        "meta": {
            "experiment": v5t.get("experiment") or v5.get("experiment"),
            "window": v5t.get("window") or v5.get("window"),
            "n_days": v5t.get("n_days") or v5.get("n_days"),
        },
        "triggers": rows,
        "state_findings": state_findings,
        "residual_ic_top": residual[:6],
        "disclosure": v5t.get("disclosure") or {},
    }
