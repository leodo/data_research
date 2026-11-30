# -*- coding: utf-8 -*-
"""stock_daily 统一逐股缓存：合并只更新指定列、旧列不丢。

运行：python -m tests.stockcache_check
"""
from __future__ import annotations

import pandas as pd

from tests._harness import Suite, patched, temp_dir
from workbench import stockcache


def main() -> int:
    s = Suite("stockcache check")
    with temp_dir("wb_stock_") as tmp:
        with patched(stockcache, STOCK_DIR=tmp, STOCK_CACHE_DUAL="0"):
            s.section("1/3 只更新指定列")
            close = pd.DataFrame({"date": ["2026-11-27", "2026-11-30"],
                                  "close": [10.0, 11.0]})
            stockcache.write("000001", stockcache.merge("000001", close, ["close"]))
            amount = pd.DataFrame({"date": ["2026-11-30"], "amount": [123.0]})
            stockcache.write("000001", stockcache.merge("000001", amount, ["amount"]))
            df = stockcache.read("000001")
            s.check("close 未被 amount 覆盖", list(df["close"]) == [10.0, 11.0], str(df))
            s.check("amount 只写新日期", df["amount"].iloc[-1] == 123.0, str(df["amount"]))
            s.check("缺失列为空", pd.isna(df["volume"].iloc[0]))

            s.section("2/3 同日覆盖")
            new = pd.DataFrame({"date": ["2026-11-30"], "close": [12.0]})
            stockcache.write("000001", stockcache.merge("000001", new, ["close"]))
            s.check("同日 close 新值覆盖", stockcache.read("000001")["close"].iloc[-1] == 12.0)

            s.section("3/3 快照追加")
            snap = {"000001": {"close": 13.0, "amount": 456.0, "volume": 100.0},
                    "000002": {"close": 1.0, "amount": 1.0, "volume": 0.0}}
            done = stockcache.append_snapshot(snap, "2026-11-30", "2026-12-01")
            s.check("只处理有成交且末日匹配的代码", done == {"000001"}, str(done))
            last = stockcache.read("000001").iloc[-1]
            s.check("快照写四列", last["close"] == 13.0 and last["amount"] == 456.0
                    and last["volume"] == 100.0, str(last))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
