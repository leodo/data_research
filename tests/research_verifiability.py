# -*- coding: utf-8 -*-
"""R9：可验证性地图（全量 71 序列，原生频率）。

运行：python -m tests.research_verifiability
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite
from workbench.research import verifiability as V

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("research verifiability")
    if not (ROOT / "data" / "mood_data.json").exists():
        print("  SKIP  无生产 data/mood_data.json（CI 正常）")
        return s.finish()
    payload = V.build_map(as_of="2026-12-09", horizon=20)
    rows = payload["rows"]
    s.check("71 条序列", len(rows) == 71, str(len(rows)))
    counts = payload["meta"]["counts"]
    s.check("状态计数求和", sum(counts.values()) == 71, str(counts))
    s.check("状态合法",
            all(r["status"] in ("testable", "unbalanced", "low_power", "no_data") for r in rows))
    s.check("有可测序列", counts["testable"] > 0, str(counts))
    s.check("有不可测序列", counts["unbalanced"] + counts["low_power"] > 0, str(counts))
    monthly = [r for r in rows if r["key"] in ("m1m2_gap", "fund_position", "a_pb")]
    s.check("月/周频 n 不被 ffill 放大",
            all(r["n"] < 1000 for r in monthly), str([(r["key"], r["n"]) for r in monthly]))
    s.check("JSON 严格可序列化",
            bool(json.dumps(payload, ensure_ascii=False, allow_nan=False)))
    print(f"  [counts] {counts}")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
