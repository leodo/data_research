# -*- coding: utf-8 -*-
"""R8-01 CI 契约：关键门禁/权限/SHA/超时在 workflow 中。

运行：python -m tests.ci_contract
"""
from __future__ import annotations

import re
from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("ci contract")
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    s.check("permissions contents:read", "permissions:\n  contents: read" in ci)
    for cmd in ("tests.futures_history_gate", "tests.verify_fixture",
                "tests.smoke_static", "tests.smoke", "workbench.verify --no-network",
                "tests.module_contract", "tests.module_coldstart",
                "tests.storage_contract", "tests.point_in_time", "tests.adj_contract"):
        s.check(f"CI 含 {cmd}", cmd in ci, cmd)
    s.check("Actions 固定 SHA", "actions/checkout@11bd719" in ci
            and "actions/setup-python@a26af69" in ci)
    s.check("超时 45 分钟", "timeout-minutes: 45" in ci)
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for cmd in ("tests.frontend_budget", "tests.nav_contract", "workbench.verify --no-network"):
        s.check(f"AGENTS 必跑含 {cmd}", cmd in agents, cmd)
    # AGENTS 必跑清单与 CI 执行清单必须一一对齐（不依赖数字注释）：
    # AGENTS 取行首 `python -m tests.*`；CI 取 `gate tests.*` 与 `run: python -m tests.*`。
    agents_set = set(re.findall(r"^python -m (tests\.\w+)", agents, re.M))
    ci_set = set(re.findall(r"gate (tests\.\w+)", ci)) | set(
        re.findall(r"run: python -m (tests\.\w+)", ci))
    s.check("AGENTS/CI tests.* 集合非空", bool(agents_set) and bool(ci_set))
    s.check("AGENTS 必跑含代表性门禁（防空集）",
            {"tests.manifest_contract", "tests.composite_contract"} <= agents_set,
            str(sorted({"tests.manifest_contract", "tests.composite_contract"} - agents_set)))
    s.check("AGENTS\\CI 为空", not (agents_set - ci_set), str(sorted(agents_set - ci_set)))
    s.check("CI\\AGENTS 为空", not (ci_set - agents_set), str(sorted(ci_set - agents_set)))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
