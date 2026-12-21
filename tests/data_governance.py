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
    import workbench.pipeline.mood_core as bm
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

    print("[6/6] 期指持仓：解析/聚合/缓存只增不减/节流")
    from workbench.pipeline import build_futures as bf

    text = ("交易日,合约,排名,成交量排名,,,持买单量排名,,,持卖单量排名,,\n"
            ",,,会员简称,成交量,比上一交易日增减,会员简称,持买单量,比上一交易日增减,"
            "会员简称,持卖单量,比上一交易日增减\n"
            "20261127,IF2612,1,中信期货(代客),100,1,中信期货(代客),100,10,中信期货(代客),150,20\n"
            "20261127,IF2612,2,国泰君安(代客),80,1,国泰君安(代客),80,5,国泰君安(代客),40,-2\n")
    parsed = bf.parse_rank_csv(text.encode("gbk"), "IF", "20261127")
    check("期指排名解析为多空长表", len(parsed) == 4 and
          set(parsed["side"]) == {"long", "short"}, f"len={len(parsed)}")
    check("期指排名数值解析", int(parsed[(parsed.side == "long") &
          (parsed.member == "中信期货(代客)")]["oi"].iloc[0]) == 100)

    # 旧格式（2020-03-16 前）：排名表前多一段 9 列「会员类别」汇总，解析须跳过。
    old_text = ("交易日,合约,会员类别,总成交量,比上交易日增减,总持买单量,比上交易日增减,总持卖单量,比上一交易日增减\n"
                "20200102,IF2001,期货公司,163630,36400,81731,8705,81731,8705\n"
                "20200102,IF2001,非期货公司,0,0,0,0,0,0\n"
                "交易日,合约,排名,成交量排名,,,持买单量排名,,,持卖单量排名,,\n"
                ",,,会员简称,成交量,比上一交易日增减,会员简称,持买单量,比上一交易日增减,会员简称,持卖单量,比上一交易日增减\n"
                "20200102,IF2001,1,中信期货,15404,4258,中信期货,8205,1944,中信期货,8832,1698\n"
                "20200102,IF2001,2,国泰君安,11070,2869,国泰君安,5008,-208,国泰君安,7759,340\n")
    old_parsed = bf.parse_rank_csv(old_text.encode("gbk"), "IF", "20200102")
    check("旧格式期指排名跳过会员类别段", len(old_parsed) == 4 and
          not old_parsed["member"].isin(["期货公司", "非期货公司"]).any(),
          f"len={len(old_parsed)} members={old_parsed['member'].tolist()}")
    check("旧格式期指排名数值解析", int(old_parsed[(old_parsed.side == "long") &
          (old_parsed.member == "中信期货")]["oi"].iloc[0]) == 8205 and
          int(old_parsed[(old_parsed.side == "short") &
                (old_parsed.member == "国泰君安")]["oi"].iloc[0]) == 7759)

    rank = pd.DataFrame([
        dict(date="2026-11-27", product="IF", contract="IF2612", side="long", rank=1,
             member="中信期货(代客)", oi=100, oi_chg=10),
        dict(date="2026-11-27", product="IF", contract="IF2612", side="long", rank=2,
             member="国泰君安(代客)", oi=80, oi_chg=5),
        dict(date="2026-11-27", product="IF", contract="IF2612", side="long", rank=3,
             member="永安期货(代客)", oi=50, oi_chg=-5),
        dict(date="2026-11-27", product="IF", contract="IF2612", side="short", rank=1,
             member="中信期货(代客)", oi=150, oi_chg=20),
        dict(date="2026-11-27", product="IF", contract="IF2612", side="short", rank=2,
             member="国泰君安(代客)", oi=40, oi_chg=-2),
        dict(date="2026-11-27", product="IF", contract="IF2612", side="short", rank=3,
             member="永安期货(代客)", oi=20, oi_chg=1),
    ])
    quote = pd.DataFrame([dict(date="2026-11-27", product="IF", contract="IF2612",
                               settle=4000.0, pre_settle=3900.0, close=3990.0,
                               oi=1000, oi_chg=12, volume=100, amount=1.0)])
    a = bf.aggregate_product(rank, quote, "IF")
    check("期指净持仓/变化聚合", a["net_oi"] == 20 and a["net_chg"] == -9,
          f"net={a['net_oi']} chg={a['net_chg']}")
    check("期指中信/国君/其他拆分", a["citic"]["net_oi"] == -50 and
          a["gtja"]["net_oi"] == 40 and a["other"]["net_oi"] == 30,
          str((a["citic"]["net_oi"], a["gtja"]["net_oi"], a["other"]["net_oi"])))
    check("期指净空席位合计（只加净空会员）", a["net_short"] == 50 and a["net_short_n"] == 1,
          str((a.get("net_short"), a.get("net_short_n"))))
    check("期指净名义金额", abs(a["net_amt"] - 0.24) < 1e-6, str(a["net_amt"]))
    check("期指动作分类", a["citic"]["action"] == "双增" and
          bf._action(-1, 1) == "多减空增" and bf._action(1, -1) == "多增空减")

    # 网络/缓存：首次 5 个请求（4 品种 + 1 日行情），第二次命中缓存，force 才重抓。
    rank_csv = text.encode("gbk")
    quote_csv = ("合约代码,今开盘,最高价,最低价,成交量,成交金额,持仓量,持仓变化,今收盘,今结算,前结算,涨跌1,涨跌2,Delta\n"
                 "IF2612,0,0,0,100,1,1000,12,3990,4000,3900,100,100,0\n"
                 "IH2612,0,0,0,100,1,1000,12,2800,2820,2750,70,70,0\n"
                 "IC2612,0,0,0,100,1,1000,12,6300,6320,6200,120,120,0\n"
                 "IM2612,0,0,0,100,1,1000,12,5900,5920,5800,120,120,0\n").encode("gbk")
    calls = {"http": 0, "thr": 0}

    def fake_http(url, retries=3):
        bf.throttle()
        calls["http"] += 1
        return quote_csv if "hqsj" in url else rank_csv

    def fake_thr(min_interval=0.35):
        calls["thr"] += 1

    with tempfile.TemporaryDirectory() as tmp:
        orig = (bf.CACHE, bf._http_get, bf.throttle, core._MANIFEST)
        bf.CACHE = Path(tmp) / "cache"
        bf._http_get = fake_http
        bf.throttle = fake_thr
        core._MANIFEST = Path(tmp) / "_manifest.json"
        try:
            got = bf.fetch_day("20261127")
            check("期指单日抓取5个源", got is not None and calls["http"] == 5 and calls["thr"] == 5,
                  f"got={got} http={calls['http']} thr={calls['thr']}")
            n = calls["http"]
            bf.fetch_day("20261127")
            check("期指有效缓存不重抓", calls["http"] == n, f"http={calls['http']}")
            bf.fetch_day("20261127", force=True)
            check("期指force重抓", calls["http"] == n + 5, f"http={calls['http']}")
            n = calls["http"]
            rows = bf.day_rank_rows("20261127", force=True)
            check("期指L3重抓行数", rows == 16 and calls["http"] == n + 4, f"rows={rows}")
        finally:
            bf.CACHE, bf._http_get, bf.throttle, core._MANIFEST = orig

    print("[cn_stress] 面板 / 状态 / 中债合并")
    import workbench.pipeline.build_cn_stress as cs

    check("状态 calm", cs.state_of(0.0, 0, 0, -0.05) == "calm")
    check("状态 watch", cs.state_of(0.6, 0, 0, -0.05) == "watch")
    check("状态 stress(fast)", cs.state_of(0.0, 7, 0, -0.05) == "stress")
    check("状态 capitulation", cs.state_of(1.3, 0, 0, -0.25) == "capitulation")

    n = 700
    idx = pd.bdate_range("2020-01-01", periods=n)
    rng = np.random.default_rng(20261202)
    base = rng.normal(0, 0.1, n)
    base[-5:] += 3.0
    raw = pd.DataFrame(index=idx)
    for c in cs.COMPONENTS:
        raw[c["key"]] = base * (1 if c["direction"] == 1 else -1)
    raw["hs300"] = np.linspace(4000, 3500, n)
    dd = raw["hs300"] / np.maximum.accumulate(raw["hs300"]) * 100 - 100
    raw["hs300_dd"] = dd - base * 5
    panel = cs.compute_panel(raw)
    last = panel.iloc[-1]
    check("面板末行 level/fast/slow 有效",
          pd.notna(last["level"]) and last["fast"] == 11 and last["slow"] == 11,
          f"level={last['level']} fast={last['fast']} slow={last['slow']}")
    check("压力加速时 level 上行", last["level"] > panel["level"].iloc[-40],
          f"{panel['level'].iloc[-40]:.3f} -> {last['level']:.3f}")
    check("三类类别分都在", all(pd.notna(last[k]) for k in ("equity", "breadth", "credit")),
          str((last["equity"], last["breadth"], last["credit"])))

    # 无前视：截断到 600 行后，第 600 行的 level 必须与全样本同一点一致
    p2 = cs.compute_panel(raw.iloc[:600])
    check("无前视：截断前后同点 level 一致",
          abs(float(p2["level"].iloc[-1]) - float(panel["level"].iloc[599])) < 1e-9,
          f"{p2['level'].iloc[-1]} vs {panel['level'].iloc[599]}")

    old = pd.DataFrame({"date": pd.to_datetime(["2020-01-01", "2020-01-02"]),
                        "曲线名称": ["x", "x"], "5年": [1.0, 2.0]})
    new = pd.DataFrame({"date": pd.to_datetime(["2020-01-02", "2020-01-03"]),
                        "曲线名称": ["x", "x"], "5年": [9.0, 3.0]})
    merged = cs.merge_cbond_frames(old, new)
    check("中债合并只增不减/同日覆盖",
          len(merged) == 3 and float(merged.loc[merged.date == "2020-01-02", "5年"].iloc[0]) == 9.0,
          f"len={len(merged)}")

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
