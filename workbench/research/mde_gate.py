# -*- coding: utf-8 -*-
"""P16 MDE 准入门禁：连续族新扫描因子的效应量-噪声地板前置检验。

动机：V3 连续族 BH 全灭于功率天花板（效应 0.02-0.06 vs MDE 0.15-0.23），
D1 新扫描若不做 MDE 前置门禁会重复零 treadmill。本模块把 mde_ic(n_eff) 封装为
可复用的准入判定：expected_effect > ratio×MDE(n_eff(n_days,horizon)) 才入连续族扫描队列；
否则路由至极值族/延迟池，不浪费 BH 功率。

接口：
    admit(expected_effect_pp, n_days, horizon, ratio=0.5) -> dict
        {mde, threshold, expected, pass, route, n_eff}
    batch_admit(candidates: list[dict]) -> dict
        批量评估，candidates 每条含 factor/expected_effect_pp/n_days/horizon
    run(root, force) -> 产物 data/research/mde_gate/admission_log.{json,md} + trial T_V4_P16-<month>

零网络；只读 data/ 生产缓存推断 n_days（默认用窗口 2016-01-11→今）。

用法：
    python -m workbench.research.mde_gate
    python -m workbench.research.mde_gate --force
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research.stats import mde_ic, n_eff

OUT_DIR = Path(DATA) / "research" / "mde_gate"
DEFAULT_RATIO = 0.5
# D1 候选队列：P14/P15 已审计的边缘候选 + 左尾因子，预期效应取各自先验证据
D1_CANDIDATES = [
    {"factor": "crowding_share|h60", "expected_effect_pp": 5.35, "horizon": 60,
     "prior_evidence": "P3 raw IC=-0.0535 expanding250；P14 R1 power_insufficient（like-for-like 窗口无符号翻转）",
     "note": "效应量 5.35pp > MDE(60d) 阈值？待算"},
    {"factor": "crowding_share|h1", "expected_effect_pp": 1.58, "horizon": 1,
     "prior_evidence": "P15 R1 BH q=0.03 IC=-0.0158；P14 R1 power_insufficient；MDE 门禁灭",
     "note": "效应量 1.58pp 远低于 MDE(1d)"},
    {"factor": "div20|h5", "expected_effect_pp": 3.99, "horizon": 5,
     "prior_evidence": "iv_term q=0.068；P14 R1 true_null_candidate（own_iv div20 lag 无衰减）",
     "note": "效应量 3.99pp vs MDE(5d)"},
    {"factor": "margin_participation|lefttail", "expected_effect_pp": 4.90, "horizon": 20,
     "prior_evidence": "asym_ratio=4.90 q=0.2189 未显著；P13 power_insufficient",
     "note": "左尾 asym 非标准 IC，量纲不可比，仅占位"},
    {"factor": "qschsl|market_ts", "expected_effect_pp": 1.71, "horizon": 5,
     "prior_evidence": "P15 Track B lag5 IC=-0.0171 p=0.56 无显著",
     "note": "效应量 1.71pp vs MDE(5d)"},
]


def admit(expected_effect_pp: float, n_days: int, horizon: int, ratio: float = DEFAULT_RATIO) -> dict:
    """单因子准入判定。expected_effect_pp 为百分点效应量（如 IC×100 或 asym pp）。"""
    ne = n_eff(max(n_days, 1), horizon)
    mde = float(mde_ic(ne)) if ne > 0 else float("nan")
    # mde_ic 返回 IC 单位；转为 pp 口径比较（IC×100 = pp）
    mde_pp = mde * 100 if not np.isnan(mde) else float("nan")
    threshold_pp = ratio * mde_pp
    passed = bool(not np.isnan(mde_pp) and expected_effect_pp > threshold_pp)
    route = "continuous_family_admit" if passed else "extreme_family_or_deferred_pool"
    return {
        "expected_effect_pp": round(expected_effect_pp, 3),
        "n_eff": round(ne, 1), "mde_ic": round(mde, 4) if not np.isnan(mde) else None,
        "mde_pp": round(mde_pp, 3) if not np.isnan(mde_pp) else None,
        "threshold_pp": round(threshold_pp, 3) if not np.isnan(threshold_pp) else None,
        "ratio": ratio, "pass": passed, "route": route,
    }


def batch_admit(candidates: list[dict], n_days: int, ratio: float = DEFAULT_RATIO) -> dict:
    results = []
    for c in candidates:
        a = admit(c["expected_effect_pp"], n_days, c["horizon"], ratio)
        results.append({**c, **a})
    n_pass = sum(1 for r in results if r["pass"])
    return {
        "n_candidates": len(results), "n_pass": n_pass, "n_fail": len(results) - n_pass,
        "pass_rate": round(n_pass / len(results), 3) if results else None,
        "results": results,
        "verdict": (f"D1 队列 {n_pass}/{len(results)} 过 MDE 门禁入连续族扫描；"
                    f"{len(results)-n_pass} 路由极值族/延迟池"),
    }


def _md(payload: dict) -> str:
    lines = [f"# P16 MDE 准入门禁（n_days={payload['n_days']}，ratio={payload['ratio']}）", "",
             f"D1 候选队列 {payload['batch']['n_candidates']} 条，过门禁 {payload['batch']['n_pass']} 条。", "",
             "## 逐候选判定", "",
             "| 因子 | h | 预期效应 pp | MDE pp | 阈值 pp | pass | 路由 |",
             "|---|---:|---:|---:|---:|---|---|"]
    for r in payload["batch"]["results"]:
        fac_disp = str(r["factor"]).replace("|", "\\|")
        lines.append(f"| {fac_disp} | {r['horizon']} | {r['expected_effect_pp']} | "
                     f"{r.get('mde_pp', '—')} | {r.get('threshold_pp', '—')} | "
                     f"{'✓' if r['pass'] else '✗'} | {r['route']} |")
    lines += ["", "## 判定", "", payload["batch"]["verdict"], "",
              "*门禁基础设施层产物；不构成投资建议。*"]
    return "\n".join(lines) + "\n"


def _append_trial(payload: dict, root=DATA) -> bool:
    trial_p = Path(root) / "trial_log.json"
    entry_id = f"T_V4_P16-{payload['window_end'][:7]}-R1"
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
    b = payload["batch"]
    obj["entries"].append({
        "id": entry_id,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V4",
        "desc": f"P16 MDE 准入门禁 R1（修订版，supersedes T_V4_P16-{payload['window_end'][:7]}）：D1 队列 {b['n_candidates']} 候选过 ratio={payload['ratio']}×MDE(n_eff) 门禁；{b['n_pass']} pass {b['n_fail']} fail",
        "spec": {"n_days": payload["n_days"], "ratio": payload["ratio"],
                 "candidates": [r["factor"] for r in b["results"]]},
        "n_tests": b["n_candidates"],
        "result": b["verdict"],
        "decision": f"pass_rate={b['pass_rate']}",
        "failure_mode": "not_applicable",
        "confounder_detail": "MDE 门禁为连续族准入基础设施，非信号失败；防零 BH treadmill",
    })
    core.atomic_write_text(trial_p, json.dumps(obj, ensure_ascii=False, indent=1))
    return True


def run(root=DATA, force: bool = False) -> dict:
    root = Path(root)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # n_days 用生产窗口推断
    hs = pd.read_csv(root / "mood_hs300.csv")
    hs["date"] = pd.to_datetime(hs["date"])
    window = hs[hs["date"] >= pd.Timestamp("2016-01-11")]
    n_days = len(window)
    window_end = str(window["date"].max().date())
    batch = batch_admit(D1_CANDIDATES, n_days=n_days)
    payload = {"experiment": "P16_mde_gate", "n_days": n_days, "ratio": DEFAULT_RATIO,
               "window_end": window_end, "batch": batch}
    month = window_end[:7]
    jf = OUT_DIR / "admission_log.json"
    mf = OUT_DIR / "admission_log.md"
    if jf.exists() and not force:
        return {"month": month, "written": False, "json": str(jf), "md": str(mf)}
    core.atomic_write_text(jf, json.dumps(payload, ensure_ascii=False, indent=1))
    core.atomic_write_text(mf, _md(payload))
    appended = _append_trial(payload, root=root)
    return {"month": month, "written": True, "json": str(jf), "md": str(mf),
            "trial_appended": appended, "summary": batch}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="P16 MDE 准入门禁")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--data-dir", default=str(DATA))
    args = ap.parse_args(argv)
    out = run(root=args.data_dir, force=args.force)
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
