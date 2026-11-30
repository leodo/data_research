# -*- coding: utf-8 -*-
"""R1-03 死源缓存守卫：读失败/写失败都不得覆盖旧 QVIX 孤本。

运行：python -m tests.qivix_guard
"""
from __future__ import annotations

import pandas as pd

from tests._harness import Suite, patched, temp_dir
from workbench.pipeline import build_fear_greed as fg


def main() -> int:
    s = Suite("qivix guard")
    with temp_dir("wb_qvix_") as tmp:
        p = tmp / "fear_greed_qvix_300etf.csv"
        old = "date,qvix\n2024-01-02,20.0\n2024-01-03,21.0\n"
        p.write_text(old, encoding="utf-8")

        s.section("1/2 写失败保留旧文件")
        def boom(path, text):
            raise OSError("disk full")
        with patched(fg, DATA=tmp, atomic_write_text=boom):
            fg._write_qvix_cache("300etf", pd.Series(
                [30.0], index=pd.to_datetime(["2024-01-04"]), name="qvix"))
        s.check("写失败后旧文件逐字节不变", p.read_text(encoding="utf-8") == old)

        s.section("2/2 旧缓存不可读时拒绝写入")
        p.write_bytes(b"\xff\xfe\x00\x01")
        bad = p.read_bytes()
        with patched(fg, DATA=tmp):
            fg._write_qvix_cache("300etf", pd.Series(
                [31.0], index=pd.to_datetime(["2024-01-04"]), name="qvix"))
        s.check("坏缓存不被覆盖", p.read_bytes() == bad)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
