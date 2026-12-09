# -*- coding: utf-8 -*-
"""R6-04 文档数字单一事实源：README 与代码实测一致。

运行：python -m tests.doc_stats_check
"""
from __future__ import annotations

import re
from pathlib import Path

from tests._harness import Suite
from tools.doc_stats import stats

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("doc stats check")
    d = stats()
    s.check("Python 3.12+", tuple(int(x) for x in d["python"].split(".")[:2]) >= (3, 12), d["python"])
    s.check("13 个页面", d["pages"] == 13, str(d["pages"]))
    s.check("DAG 33 步", d["steps"] == 33, str(d["steps"]))
    s.check("REGISTRY 59 序列", d["series"] == 59, str(d["series"]))
    s.check("页面产物 20 个", d["products"] == 20, str(d["products"]))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    s.check("README Python 3.12+", "Python 3.12+" in readme)
    s.check("README 13 个页面", "13 个页面" in readme)
    s.check("README DAG 33 步", "DAG 33 步" in readme)
    s.check("README 不再混发布日志", "## 已完成\n" not in readme)
    s.check("README 链接 CHANGELOG", "CHANGELOG.md" in readme)
    rows = re.findall(r"^\|\s*[^|]+\|\s*`http://localhost:8040/", readme, re.M)
    s.check("README 页面表 13 行", len(rows) == 13, str(len(rows)))
    s.check("README 无六页残留", "六页" not in readme and "6 个页面" not in readme)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
