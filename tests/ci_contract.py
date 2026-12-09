# -*- coding: utf-8 -*-
"""R8-01 CI 契约：关键门禁/权限/SHA/超时在 workflow 中。

运行：python -m tests.ci_contract
"""
from __future__ import annotations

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
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
