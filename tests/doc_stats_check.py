# -*- coding: utf-8 -*-
"""R6-04 文档数字单一事实源：README 的数字与代码实测一致（期望值不写死）。

期望值来源（W4 Phase 0 起改为从声明/实测派生，不再硬编码 13/33/20）：
- 页面数：workbench.pages.PAGES
- DAG 步数：workbench.entry.start_site.STEPS
- 序列数：workbench.verify.REGISTRY
- 页面产物数：workbench.products.PRODUCTS

运行：python -m tests.doc_stats_check
"""
from __future__ import annotations

import re
from pathlib import Path

from tests._harness import Suite
from tools.doc_stats import stats
from workbench.entry.start_site import STEPS
from workbench.pages import PAGES
from workbench.products import PRODUCTS
from workbench.verify import REGISTRY

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("doc stats check")
    d = stats()
    pages, steps = len(PAGES), len(STEPS)
    series, products = len(REGISTRY), len(PRODUCTS)

    s.check("Python 3.12+", tuple(int(x) for x in d["python"].split(".")[:2]) >= (3, 12),
            d["python"])
    s.check(f"实测页面数 == PAGES（{pages}）", d["pages"] == pages, str(d["pages"]))
    s.check(f"实测 DAG 步数 == STEPS（{steps}）", d["steps"] == steps, str(d["steps"]))
    s.check(f"实测序列数 == REGISTRY（{series}）", d["series"] == series, str(d["series"]))
    s.check(f"实测页面产物数 == PRODUCTS（{products}）", d["products"] == products,
            str(d["products"]))

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    s.check("README Python 3.12+", "Python 3.12+" in readme)
    s.check(f"README 页面数 {pages}", f"{pages} 个页面" in readme)
    s.check(f"README DAG {steps} 步", f"DAG {steps} 步" in readme)
    s.check("README 不再混发布日志", "## 已完成\n" not in readme)
    s.check("README 链接 CHANGELOG", "CHANGELOG.md" in readme)
    rows = re.findall(r"^\|\s*[^|]+\|\s*`http://localhost:8040/", readme, re.M)
    s.check(f"README 页面表 {pages} 行", len(rows) == pages, str(len(rows)))
    s.check("README 无六页残留", "六页" not in readme and "6 个页面" not in readme)
    product_row = re.search(r"页面产物\s*\|\s*(\d+)\s*个", readme)
    s.check(f"README 页面产物 {products} 个",
            product_row is not None and int(product_row.group(1)) == products,
            product_row.group(0) if product_row else "未找到页面产物行")
    registry_row = re.search(r"REGISTRY\s*\|\s*(\d+)\s*条", readme)
    s.check(f"README REGISTRY {series} 条",
            registry_row is not None and int(registry_row.group(1)) == series,
            registry_row.group(0) if registry_row else "未找到 REGISTRY 行")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
