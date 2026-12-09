# -*- coding: utf-8 -*-
"""IC 检验插件：单调关联 + 块 bootstrap + 块 IC 稳定性。

R2 先提供两条路径：

* ``run_ic``：研究引擎的通用入口，seed 由调用方显式传入（per-test）；
* ``l1_parity``：**只用于复现 L1** 的旧路径——单一全局 RNG、按 L0 因子顺序
  顺序消费随机数，以便与 ``data/efficacy_audit.json`` 的 60 个结果逐行对齐。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §6.1、§13。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from workbench.research.stats import bh_fdr, block_boot_p, spearman


@dataclass
class ICResult:
    key: str
    horizon: int
    n: int
    ic: float
    ci_lo: float | None
    ci_hi: float | None
    p: float
    ir: float | None = None
    ic_pos_rate: float | None = None
    n_blocks: int = 0
    q: float | None = None
    sig_fdr: bool = False
    verdict: str = ""

    def as_dict(self) -> dict:
        return {
            "key": self.key, "h": self.horizon, "n": self.n,
            "ic": self.ic, "ci_lo": self.ci_lo, "ci_hi": self.ci_hi,
            "p": self.p, "q": self.q, "ir": self.ir, "verdict": self.verdict,
        }


def ir_series(x, y, block: int = 60):
    """不重叠块 IC 的 IR / 正率 / 块数；与 L1 口径一致。"""
    vals, n = [], len(x)
    for i in range(0, n - block + 1, block):
        v = spearman(x[i:i + block], y[i:i + block])
        if np.isfinite(v):
            vals.append(v)
    if len(vals) < 4:
        return None, None, 0
    a = np.array(vals, float)
    sd = float(a.std(ddof=1))
    ir = round(float(a.mean() / sd), 3) if sd > 1e-9 else None
    return ir, round(float((a > 0).mean() * 100), 1), len(vals)


def verdict_of(ic, sig: bool, ir) -> str:
    """与 L1 相同的措辞，保证 golden 对齐。"""
    if not np.isfinite(ic):
        return "样本不足"
    if sig and abs(ic) >= 0.05 and ir is not None and abs(ir) >= 0.5:
        return "有效"
    if sig and abs(ic) >= 0.03:
        return "弱有效"
    if sig:
        return "显著但效应极小"
    return "不显著"


def run_ic(x, y, *, key: str = "", horizon: int = 60, block: int = 60,
           n_boot: int = 1200, rng=None, seed: int | None = None) -> ICResult:
    """通用 IC：x/y 已按同一索引对齐；NaN 在这里剔除。"""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    ic = spearman(x, y) if len(x) >= 30 else float("nan")
    gen = rng if rng is not None else np.random.default_rng(seed)
    if len(x) >= max(2 * block, 30):
        lo, hi, p = block_boot_p(x, y, gen, n_boot, block)
    else:
        lo, hi, p = None, None, 1.0
    ir, pos, nblk = ir_series(x, y, block)
    return ICResult(key=key, horizon=horizon, n=int(len(x)), ic=round(float(ic), 4)
                    if np.isfinite(ic) else float("nan"),
                    ci_lo=lo, ci_hi=hi, p=p, ir=ir, ic_pos_rate=pos, n_blocks=nblk)


def l1_parity(matrix: pd.DataFrame, hs: pd.Series, factors, *,
              horizons=(20, 60, 120), start: str = "2016-01-11",
              seed: int = 20261121, block: int = 60, n_boot: int = 1200,
              min_obs: int = 120) -> list[ICResult]:
    """复现 L1 主检验：全局 RNG 顺序消费，因子顺序 = L0 的 in_matrix 顺序。"""
    rng = np.random.default_rng(seed)
    fwd = {h: (hs.shift(-h) / hs - 1.0) for h in horizons}
    rows: list[ICResult] = []
    for k in factors:
        col = f"{k}__pct_exp"
        if col not in matrix.columns:
            continue
        for h in horizons:
            x = matrix[col].loc[start:].to_numpy(float)
            y = fwd[h].loc[start:].to_numpy(float)
            ok = np.isfinite(x) & np.isfinite(y)
            if ok.sum() < min_obs:
                continue
            rows.append(run_ic(x[ok], y[ok], key=k, horizon=h, block=block,
                               n_boot=n_boot, rng=rng))
    ps = np.array([r.p for r in rows], float)
    qs = bh_fdr(ps)
    for r, q in zip(rows, qs):
        r.q = round(float(q), 4)
        r.sig_fdr = bool(q < 0.05)
        r.verdict = verdict_of(r.ic, r.sig_fdr, r.ir)
    return rows
