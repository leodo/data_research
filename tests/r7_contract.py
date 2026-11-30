# -*- coding: utf-8 -*-
"""R7-03/06 契约：15:30 单源、Clock 收敛、k-chart 环境变量、CFFEX zip 原子/校验。

运行：python -m tests.r7_contract
"""
from __future__ import annotations

from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("r7 contract")
    clock = (ROOT / "workbench/clock.py").read_text(encoding="utf-8")
    snapshot = (ROOT / "workbench/snapshot.py").read_text(encoding="utf-8")
    futures = (ROOT / "workbench/pipeline/build_futures.py").read_text(encoding="utf-8")
    own = (ROOT / "workbench/pipeline/build_own_iv.py").read_text(encoding="utf-8")
    s.check("15:30 只在 clock 定义", "CLOSE = (15, 30)" in clock
            and "(15, 30)" not in snapshot)
    s.check("snapshot 用 CLOSE", "from workbench.clock import CLOSE" in snapshot
            and "< CLOSE" in snapshot)
    s.check("futures 用 clock.last_closed", "clock().last_closed()" in futures)
    s.check("own_iv 无硬编码 k-chart 路径", "D:\\project\\develop\\k-chart" not in own)
    s.check("own_iv 读 KCHART_DB/KCHART_BARS",
            'os.environ.get("KCHART_DB")' in own and 'os.environ.get("KCHART_BARS")' in own)
    s.check("CFFEX zip 校验", "is_zipfile" in own)
    s.check("CFFEX zip 原子替换", "os.replace(tmp, path)" in own
            and "os.replace(tmp, path)" in (ROOT / "workbench/option_core.py").read_text(encoding="utf-8"))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
