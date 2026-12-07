# -*- coding: utf-8 -*-
"""python -m workbench.review 等价于 python -m workbench.review.build。"""
from __future__ import annotations

from workbench.review.build import main

if __name__ == "__main__":
    main()
