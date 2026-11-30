# -*- coding: utf-8 -*-
"""页面产品契约检查。

本地（有生产 data/）：校验全部 15 个产物 + 数据日期；
CI（无 data/）：`--fixtures` 只校验 tests/fixtures 里存在的 3 个产物。

运行：
    python -m tests.products_check
    python -m tests.products_check --fixtures
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from tests._harness import Suite, temp_dir
from workbench import products as P

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "products"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixtures", action="store_true", help="校验 tests/fixtures（CI 用）")
    a = ap.parse_args()
    s = Suite("products check")

    root = FIXTURES if a.fixtures else None
    clk = None
    if not a.fixtures:
        try:
            from workbench.clock import clock

            clk = clock()
        except Exception as e:  # noqa: BLE001
            print(f"[products] 日历不可用，跳过日期时点检查：{type(e).__name__}")

    issues = P.validate_all(data_dir=root, clk=clk, only_present=a.fixtures)
    s.check(f"契约通过（{len(P.PRODUCTS)} 个声明）", not issues, json.dumps(issues, ensure_ascii=False)[:400])

    if a.fixtures:
        s.section("负面对照")
        with temp_dir("wb_products_") as tmp:
            for f in FIXTURES.glob("*.json"):
                shutil.copy(f, tmp / f.name)
            bad = tmp / "mood_data.json"
            obj = json.loads(bad.read_text(encoding="utf-8"))
            obj.pop("composite")
            bad.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
            s.check("缺键被抓", bool(P.validate("mood", data_dir=tmp)))
            bad.write_text("{not json", encoding="utf-8")
            s.check("坏 JSON 被抓", bool(P.validate("mood", data_dir=tmp)))
    else:
        s.section("步骤归属")
        for spec in P.PRODUCTS:
            if spec.step is not None:
                s.check(f"{spec.key} 归属步骤 {spec.step} 存在",
                        spec.step in _step_keys(), spec.step)
    return s.finish()


def _step_keys() -> set[str]:
    from workbench.entry import start_site as ss

    return {x["key"] for x in ss.STEPS}


if __name__ == "__main__":
    sys.exit(main())
