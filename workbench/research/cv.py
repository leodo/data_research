# -*- coding: utf-8 -*-
"""W9/D4：purged/embargoed walk-forward CV + 校准 + deflated 命中率。

设计见 docs/design/RESEARCH_DIRECTIONAL_V2.md §4 D4。三件事：

1. :func:`purged_splits`——重叠标签（h 日前向收益）下，把训练集里标签窗
   ``[t, t+h]`` 与测试窗重叠的样本剔除，并在边界加禁运期（López de Prado）。
   现有 ``tests/walkforward.walkforward_odds`` 对固定信号做滚动 OOS 评估、无显式
   purging/embargo；这里是新工作，针对「训练窗上重选锚+挑候选格、测试窗评估」的
   条件方向信号。

2. :func:`walkforward_validate`——逐折：在训练窗重选方向锚（h=60 IC 符号）并计算
   全格条件 edge，挑出训练 edge 超阈的候选格，再到测试窗（OOS）评估同一格的 edge。
   聚合 OOS 命中率 / 平均 OOS edge / 相对训练的衰减。选择与评估分离，控选择偏差。

3. :func:`brier_score` / :func:`reliability_table` / :func:`deflate_hit_rate`——
   校准（P(up)=0.6 是否真 60% 涨）与多重检验 deflation（Harvey–Liu–Zhu 精神）。

纪律：纯计算，不读文件；尾档逻辑与 :func:`directional.favorable_mask` 逐字一致；
随机性由显式 seed 控制。
"""
from __future__ import annotations

import numpy as np

from workbench.research.stats import spearman

# 尾档有利方向：与 directional.favorable_mask 一致（多=上尾、空=下尾）。
_TAIL_Q_DEFAULT = 0.20


def purged_splits(n: int, horizon: int, *, embargo: int = 5, min_train: int = 250,
                  test_size: int = 250, step: int | None = None,
                  oos_frac: float = 0.4) -> list[tuple[np.ndarray, np.ndarray]]:
    """Purged/embargoed 滚动训练/测试位置划分。

    对每个测试折 ``[ts, ts+test_size)``：
      train = 位置 ``p`` 满足 ``p + horizon + embargo < ts``
      （标签窗 ``[p, p+horizon]`` 完全落在测试窗前，且留 embargo 禁运期），
      且训练位置数 ``>= min_train``。

    返回 ``[(train_pos, test_pos), ...]``，均为 ``np.ndarray`` 整数位置。
    ``step`` 默认等于 ``test_size``（不重叠测试折）。
    """
    n = int(n)
    horizon = max(1, int(horizon))
    test_size = int(test_size)
    if step is None:
        step = test_size
    first_test = int(n * (1.0 - oos_frac))
    starts = list(range(first_test, n - test_size + 1, max(1, int(step))))
    splits: list[tuple[np.ndarray, np.ndarray]] = []
    for ts in starts:
        te = ts + test_size
        train_hi = ts - horizon - embargo  # exclusive：训练标签窗须止于测试窗前
        if train_hi <= 0:
            continue
        train_pos = np.arange(0, train_hi)
        if len(train_pos) < min_train:
            continue
        splits.append((train_pos, np.arange(ts, te)))
    return splits


def edge_stats(pct, up, direction: int,
               tail_q: float = _TAIL_Q_DEFAULT) -> tuple:
    """子集上的条件 edge：返回 ``(p_up, baseline, edge_pp, n_signal, n_valid)``。

    ``pct`` / ``up`` 为一维数组（已子集化到状态 & 有效标签）。尾档逻辑与
    :func:`directional.favorable_mask` 逐字一致：direction>0 上尾 ``q>=1-tail_q``，
    direction<0 下尾 ``q<=tail_q``。``baseline = mean(up)`` = P(上涨|子集)。
    """
    pct = np.asarray(pct, float)
    up = np.asarray(up, float)
    ok = np.isfinite(pct) & np.isfinite(up)
    pct, up = pct[ok], up[ok]
    n_valid = int(len(up))
    if n_valid == 0 or int(direction) == 0:
        return (float("nan"), float("nan"), float("nan"), 0, n_valid)
    if direction > 0:
        thr = float(np.quantile(pct, 1.0 - tail_q))
        mask = pct >= thr
    else:
        thr = float(np.quantile(pct, tail_q))
        mask = pct <= thr
    n_signal = int(mask.sum())
    baseline = float(up.mean())
    if n_signal == 0:
        return (float("nan"), baseline, float("nan"), 0, n_valid)
    p_up = float(up[mask].mean())
    return (p_up, baseline, (p_up - baseline) * 100.0, n_signal, n_valid)


def _anchor_signs(pct_arr: dict, fwd_anchor: np.ndarray, train_pos: np.ndarray,
                  keys: list) -> dict:
    """训练窗上重选方向锚：每因子 spearman(pct, fwd_anchor) 的符号。"""
    anchors = {}
    for k in keys:
        x = pct_arr[k][train_pos]
        y = fwd_anchor[train_pos]
        ok = np.isfinite(x) & np.isfinite(y)
        if ok.sum() < 30:
            anchors[k] = 0
            continue
        rho = spearman(x[ok], y[ok])
        anchors[k] = int(np.sign(rho)) if rho == rho and rho != 0 else 0
    return anchors


def walkforward_validate(pct_map: dict, close, states: dict, direction_map: dict,
                         horizons, *, tail_q: float = _TAIL_Q_DEFAULT,
                         embargo: int = 5, min_train: int = 250,
                         test_size: int = 250, step: int | None = None,
                         oos_frac: float = 0.4, anchor_horizon: int = 60,
                         cand_edge_pp: float = 2.0, min_cand_signal: int = 20,
                         min_oos_signal: int = 10) -> dict:
    """Purged walk-forward 验证条件方向信号（训练窗选择、测试窗评估）。

    逐折：训练窗重选方向锚 + 计算全格 train edge；候选 = train edge >
    ``cand_edge_pp`` 且 ``n_signal >= min_cand_signal``；测试窗对同一格算 OOS edge
    （要求 ``n_signal >= min_oos_signal``）。聚合 OOS 命中率（OOS edge>0 占比）、
    平均 OOS edge、平均 train edge 与衰减。

    返回 dict：``n_folds`` / ``n_candidates`` / ``oos_hit_rate`` / ``mean_oos_edge_pp``
    / ``mean_train_edge_pp`` / ``decay_pp`` / ``folds`` / ``candidates``。
    """
    idx = close.index
    n = len(idx)
    keys = [k for k in pct_map if int(direction_map.get(k, 0)) != 0]
    pct_arr = {k: np.asarray(pct_map[k].reindex(idx), float) for k in keys}
    up_arr = {}
    for h in horizons:
        from workbench.research.directional import forward_up
        up_arr[h] = np.asarray(forward_up(close, h), float)
    fwd_anchor = np.asarray(close.shift(-anchor_horizon) / close - 1.0, float)
    state_arr = {s: np.asarray(states[s].reindex(idx).fillna(False), bool)
                 for s in states}

    splits = purged_splits(n, max(horizons), embargo=embargo, min_train=min_train,
                           test_size=test_size, step=step, oos_frac=oos_frac)
    candidates = []
    fold_summaries = []
    for fi, (train_pos, test_pos) in enumerate(splits):
        anchors = _anchor_signs(pct_arr, fwd_anchor, train_pos, keys)
        train_trains, test_trains = [], []
        for sname, smask in state_arr.items():
            for k in keys:
                d = anchors.get(k, 0)
                if d == 0:
                    continue
                for h in horizons:
                    up = up_arr[h]
                    pk = pct_arr[k]
                    tr_ok = smask[train_pos] & np.isfinite(pk[train_pos]) & np.isfinite(up[train_pos])
                    te_ok = smask[test_pos] & np.isfinite(pk[test_pos]) & np.isfinite(up[test_pos])
                    if tr_ok.sum() < 30 or te_ok.sum() < 10:
                        continue
                    tr_pu, _, tr_edge, tr_ns, _ = edge_stats(
                        pk[train_pos][tr_ok], up[train_pos][tr_ok], d, tail_q)
                    if not (tr_edge == tr_edge) or tr_edge <= cand_edge_pp:
                        continue
                    if tr_ns < min_cand_signal:
                        continue
                    te_pu, _, te_edge, te_ns, te_nv = edge_stats(
                        pk[test_pos][te_ok], up[test_pos][te_ok], d, tail_q)
                    if te_ns < min_oos_signal or not (te_edge == te_edge):
                        continue
                    rec = {
                        "fold": fi, "state": sname, "key": k, "horizon": h,
                        "direction_train": d,
                        "direction_d2": int(direction_map.get(k, 0)),
                        "anchor_match": bool(d == int(direction_map.get(k, 0))),
                        "train_edge_pp": round(tr_edge, 2),
                        "oos_edge_pp": round(te_edge, 2),
                        "train_p_up": (round(tr_pu, 4) if tr_pu == tr_pu else None),
                        "oos_p_up": (round(te_pu, 4) if te_pu == te_pu else None),
                        "train_n_signal": tr_ns, "oos_n_signal": te_ns,
                        "oos_hit": bool(te_edge > 0),
                    }
                    candidates.append(rec)
                    train_trains.append(tr_edge)
                    test_trains.append(te_edge)
        fold_summaries.append({
            "fold": fi,
            "train_range": [str(idx[train_pos[0]].date()), str(idx[train_pos[-1]].date())],
            "test_range": [str(idx[test_pos[0]].date()), str(idx[test_pos[-1]].date())],
            "n_train": int(len(train_pos)), "n_test": int(len(test_pos)),
            "n_candidates": len(train_trains),
            "mean_train_edge_pp": (round(float(np.mean(train_trains)), 2)
                                   if train_trains else None),
            "mean_oos_edge_pp": (round(float(np.mean(test_trains)), 2)
                                 if test_trains else None),
        })

    oos_edges = [c["oos_edge_pp"] for c in candidates]
    train_edges = [c["train_edge_pp"] for c in candidates]
    result = {
        "n_folds": len(splits),
        "n_candidates": len(candidates),
        "oos_hit_rate": (round(float(np.mean([c["oos_hit"] for c in candidates])), 3)
                         if candidates else None),
        "mean_oos_edge_pp": (round(float(np.mean(oos_edges)), 2)
                             if oos_edges else None),
        "mean_train_edge_pp": (round(float(np.mean(train_edges)), 2)
                               if train_edges else None),
        "decay_pp": (round(float(np.mean(train_edges) - np.mean(oos_edges)), 2)
                     if (train_edges and oos_edges) else None),
        "anchor_match_rate": (round(float(np.mean([c["anchor_match"] for c in candidates])), 3)
                              if candidates else None),
        "horizons": list(horizons),
        "embargo": embargo, "test_size": test_size, "oos_frac": oos_frac,
        "folds": fold_summaries,
        "candidates": candidates,
    }
    return result


def brier_score(p_pred, y_true) -> float:
    """Brier 分数：mean((p - y)^2)，越小越校准。p/y 为一维数组。"""
    p = np.asarray(p_pred, float)
    y = np.asarray(y_true, float)
    ok = np.isfinite(p) & np.isfinite(y)
    if ok.sum() == 0:
        return float("nan")
    return float(np.mean((p[ok] - y[ok]) ** 2))


def reliability_table(p_pred, y_true, n_bins: int = 10) -> list:
    """可靠性表：按预测概率分箱，返回每箱 (lo, hi, n, mean_pred, mean_obs)。"""
    p = np.asarray(p_pred, float)
    y = np.asarray(y_true, float)
    ok = np.isfinite(p) & np.isfinite(y)
    p, y = p[ok], y[ok]
    if len(p) == 0:
        return []
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    rows = []
    for i in range(n_bins):
        lo, hi = edges[i], edges[i + 1]
        if i == n_bins - 1:
            sel = (p >= lo) & (p <= hi)
        else:
            sel = (p >= lo) & (p < hi)
        if sel.sum() == 0:
            rows.append((round(lo, 2), round(hi, 2), 0, None, None))
        else:
            rows.append((round(lo, 2), round(hi, 2), int(sel.sum()),
                         round(float(p[sel].mean()), 3),
                         round(float(y[sel].mean()), 3)))
    return rows


def deflate_hit_rate(hit_rate: float, n_tests: int, n_samples: int,
                     horizon: int) -> float:
    """Deflated 命中率：按有效检验数与重叠标签独立窗数打折（Harvey–Liu–Zhu 精神）。

    ``hit_rate`` 为观测命中率；``n_tests`` 为族内检验数；``n_samples`` / ``horizon``
    用于估独立窗数 ``n_eff = n_samples / horizon``。返回打折后的命中率
    （近似：把观测 edge 相对 0.5 的超出按 ``1/sqrt(n_eff)`` 的标准误收缩）。
    """
    if hit_rate is None or n_samples <= 0 or horizon <= 0:
        return hit_rate
    n_eff = max(1.0, n_samples / float(horizon))
    # 观测命中率相对随机 0.5 的超出，按独立窗标准误收缩（t 型 deflation）。
    edge = hit_rate - 0.5
    se = 0.5 / np.sqrt(n_eff)
    t = edge / se if se > 0 else 0.0
    # deflated：若 t 不足 3（Harvey–Liu–Zhu 阈值），命中率向 0.5 收缩。
    if abs(t) < 3.0:
        shrink = max(0.0, abs(t) / 3.0)
        return round(0.5 + edge * shrink, 3)
    return round(hit_rate, 3)
