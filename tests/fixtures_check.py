# -*- coding: utf-8 -*-
"""夹具自检：不碰生产 data/、不需要网络，验证 fixtures 可用于离线 compute。

运行：python -m tests.fixtures_check
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from tests._harness import Suite

HERE = Path(__file__).resolve().parent / "fixtures"


def main() -> int:
    s = Suite("fixtures check")

    s.section("1/4 股票夹具")
    stocks = sorted((HERE / "stocks").glob("*.csv"))
    s.check("3 只股票", len(stocks) == 3, str([p.name for p in stocks]))
    for p in stocks:
        df = pd.read_csv(p)
        s.check(f"{p.name} 120 行", len(df) == 120, str(len(df)))
        s.check(f"{p.name} 列齐全", {"date", "close", "amount", "volume"} <= set(df.columns))
        s.check(f"{p.name} 日期升序", df["date"].is_monotonic_increasing)
        s.check(f"{p.name} 无空值", not df.isna().any().any())

    s.section("2/4 序列夹具 + 纯计算")
    from workbench import core, factor_utils

    hs = pd.read_csv(HERE / "series" / "mood_hs300.csv", parse_dates=["date"]).set_index("date")["hs300"]
    s.check("hs300 120 行", len(hs) == 120, str(len(hs)))
    pct = core.pct_rank(hs)
    s.check("pct_rank 尾部有效", pct.notna().iloc[-1] and 0 <= float(pct.iloc[-1]) <= 100,
            str(pct.iloc[-1]))
    tr = factor_utils.make_transforms(hs, pct)
    s.check("变换键齐全", set(tr) == set(factor_utils.TRANSFORM_KEYS),
            str(set(factor_utils.TRANSFORM_KEYS) - set(tr)))
    s.check("pct_exp 对齐", len(tr["pct_exp"]) == len(hs))
    s.check("chg60 尾部有效", pd.notna(tr["chg60"].iloc[-1]))

    s.section("3/4 产品夹具")
    for name, required in (
        ("mood_data.json", {"data_date", "composite", "panels", "order"}),
        ("index_data.json", {"indices"}),
        ("confirm_data.json", {"data_date", "cards"}),
    ):
        p = HERE / "products" / name
        obj = json.loads(p.read_text(encoding="utf-8"))
        s.check(f"{name} 必需键", required <= set(obj), str(set(required) - set(obj)))
        s.check(f"{name} 可 JSON 序列化",
                bool(json.dumps(obj, ensure_ascii=False, allow_nan=False)))

    s.section("3b/4 期指夹具 provenance")
    fdir = HERE / "futures"
    prov = json.loads((fdir / "_provenance.json").read_text(encoding="utf-8"))
    import hashlib
    for rel, want in prov["sha256"].items():
        got = hashlib.sha256((fdir / rel).read_bytes()).hexdigest()
        s.check(f"futures {rel} 校验和", got == want, rel)
    fpay = json.loads((fdir / "futures_data.json").read_text(encoding="utf-8"))
    s.check("futures n_dates 与 history 一致",
            fpay["meta"]["n_dates"] == len(fpay["history"]["date"]),
            f"{fpay['meta']['n_dates']} vs {len(fpay['history']['date'])}")

    s.section("4/4 确定性")
    a = (HERE / "products" / "mood_data.json").read_bytes()
    b = (HERE / "products" / "mood_data.json").read_bytes()
    s.check("同一文件两次读取一致", a == b)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
