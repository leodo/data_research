# -*- coding: utf-8 -*-
"""无网络测试：QVIX 缓存只增不减 + PCR 节流 + 全局节流 + own_iv 空缓存不冻结 + confirm 自动补齐。

运行：python -m tests.data_governance
"""
from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd


def main() -> int:
    failures = []

    def check(name, cond, detail=""):
        if cond:
            print(f"  PASS  {name}")
        else:
            failures.append(name)
            print(f"  FAIL  {name}  {detail}")

    print("[1/5] QVIX 缓存只增不减")
    import workbench.pipeline.build_fear_greed as fg

    full_idx = pd.bdate_range("2020-01-01", "2026-11-18")
    full = pd.Series(np.arange(len(full_idx), dtype=float), index=full_idx, name="qvix")
    window_idx = pd.bdate_range("2026-11-01", "2026-11-27")
    window = pd.Series(np.full(len(window_idx), 99.0), index=window_idx.strftime("%Y-%m-%d"), name="qvix")

    with tempfile.TemporaryDirectory() as tmp:
        fg.DATA = tmp
        full.to_csv(Path(tmp) / "fear_greed_qvix_300etf.csv")
        # 负面对照：旧写法（整表覆盖）会把历史削成窗口
        window.to_csv(Path(tmp) / "fear_greed_qvix_300etf.csv")
        shrunk = pd.read_csv(Path(tmp) / "fear_greed_qvix_300etf.csv", index_col=0)
        check("旧写法削历史(对照)", len(shrunk) == len(window_idx), f"len={len(shrunk)}")

        full.to_csv(Path(tmp) / "fear_greed_qvix_300etf.csv")
        fg._write_qvix_cache("300etf", window)
        merged = fg._read_qvix_cache("300etf")
        check("部分窗口不削历史", len(merged) == len(full_idx.union(window_idx)) and
              merged.index.min() == full_idx[0], f"len={len(merged)}")
        check("同日新值覆盖", (merged.loc[window_idx] == 99.0).all())
        check("历史段原值保留", (merged.loc[full_idx.difference(window_idx)] ==
              full.loc[full_idx.difference(window_idx)]).all())

    print("[2/5] PCR 逐日节流与连续失败退出")
    import workbench.pipeline.build_mood as bm
    import workbench.core as core

    cal = [d.strftime("%Y%m%d") for d in pd.bdate_range("2026-01-05", "2026-03-20")]

    class _Time:
        def __init__(self):
            self.sleeps = []

        def sleep(self, s):
            self.sleeps.append(s)

    class _Ak:
        @staticmethod
        def option_daily_stats_sse(date):
            return pd.DataFrame({"未平仓认购合约数": [100.0], "未平仓认沽合约数": [80.0]})

    class _AkDead:
        @staticmethod
        def option_daily_stats_sse(date):
            raise ConnectionError("simulated")

    orig = (bm.DATA, bm.ak, bm.time, core.trade_dates)
    with tempfile.TemporaryDirectory() as tmp:
        bm.DATA, bm.ak, bm.time = Path(tmp), _Ak(), _Time()
        core.trade_dates = lambda a, b: list(cal)
        try:
            s = bm.fetch_pcr()
            check("PCR全量补齐", len(s) == len(cal), f"len={len(s)}")
            check("逐日0.35s节流", len(bm.time.sleeps) == len(cal) and
                  all(x == 0.35 for x in bm.time.sleeps), f"n={len(bm.time.sleeps)}")

            bm.ak, bm.time = _AkDead(), _Time()
            s = bm.fetch_pcr()
            check("连续失败30次提前退出", len(bm.time.sleeps) == 30 and len(s) == 0,
                  f"n={len(bm.time.sleeps)} len={len(s)}")
        finally:
            bm.DATA, bm.ak, bm.time, core.trade_dates = orig

    print("[3/5] 全局节流跨线程间隔")
    core._last_request = 0.0
    stamps, lock = [], threading.Lock()

    def worker():
        for _ in range(5):
            core.throttle(min_interval=0.05)
            with lock:
                stamps.append(time.monotonic())

    ts = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    gaps = np.diff(sorted(stamps))
    check("20次并发请求间隔≥0.045s", len(stamps) == 20 and gaps.min() >= 0.045,
          f"n={len(stamps)} min_gap={gaps.min():.4f}")
    core._last_request = 0.0

    print("[4/5] own_iv 失败不落空缓存 / 空缓存视为未命中")
    import workbench.pipeline.build_own_iv as oi

    calls = {"n": 0}

    def sse_ok(ds, px):
        calls["n"] += 1
        return {"510300": {"iv": 20.0}}

    def sse_dead(ds, px):
        calls["n"] += 1
        raise ConnectionError("simulated")

    class _T:
        @staticmethod
        def sleep(s):
            pass

    orig_oi = (oi.DAYS, oi.sse_day, oi.time)
    with tempfile.TemporaryDirectory() as tmp:
        oi.DAYS, oi.time = Path(tmp), _T()
        try:
            oi.sse_day = sse_dead
            _, out = oi._day_worker("20261127", {})
            check("失败不落空缓存", not (Path(tmp) / "20261127.json").exists() and out["sse"] == {})

            oi.sse_day = sse_ok
            n0 = calls["n"]
            oi._day_worker("20261127", {})
            check("成功落缓存", (Path(tmp) / "20261127.json").exists() and calls["n"] == n0 + 1)
            n0 = calls["n"]
            oi._day_worker("20261127", {})
            check("有效缓存不重抓", calls["n"] == n0)

            (Path(tmp) / "20261126.json").write_text('{"sse":{}}', encoding="utf-8")
            n0 = calls["n"]
            _, out = oi._day_worker("20261126", {})
            check("历史空缓存视为未命中重抓", calls["n"] == n0 + 1 and bool(out["sse"]))
        finally:
            oi.DAYS, oi.sse_day, oi.time = orig_oi

    print("[5/5] confirm QVIX 长历史自动补齐与合并")
    import workbench.pipeline.build_confirm as cf
    import akshare as ak

    cal = pd.bdate_range("2026-01-05", "2026-11-27")
    probe = {"n": 0}
    fetched = {"n": 0}

    def fake_probe(timeout=5):
        probe["n"] += 1
        return probe["alive"]

    def fake_full():
        fetched["n"] += 1

    orig_cf = (cf.QVIX_CACHE, cf.fetch_qvix_full, fg.qvix_source_ok)
    with tempfile.TemporaryDirectory() as tmp:
        cf.QVIX_CACHE = Path(tmp) / "mood_qvix.csv"
        cf.fetch_qvix_full = fake_full
        fg.qvix_source_ok = fake_probe
        try:
            probe["alive"] = False
            cf.auto_qvix_history(cal)
            check("缓存缺失+源死→登记降级不抓", fetched["n"] == 0 and probe["n"] == 1)

            probe["alive"] = True
            cf.auto_qvix_history(cal)
            check("缓存缺失+源活→自动抓", fetched["n"] == 1)

            fresh = pd.DataFrame({"qvix_300etf": np.arange(len(cal), dtype=float)}, index=cal)
            fresh.to_csv(cf.QVIX_CACHE, index_label="date")
            n0 = probe["n"]
            cf.auto_qvix_history(cal)
            check("缓存新鲜→零探测零抓取", probe["n"] == n0 and fetched["n"] == 1)

            stale = fresh.iloc[:-30]
            stale.to_csv(cf.QVIX_CACHE, index_label="date")
            cf.auto_qvix_history(cal)
            check("缓存滞后30日+源活→自动抓", fetched["n"] == 2)
        finally:
            cf.QVIX_CACHE, cf.fetch_qvix_full, fg.qvix_source_ok = orig_cf

    # fetch_qvix_full 合并：源端截短历史时不削旧缓存
    old_idx = pd.bdate_range("2015-01-05", "2026-11-27")
    old = pd.DataFrame({"qvix_300etf": np.arange(len(old_idx), dtype=float)}, index=old_idx)
    win_idx = pd.bdate_range("2026-11-02", "2026-11-27")
    win_df = pd.DataFrame({"date": win_idx.strftime("%Y-%m-%d"),
                           "close": np.full(len(win_idx), 99.0)})

    def fake_qvix():
        return win_df.copy()

    orig_ak = {n: getattr(ak, "index_option_" + n + "_qvix", None)
               for n in ("50etf", "300etf", "500etf")}
    orig_misc = (cf.QVIX_CACHE, cf.throttle, core._MANIFEST)
    with tempfile.TemporaryDirectory() as tmp:
        cf.QVIX_CACHE = Path(tmp) / "mood_qvix.csv"
        cf.throttle = lambda *a, **k: None
        core._MANIFEST = Path(tmp) / "_manifest.json"
        old.to_csv(cf.QVIX_CACHE, index_label="date")
        for n in orig_ak:
            setattr(ak, "index_option_" + n + "_qvix", fake_qvix)
        try:
            cf.fetch_qvix_full()
            merged = pd.read_csv(cf.QVIX_CACHE, index_col=0, parse_dates=True)
            kept = merged["qvix_300etf"].dropna()
            check("confirm全历史合并不削旧缓存", kept.index.min() == old_idx[0] and
                  len(kept) == len(old_idx), f"len={len(kept)} min={kept.index.min()}")
            check("重叠段用新抓值", (kept.loc[win_idx] == 99.0).all())
        finally:
            for n, f in orig_ak.items():
                if f is not None:
                    setattr(ak, "index_option_" + n + "_qvix", f)
            cf.QVIX_CACHE, cf.throttle, core._MANIFEST = orig_misc

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())