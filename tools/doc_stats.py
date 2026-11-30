#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""文档数字单一事实源：Python/页面/DAG/REGISTRY/产物/数据体积实测。

用法：python tools/doc_stats.py [--json]
"""
from __future__ import annotations

import json
import platform
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def stats() -> dict:
    from workbench.entry.start_site import STEPS
    from workbench.paths import DATA, ROOT as R
    from workbench.products import PRODUCTS
    from workbench.verify import REGISTRY

    pages = sorted(p.name for p in (R / "web").glob("*.html"))
    data_bytes = sum(p.stat().st_size for p in DATA.rglob("*") if p.is_file())
    return {
        "python": platform.python_version(),
        "pages": len(pages),
        "page_names": pages,
        "steps": len(STEPS),
        "series": len(REGISTRY),
        "products": len(PRODUCTS),
        "pipeline_scripts": len(list((R / "workbench" / "pipeline").glob("build_*.py"))),
        "data_mb": round(data_bytes / 1048576, 1),
    }


def main() -> int:
    d = stats()
    if "--json" in sys.argv:
        print(json.dumps(d, ensure_ascii=False, indent=1))
    else:
        print(f"Python {d['python']}")
        print(f"页面 {d['pages']}：{', '.join(d['page_names'])}")
        print(f"DAG {d['steps']} 步")
        print(f"REGISTRY {d['series']} 序列")
        print(f"页面产物 {d['products']} 个")
        print(f"pipeline 构建脚本 {d['pipeline_scripts']} 个")
        print(f"data {d['data_mb']} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
