# -*- coding: utf-8 -*-
"""R8-04 发布契约：PR 模板、CHANGELOG、批次 tag 存在。

运行：python -m tests.release_contract
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("release contract")
    s.check("PR 模板存在", (ROOT / ".github/PULL_REQUEST_TEMPLATE.md").exists())
    s.check("PR 模板含门禁清单",
            "workbench.verify --no-network" in (ROOT / ".github/PULL_REQUEST_TEMPLATE.md").read_text(encoding="utf-8"))
    log = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    for batch in ("R0", "R1", "R2", "R3", "R4", "R5", "R6", "R7-03", "R7-04", "R8-02"):
        s.check(f"CHANGELOG 含 {batch}", batch in log, batch)
    tags = subprocess.run(["git", "tag", "--list", "p2-*"], cwd=ROOT,
                          capture_output=True, text=True, encoding="utf-8").stdout
    s.check("存在 p2 批次 tag", "p2-R6-done" in tags, tags[:120])
    for tag in ("p2-R7-03-done", "p2-R7-04-done", "p2-R8-02-done"):
        s.check(f"tag {tag}", tag in tags.split(), tag)
    s.check("分支审计", (ROOT / "docs/remediation/BRANCH_AUDIT.md").exists())
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
