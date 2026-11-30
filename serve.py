# -*- coding: utf-8 -*-
"""兼容入口：实际逻辑在 workbench/entry/serve.py。"""
from workbench.entry.serve import main

if __name__ == "__main__":
    raise SystemExit(main())
