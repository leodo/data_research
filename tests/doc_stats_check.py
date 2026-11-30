# -*- coding: utf-8 -*-
"""R6-04 文档数字单一事实源：README 与代码实测一致。

运行：python -m tests.doc_stats_check
"""
from __future__ import annotations

from pathlib import Path

from tests._harness import Suite
from tools.doc_stats import stats

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("doc stats check")
    d = stats()
    s.check("Python 3.12", d["python"].startswith("3.12"), d["python"])
    s.check("9 个页面", d["pages"] == 9, str(d["pages"]))
    s.check("DAG 28 步", d["steps"] == 28, str(d["steps"]))
    s.check("REGISTRY 51 序列", d["series"] == 51, str(d["series"]))
    s.check("页面产物 16 个", d["products"] == 16, str(d["products"]))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    s.check("README Python 3.12", "Python 3.12" in readme)
    s.check("README 9 个页面", "9 个页面" in readme)
    s.check("README DAG 28 步", "DAG 28 步" in readme)
    s.check("README 不再混发布日志", "## 已完成\n" not in readme)
    s.check("README 链接 CHANGELOG", "CHANGELOG.md" in readme)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
