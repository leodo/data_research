# -*- coding: utf-8 -*-
"""R1-01 逐股缓存契约：stock_daily / legacy / dual 三模式 + 读者不直连旧目录 +
派生缓存列契约（mood_arms 放量倍数）。

运行：python -m tests.cache_contract
"""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import pandas as pd

from tests._harness import Suite, patched, temp_dir
from workbench import stockcache

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
READERS = (
    "workbench/pipeline/build_arms.py",
    "workbench/pipeline/build_confirm.py",
    "workbench/pipeline/build_breadth_extra.py",
    "workbench/pipeline/build_rsi_breadth.py",
)


def _use_dual(v: bool):
    os.environ["STOCK_CACHE_DUAL"] = "1" if v else "0"


def _legacy_reader_calls(src: str) -> list[str]:
    """AST：只抓真正读旧目录的调用（docstring 里的说明不算）。"""
    bad = []
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        name = ""
        if isinstance(fn, ast.Attribute):
            name = fn.attr
        elif isinstance(fn, ast.Name):
            name = fn.id
        if name not in ("read_csv", "glob"):
            continue
        for a in node.args:
            if isinstance(a, ast.Constant) and isinstance(a.value, str) \
                    and ("breadth_prices" in a.value or "crowding_amounts" in a.value):
                bad.append(f"line {a.lineno}: {a.value}")
            if isinstance(a, ast.BinOp) and isinstance(a.right, ast.Constant) \
                    and isinstance(a.right.value, str) \
                    and ("breadth_prices" in a.right.value
                         or "crowding_amounts" in a.right.value):
                bad.append(f"line {a.lineno}: {a.right.value}")
    return bad


def main() -> int:
    s = Suite("cache contract")

    with temp_dir("wb_cache_") as tmp:
        sd = tmp / "stock_daily"
        bp = tmp / "breadth_prices"
        ca = tmp / "crowding_amounts"
        with patched(stockcache, STOCK_DIR=sd, BREADTH_DIR=bp, CROWDING_DIR=ca):
            s.section("1/5 stock_daily 主源")
            with patched(stockcache, STOCK_CACHE_SOURCE="stock_daily"):
                _use_dual(False)
                close = pd.DataFrame({"date": ["2026-11-27", "2026-11-30"],
                                      "close": [10.0, 11.0]})
                amount = pd.DataFrame({"date": ["2026-11-30"], "amount": [100.0]})
                stockcache.write("000001", stockcache.merge("000001", close, ["close"]))
                stockcache.write("000001", stockcache.merge("000001", amount, ["amount"]))
                df = stockcache.read("000001")
                s.check("stock_daily 读四列", list(df.columns) == list(stockcache.COLUMNS))
                s.check("close/amount 合并", float(df["close"].iloc[-1]) == 11.0
                        and float(df["amount"].iloc[-1]) == 100.0, str(df))
                s.check("缺列体积为空", pd.isna(df["volume"].iloc[-1]))

            s.section("2/5 legacy 双目录适配")
            with patched(stockcache, STOCK_CACHE_SOURCE="legacy"):
                _use_dual(False)
                stockcache.write("000002",
                                 pd.DataFrame({"date": ["2026-11-30"], "close": [2.0]}),
                                 columns=("close",))
                stockcache.write("000002",
                                 pd.DataFrame({"date": ["2026-11-30"], "amount": [20.0]}),
                                 columns=("amount",))
                s.check("legacy close 落 breadth_prices", (bp / "000002.csv").exists())
                s.check("legacy amount 落 crowding_amounts", (ca / "000002.csv").exists())
                led = stockcache.read("000002")
                s.check("legacy 读合并 close/amount",
                        float(led["close"].iloc[-1]) == 2.0
                        and float(led["amount"].iloc[-1]) == 20.0, str(led))
                s.check("legacy volume 为空", pd.isna(led["volume"].iloc[-1]))
                s.check("legacy codes 取并集", stockcache.codes() == ["000002"],
                        str(stockcache.codes()))
                # 只有单侧文件的代码不能走快照快路径（否则生成单边 1 行文件）
                (bp / "000004.csv").write_text("date,close\n2026-11-30,4.0\n",
                                               encoding="utf-8")
                done = stockcache.append_snapshot(
                    {"000004": {"close": 5.0, "amount": 50.0, "volume": 10.0}},
                    "2026-11-30", "2026-12-01")
                s.check("单侧 legacy 不 append", done == set(), str(done))
                s.check("单侧 legacy 不创建对侧文件",
                        not (ca / "000004.csv").exists())

            s.section("3/5 dual 双写与 volume 保留")
            with patched(stockcache, STOCK_CACHE_SOURCE="legacy"):
                _use_dual(True)
                # 统一缓存先有 volume；legacy 侧只写 close，dual 不得清掉 volume
                stockcache._write_unified("000002", pd.DataFrame({
                    "date": ["2026-11-30"], "close": [2.0],
                    "amount": [20.0], "volume": [100.0]}))
                stockcache.write("000002",
                                 pd.DataFrame({"date": ["2026-11-30"], "close": [3.0]}),
                                 columns=("close",))
                uni = stockcache._read_unified("000002")
                s.check("dual 后统一缓存 close 更新",
                        float(uni["close"].iloc[-1]) == 3.0, str(uni))
                s.check("dual 不清空既有 volume",
                        len(uni) == 1 and float(uni["volume"].iloc[-1]) == 100.0, str(uni))
                s.check("dual 后 legacy close 同步",
                        float(pd.read_csv(bp / "000002.csv")["close"].iloc[-1]) == 3.0)
                _use_dual(False)

            s.section("3b/5 dual 副源失败必须抛出")
            with patched(stockcache, STOCK_CACHE_SOURCE="stock_daily"):
                _use_dual(True)
                def _boom(code, df, columns):
                    raise RuntimeError("simulated legacy failure")
                raised = False
                with patched(stockcache, _write_legacy=_boom):
                    try:
                        stockcache.write("000003",
                                         pd.DataFrame({"date": ["2026-11-30"],
                                                       "close": [9.0]}),
                                         columns=("close",))
                    except RuntimeError:
                        raised = True
                s.check("dual 副源失败不被吞掉", raised)
                _use_dual(False)

    s.section("4/5 读者不直连旧目录 + 产物末日一致")
    bad = []
    for rel in READERS:
        bad += [f"{rel}: {x}" for x in _legacy_reader_calls((ROOT / rel).read_text(encoding="utf-8"))]
    s.check("四个读者无直接旧目录读取", not bad, "; ".join(bad[:5]))

    bp_csv = DATA / "mood_breadth.csv"
    cc_csv = DATA / "mood_crowding.csv"
    if not bp_csv.exists() or not cc_csv.exists():
        print("  SKIP  生产产物不存在")
    else:
        def last_date(path, col="date"):
            d = pd.read_csv(path)
            col = col if col in d.columns else d.columns[0]
            return str(pd.to_datetime(d[col], errors="coerce").max().date())

        base = min(last_date(bp_csv), last_date(cc_csv))
        checks = []
        if (DATA / "mood_arms.csv").exists():
            checks.append(("mood_arms", last_date(DATA / "mood_arms.csv")))
        if (DATA / "mood_breadth_extra.csv").exists():
            checks.append(("mood_breadth_extra", last_date(DATA / "mood_breadth_extra.csv")))
        if (DATA / "rsi_breadth.json").exists():
            obj = json.loads((DATA / "rsi_breadth.json").read_text(encoding="utf-8"))
            checks.append(("rsi_breadth", str((obj.get("today") or {}).get("date"))))
        if (DATA / "mood_confirm_limits.csv").exists():
            checks.append(("confirm_limits", last_date(DATA / "mood_confirm_limits.csv")))
        for name, got in checks:
            s.check(f"{name} 末日 >= 宽度/拥挤度 ({base})", got >= base, got)

    # ---- 5/5 派生缓存列契约：mood_arms 的放量倍数（2026-12-08 新增）----
    s.section("5/5 派生缓存列契约（dec_volx / up_volx）")
    arms_csv = DATA / "mood_arms.csv"
    if not arms_csv.exists():
        print("  SKIP  mood_arms.csv 不存在")
    else:
        a = pd.read_csv(arms_csv, parse_dates=["date"])
        need = {"dec_volx", "up_volx", "n_adv", "n_dec", "adv_share"}
        s.check("列齐全", need <= set(a.columns), str(sorted(set(a.columns) - need)))
        from workbench.config import ARMS_VOLX_MIN_LEG
        last = a.iloc[-1]
        for col in ("dec_volx", "up_volx"):
            v = last[col]
            s.check(f"末行 {col} 有值且在合理区间", pd.notna(v) and 0.2 < float(v) < 5.0, str(v))
            leg = last["n_dec"] if col == "dec_volx" else last["n_adv"]
            s.check(f"末行 {col} 的家数不低于守卫", float(leg) >= ARMS_VOLX_MIN_LEG, str(leg))
        # 单边日另一侧家数不足时不许出值：否则几只权重股就能把比值顶飞
        thin = a[(a["n_dec"] < ARMS_VOLX_MIN_LEG) & a["dec_volx"].notna()]
        s.check("下跌家数不足时 dec_volx 置空", thin.empty, f"{len(thin)} 行越界")
        thin_u = a[(a["n_adv"] < ARMS_VOLX_MIN_LEG) & a["up_volx"].notna()]
        s.check("上涨家数不足时 up_volx 置空", thin_u.empty, f"{len(thin_u)} 行越界")
        med_d = float(a["dec_volx"].median())
        med_u = float(a["up_volx"].median())
        # 两列若被写成常数或全空，中位会贴在 1.0 或 NaN 上
        s.check("dec_volx 中位落在 0.7~1.1", 0.7 < med_d < 1.1, f"{med_d:.3f}")
        s.check("up_volx 中位落在 1.0~1.4", 1.0 < med_u < 1.4, f"{med_u:.3f}")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
