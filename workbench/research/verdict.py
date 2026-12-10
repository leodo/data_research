# -*- coding: utf-8 -*-
"""五态判定：verified / weak / null / insufficient / n/a。

设计见 docs/RESEARCH_ENGINE_DESIGN.md §7.4–7.5。硬约束：

* 只有 ``verified`` 允许 ``catalog.odds != 0``；
* 判定是枚举 + 理由，不允许自由文本；
* 判定所需的证据（n_eff / MDE / q / CI / 子期 / 控价 / OOS / placebo）必须由调用方显式传入，
  缺证据时只能降级，不能默认通过。
"""
from __future__ import annotations

from dataclasses import dataclass

from workbench.research.power import PowerResult

VERDICTS = ("verified", "weak", "null", "insufficient", "n/a")

LABELS = {
    "weak": "先验方向（未达显著）",
    "null": "无显著证据",
    "insufficient": "样本不足",
    "n/a": "状态量·不适用",
}
FAV, BAD = "赔率偏有利", "赔率偏差"

# global_q 未传入时的哨兵：保持旧调用行为；显式传 None 表示“全局 FDR 缺失/未通过”。
_UNSET = object()


@dataclass(frozen=True)
class Criteria:
    alpha: float = 0.05
    weak_alpha: float = 0.20
    min_effect_pp: float = 2.0
    min_subperiod_agree: int = 2
    require_price_control: bool = True
    require_walkforward: bool = True
    require_placebo: bool = True


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str = ""

    def __post_init__(self):
        if self.status not in VERDICTS:
            raise ValueError(f"非法 verdict：{self.status!r}")


def decide(*, sign: int, effect_pp: float, q: float | None,
           ci_pp: tuple[float | None, float | None] | None,
           power: PowerResult, subperiod_signs=(),
           price_controlled_pp: float | None = None,
           wf_pass: bool | None = None,
           placebo_ok: bool | None = None,
           criteria: Criteria | None = None,
           min_effect_pp: float | None = None,
           mode: str = "confirmatory",
           snapshot_ok: bool = True,
           global_q=_UNSET) -> Verdict:
    """按预登记标准给判定；缺一项硬证据就降级。

    ``min_effect_pp`` 可按格子覆盖 ``criteria.min_effect_pp``（同实验不同周期门槛不同）。

    W1 研究诚信（docs/design/RESEARCH_INTEGRITY.md §5.4）：

    * ``verified`` = 局部 FDR 通过 + 全部硬证据 + ``mode == "confirmatory"``；
    * ``global_q`` 显式传入（``None`` 表示族系全局 q 缺失）时，还要求
      ``global_q < alpha``；未传入（哨兵）保持旧行为，供不涉及族系的单元调用；
    * ``snapshot_ok=False``（如 ``--no-snapshot``）不可 ``verified``（W2）。
    """
    c = criteria or Criteria()
    me = c.min_effect_pp if min_effect_pp is None else float(min_effect_pp)
    if mode not in ("confirmatory", "exploratory", "legacy"):
        raise ValueError(f"非法运行模式：{mode!r}")
    if sign not in (-1, 0, 1):
        raise ValueError(f"sign 只能是 -1/0/1，得到 {sign!r}")
    if sign == 0:
        return Verdict("n/a", "未声明赔率方向")
    if not power.passed:
        return Verdict("insufficient", power.reason)
    if q is None:
        return Verdict("insufficient", "无 q 值")

    same = [int(s) for s in subperiod_signs if s in (-1, 0, 1) and s != 0]
    agree = sum(1 for s in same if s == sign)
    consistent = effect_pp * sign > 0
    if not consistent:
        return Verdict("null", "方向与声明相反")

    if len(same) >= 3 and agree < c.min_subperiod_agree:
        return Verdict("weak" if q < c.weak_alpha else "null",
                       f"子期同号 {agree}/{len(same)}")

    if q < c.alpha and abs(effect_pp) >= me:
        missing = []
        if c.require_price_control and (price_controlled_pp is None
                                        or price_controlled_pp * sign <= 0):
            missing.append("控价后不同号/缺失")
        if c.require_walkforward and wf_pass is not True:
            missing.append("OOS 未通过/缺失")
        if c.require_placebo and placebo_ok is not True:
            missing.append("placebo 未通过/缺失")
        if not snapshot_ok:
            missing.append("无输入快照（W2：不可 verified）")
        if global_q is not _UNSET and (global_q is None
                                       or float(global_q) >= c.alpha):
            missing.append("全局 FDR 未通过/缺失")
        if mode != "confirmatory":
            missing.append("非 confirmatory（exploratory/legacy 不参与 promotion）")
        if not missing:
            return Verdict("verified", "")
        return Verdict("weak", "；".join(missing))

    if q < c.weak_alpha:
        return Verdict("weak", "未达 verified 的显著性/幅度")
    if ci_pp is not None and ci_pp[0] is not None and ci_pp[1] is not None:
        lo, hi = float(ci_pp[0]), float(ci_pp[1])
        if hi < me and lo > -me:
            return Verdict("null", "CI 可排除 min_effect")
    return Verdict("weak", "不显著但方向未否证")


def catalog_odds(v: Verdict, sign: int) -> int:
    """映射到 catalog.odds：只有 verified 给非零。"""
    return int(sign) if v.status == "verified" and sign in (-1, 1) else 0


def label(v: Verdict, sign: int) -> str:
    if v.status == "verified":
        return FAV if sign > 0 else BAD
    return LABELS[v.status]
