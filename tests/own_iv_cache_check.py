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

        with temp_dir("wb_iv_out_") as out:
            with patched(O, DATA=out):
                O._write_own_iv_csv("demo", [
                    {"date": "2026-11-27", "iv": 20.0, "e1": 1, "e2": 2, "n1": 3, "n2": 4},
                ])
            d = pd.read_csv(out / "own_iv" / "demo.csv")
            s.check("own_iv CSV 保留 date 首列", list(d.columns)[0] == "date", str(d.columns))
            s.check("own_iv CSV 可被 read_series 读", pd.read_csv(
                out / "own_iv" / "demo.csv").iloc[0]["iv"] == 20.0)

        # F-6：px_at 只取当日价，绝不 .loc[:date] 回退上一交易日
        stale = pd.Series({"2026-11-27": 100.0}, dtype=float)
        stale.index = pd.to_datetime(stale.index)
        s.check("px_at 缺当日价返回 None（不回退 11-27）",
                O.px_at(stale, "2026-11-30") is None)
        fresh_px = pd.Series({"2026-11-27": 100.0, "2026-11-30": 110.0}, dtype=float)
        fresh_px.index = pd.to_datetime(fresh_px.index)
        s.check("px_at 有当日价返回精确值",
                O.px_at(fresh_px, "2026-11-30") == 110.0)
        s.check("px_at 有当日价时不取上一日",
                O.px_at(fresh_px, "2026-11-27") == 100.0)

        # 去重未回潮：build_own_iv 的 BS 函数与 option_core 是同一对象
        from workbench import option_core as OC

        s.check("bs_iv 与 option_core 同一对象", O.bs_iv is OC.bs_iv)
        s.check("bs_price 与 option_core 同一对象", O.bs_price is OC.bs_price)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
