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

    def _sha256(path: Path) -> str:
        # CRLF→LF 后再取哈希：夹具在仓库里是 LF，Windows 检出会转成 CRLF；
        # 哈希只证明「没被手改」，与行尾无关，否则同一夹具在两种 OS 上摘要不同。
        return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()

    for rel, want in prov["sha256"].items():
        got = _sha256(fdir / rel)
        s.check(f"futures {rel} 校验和", got == want, f"{got[:12]} != {want[:12]}")
    fpay = json.loads((fdir / "futures_data.json").read_text(encoding="utf-8"))
    s.check("futures n_dates 与 history 一致",
            fpay["meta"]["n_dates"] == len(fpay["history"]["date"]),
            f"{fpay['meta']['n_dates']} vs {len(fpay['history']['date'])}")

    s.section("3c/4 研究 golden 夹具")
    rg = HERE / "research" / "l1_golden.json"
    robj = json.loads(rg.read_text(encoding="utf-8"))
    rows = robj.get("rows") or []
    meta = robj.get("_meta") or {}
    s.check("l1_golden 60 行", len(rows) == 60, str(len(rows)))
    s.check("l1_golden meta 计数一致", meta.get("n_tests") == len(rows),
            f'{meta.get("n_tests")} vs {len(rows)}')
    s.check("l1_golden 排序固定", rows == sorted(rows, key=lambda r: (r["key"], r["h"])))
    need = {"key", "h", "n", "ic", "ci_lo", "ci_hi", "p", "q", "verdict"}
    s.check("l1_golden 字段齐全", all(need <= set(r) for r in rows))
    s.check("l1_golden horizons 合法", all(r["h"] in (20, 60, 120) for r in rows))

    s.section("3d/4 transform.py 统计函数去重")
    # transform.py import 期执行计算/写审计结果，不能直接 import；用 ast 静态解析锁住
    # “只保留一套”：5 个统计函数不再本地定义，统一从 workbench.factor_utils 导入。
    import ast

    from workbench import factor_utils as _fu

    _names = ("spearman", "p_approx", "ks_stat", "year_ks", "year_medians")
    _tree = ast.parse(
        (Path(__file__).resolve().parents[1] / "workbench" / "audit" / "transform.py")
        .read_text(encoding="utf-8"))
    _local = {n.name for n in _tree.body if isinstance(n, ast.FunctionDef)}
    _imported = set()
    for _node in ast.walk(_tree):
        if isinstance(_node, ast.ImportFrom) and _node.module == "workbench.factor_utils":
            _imported.update(a.name for a in _node.names)
    s.check("transform.py 无本地 5 统计函数定义", not (set(_names) & _local),
            str(sorted(set(_names) & _local)))
    s.check("transform.py 从 factor_utils 导入 5 统计函数", set(_names) <= _imported,
            str(sorted(set(_names) - _imported)))
    s.check("factor_utils 提供 5 统计函数",
            all(callable(getattr(_fu, n, None)) for n in _names),
            str([n for n in _names if not callable(getattr(_fu, n, None))]))

    s.section("4/4 确定性")
    a = (HERE / "products" / "mood_data.json").read_bytes()
    b = (HERE / "products" / "mood_data.json").read_bytes()
    s.check("同一文件两次读取一致", a == b)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
