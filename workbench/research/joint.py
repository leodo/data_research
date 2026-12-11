# -*- coding: utf-8 -*-
"""W9/D6：多指标联立——共振剂量-反应 + 岭 logistic 联立模型。

设计动机（吸收负结果库教训，research/negative_results_backlog.md N7/N8）：
* N7「极值共振」15 格 0 FDR 显著、N8「底部概率模型」事件太少/阈值敏感——
  复活判据 = 预登记事件定义 + 真样本外（滚动起点）+ 不样本内挑阈值。
* D6 因此选两种「少检验、无阈值挑选」的联立方法：

A. 共振剂量-反应（dose-response）
   共振度 k = 当日处于有利侧的指标数（direction*(pct-50)>0，缺失记不利）。
   输出 P(up|k) 全表 + Spearman 趋势检验（循环平移 p，单一检验、不挑阈值）
   + 高共振尾档格（k ≥ 分位 (1-tail_q)，与 D1/D3 同端点可比）。

B. 岭 logistic 联立模型（ridge logistic joint model）
   P(up | 因子百分位向量)，L2 正则（截距不罚）；λ 由每折训练集内层
   purged 时序 CV 选（平票取大 λ=更强收缩）；外层 purged walk-forward
   （cv.purged_splits：非重叠测试折 + embargo + 标签窗 purge）。
   OOS 评估 = log-loss/Brier/AUC/方向准确率 vs 两个朴素基准 + 可比尾档端点：
   * 朴素基准双口径：OOS 事后基率（强基准，含水平漂移惩罚）与逐折训练
     基率（公平基准，分离水平漂移与条件技巧）；
   * call 格：模型判涨（p≥0.5）的 P(up)；
   * high 格：OOS 预测概率顶 tail_q 尾档的 P(up)。
   后两者都用循环平移 p（抗自相关），与 D1/D2/D3 同口径。

纪律
----
* 纯计算，不读文件、不碰全局；随机性由显式 seed 控制（stats.random_seed）。
* 标准化只用训练折统计（均值/标准差），测试折不参与（无泄漏）。
* 缺失百分位以 50（中性）填充后再标准化。
* 方向锚由调用方传入（仓库惯例：审计 h=60 IC 符号）；logistic 模型自学习
  符号，方向锚只用于因子筛选（与 D1/D3 一致）。
* 复用 cv.purged_splits / stats.circular_shift_p / wilson_ci /
  factor_utils.spearman，不造第二套口径。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from workbench.factor_utils import spearman
from workbench.research import cv as CV
from workbench.research.directional import (
    DEFAULT_TAIL_Q,
    baseline_up_rate,
    forward_up,
)
from workbench.research.stats import (
    circular_shift_p,
    random_seed,
    wilson_ci,
)

# λ 网格：标准化特征 + n≈10²~10³ 下的常规量级；内层 CV 选择，不手调。
# 上界扩到 3000：真实数据上内层 CV 常顶到边界（训练内关系弱），扩展网格
# 让「≈无信号」的强收缩解可被诚实选中，而非被迫停在欠收缩的边界值。
LAM_GRID: tuple[float, ...] = (0.3, 1.0, 3.0, 10.0, 30.0, 100.0, 300.0,
                               1000.0, 3000.0)
# 中性百分位：缺失因子以 50 填充（标准化后≈0，不偏拉任何一侧）。
NEUTRAL_PCT = 50.0


# ---------------------------------------------------------------- A. 剂量-反应
def resonance_count(factor_pct: dict[str, pd.Series],
                    direction_map: dict[str, int]) -> pd.Series:
    """共振度 k：当日处于有利侧的指标数（direction*(pct-50)>0）。

    缺失百分位记不利（不计入 k）；direction_map 缺/为 0 的因子跳过。
    返回与输入同索引的 float Series（取值 0..n_factors）。
    """
    k: pd.Series | None = None
    for key in sorted(factor_pct):
        d = int(direction_map.get(key, 0))
        if d == 0:
            continue
        pct = factor_pct[key]
        fav = ((d * (pct - 50.0) > 0) & pct.notna()).astype(float)
        k = fav if k is None else k + fav
    if k is None:
        idx = next(iter(factor_pct.values())).index
        return pd.Series(0.0, index=idx)
    return k


def dose_response(k: pd.Series, up: pd.Series, *, horizon: int,
                  n_factors: int, tail_q: float = DEFAULT_TAIL_Q,
                  n_boot: int = 1200, seed: int | None = None) -> dict:
    """共振剂量-反应：P(up|k) 表 + 趋势检验 + 高共振尾档格。

    * ``trend``：Spearman(k, up) + 循环平移 p（平移 k 相对 up，保留两条序列
      各自的自相关，只打破 k↔up 对齐）——单一趋势检验，不挑阈值（N7 教训）。
    * ``high_cell``：k ≥ 全样本 (1-tail_q) 分位的高共振格，P(up)/edge/Wilson CI
      + 循环平移 p——与 D1/D3 尾档端点同口径可比。
    """
    ok = k.notna() & up.notna()
    k_v = k[ok].to_numpy(float)
    up_v = up[ok].to_numpy(float)
    n_valid = int(len(up_v))
    out: dict = {
        "method": "dose_response", "horizon": int(horizon),
        "n_valid": n_valid, "n_factors": int(n_factors), "tail_q": tail_q,
        "baseline": (round(baseline_up_rate(up), 4) if n_valid else None),
        "table": [], "trend_spearman": None, "trend_p_shift": None,
        "high_cell": None,
    }
    if n_valid < 60:
        return out
    k_int = k_v.astype(int)
    for j in sorted(set(k_int.tolist())):
        m = k_int == j
        out["table"].append({"k": int(j), "n": int(m.sum()),
                             "p_up": round(float(up_v[m].mean()), 4)})
    rho = spearman(k_v, up_v)
    out["trend_spearman"] = None if rho != rho else round(float(rho), 4)
    s = random_seed("dose_trend", horizon, "shift") if seed is None else int(seed)
    out["trend_p_shift"] = _trend_shift_p(k_v, up_v, n_boot=n_boot, seed=s)
    thr = float(np.quantile(k_v, 1.0 - tail_q))
    mask = k_v >= thr
    n_sig = int(mask.sum())
    if n_sig >= 20:
        k_up = int(up_v[mask].sum())
        p_up = k_up / n_sig
        base = float(up_v.mean())
        ci_lo, ci_hi = wilson_ci(k_up, n_sig)
        s2 = (random_seed("dose_high", horizon, "shift")
              if seed is None else int(seed))
        res = circular_shift_p(up_v, np.flatnonzero(mask),
                               n_boot=n_boot, seed=s2, statistic=np.mean)
        out["high_cell"] = {
            "n_signal": n_sig, "p_up": round(p_up, 4),
            "ci": [round(ci_lo, 4), round(ci_hi, 4)],
            "baseline": round(base, 4),
            "edge_pp": round((p_up - base) * 100.0, 2),
            "p_shift": (None if res.get("p") is None
                        else round(float(res["p"]), 4)),
        }
    return out


def _trend_shift_p(k_v: np.ndarray, up_v: np.ndarray, *,
                   n_boot: int, seed: int) -> float | None:
    """Spearman 趋势的循环平移 p：平移 k 相对 up（保留自相关）。"""
    if len(k_v) < 60:
        return None
    res = circular_shift_p(k_v, np.arange(len(k_v)), n_boot=n_boot,
                           seed=seed,
                           statistic=lambda x: spearman(x, up_v, min_n=30))
    p = res.get("p")
    return None if p is None else round(float(p), 4)


# ---------------------------------------------------------------- B. 岭 logistic
def _sigmoid(z: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(np.asarray(z, float), -30.0, 30.0)))


def fit_ridge_logistic(X: np.ndarray, y: np.ndarray, lam: float, *,
                       iters: int = 60, tol: float = 1e-9) -> np.ndarray:
    """L2 岭 logistic（IRLS 牛顿步）；X 第 0 列为截距（不罚）。

    返回系数向量 b（含截距）。lam 只罚非截距系数。
    """
    X = np.asarray(X, float)
    y = np.asarray(y, float)
    n, d = X.shape
    if n == 0 or d == 0:
        return np.zeros(d)
    b = np.zeros(d)
    P = np.eye(d) * float(lam)
    P[0, 0] = 0.0
    for _ in range(int(iters)):
        w = np.clip(_sigmoid(X @ b), 1e-6, 1.0 - 1e-6)
        S = w * (1.0 - w)
        A = X.T @ (X * S[:, None]) + P
        g = X.T @ (y - w) - P @ b
        try:
            db = np.linalg.solve(A, g)
        except np.linalg.LinAlgError:
            db = np.linalg.lstsq(A, g, rcond=None)[0]
        b = b + db
        if not np.all(np.isfinite(b)) or float(np.max(np.abs(db))) < tol:
            break
    return b


def _log_loss(p: np.ndarray, y: np.ndarray) -> float:
    p = np.clip(np.asarray(p, float), 1e-6, 1.0 - 1e-6)
    y = np.asarray(y, float)
    return float(-np.mean(y * np.log(p) + (1.0 - y) * np.log(1.0 - p)))


def _auc(p: np.ndarray, y: np.ndarray) -> float:
    """Mann-Whitney AUC（秩公式，平权 0.5）。"""
    p = np.asarray(p, float)
    y = np.asarray(y, float).astype(int)
    n1 = int(y.sum())
    n0 = int(len(y) - n1)
    if n1 == 0 or n0 == 0 or len(y) == 0:
        return float("nan")
    r = pd.Series(p).rank().to_numpy(float)
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2.0) / (n1 * n0))


def _feature_stats(pct_map: dict[str, pd.Series], keys: list[str],
                   train_pos: np.ndarray) -> tuple[dict, dict]:
    """训练折统计（均值/标准差）；测试折只用它标准化（无泄漏）。"""
    mu: dict[str, float] = {}
    sd: dict[str, float] = {}
    for key in keys:
        v = pct_map[key].to_numpy(float)[train_pos]
        v = v[np.isfinite(v)]
        if len(v) >= 2:
            m, s = float(v.mean()), float(v.std())
            mu[key] = m if np.isfinite(m) else NEUTRAL_PCT
            sd[key] = s if np.isfinite(s) and s > 1e-9 else 1.0
        else:
            mu[key], sd[key] = NEUTRAL_PCT, 1.0
    return mu, sd


def _transform(pct_map: dict[str, pd.Series], keys: list[str],
               mu: dict[str, float], sd: dict[str, float],
               pos: np.ndarray) -> np.ndarray:
    """缺失填 50 → 训练折标准化 →  prepend 截距列。"""
    X = np.empty((len(pos), len(keys)))
    for j, key in enumerate(keys):
        v = pct_map[key].to_numpy(float)[pos]
        v = np.where(np.isfinite(v), v, NEUTRAL_PCT)
        X[:, j] = (v - mu[key]) / sd[key]
    return np.hstack([np.ones((len(pos), 1)), X])


def _select_lambda(X: np.ndarray, y: np.ndarray, horizon: int,
                   lam_grid: tuple[float, ...] = LAM_GRID,
                   *, min_train: int = 150,
                   seed: int = 0) -> tuple[float, np.ndarray]:
    """训练折内层 purged 时序 CV 选 λ；平票取大 λ（更强收缩）。

    内层划分复用 cv.purged_splits（oos_frac=0.5：训练集后一半做验证）。
    内层划分不足时退回网格中位 λ（显式记录，不静默）。
    """
    m = len(y)
    inner = CV.purged_splits(m, horizon, embargo=5, min_train=min_train,
                             test_size=max(60, m // 5), oos_frac=0.5)
    if not inner or m < 2 * min_train:
        lam = float(lam_grid[len(lam_grid) // 2])
        return lam, fit_ridge_logistic(X, y, lam)
    losses: dict[float, list[float]] = {lam: [] for lam in lam_grid}
    for tr, te in inner:
        for lam in lam_grid:
            b = fit_ridge_logistic(X[tr], y[tr], lam)
            losses[lam].append(_log_loss(_sigmoid(X[te] @ b), y[te]))
    mean = {lam: float(np.mean(v)) for lam, v in losses.items()}
    best = min(mean.values())
    lam = max(cand for cand in lam_grid if mean[cand] <= best + 1e-12)
    return float(lam), fit_ridge_logistic(X, y, lam)


def joint_walkforward(pct_map: dict[str, pd.Series], close: pd.Series, *,
                      horizon: int, keys: list[str] | None = None,
                      lam_grid: tuple[float, ...] = LAM_GRID,
                      tail_q: float = DEFAULT_TAIL_Q, n_boot: int = 1200,
                      seed: int = 0, test_size: int = 250,
                      oos_frac: float = 0.4, embargo: int = 5,
                      min_train: int = 250) -> dict:
    """岭 logistic 联立模型的 purged walk-forward OOS 评估。

    返回：``metrics``（OOS log-loss/Brier/AUC/方向准确率 vs 朴素基准）、
    ``cells``（call p≥0.5 与 high 顶尾档两个可比端点 + 循环平移 p）、
    ``reliability``（校准表）、``folds``（每折 λ/n/折内指标）、``lams``。
    """
    if keys is None:
        keys = sorted(pct_map)
    up = forward_up(close, horizon)
    up_all = up.to_numpy(float)
    n = len(close)
    splits = CV.purged_splits(n, horizon, embargo=embargo,
                              min_train=min_train, test_size=test_size,
                              oos_frac=oos_frac)
    oos_p: list[np.ndarray] = []
    oos_y: list[np.ndarray] = []
    oos_naive: list[np.ndarray] = []
    folds: list[dict] = []
    for tr, te in splits:
        tr = tr[np.isfinite(up_all[tr])]
        te = te[np.isfinite(up_all[te])]
        if len(tr) < min_train or len(te) < 30:
            continue
        mu, sd = _feature_stats(pct_map, keys, tr)
        Xtr = _transform(pct_map, keys, mu, sd, tr)
        ytr = up_all[tr]
        lam, b = _select_lambda(Xtr, ytr, horizon, lam_grid, seed=seed)
        Xte = _transform(pct_map, keys, mu, sd, te)
        p = _sigmoid(Xte @ b)
        yte = up_all[te]
        base = float(ytr.mean())
        oos_p.append(p)
        oos_y.append(yte)
        oos_naive.append(np.full(len(p), base))
        folds.append({
            "test_start": str(close.index[te[0]].date()),
            "test_end": str(close.index[te[-1]].date()),
            "n": int(len(te)), "lam": float(lam),
            "train_base": round(base, 4),
            "logloss": round(_log_loss(p, yte), 4),
            "naive_logloss": round(_log_loss(np.full(len(p), base), yte), 4),
            "auc": (None if not np.isfinite(_auc(p, yte))
                    else round(_auc(p, yte), 4)),
        })
    if not oos_p:
        return {"method": "logit_walkforward", "horizon": int(horizon),
                "n_factors": len(keys), "keys": list(keys),
                "lam_grid": list(lam_grid), "tail_q": tail_q,
                "n_oos": 0, "metrics": None, "cells": {},
                "reliability": [], "folds": [], "lams": []}
    p_oos = np.concatenate(oos_p)
    y_oos = np.concatenate(oos_y)
    naive_train = np.concatenate(oos_naive)
    base_oos = float(y_oos.mean())
    naive = np.full(len(y_oos), base_oos)
    ll_model = _log_loss(p_oos, y_oos)
    ll_naive = _log_loss(naive, y_oos)
    ll_naive_train = _log_loss(naive_train, y_oos)
    auc = _auc(p_oos, y_oos)
    call_mask = p_oos >= 0.5
    high_mask = p_oos >= float(np.quantile(p_oos, 1.0 - tail_q))
    metrics = {
        "n_oos": int(len(y_oos)),
        "baseline": round(base_oos, 4),
        "brier": round(float(np.mean((p_oos - y_oos) ** 2)), 4),
        "brier_naive": round(float(np.mean((naive - y_oos) ** 2)), 4),
        "logloss": round(ll_model, 4),
        "logloss_naive": round(ll_naive, 4),
        "logloss_improve": round(ll_naive - ll_model, 4),
        "logloss_naive_train": round(ll_naive_train, 4),
        "logloss_improve_train": round(ll_naive_train - ll_model, 4),
        "auc": (None if not np.isfinite(auc) else round(auc, 4)),
        "call_acc": (None if not call_mask.any()
                     else round(float(y_oos[call_mask].mean()), 4)),
        "call_n": int(call_mask.sum()),
        "pred_mean": round(float(p_oos.mean()), 4),
    }
    cells = {
        "call": _cell(p_oos, y_oos, call_mask, "logit_call", horizon,
                      tail_q, n_boot, seed),
        "high": _cell(p_oos, y_oos, high_mask, "logit_high", horizon,
                      tail_q, n_boot, seed),
    }
    reliability = CV.reliability_table(p_oos, y_oos)
    return {"method": "logit_walkforward", "horizon": int(horizon),
            "n_factors": len(keys), "keys": list(keys),
            "lam_grid": list(lam_grid), "tail_q": tail_q, "n_boot": n_boot,
            "n_oos": int(len(y_oos)), "metrics": metrics, "cells": cells,
            "reliability": reliability, "folds": folds,
            "lams": [f["lam"] for f in folds]}


def _cell(p_oos: np.ndarray, y_oos: np.ndarray, mask: np.ndarray,
          name: str, horizon: int, tail_q: float, n_boot: int,
          seed: int) -> dict | None:
    """OOS 尾档格：P(up)/edge/Wilson CI + 循环平移 p（与 D1 同口径）。"""
    n_sig = int(mask.sum())
    if n_sig < 20:
        return {"n_signal": n_sig, "p_up": None, "ci": None,
                "baseline": round(float(y_oos.mean()), 4),
                "edge_pp": None, "p_shift": None}
    k_up = int(y_oos[mask].sum())
    p_up = k_up / n_sig
    base = float(y_oos.mean())
    ci_lo, ci_hi = wilson_ci(k_up, n_sig)
    s = random_seed(name, horizon, "shift") + int(seed)
    res = circular_shift_p(y_oos, np.flatnonzero(mask),
                           n_boot=n_boot, seed=s, statistic=np.mean)
    return {"n_signal": n_sig, "p_up": round(p_up, 4),
            "ci": [round(ci_lo, 4), round(ci_hi, 4)],
            "baseline": round(base, 4),
            "edge_pp": round((p_up - base) * 100.0, 2),
            "p_shift": (None if res.get("p") is None
                        else round(float(res["p"]), 4))}
