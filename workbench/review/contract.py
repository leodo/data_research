# -*- coding: utf-8 -*-
"""复盘子系统的数据契约与上下文。

这里只放「类型与常量」，不放业务逻辑：任何章节都通过 SectionContext 取数，
彼此不互相调用，也不直接读文件。这样加章节 = 加文件 + 注册一行。

方向口径（v2）：一条序列的「高 PIT 分位」有两层互不替代的含义，必须分开声明：

* ``stance`` 描述**当下状态**（偏热 / 偏冷），是同期状态量，不含未来判断；
* ``odds``  描述**中期赔率**（偏有利 / 偏差），只有项目内已有量化审计依据
  才允许给值，其余一律 0 = 未验证。``odds != 0`` 强制要求 ``evidence`` 非空，
  由 ``__post_init__`` 在导入时校验，防止把研究结论偷偷扩写成预测器。

单轴 direction（v1）会把「状态偏冷」和「赔率偏有利」压成同一个词，
导致破净率、PCR 等反向/顺周期指标在同一张证据表里自相矛盾，已在 v2 移除。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import pandas as pd

SCHEMA_VERSION = 3
# v3：序列身份只落一处（sections.evidence.rows），顶层不再复制一份 `sources`，
# 只留 `source_keys` 供审计与契约断言。旧归档（v2）保留原样，由前端降级渲染。
REQUIRED_KEYS = ("meta", "source_keys", "sections", "narrative", "history_index")

DISCLAIMER = (
    "本页为盘后派生复盘：只给历史位置、结构解释与已完结判断的结算，"
    "不是点位预测、不是择时信号。样本重叠、未计成本与分红；"
    "各数字的数据截止日见「数据血缘」。"
)

# 归档目录名：与 daily_reports 同类的「日期命名派生产物」，非源缓存。
ARCHIVE_NAME = "review"
PRODUCT_NAME = "review_data"

# 状态轴 / 赔率轴标签：payload 与前端共用，避免两边各写一套中文。
STANCE_LABELS = {1: "状态偏热", -1: "状态偏冷", 0: "无方向"}
ODDS_LABELS = {1: "赔率偏有利", -1: "赔率偏差", 0: "未验证"}
STATE_NEUTRAL = "状态中性"
ODDS_NEUTRAL = "赔率中性"


@dataclass(frozen=True)
class SeriesSpec:
    """一条数值序列的唯一声明（哪个文件、哪一列、高分位怎么读）。"""

    key: str
    file: str
    field: str
    name: str
    group: str
    stance: int = 0            # +1 高分位=状态偏热/参与强；-1 高分位=状态偏冷/压力高；0 无稳定状态含义
    odds: int = 0              # +1 高分位=中期赔率偏有利；-1 高分位=中期赔率偏差；0 无已验证结论
    lag_days: int = 0          # 允许落后的**交易观测点**数（lineage.fresh 用，详见 sources.load_frame）
    unit: str = ""
    note: str = ""
    kind: str = "csv"          # csv | own_iv
    evidence: str = ""         # odds != 0 时必填：项目内研究/审计依据；odds==0 时必须留空

    def __post_init__(self):
        if self.stance not in (-1, 0, 1) or self.odds not in (-1, 0, 1):
            raise ValueError(f"{self.key}: stance/odds 只能是 -1/0/1")
        if self.lag_days < 0:
            raise ValueError(f"{self.key}: lag_days 不能为负")
        if self.odds and not self.evidence:
            raise ValueError(f"{self.key}: 声明赔率方向必须同时给出项目内审计依据 evidence")
        if not self.odds and self.evidence:
            raise ValueError(f"{self.key}: 未验证赔率不得附带依据（避免误读为已验证）")


@dataclass(frozen=True)
class Section:
    """章节插件声明。build 必须返回带 title 的 dict，异常由编排层降级记录。"""

    key: str
    title: str
    build: Callable[["SectionContext"], dict]
    order: int = 100


@dataclass
class SectionContext:
    """所有章节共享的只读上下文（PIT 已截断）。"""

    frame: pd.DataFrame
    specs: tuple[SeriesSpec, ...]
    lineage: list[dict[str, Any]]
    raw: dict[str, Any]
    turning: pd.DataFrame
    reports: dict[str, dict]
    as_of: pd.Timestamp
    errors: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.by_key = {s.key: s for s in self.specs}

    @property
    def date(self) -> str:
        return self.as_of.date().isoformat()

    def get(self, key: str) -> pd.Series:
        """取列；缺失列返回空 Series，让章节自行降级而不抛异常。"""
        if key in self.frame.columns:
            return self.frame[key].dropna()
        return pd.Series(dtype=float, name=key)

    def spec(self, key: str) -> SeriesSpec | None:
        return self.by_key.get(key)

    def payload(self, name: str) -> dict:
        obj = self.raw.get(name)
        return obj if isinstance(obj, dict) else {}

    def note_error(self, where: str, exc: Exception) -> None:
        """显式记录降级原因，绝不静默吞异常。"""
        self.errors.append(f"{where}: {type(exc).__name__}: {exc}")
