# -*- coding: utf-8 -*-
"""无网络测试：换手率连续性门禁 + 采集循环路由/续抓/退避。

运行：python -m tests.turnover_gate
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from workbench.core import audit_daily_continuity

CAL = [d.strftime("%Y%m%d") for d in pd.bdate_range("2021-12-20", "2022-01-14")]


def _series(cal, drop=()):
    idx = pd.to_datetime(cal, format="%Y%m%d")
    s = pd.Series(np.arange(len(cal), dtype=float), index=idx, name="x")
    return s.drop(pd.to_datetime(list(drop), format="%Y%m%d")) if drop else s


def main() -> int:
    failures = []

    def check(name, cond, detail=""):
        if cond:
            print(f"  PASS  {name}")
        else:
            failures.append(name)
            print(f"  FAIL  {name}  {detail}")

    print("[1/3] 连续性门禁")
    s = _series(CAL)
    out, rep = audit_daily_continuity(s, CAL, label="t")
    check("无缺口原样通过", len(out) == len(CAL) and not rep["interpolated"] and not rep["hard_gaps"])

    drop5 = CAL[5:10]
    out, rep = audit_daily_continuity(_series(CAL, drop5), CAL, label="t")
    check("5日短缺口插值并登记", len(out) == len(CAL) and rep["interpolated"] ==
          [str(pd.Timestamp(d).date()) for d in drop5] and not out.isna().any())

    drop100 = [d.strftime("%Y%m%d") for d in pd.bdate_range("2021-06-01", "2021-10-20")]
    cal100 = [d.strftime("%Y%m%d") for d in pd.bdate_range("2021-01-04", "2021-12-31")]
    s100 = _series(cal100, drop100)
    try:
        audit_daily_continuity(s100, cal100, label="t")
        check("100日长缺口报错", False, "未抛异常")
    except ValueError as e:
        check("100日长缺口报错", "2021-06-01" in str(e) and "2021-10-20" in str(e), str(e)[:120])

    # 负面对照：旧逻辑 interpolate(limit=7)+dropna 对同一缺口静默缩容、不报错
    old = s100.interpolate(method="linear", limit=7).dropna()
    check("旧逻辑静默丢缺口(对照)", len(old) < len(cal100) - 90, f"old={len(old)} cal={len(cal100)}")

    try:
        audit_daily_continuity(_series(CAL[3:], []), CAL, label="t", expected_start=CAL[0])
        check("边界缺口报错", False, "未抛异常")
    except ValueError:
        check("边界缺口报错", True)

    print("[2/3] 采集循环：路由 / 续抓 / 退避（mock，无网络）")
    import workbench.pipeline.rebuild_turnover as rt

    class _Time:
        def __init__(self):
            self.sleeps = []

        def sleep(self, s):
            self.sleeps.append(s)

        def time(self):
            return 0.0

    def setup(tmp, cal):
        tmp = Path(tmp)
        rt.DATA, rt.OUT = tmp, tmp / "rate.csv"
        rt.RAW, rt.DONE, rt.AUDIT = tmp / "raw.csv", tmp / "done.csv", tmp / "audit.json"
        rt.trade_dates = lambda a, b: list(cal)
        rt.time = _Time()
        calls = {"sz": [], "sh": []}

        def sz(ds):
            calls["sz"].append(ds)
            return {"amt": 100.0, "tot": 1000.0, "flow": 800.0}

        def sh(ds):
            calls["sh"].append(ds)
            return 2.0

        rt.fetch_sz_raw, rt.fetch_sh_rate = sz, sh
        return calls

    with tempfile.TemporaryDirectory() as tmp:
        calls = setup(tmp, CAL)
        rt.main()
        check("2021走深市/2022走沪市",
              all(d <= "20211231" for d in calls["sz"]) and all(d > "20211231" for d in calls["sh"])
              and len(calls["sz"]) + len(calls["sh"]) == len(CAL),
              f'sz={len(calls["sz"])} sh={len(calls["sh"])}')
        out = pd.read_csv(Path(tmp) / "rate.csv", index_col=0)
        check("首抓产出连续无NaN", len(out) == len(CAL) and not out.isna().any().any())
        check("RAW落盘官方分量", (Path(tmp) / "raw.csv").exists() and
              len(pd.read_csv(Path(tmp) / "raw.csv")) == len(calls["sz"]))
        rep = json.loads((Path(tmp) / "audit.json").read_text(encoding="utf-8"))
        check("审计报告无硬缺口", not rep["hard_gaps"] and rep["n_present"] == len(CAL))
        check("节流sleep生效", len(rt.time.sleeps) >= len(CAL))

        # 续抓：DONE 已有的日期不再请求
        calls = setup(tmp, CAL)
        rt.main()
        check("续抓零重复请求", not calls["sz"] and not calls["sh"],
              f'sz={len(calls["sz"])} sh={len(calls["sh"])}')

        # 删 DONE 留 RAW：从 RAW 恢复深市段，不重抓
        (Path(tmp) / "done.csv").unlink()
        calls = setup(tmp, CAL)
        rt.main()
        check("RAW恢复不重抓深市", not calls["sz"] and len(calls["sh"]) == 10,
              f'sz={len(calls["sz"])} sh={len(calls["sh"])}')

    with tempfile.TemporaryDirectory() as tmp:
        calls = setup(tmp, CAL)
        real_sz = rt.fetch_sz_raw
        state = {"n": 0}

        def flaky(ds):
            state["n"] += 1
            if state["n"] <= 2:
                raise ConnectionError("simulated WAF")
            return real_sz(ds)

        rt.fetch_sz_raw = flaky
        rt.main()
        sz_n = len([d for d in CAL if d <= rt.SZ_END])
        check("失败退避重试后成功", state["n"] == sz_n + 2 and
              0.5 in rt.time.sleeps and 1.0 in rt.time.sleeps,
              f'n={state["n"]} sleeps={rt.time.sleeps[:6]}')

    with tempfile.TemporaryDirectory() as tmp:
        setup(tmp, CAL)
        gap = set(CAL[5:15])
        rt.fetch_sz_raw = lambda ds: None if ds in gap else {"amt": 100.0, "tot": 1000.0, "flow": 800.0}
        rt.fetch_sh_rate = lambda ds: None if ds in gap else 2.0
        try:
            rt.main()
            check("长缺口使构建失败", False, "未抛异常")
        except ValueError:
            check("长缺口使构建失败", True)
        check("失败前DONE已落盘可续抓", (Path(tmp) / "done.csv").exists() and
              len(pd.read_csv(Path(tmp) / "done.csv")) == len(CAL) - 10)

    print("[3/3] 沪市分板求和回退（2022-02-25 前汇总列 NaN）")
    import importlib
    import workbench.pipeline.rebuild_turnover as rt2
    importlib.reload(rt2)   # [2/3] 的 mock 替换过模块函数，恢复真实实现再测

    class _Ak:
        @staticmethod
        def stock_deal_daily_sse(date):
            return pd.DataFrame({
                "单日情况": ["成交金额", "市价总值"],
                "股票": [np.nan, np.nan],
                "主板A": [4572.35, 462390.21],
                "主板B": [1.63, 905.43],
                "科创板": [536.56, 55282.51],
            })

    orig_ak = rt2.ak
    rt2.ak = _Ak()
    try:
        v = rt2.fetch_sh_rate("20220104")
        expect = (4572.35 + 1.63 + 536.56) / (462390.21 + 905.43 + 55282.51) * 100
        check("汇总NaN时分板求和", np.isfinite(v) and abs(v - expect) < 1e-9, f"v={v}")
    finally:
        rt2.ak = orig_ak

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())