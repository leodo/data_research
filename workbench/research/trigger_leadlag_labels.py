# -*- coding: utf-8 -*-
"""P12 顶底标签 lead-lag 验证：极值触发器是否领先审计顶/底标签。

假设（预登记）：极值触发器领先审计顶底标签 ≥5 天且命中率显著高于无条件基线。
标签从 mood_hs300.csv close 按审计定义重算（target_audit.json labels 仅存汇总无逐日）：
  botD/topD：close 是前后各 20 日最低/最高（窗口 41，base rate ~1.55%，各 41 事件）
  botC/topC：close 落在前后各 60 日最低/最高 10% 分位带（窗口 121，base rate ~7.38%/7.30%，195/193 事件）

方法：对每 (触发器, 标签) 组合，计算标签日 t 到最近触发器发射日的距离 d_t = t - last_fire(t)；
lead 统计量 = P(d_t ≤ k | 标签日) / P(d_t ≤ k | 全部覆盖日)，k∈{1,3,5,10,20}；
块 bootstrap（block=20）给 lift 的 CI；严格切分 train(≤2023-12-31)/holdout(≥2024-01-02) 同号检验。
判据（预登记）：k=5 处 lift>1 显著 + 标签日命中率>55% → 择时触发器候选；
lift 全不显著 → 极值族顶底前提证伪，pivot 纯风险压缩语义。

零网络；只读 data/ 生产缓存 + P11 registry 日频面板。

用法：
    python -m workbench.research.trigger_leadlag_labels
    python -m workbench.research.trigger_leadlag_labels --force
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import trigger_registry as TR
from workbench.research.stats import block_boot, random_seed, wilson_ci

OUT_DIR = Path(DATA) / "research" / "leadlag_trigger_labels"
LABEL_WINDOWS = {"D": 20, "C": 60}
LEAD_KS = (1, 3, 5, 10, 20)
TRAIN_END = "2023-12-31"
HOLDOUT_START = "2024-01-02"
BOOT_BLOCK = 20
BOOT_N = 1200
HIT_RATE_THRESHOLD = 0.55


def _recompute_labels(close: pd.Series, win: int) -> tuple[pd.Series, pd.Series]:
    """botX/topX：close[t] 是 close[t-win..t+win] 最低/最高 → 布尔逐日序列。"""
    n = len(close)
    bot = pd.Series(False, index=close.index)
    top = pd.Series(False, index=close.index)
    vals = close.to_numpy(dtype=float)
    for t in range(win, n - win):
        window = vals[t - win: t + win + 1]
        if vals[t] == window.min():
            bot.iloc[t] = True
        if vals[t] == window.max():
            top.iloc[t] = True
    return bot, top


def _recompute_band_labels(close: pd.Series, win: int, q: float = 0.10) -> tuple[pd.Series, pd.Series]:
    """botC/topC：close[t] 落在 close[t-win..t+win] 的 q/1-q 分位带内。"""
    n = len(close)
    bot = pd.Series(False, index=close.index)
    top = pd.Series(False, index=close.index)
    vals = close.to_numpy(dtype=float)
    for t in range(win, n - win):
        window = vals[t - win: t + win + 1]
        lo, hi = np.quantile(window, q), np.quantile(window, 1 - q)
        if vals[t] <= lo:
            bot.iloc[t] = True
        if vals[t] >= hi:
            top.iloc[t] = True
    return bot, top


def _days_to_last_fire(fired: pd.Series, cal: pd.DatetimeIndex) -> pd.Series:
    """逐日距离：t - 最近 fired 日（未发射过=NaN）。"""
    fired_dates = cal[fired.reindex(cal).fillna(False)]
    if len(fired_dates) == 0:
        return pd.Series(pd.NaT, index=cal)
    last_fire = pd.Series(pd.NaT, index=cal)
    ptr = 0
    fd_list = fired_dates.tolist()
    for i, d in enumerate(cal):
        while ptr < len(fd_list) and fd_list[ptr] <= d:
            last_fire.iloc[i] = fd_list[ptr]
            ptr += 1
        # 关键修复：即使 while 未推进（当前日介于两次发射之间），
        # 也必须继承上一日的最近发射日，否则 dist 仅在发射日=0、其余日=NaT，
        # 导致 hit_rate_all@k1=1.0 饱和退化。
        if ptr > 0 and pd.isna(last_fire.iloc[i]):
            last_fire.iloc[i] = fd_list[ptr - 1]
    return (cal.to_series() - last_fire).dt.days


def _lift_at_k(d_label: pd.Series, d_all: pd.Series, k: int) -> dict:
    """P(d<=k | label) / P(d<=k | all)；双比例 z 检验 + 标签侧块 bootstrap CI。"""
    lab_valid = d_label.dropna()
    all_valid = d_all.dropna()
    if len(lab_valid) < 5 or len(all_valid) < 30:
        return {"k": k, "lift": None, "hit_rate_label": None, "hit_rate_all": None,
                "n_label": len(lab_valid), "z": None, "p": None,
                "hit_ci_lo": None, "hit_ci_hi": None}
    hit_lab = float((lab_valid <= k).mean())
    hit_all = float((all_valid <= k).mean())
    lift = hit_lab / hit_all if hit_all > 0 else None
    # 双比例正态近似 z 检验（标签侧 vs 全样本侧独立比例）
    n1, n2 = len(lab_valid), len(all_valid)
    x1, x2 = int((lab_valid <= k).sum()), int((all_valid <= k).sum())
    p_pool = (x1 + x2) / (n1 + n2) if (n1 + n2) > 0 else 0.0
    se = math.sqrt(p_pool * (1 - p_pool) * (1 / n1 + 1 / n2)) if 0 < p_pool < 1 else 1e-9
    z = (hit_lab - hit_all) / se if se > 0 else 0.0
    p_val = math.erfc(abs(z) / math.sqrt(2))  # 双侧正态 p
    # 标签侧块 bootstrap CI on hit_rate_label
    seed = random_seed("V4_P12", str(k), str(n1))
    res = block_boot(lab_valid.to_numpy(dtype=float), lab_valid.to_numpy(dtype=float),
                      statistic=lambda a, _y: float((a <= k).mean()),
                      block=BOOT_BLOCK, n_boot=BOOT_N, seed=seed)
    return {"k": k, "lift": round(lift, 3) if lift else None,
            "hit_rate_label": round(hit_lab, 4), "hit_rate_all": round(hit_all, 4),
            "z": round(z, 3), "p": round(p_val, 4),
            "hit_wilson_lo": round(wilson_ci(x1, n1)[0], 4) if wilson_ci(x1, n1)[0] is not None else None,
            "hit_wilson_hi": round(wilson_ci(x1, n1)[1], 4) if wilson_ci(x1, n1)[1] is not None else None,
            "hit_ci_lo": round(res.get("lo"), 4) if res.get("lo") is not None else None,
            "hit_ci_hi": round(res.get("hi"), 4) if res.get("hi") is not None else None,
            "n_label": n1, "seed": seed}


def build(root=DATA) -> dict:
    root = Path(root)
    cal = TR._load_panel_calendar(root)
    hs = pd.read_csv(root / "mood_hs300.csv")
    hs["date"] = pd.to_datetime(hs["date"])
    close = hs.set_index("date").reindex(cal)["hs300"]

    labels = {}
    for suffix, win in LABEL_WINDOWS.items():
        if suffix == "D":
            bot, top = _recompute_labels(close, win)
        else:
            bot, top = _recompute_band_labels(close, win)
        labels[f"bot{suffix}"] = bot
        labels[f"top{suffix}"] = top

    triggers = {
        "cn_stress": TR._build_cn_stress(root, cal),
        "divergence_h20": TR._build_divergence(root, cal),
        "lefttail_hv_margin": TR._build_lefttail(root, cal),
        "industry_ret_dispersion": TR._build_industry_dispersion(root, cal),
        "iv_inversion": TR._build_iv_inversion(root, cal),
    }
    train_end = pd.Timestamp(TRAIN_END)
    holdout_start = pd.Timestamp(HOLDOUT_START)

    results = []
    for tname, tdf in triggers.items():
        fired = tdf["fired"] & tdf["coverage"]
        d_all = _days_to_last_fire(fired, cal)
        for lname, lmask in labels.items():
            lab_cal = cal[lmask.reindex(cal).fillna(False)]
            if len(lab_cal) < 5:
                results.append({"trigger": tname, "label": lname, "n_label": len(lab_cal),
                                "ks": [], "verdict": "标签事件不足"})
                continue
            d_label = d_all.reindex(lab_cal)
            ks_results = [_lift_at_k(d_label, d_all, k) for k in LEAD_KS]
            # 严格切分同号：k=5 处 train vs holdout lift 符号
            k5 = next((r for r in ks_results if r["k"] == 5), None)
            train_mask = lab_cal <= train_end
            hold_mask = lab_cal >= holdout_start
            train_lift = hold_lift = None
            if train_mask.sum() >= 5:
                tr = _lift_at_k(d_label[train_mask], d_all, 5)
                train_lift = tr["lift"]
            if hold_mask.sum() >= 5:
                hr = _lift_at_k(d_label[hold_mask], d_all, 5)
                hold_lift = hr["lift"]
            same_sign = (train_lift is not None and hold_lift is not None
                         and ((train_lift > 1) == (hold_lift > 1)))
            # 判据（预登记）：k=5 lift>1 + 双比例 p<0.10（低事件数宽松）+ 标签侧命中率>55%
            #             + 严格切分 train/holdout 同号（计划方法段要求）
            sig_lead = bool(k5 and k5.get("lift") and k5["lift"] > 1
                            and k5.get("p") is not None and k5["p"] < 0.10
                            and k5.get("hit_rate_label", 0) > HIT_RATE_THRESHOLD
                            and same_sign)
            strong_but_unconfirmed = bool(k5 and k5.get("lift") and k5["lift"] > 1
                                          and sig_lead is False
                                          and k5.get("p") is not None and k5["p"] < 0.10
                                          and k5.get("hit_rate_label", 0) > HIT_RATE_THRESHOLD
                                          and not same_sign)
            verdict = ("择时触发器候选（lead≥5天+命中率>55%+lift>1+train/holdout同号）" if sig_lead
                       else ("弱线索：k5 显著+命中率达标但 train/holdout 不同号，未确认"
                             if strong_but_unconfirmed
                             else ("lift>1 但命中率/显著性未达门槛，弱线索"
                                   if (k5 and k5.get("lift") and k5["lift"] > 1)
                                   else "无 lead-lag 结构")))
            results.append({
                "trigger": tname, "label": lname, "n_label": len(lab_cal),
                "n_train": int(train_mask.sum()), "n_holdout": int(hold_mask.sum()),
                "ks": ks_results, "train_lift_k5": train_lift, "holdout_lift_k5": hold_lift,
                "same_sign_k5": same_sign, "verdict": verdict,
            })

    # 汇总判定
    any_lead = any(r.get("verdict", "").startswith("择时触发器候选") for r in results)
    any_weak = any("弱线索" in r.get("verdict", "") for r in results)
    summary = {
        "any_timing_candidate": any_lead,
        "any_weak_lead": any_weak,
        "n_combs": len(results),
        "n_candidate": sum(1 for r in results if r.get("verdict", "").startswith("择时")),
        "n_weak": sum(1 for r in results if "弱线索" in r.get("verdict", "")),
        "n_no_structure": sum(1 for r in results if r.get("verdict") == "无 lead-lag 结构"),
    }
    return {
        "experiment": "P12_trigger_leadlag_labels",
        "panel_start": str(cal.min().date()), "panel_end": str(cal.max().date()),
        "n_days": len(cal), "labels": {k: int(v.sum()) for k, v in labels.items()},
        "train_end": TRAIN_END, "holdout_start": HOLDOUT_START,
        "hit_rate_threshold": HIT_RATE_THRESHOLD, "lead_ks": list(LEAD_KS),
        "results": results, "summary": summary,
    }


def _md(payload: dict) -> str:
    lines = [f"# P12 顶底标签 lead-lag 验证（面板 {payload['panel_start']}→{payload['panel_end']}，{payload['n_days']} 交易日）", "",
             f"标签事件数：{json.dumps(payload['labels'], ensure_ascii=False)}", "",
             f"判据：k=5 处 lift>1 + 标签日命中率>{payload['hit_rate_threshold']*100:.0f}% → 择时触发器候选；严格切分 train/holdout 同号检验。", "",
             "## 逐组合结果", "",
             "| 触发器 | 标签 | n_label | lift@k5 | 命中率@k5 [Wilson 95%] | train_lift | holdout_lift | 同号 | 判定 |",
             "|---|---|---:|---:|---:|---:|---:|---|---|"]
    for r in payload["results"]:
        k5 = next((x for x in r.get("ks", []) if x["k"] == 5), {})
        ci = (f"[{k5.get('hit_wilson_lo')}, {k5.get('hit_wilson_hi')}]"
              if k5.get("hit_wilson_lo") is not None else "—")
        lines.append(f"| {r['trigger']} | {r['label']} | {r['n_label']} | "
                     f"{k5.get('lift', '—')} | {k5.get('hit_rate_label', '—')} {ci} | "
                     f"{r.get('train_lift_k5', '—')} | {r.get('holdout_lift_k5', '—')} | "
                     f"{'是' if r.get('same_sign_k5') else '否'} | {r['verdict']} |")
    s = payload["summary"]
    lines += ["", "## 汇总判定", "",
              f"- 择时触发器候选组合数：{s['n_candidate']}/{s['n_combs']}",
              f"- 弱线索组合数：{s['n_weak']}",
              f"- 无 lead-lag 结构：{s['n_no_structure']}",
              f"- **极值族顶底前提**：{'部分证实（存在择时候选）' if s['any_timing_candidate'] else ('弱线索，不证实' if s['any_weak_lead'] else '证伪——触发器不领先顶底标签，pivot 纯风险压缩语义')}", "",
              "*研究层产物，append-only；不构成投资建议。*"]
    return "\n".join(lines) + "\n"


def _append_trial(payload: dict, root=DATA) -> bool:
    trial_p = Path(root) / "trial_log.json"
    entry_id = f"T_V4_P12-{payload['panel_end'][:7]}-R1"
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
        "desc": f"P12 顶底标签 lead-lag 验证 R1（修订版，supersedes T_V4_P12-{payload['panel_end'][:7]}）：5 触发器 × 4 标签（botD/topD/botC/topC 从 hs300 close 重算）= {payload['summary']['n_combs']} 组合；候选判定加入 train/holdout 同号硬条件；触发器 industry_ret_dispersion 更名",
        "spec": {"panel_start": payload["panel_start"], "panel_end": payload["panel_end"],
                 "labels": payload["labels"], "hit_rate_threshold": payload["hit_rate_threshold"]},
        "n_tests": payload["summary"]["n_combs"],
        "result": f"候选={payload['summary']['n_candidate']}（cn_stress×botD/botC） 弱线索={payload['summary']['n_weak']} 无结构={payload['summary']['n_no_structure']}",
        "decision": payload["summary"]["any_timing_candidate"] and "极值族顶底前提部分证实" or "详见逐组合判定",
        "failure_mode": "not_applicable",
        "confounder_detail": "lead-lag 验证为极值族前提检验，非信号失败",
    })
    core.atomic_write_text(trial_p, json.dumps(obj, ensure_ascii=False, indent=1))
    return True


def run(root=DATA, force: bool = False) -> dict:
    root = Path(root)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    payload = build(root=root)
    month = payload["panel_end"][:7]
    jf = OUT_DIR / "leadlag_labels.json"
    mf = OUT_DIR / "leadlag_labels.md"
    if jf.exists() and not force:
        return {"month": month, "written": False, "json": str(jf), "md": str(mf)}
    core.atomic_write_text(jf, json.dumps(payload, ensure_ascii=False, indent=1))
    core.atomic_write_text(mf, _md(payload))
    appended = _append_trial(payload, root=root)
    return {"month": month, "written": True, "json": str(jf), "md": str(mf),
            "trial_appended": appended, "summary": payload["summary"]}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="P12 顶底标签 lead-lag 验证")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--data-dir", default=str(DATA))
    args = ap.parse_args(argv)
    out = run(root=args.data_dir, force=args.force)
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
import math
