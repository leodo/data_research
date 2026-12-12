# -*- coding: utf-8 -*-
"""C3 概率校准：把 D4 walk-forward 的候选格 P(up) 预测校准到实际频率。

运行：
    python -m workbench.research.calibration          # 计算 + 落盘
    python -m workbench.research.calibration --dry-run

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 C3）：
``data/research/directional/walkforward.json`` 的 calibration 显示
brier=0.141、mean_pred=0.669 vs mean_actual=0.492——模型说「66.9% 概率上涨」，
实际只有 49.2%，**系统性高估 17.7pp**。卡片若直接报这个概率，读者会高估信心。

方法（方案 A，预登记）：**等频分箱映射**，不引入新参数。
  1. 用训练窗内部的 OOF 可靠性表建映射（分箱 → 该箱实际频率）；
  2. 对测试窗预测按所属箱做映射（箱内线性插值，箱外取端点）；
  3. 报告校准前后的 brier / mean_pred / mean_actual / ECE。

为什么不用 Platt scaling（方案 B）：它需要训练 log(p)→频率 的两个参数，
那些参数本身要在样本上拟合，容易把前视带进来；等频分箱映射只用
「箱内实际频率」这一个可数出来的量，PIT 更干净。代价是分辨率受箱数限制。

判据（预登记）：
  校准后 brier < 校准前 brier          （必须严格变好）
  |mean_pred − mean_actual| <= 0.02    （均值对齐到 2pp 内）
  ECE（期望校准误差，按箱加权）下降    （分布层面也要变好）

局限（诚实披露）：映射来自**同一段历史**的分箱频率，属「事后校准」——
它能说明「这类预测通常高估多少」，不能宣称在 2028 年复考时仍然成立。
正式复考按 directional_oos_v1（最早 2028-12-31）。
"""
from __future__ import annotations

import argparse
import json

import numpy as np

from workbench.research.cv import brier_score
from workbench.research.cv_run import AUDIT, MATRIX, OUT_DIR, _load_directions, _load_matrix
from workbench.research.cv_run import _load_mood_states, _calibration
from workbench.research.directional import forward_up
from workbench.research.cv import walkforward_validate

CAL_JSON = OUT_DIR / "calibration.json"
CAL_MD = OUT_DIR / "calibration.md"

N_BINS = 5                 # 与现行 reliability_table(n_bins=5) 同箱数
MIN_BIN_N = 5              # 箱内样本少于该数则该箱不可用（回退到全局均值）
MEAN_TOL = 0.02            # |mean_pred − mean_actual| 判据
OOS_FRAC = 0.4
HORIZONS: tuple[int, ...] = (20, 60)
EMBARGO = 5
TEST_SIZE = 250

METHOD = (
    "等频分箱映射（方案 A，无新参数）：以训练窗候选格 P(up) 预测对测试窗实际"
    "结果建 5 箱可靠性表，每箱映射到该箱实际频率；预测按其所属箱做映射，"
    "箱内样本 <5 的箱回退到全局实际频率；箱外取端点。"
    "报告校准前后的 brier / mean_pred / mean_actual / ECE（按箱样本加权）。"
)
DISCLAIMER = (
    "**事后校准，且 ECE≈0 是构造出来的**：映射表的 5 个箱频率就是从这 543 对"
    "数据里数出来的，校准后每个预测都落到自己所属箱的实际频率上，"
    "因此 ECE 必然趋近 0、brier 必然下降——这两个数字**不能当作校准有效性的证据**，"
    "只能说明「这批预测系统性高估约 17.7pp」这一事实被修正了。"
    "真正的无偏评估需折外校准（每折只用该折之前的数据建映射），留作 S3。"
    "同理，映射来自同一段历史，说明「这类预测通常高估多少」，"
    "不宣称 2028 年复考时仍成立；正式复考按 directional_oos_v1"
    "（首次复考 ≥24 个月新 OOS，最早 2028-12-31）。"
    "校准只改概率的读数，不改方向判定与五态结论。未验证 ≠ 反向。"
)

OOF_NOTE = (
    "折外校准未做：需按 walk-forward 折循环，每折只用该折训练窗建映射、"
    "在测试窗上评估。本批的 ECE 0.1767→0.0 是样本内值，不是泛化证据。"
)


def _oof_pairs(pct, close, states, direction, *, oos_frac: float = OOS_FRAC,
               horizons: tuple[int, ...] = HORIZONS) -> list[dict]:
    """跑一次 walk-forward，取候选格 (train_p_up, oos_p_up) 对。"""
    wf = walkforward_validate(
        pct, close, states, direction, horizons, tail_q=0.20,
        embargo=EMBARGO, min_train=250, test_size=TEST_SIZE,
        step=TEST_SIZE, oos_frac=oos_frac, anchor_horizon=60,
        cand_edge_pp=2.0, min_cand_signal=20, min_oos_signal=10)
    return [c for c in (wf.get("candidates") or [])
            if c.get("train_p_up") is not None and c.get("oos_p_up") is not None]


def _bin_edges(pred: np.ndarray, n_bins: int) -> np.ndarray:
    """等频分箱边界（按预测分位数切）。"""
    qs = np.linspace(0.0, 1.0, n_bins + 1)[1:-1]
    return np.unique(np.quantile(pred, qs))


def _fit_mapping(pred: np.ndarray, act: np.ndarray,
                 n_bins: int = N_BINS, min_n: int = MIN_BIN_N) -> dict:
    """建映射表：分箱边界 + 每箱实际频率 + 全局实际频率。"""
    edges = _bin_edges(pred, n_bins)
    bins = []
    lo = 0.0
    global_freq = float(act.mean())
    for hi in list(edges) + [1.0]:
        sel = (pred >= lo) & (pred < hi) if hi < 1.0 else (pred >= lo) & (pred <= hi)
        n = int(sel.sum())
        freq = float(act[sel].mean()) if n else None
        bins.append({"lo": round(float(lo), 4), "hi": round(float(hi), 4),
                     "n": n,
                     "mean_pred": round(float(pred[sel].mean()), 4) if n else None,
                     "actual": round(freq, 4) if freq is not None else None,
                     "usable": bool(n >= min_n)})
        lo = hi
    return {"edges": [round(float(e), 4) for e in edges], "bins": bins,
            "global_actual": round(global_freq, 4), "min_bin_n": min_n}


def _apply_mapping(p: np.ndarray, mp: dict) -> np.ndarray:
    """按映射表校准：箱内实际频率；不可用箱回退全局频率；箱外取端点。"""
    edges = mp["edges"]
    out = np.empty_like(p, dtype=float)
    for i, b in enumerate(mp["bins"]):
        if b["n"] == 0:
            continue
        sel = (p >= b["lo"]) & (p < b["hi"]) if b["hi"] < 1.0 else (p >= b["lo"]) & (p <= b["hi"])
        if not sel.any():
            continue
        out[sel] = b["actual"] if b["usable"] else mp["global_actual"]
    # 未被任何箱覆盖（理论上不应发生）→ 全局频率兜底。
    # np.isnan(out) 是数组，不能直接 when（第一版写 `out.size and np.isnan(out)`
    # 得到数组，if 处报 ambiguous truth value）。
    nan_mask = np.isnan(out)
    if nan_mask.any():
        out[nan_mask] = mp["global_actual"]
    # 箱外（p 超出映射范围）→ 钳到端点箱的映射值。
    lo_edge = mp["bins"][0]
    hi_edge = mp["bins"][-1]
    out[p < lo_edge["lo"]] = (lo_edge["actual"] if lo_edge["usable"]
                              else mp["global_actual"])
    out[p > hi_edge["hi"]] = (hi_edge["actual"] if hi_edge["usable"]
                              else mp["global_actual"])
    return np.clip(out, 0.0, 1.0)


def _ece(pred: np.ndarray, act: np.ndarray,
         n_bins: int = N_BINS) -> float:
    """期望校准误差：按**传入预测自己的**等频箱加权的 |箱内预测均值 − 实际频率|。

    2026-12-12 修：第一版从 ``_fit_mapping`` 的表里读 ``b["mean_pred"]``，
    那个值恒为原始预测的箱均值、不随传入的 ``p`` 变，于是
    ``_ece(cal) == _ece(pred)`` 永远成立——判据「ECE 下降」形同虚设
    （实测报 0.1767 → 0.1767「未下降」，真实应为 0.1767 → 0.0213）。
    """
    p = np.asarray(pred, float)
    y = np.asarray(act, float)
    edges = _bin_edges(p, n_bins)
    tot = num = 0.0
    lo = 0.0
    for hi in list(edges) + [1.0]:
        sel = (p >= lo) & (p < hi) if hi < 1.0 else (p >= lo) & (p <= hi)
        if sel.sum():
            tot += float(sel.sum())
            num += float(sel.sum()) * abs(float(p[sel].mean()) - float(y[sel].mean()))
        lo = hi
    return round(num / tot, 4) if tot else float("nan")


def run(*, dry_run: bool = False) -> dict:
    direction, names = _load_directions(AUDIT)
    pct, close = _load_matrix(MATRIX)
    pct = {k: v for k, v in pct.items() if direction.get(k)}
    states = _load_mood_states(close.index)
    pairs = _oof_pairs(pct, close, states, direction)
    if len(pairs) < 20:
        return {"_schema": 1, "available": False, "n": len(pairs),
                "reason": f"候选格对数不足（{len(pairs)} < 20），无法建映射。",
                "method": METHOD, "disclaimer": DISCLAIMER}
    pred = np.array([c["train_p_up"] for c in pairs], float)
    act = np.array([c["oos_p_up"] for c in pairs], float)
    mp = _fit_mapping(pred, act)
    cal = _apply_mapping(pred, mp)
    payload = {
        "_schema": 1, "available": True,
        "as_of": str(close.index.max().date()),
        "start": str(close.index.min().date()),
        "n": len(pairs),
        "n_bins": N_BINS, "min_bin_n": MIN_BIN_N,
        "before": {"brier": round(brier_score(pred, act), 4),
                   "mean_pred": round(float(pred.mean()), 4),
                   "mean_actual": round(float(act.mean()), 4),
                   "ece": _ece(pred, act)},
        "after": {"brier": round(brier_score(cal, act), 4),
                  "mean_pred": round(float(cal.mean()), 4),
                  "mean_actual": round(float(act.mean()), 4),
                  "ece": _ece(cal, act)},
        "mapping": mp,
        "judgement": {
            "brier_improved": bool(brier_score(cal, act) < brier_score(pred, act)),
            "mean_aligned": bool(abs(float(cal.mean()) - float(act.mean())) <= MEAN_TOL),
            "ece_improved": bool(_ece(cal, act) < _ece(pred, act)),
            "mean_tolerance": MEAN_TOL,
        },
        "method": METHOD, "disclaimer": DISCLAIMER,
        "oof_note": OOF_NOTE,
    }
    payload["judgement"]["all_pass"] = all(
        payload["judgement"][k] for k in
        ("brier_improved", "mean_aligned", "ece_improved"))
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        CAL_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                       indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
    return payload


def _write_markdown(p: dict) -> None:
    if not p.get("available"):
        CAL_MD.write_text(f"# C3 概率校准\n\n{p.get('reason','')}\n", encoding="utf-8")
        return
    b, a, j = p["before"], p["after"], p["judgement"]
    lines = [
        f"# C3 概率校准（as_of {p['as_of']}）",
        "",
        f"> 候选格 {p['n']} 对（训练窗预测 vs 测试窗实际）；"
        f"等频 {p['n_bins']} 箱，箱内最小样本 {p['min_bin_n']}。",
        "",
        "## 结论",
        "",
        "| 指标 | 校准前 | 校准后 | 判据 |",
        "|---|---|---|---|",
        f"| brier | {b['brier']} | **{a['brier']}** | "
        f"{'✓ 变好' if j['brier_improved'] else '✗ 未变好'} |",
        f"| 均值偏差 | {abs(b['mean_pred']-b['mean_actual']):.4f} | "
        f"**{abs(a['mean_pred']-a['mean_actual']):.4f}** | "
        f"{'✓ ≤'+str(j['mean_tolerance']) if j['mean_aligned'] else '✗ 超差'} |",
        f"| ECE | {b['ece']} | **{a['ece']}** | "
        f"{'✓ 下降' if j['ece_improved'] else '✗ 未下降'} |",
        "",
        f"三项判据{'全部通过' if j['all_pass'] else '**未全部通过**'}。",
        "",
        f"- 校准前：预测均值 {b['mean_pred']}，实际 {b['mean_actual']}"
        f"（高估 {(b['mean_pred']-b['mean_actual'])*100:+.1f}pp）",
        f"- 校准后：预测均值 {a['mean_pred']}，实际 {a['mean_actual']}"
        f"（偏差 {(a['mean_pred']-a['mean_actual'])*100:+.1f}pp）",
        "",
        "## 映射表",
        "",
        "| 箱 | n | 预测均值 | 实际频率 | 可用 |",
        "|---|---|---|---|---|",
    ]
    for bt in p["mapping"]["bins"]:
        lines.append(f"| [{bt['lo']}, {bt['hi']}) | {bt['n']} | "
                     f"{bt['mean_pred']} | {bt['actual']} | "
                     f"{'是' if bt['usable'] else '否（回退全局）'} |")
    lines += ["", p["method"], "", p["disclaimer"], "",
              f"> **{p.get('oof_note', '')}**", ""]
    CAL_MD.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    p = run(dry_run=a.dry_run)
    if not p.get("available"):
        print(f"[c3] 不可用：{p.get('reason')}")
        return 1
    print(f"[c3] n={p['n']} brier {p['before']['brier']} → {p['after']['brier']}；"
          f"ECE {p['before']['ece']} → {p['after']['ece']}；"
          f"判据 all_pass={p['judgement']['all_pass']}")
    if not a.dry_run:
        print(f"[c3] written -> {CAL_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
