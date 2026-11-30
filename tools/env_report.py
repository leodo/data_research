#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""输出可复现的环境报告（Python/OS/关键依赖版本 + 常用命令）。"""
from __future__ import annotations

import platform
import sys


def main() -> int:
    print(f"python {sys.version.split()[0]} ({sys.executable})")
    print(f"platform {platform.platform()}")
    print(f"machine {platform.machine()}")
    for name in ("akshare", "pandas", "numpy", "requests", "urllib3",
                 "bs4", "lxml", "openpyxl", "xlrd", "tqdm", "dateutil"):
        try:
            m = __import__(name)
            print(f"{name} {getattr(m, '__version__', '?')}")
        except Exception as e:  # noqa: BLE001
            print(f"{name} MISSING ({type(e).__name__})")
    print("verify: python -m workbench.verify --no-network")
    print("site:   python start_site.py --no-browser")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
