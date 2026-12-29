# -*- coding: utf-8 -*-
"""DuckDB 读侧加速层测试：物化 / 增量刷新 / 删除 / 读格式对齐 stockcache。

运行：python -m tests.duckdb_cache_check
"""
from __future__ import annotations

from pathlib import Path

from tests._harness import Suite, temp_dir
from workbench import duckdb_cache


def _write(d: Path, name: str, text: str) -> Path:
    p = d / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def main() -> int:
    s = Suite("duckdb cache check")

    with temp_dir("wb_duckdb_") as tmp:
        d = tmp / "stock_daily"
        _write(d, "sh600000.csv",
               "date,close,amount,volume\n"
               "2026-01-06,11.0,100.0,10.0\n"
               "2026-01-05,10.0,90.0,9.0\n"
               "2026-01-05,10.5,91.0,9.5\n"      # 重复日期：保留最后
               "2026-01-07,12.0,110.0,\n")
        _write(d, "sz000001.csv",                       # 缺 volume 列
               "date,close,amount\n"
               "2026-01-05,5.0,50.0\n"
               "2026-01-06,5.5,55.0\n")
        _write(d, "bj920000.csv",
               "date,close,amount,volume\n2026-01-05,2.5,10.0,\n")

        s.section("1/5 首次物化")
        r = duckdb_cache.refresh(tmp)
        s.check("n_codes=3", r["n_codes"] == 3, str(r))
        s.check("n_rows=6（重复日期去重）", r["n_rows"] == 6, str(r))
        s.check("is_fresh", duckdb_cache.is_fresh(tmp))
        s.check("stats", duckdb_cache.stats(tmp)["n_rows"] == 6)

        s.section("2/5 读格式对齐 stockcache")
        got = duckdb_cache.read_code("sh600000", tmp)
        s.check("列齐全", list(got.columns) == ["date", "close", "amount", "volume"],
                str(list(got.columns)))
        s.check("日期升序字符串", list(got["date"]) == ["2026-01-05", "2026-01-06", "2026-01-07"],
                str(list(got["date"])))
        s.check("重复日期保留最后", got.iloc[0]["close"] == 10.5,
                str(got.iloc[0]["close"]))
        s.check("缺 volume 补 NA", duckdb_cache.read_code("sz000001", tmp)["volume"].isna().all())
        s.check("缺失 code 返回空表", len(duckdb_cache.read_code("zz999999", tmp)) == 0)
        s.check("codes 排序", duckdb_cache.codes(tmp) == ["bj920000", "sh600000", "sz000001"])

        s.section("3/5 幂等与增量刷新")
        r2 = duckdb_cache.refresh(tmp)
        s.check("无变化 updated 为空", r2["updated"] == [], str(r2["updated"]))
        _write(d, "sh600000.csv",
               "date,close,amount,volume\n"
               "2026-01-05,10.5,91.0,9.5\n"
               "2026-01-06,11.0,100.0,10.0\n"
               "2026-01-07,12.0,110.0,\n"
               "2026-01-08,13.0,120.0,12.0\n")
        s.check("改后 is_fresh 为假", not duckdb_cache.is_fresh(tmp))
        r3 = duckdb_cache.refresh(tmp)
        s.check("只重插改动文件", r3["updated"] == ["sh600000"], str(r3["updated"]))
        s.check("新增行生效", len(duckdb_cache.read_code("sh600000", tmp)) == 4)

        s.section("4/5 删除与 SQL 扫描")
        (d / "bj920000.csv").unlink()
        duckdb_cache.refresh(tmp)
        s.check("删除文件同步删除", "bj920000" not in duckdb_cache.codes(tmp)
                and len(duckdb_cache.read_code("bj920000", tmp)) == 0)
        agg = duckdb_cache.scan(
            "SELECT date, count(*) AS n FROM stock_daily GROUP BY 1 ORDER BY 1",
            data_dir=tmp)
        s.check("scan 按日聚合", len(agg) == 4, str(agg))
        s.check("scan 参数化单只", len(duckdb_cache.scan(
            "SELECT * FROM stock_daily WHERE code = ?", ["sz000001"], data_dir=tmp)) == 2)

        s.section("5/5 force 全量重建")
        r4 = duckdb_cache.refresh(tmp, force=True)
        s.check("force 重插全部", sorted(r4["updated"]) == ["sh600000", "sz000001"],
                str(r4["updated"]))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
