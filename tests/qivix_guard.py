# -*- coding: utf-8 -*-
"""R1-03 死源缓存守卫：读失败/写失败都不得覆盖旧 QVIX 孤本。

运行：python -m tests.qivix_guard
"""
from __future__ import annotations

import pandas as pd

from tests._harness import Suite, patched, temp_dir
from workbench import core
from workbench.pipeline import build_confirm as bc
from workbench.pipeline import build_fear_greed as fg


def main() -> int:
    s = Suite("qivix guard")
    with temp_dir("wb_qvix_") as tmp:
        p = tmp / "fear_greed_qvix_300etf.csv"
        old = "date,qvix\n2024-01-02,20.0\n2024-01-03,21.0\n"
        p.write_text(old, encoding="utf-8")

        s.section("1/4 写失败保留旧文件（真实 os.replace 注入）")
        def boom_replace(src, dst):
            raise OSError("disk full")
        with patched(fg, DATA=tmp), patched(core.os, replace=boom_replace):
            fg._write_qvix_cache("300etf", pd.Series(
                [30.0], index=pd.to_datetime(["2024-01-04"]), name="qvix"))
        s.check("写失败后旧文件逐字节不变", p.read_text(encoding="utf-8") == old)
        s.check("写失败无 tmp 残留", not list(tmp.glob("*.tmp.*")))

        s.section("2/4 旧缓存不可读时拒绝写入")
        p.write_bytes(b"\xff\xfe\x00\x01")
        bad = p.read_bytes()
        with patched(fg, DATA=tmp):
            fg._write_qvix_cache("300etf", pd.Series(
                [31.0], index=pd.to_datetime(["2024-01-04"]), name="qvix"))
        s.check("坏缓存不被覆盖", p.read_bytes() == bad)

        s.section("3/4 坏缓存 + 有效 mood_qvix：降级不中断")
        bad_qvix = p.read_bytes()
        (tmp / "mood_qvix.csv").write_text(
            "date,qvix_300etf\n2024-01-02,20.0\n2024-01-03,21.0\n", encoding="utf-8")
        fg.QVIX_FALLBACK.clear()

        def dead_live(kind):
            raise RuntimeError("source dead")
        with patched(fg, DATA=tmp, _fetch_qvix_live=dead_live):
            got = fg.fetch_qvix("300etf")
        s.check("降级到 mood_qvix 而非 RV20", len(got) == 2, str(len(got)))
        s.check("fallback 标签指向 mood_qvix",
                "mood_qvix" in fg.QVIX_FALLBACK.get("300etf", ("", ""))[0],
                str(fg.QVIX_FALLBACK.get("300etf")))
        s.check("降级后坏缓存仍未被覆盖", p.read_bytes() == bad_qvix)

        s.section("4/4 fetch_qvix_full：坏旧缓存拒绝写+不盖章")
        import akshare as ak
        old_bytes = b"\xff\xfe\x00bad"
        qvix = tmp / "mood_qvix.csv"
        qvix.write_bytes(old_bytes)
        fake = pd.DataFrame({"date": pd.to_datetime(["2024-01-02", "2024-01-03"]),
                             "close": [20.0, 21.0]})
        stamps = {"n": 0}

        def fake_stamp(*a, **k):
            stamps["n"] += 1
        with patched(ak, index_option_50etf_qvix=lambda: fake.copy(),
                     index_option_300etf_qvix=lambda: fake.copy(),
                     index_option_500etf_qvix=lambda: fake.copy()):
            with patched(bc, QVIX_CACHE=qvix, throttle=lambda *a, **k: None,
                         stamp_manifest=fake_stamp):
                raised = False
                try:
                    bc.fetch_qvix_full()
                except RuntimeError:
                    raised = True
        s.check("坏旧缓存抛 RuntimeError", raised)
        s.check("坏旧缓存字节不变", qvix.read_bytes() == old_bytes)
        s.check("拒绝写时不盖章", stamps["n"] == 0, str(stamps["n"]))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
