# -*- coding: utf-8 -*-
"""研究层统计原语：收敛现有实现 + 补齐功效/零分布/置信区间。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §7。纪律：

* 不复制 ``factor_utils`` 的 ``spearman`` / ``bh_fdr`` / ``block_boot_p``，直接复用；
* 新增函数只做纯计算，随机性由显式 ``seed`` 控制，不依赖全局 RNG；
* 所有 p 值同时返回分辨率下限 ``p_floor``，调用方必须用 ``resolution_ok`` 判断；
* 这里的 MDE 是诊断近似，不是精确功效保证。
"""
from __future__ import annotations

import hashlib
import math
from statistics import NormalDist

import numpy as np

# 复用 L0/L1 的既有实现，避免两套口径漂移。
from workbench.factor_utils import bh_fdr, block_boot_p, spearman  # noqa: F401

__all__ = [
    "spearman", "bh_fdr", "block_boot_p",
    "n_eff", "mde_ic", "mde_group", "wilson_ci",
    "block_boot", "circular_shift_p", "random_seed",
    "resolution_ok", "min_boot", "z_value",
]


# ---------------------------------------------------------------- 功效
def z_value(alpha: float = 0.05, power: float = 0.8) -> float:
    """双侧 α、给定 power 的 z 和。"""
    return (NormalDist().inv_cdf(1.0 - alpha / 2.0)
            + NormalDist().inv_cdf(power))


def n_eff(n_valid: int, horizon: int, native_gap: float = 1.0) -> float:
    """重叠标签的独立窗口数。

    ``native_gap`` 是序列原生观测间隔（交易日）；日频=1，月频≈21。
    月频 + 60 日标签时，60/21≈2.86，等价于每 2.86 个月一个独立窗口。
    """
    h = max(1.0, float(horizon) / max(1.0, float(native_gap)))
    return max(1.0, float(n_valid) / h)


def mde_ic(n_eff: float, alpha: float = 0.05, power: float = 0.8) -> float:
    """80% power 下可检测的 |Spearman IC|（Fisher z 近似）。"""
    if n_eff <= 4:
        return 1.0
    return min(1.0, math.tanh(z_value(alpha, power) / math.sqrt(n_eff - 3.0)))


def mde_group(sigma: float, n_eff: float, frac: float = 0.3,
              alpha: float = 0.05, power: float = 0.8) -> float:
    """尾部分组的可检测均值差；sigma 与返回值同单位。"""
    n1 = max(1.0, float(frac) * float(n_eff))
    if n1 < 2:
        return float("inf")
    return z_value(alpha, power) * float(sigma) * math.sqrt(2.0 / n1)


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float | None, float | None]:
    """二项比例的 Wilson 区间，返回 0–1 的比例。"""
    if n <= 0:
        return None, None
    p = k / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


# ---------------------------------------------------------------- 零分布
def block_boot(x, y, statistic, *, block: int = 60, n_boot: int = 4000,
               seed: int = 0, null: float = 0.0) -> dict:
    """配对数组的移动块 bootstrap。

    ``statistic(x_sub, y_sub) -> float``；块长 = horizon，保留重叠结构。
    返回 observed / lo / hi / se / p / p_floor / n_blocks。
    """
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    n = len(x)
    if n < max(2 * block, 20):
        return {"n": n, "n_blocks": 0, "observed": None, "lo": None, "hi": None,
                "se": None, "p": 1.0, "p_floor": 1.0}
    starts = np.arange(0, n - block + 1, block)
    rng = np.random.default_rng(int(seed))
    vals = np.empty(n_boot, float)
    for b in range(n_boot):
        pick = rng.integers(0, len(starts), len(starts))
        idx = np.concatenate([np.arange(starts[j], starts[j] + block) for j in pick])
        try:
            vals[b] = float(statistic(x[idx], y[idx]))
        except (ValueError, ZeroDivisionError, FloatingPointError):
            vals[b] = np.nan
    vals = vals[np.isfinite(vals)]
    if len(vals) < 100:
        return {"n": n, "n_blocks": int(len(starts)), "observed": None,
                "lo": None, "hi": None, "se": None, "p": 1.0,
                "p_floor": 1.0 / (len(vals) + 1.0)}
    lo, hi = np.percentile(vals, [2.5, 97.5])
    p = 2.0 * min(float((vals <= null).mean()), float((vals >= null).mean()))
    return {
        "n": n, "n_blocks": int(len(starts)),
        "observed": float(statistic(x, y)),
        "lo": float(lo), "hi": float(hi),
        "se": float(vals.std(ddof=1)),
        "p": min(1.0, max(0.0, p)),
        "p_floor": 1.0 / (n_boot + 1.0),
    }


def circular_shift_p(values, event_idx, *, n_boot: int = 4000,
                     seed: int = 0, statistic=np.mean) -> dict:
    """循环平移零分布：保留事件间隔与收益自相关，只打破事件↔收益对齐。"""
    v = np.asarray(values, float)
    finite = np.flatnonzero(np.isfinite(v))
    if not len(finite):
        return {"n": 0, "observed": None, "p": 1.0, "null_ci": [None, None],
                "p_floor": 1.0 / (n_boot + 1.0)}
    n_valid = int(finite[-1]) + 1
    ev = np.asarray(event_idx, int)
    ev = ev[(ev >= 0) & (ev < n_valid)]
    if len(ev) < 5:
        return {"n": int(len(ev)), "observed": None, "p": 1.0,
                "null_ci": [None, None], "p_floor": 1.0 / (n_boot + 1.0)}
    obs = float(statistic(v[ev]))
    rng = np.random.default_rng(int(seed))
    null = np.empty(n_boot, float)
    for b in range(n_boot):
        shift = int(rng.integers(1, n_valid))
        x = np.roll(v[:n_valid], shift)[ev]
        x = x[np.isfinite(x)]
        null[b] = float(statistic(x)) if len(x) >= 5 else np.nan
    null = null[np.isfinite(null)]
    if len(null) < 100:
        return {"n": int(len(ev)), "observed": obs, "p": 1.0,
                "null_ci": [None, None], "p_floor": 1.0 / (n_boot + 1.0)}
    lo, hi = np.percentile(null, [2.5, 97.5])
    p = 2.0 * min(float((null >= obs).mean()), float((null <= obs).mean()))
    return {
        "n": int(len(ev)), "observed": obs,
        "null_mean": float(null.mean()),
        "null_ci": [float(lo), float(hi)],
        "p": min(1.0, max(0.0, p)),
        "p_floor": 1.0 / (n_boot + 1.0),
    }


# ---------------------------------------------------------------- 可复现
def random_seed(*parts) -> int:
    """由实验/序列/检验/标签/周期派生确定性 seed；不依赖全局 RNG。"""
    raw = "|".join(str(p) for p in parts).encode("utf-8")
    return int(hashlib.sha1(raw).hexdigest()[:8], 16)


def resolution_ok(n_tests: int, alpha: float = 0.05, n_boot: int = 4000) -> bool:
    """bootstrap 分辨率是否细于 BH 的最小阈值。"""
    if n_tests <= 0:
        return True
    return (1.0 / (n_boot + 1.0)) < (alpha / n_tests)


def min_boot(n_tests: int, alpha: float = 0.05) -> int:
    """满足 BH 分辨率的最小重采样次数（向上取整到 100）。"""
    if n_tests <= 0:
        return 1000
    need = math.ceil(n_tests / alpha)
    return int(math.ceil((need + 1) / 100.0) * 100)
