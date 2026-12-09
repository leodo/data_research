# -*- coding: utf-8 -*-
"""功效门禁：先算 n_eff / MDE，再决定要不要进入检验族。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §7.1–7.2。纪律：

* 门禁不过 -> ``insufficient``，不产生 p 值，也不进入 FDR 族系；
* MDE 是诊断近似，结果表必须同时给出 n_eff 与 MDE；
* sigma 与 min_effect 都用百分点（pp），避免收益小数/百分比混用。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from workbench.research import stats


@dataclass(frozen=True)
class PowerResult:
    n_eff: float
    mde_ic: float
    mde_group_pp: float
    passed: bool
    reason: str = ""

    def as_dict(self) -> dict:
        def _f(v):
            try:
                x = float(v)
            except (TypeError, ValueError):
                x = float("nan")
            return x if np.isfinite(x) else None
        return {"n_eff": _f(self.n_eff), "mde_ic": _f(self.mde_ic),
                "mde_group_pp": _f(self.mde_group_pp), "passed": self.passed,
                "reason": self.reason}


def gate(n_valid: int, horizon: int, sigma_pp: float, *,
         min_blocks: int = 30, min_effect_pp: float = 2.0,
         native_gap: float = 1.0, frac: float = 0.3,
         alpha: float = 0.05, power: float = 0.8) -> PowerResult:
    """返回门禁结果；``passed=False`` 时调用方应直接判 insufficient。"""
    ne = stats.n_eff(n_valid, horizon, native_gap)
    mde_ic = stats.mde_ic(ne, alpha, power)
    if n_valid <= 0:
        return PowerResult(ne, mde_ic, float("inf"), False, "无有效观测")
    if ne < min_blocks:
        return PowerResult(ne, mde_ic, float("inf"), False,
                           f"n_eff={ne:.1f} < min_blocks={min_blocks}")
    if not np.isfinite(sigma_pp) or sigma_pp <= 0:
        return PowerResult(ne, mde_ic, float("inf"), False, "sigma 非法")
    mde_grp = stats.mde_group(sigma_pp, ne, frac, alpha, power)
    if mde_grp > min_effect_pp:
        return PowerResult(ne, mde_ic, mde_grp, False,
                           f"MDE={mde_grp:.2f}pp > min_effect={min_effect_pp}pp")
    return PowerResult(ne, mde_ic, mde_grp, True, "")
