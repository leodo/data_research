# -*- coding: utf-8 -*-
"""own_iv 标的缓存必须增量刷新，不能“文件存在就永远用旧价”。"""
from __future__ import annotations

import pandas as pd

from tests._harness import Suite, patched, temp_dir
from workbench.pipeline import build_own_iv as O


def main() -> int:
    s = Suite("own iv cache check")
    with temp_dir("wb_iv_") as tmp:
        old = pd.DataFrame({"close": [100.0]}, index=pd.to_datetime(["2026-11-27"]))
        old.to_csv(tmp / "px_000852.csv")
        fresh = pd.DataFrame({"date": [pd.Timestamp("2026-11-30")], "close": [110.0]})
        with patched(O, CACHE=tmp, throttle=lambda: None):
            with patched(O.ak, index_zh_daily_sina=lambda symbol: fresh):
                got = O.load_px("000852")
        s.check("缓存末值被新价覆盖", float(got.iloc[-1]) == 110.0, str(got.tail()))
        s.check("历史值保留", float(got.loc["2026-11-27"]) == 100.0)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
