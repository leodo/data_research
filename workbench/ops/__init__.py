# -*- coding: utf-8 -*-
"""运维可观测层（W5，Phase 0 只读）。

* :mod:`workbench.ops.status`：纯函数 ``build_status`` + ``--dry-run`` CLI；
* :mod:`workbench.ops.rules`：``Alert`` 与 ``evaluate`` 告警规则（dry-run）。

本包不联网、不改业务数据、不接调度；设计见 ``docs/design/OPS_ALERTING.md``。
"""
from __future__ import annotations

__all__ = ("rules", "status")
