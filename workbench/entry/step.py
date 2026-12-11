# -*- coding: utf-8 -*-
"""DAG 步骤的不可变声明。

保留 `step["key"]` / `step.get("lag")` 的旧访问方式，避免一次性重写 27 个步骤
的调用点；新增字段明确默认值，便于运行器做超时/前进判据/并行。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class Step:
    key: str
    group: str
    label: str
    module: str
    probe: Callable[[], str | None]
    lag: int = 0
    depends: tuple[str, ...] = ()
    audit: str | None = None
    timeout: int = 1800
    require_advance: bool = False
    # 由计划器（entry.plan.build_plan）在每次构建计划时写入：本步仅因「上游已更新」
    # 被带入本次计划（自身探针已到位、无审计硬缺口）。此时重跑的目的是配合上游
    # 重算，自身探针日期不可能前进，runner 对其豁免 require_advance 判据。
    upstream_only: bool = False

    # 兼容旧的 dict 访问（测试会临时替换 probe 再恢复）
    def __getitem__(self, k: str) -> Any:
        return getattr(self, k)

    def __setitem__(self, k: str, v) -> None:
        setattr(self, k, v)

    def get(self, k: str, default=None):
        return getattr(self, k, default)
