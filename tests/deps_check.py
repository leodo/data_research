# -*- coding: utf-8 -*-
"""R4-03 依赖/CI 权限：requests 版本、ruff pin、Actions 最小权限。

运行：python -m tests.deps_check
"""
from __future__ import annotations

import re
from pathlib import Path

import requests

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("deps check")
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    m = re.search(r"^requests==([0-9.]+)", req, re.M)
    s.check("requirements 固定 requests", bool(m), req[:80])
    if m:
        s.check("requirements requests ≥ 2.32.4", tuple(map(int, m.group(1).split("."))) >= (2, 32, 4),
                m.group(1))
    s.check("运行环境 requests ≥ 2.32.4",
            tuple(map(int, requests.__version__.split("."))) >= (2, 32, 4),
            requests.__version__)
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    s.check("Actions 最小权限", "permissions:" in ci and "contents: read" in ci)
    s.check("Actions 固定 SHA", bool(re.search(r"actions/checkout@[0-9a-f]{40}", ci))
            and bool(re.search(r"actions/setup-python@[0-9a-f]{40}", ci)))
    s.check("ruff 版本锁定", bool(re.search(r'ruff==\d+\.\d+\.\d+', ci)))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
