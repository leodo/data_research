# -*- coding: utf-8 -*-
"""指标研究引擎（IC / 赔率 / 事件）。

设计：docs/RESEARCH_ENGINE_DESIGN.md；执行清单：docs/research/CHECKLIST.md。
本包只做研究层：零网络、只读、派生；不写源缓存、不进生产 DAG。
"""
from __future__ import annotations

__all__ = ["registry", "panel", "universe"]
