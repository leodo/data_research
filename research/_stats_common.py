# -*- coding: utf-8 -*-
"""研究脚本共用的小统计工具（均值/胜率/Wilson CI/Newey-West OLS）。

只放无副作用、无 IO 的纯函数；研究脚本从这里复用，避免各写一份。
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def wilson(k, n, z=1.96):
    if n == 0:
        return (np.nan, np.nan)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0, c - h) * 100, min(1, c + h) * 100)


def mean_stats(x):
    """均值/中位/标准差/t/上涨占比 + Wilson 95%CI。样本 <5 返回 NaN。"""
    x = pd.Series(x).dropna().values
    n = len(x)
    if n < 5:
        return dict(n=n, mean=np.nan, med=np.nan, sd=np.nan, t=np.nan,
                    up=np.nan, up_lo=np.nan, up_hi=np.nan)
    m, sd = x.mean(), x.std(ddof=1)
    up = (x > 0).sum()
    lo, hi = wilson(up, n)
    return dict(n=int(n), mean=round(float(m), 3), med=round(float(np.median(x)), 3),
                sd=round(float(sd), 3), t=round(float(m / (sd / np.sqrt(n))), 2),
                up=round(float(up / n * 100), 1), up_lo=round(lo, 1), up_hi=round(hi, 1))


def ols_hac(y, X, lags=5):
    """OLS + Newey-West(lags)。X 已含常数项。返回系数、HAC t、R²、n。"""
    y = np.asarray(y, float)
    X = np.asarray(X, float)
    mask = np.isfinite(y) & np.all(np.isfinite(X), axis=1)
    y, X = y[mask], X[mask]
    n, k = X.shape
    xtx_inv = np.linalg.pinv(X.T @ X)
    beta = xtx_inv @ (X.T @ y)
    resid = y - X @ beta
    S = (X * resid[:, None]).T @ (X * resid[:, None])
    for L in range(1, lags + 1):
        w = 1 - L / (lags + 1)
        Xe = X[L:] * resid[L:, None]
        Xb = X[:-L] * resid[:-L, None]
        G = Xe.T @ Xb
        S += w * (G + G.T)
    V = xtx_inv @ S @ xtx_inv * (n / (n - k))
    se = np.sqrt(np.diag(V))
    t = beta / se
    ss_tot = ((y - y.mean()) ** 2).sum()
    r2 = 1 - (resid @ resid) / ss_tot
    return dict(beta=[round(float(b), 4) for b in beta],
                t=[round(float(v), 2) for v in t], r2=round(float(r2), 4), n=int(n))
