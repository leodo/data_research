# -*- coding: utf-8 -*-
"""无网络测试：校验器 L1/L2/L3 + manifest + 修复器隔离/闭包/diff + 探针升级。

运行：python -m tests.verify_repair
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd


def _repair(**kw):
    from workbench import repair as R
    from workbench.entry.start_site import STEPS, run_steps
    return R.run_repair(steps=STEPS, run_steps_fn=run_steps, **kw)


def main() -> int:
    failures = []

    def check(name, cond, detail=""):
        if cond:
            print(f"  PASS  {name}")
        else:
            failures.append(name)
            print(f"  FAIL  {name}  {detail}")

    import workbench.verify as V
    import workbench.core as core

    print("[1/7] L1 结构")
    idx = pd.bdate_range("2020-01-01", periods=60)
    good = pd.Series(np.arange(60, dtype=float), index=idx)
    e = dict(key="t", range=(0, 100))
    v, r, _ = V.check_l1(e, good)
    check("干净序列 PASS", v == "PASS", f"{v} {r}")
    dup = pd.concat([good, good.iloc[[10]]])
    v, r, _ = V.check_l1(e, dup)
    check("重复日期 FAIL", v == "FAIL" and any("重复" in x for x in r), f"{v} {r}")
    unsorted = good.iloc[::-1]
    v, r, _ = V.check_l1(e, unsorted)
    check("乱序 FAIL", v == "FAIL" and any("乱序" in x for x in r), f"{v} {r}")
    out = good.copy()
    out.iloc[5] = 999.0
    v, r, _ = V.check_l1(e, out)
    check("值域越界 FAIL", v == "FAIL" and any("越界" in x for x in r), f"{v} {r}")
    inner = good.copy()
    inner.iloc[30] = np.nan
    v, r, _ = V.check_l1(e, inner)
    check("内部空值 WARN", v == "WARN" and any("内部空值" in x for x in r), f"{v} {r}")

    print("[2/7] L2 日历连续性")
    cal = [d.strftime("%Y%m%d") for d in pd.bdate_range("2020-01-01", periods=60)]
    ed = dict(key="t", freq="D", start="2020-01-01")
    s = pd.Series(1.0, index=pd.to_datetime(cal))
    v, r, _ = V.check_l2(ed, s, cal, False)
    check("全覆盖 PASS", v == "PASS", f"{v} {r}")
    hole = s.drop(s.index[20:35])           # 15 日长缺口
    v, r, _ = V.check_l2(ed, hole, cal, False)
    check("长缺口 FAIL", v == "FAIL" and any("硬缺口" in x for x in r), f"{v} {r}")
    short = s.drop(s.index[20:23])          # 3 日短缺口
    v, r, _ = V.check_l2(ed, short, cal, False)
    check("短缺口 WARN", v == "WARN" and any("短缺口" in x for x in r), f"{v} {r}")
    es = dict(ed, sparse=True, sparse_max=3, max_gap=0)
    v, r, _ = V.check_l2(es, s.drop(s.index[20:22]), cal, False)
    check("稀疏源豁免 WARN", v == "WARN" and any("稀疏" in x for x in r), f"{v} {r}")
    et = dict(ed, tail_exempt="2020-03-01")
    tail = s[s.index < "2020-03-01"]
    v, r, _ = V.check_l2(et, tail, cal, False)
    check("死源尾部豁免 WARN", v == "WARN" and any("豁免" in x for x in r), f"{v} {r}")
    v, r, _ = V.check_l2(ed, s.iloc[:-15], cal, False)
    check("活源尾部截断 FAIL", v == "FAIL" and any("硬缺口" in x for x in r), f"{v} {r}")
    v, r, _ = V.check_l2(ed, s.iloc[:-2], cal, False)
    check("尾部短缺口 WARN", v == "WARN" and any("尾部" in x for x in r), f"{v} {r}")
    el = dict(ed, lag=1)
    t1 = s[s.index <= pd.Timestamp(cal[-2])]
    v, r, _ = V.check_l2(el, t1, cal, False)
    check("T+1 lag 裁尾不误报", v == "PASS", f"{v} {r}")
    warm = pd.Series([np.nan] * 10 + [1.0] * 50, index=s.index)
    v, r, _ = V.check_l2(ed, warm, cal, False)
    check("预热 NaN 不算日期缺口", v == "PASS", f"{v} {r}")

    print("[3/7] L3 full 型出处比对")
    import workbench.pipeline.build_mood as bm
    eh = V.BY_KEY["hs300"]
    local = pd.Series(np.arange(60, dtype=float) + 1000, index=idx, name="hs300")
    orig = bm.fetch_hs300
    try:
        bm.fetch_hs300 = lambda: local.copy()
        v, r, d = V.check_l3(eh, local, 10, False)
        check("相符 PASS", v == "PASS" and d["mismatch"] == 0, f"{v} {r}")
        bad = local.copy()
        bad.iloc[10] += 5.0
        bm.fetch_hs300 = lambda: bad
        v, r, d = V.check_l3(eh, local, 10, False)
        check("不符 FAIL", v == "FAIL" and d["mismatch"] == 1, f"{v} {r} {d}")
        def explode():
            raise RuntimeError("source exploded")
        bm.fetch_hs300 = explode
        v, r, d = V.check_l3(eh, local, 10, False)
        check("L3 重抓抛错降级 WARN", v == "WARN" and any("异常" in x for x in r),
              f"{v} {r}")
    finally:
        bm.fetch_hs300 = orig

    print("[4/7] L3 daily 型（换手率分段公式）")
    import workbench.pipeline.rebuild_turnover as rt
    etf = V.BY_KEY["turnover_rate"]
    d_sz = pd.Timestamp("2021-12-30")
    d_sh = pd.Timestamp("2022-01-04")
    loc = pd.Series({d_sz: 100.0 / 1000 * 100 * rt.K_SZ_TO_ALL,
                     d_sh: 1.0 * rt.K_SH_TO_ALL})
    osz, osh = rt.fetch_sz_raw, rt.fetch_sh_rate
    try:
        rt.fetch_sz_raw = lambda ds: {"amt": 100.0, "tot": 1000.0, "flow": 800.0}
        rt.fetch_sh_rate = lambda ds: 1.0
        v, r, d = V.check_l3(etf, loc, 10, False)
        check("分段公式相符 PASS", v == "PASS" and d["compared"] == 2, f"{v} {r} {d}")
        rt.fetch_sz_raw = lambda ds: {"amt": 999.0, "tot": 1000.0, "flow": 800.0}
        v, r, d = V.check_l3(etf, loc, 10, False)
        check("深市段不符 FAIL", v == "FAIL" and d["mismatch"] == 1, f"{v} {r} {d}")
        def explode_day(ds):
            raise RuntimeError("daily source exploded")
        rt.fetch_sz_raw = explode_day
        rt.fetch_sh_rate = explode_day
        v, r, d = V.check_l3(etf, loc, 10, False)
        check("L3 daily 抛错降级 WARN",
              v == "WARN" and any(("异常" in x or "全失败" in x) for x in r), f"{v} {r}")
    finally:
        rt.fetch_sz_raw, rt.fetch_sh_rate = osz, osh

    print("[5/7] manifest 出处登记")
    with tempfile.TemporaryDirectory() as tmp:
        odata, oman = core.DATA, core._MANIFEST
        core.DATA, core._MANIFEST = Path(tmp), Path(tmp) / "_manifest.json"
        try:
            s = core.get_or_fetch("probe_key", lambda: good.copy(), source="test")
            m = json.loads(core._MANIFEST.read_text(encoding="utf-8"))
            check("成功抓取登记出处", "probe_key" in m and m["probe_key"]["source"] == "test"
                  and "commit" in m["probe_key"], str(m)[:120])
            core.get_or_fetch("probe_fail", lambda: (_ for _ in ()).throw(RuntimeError("x")),
                              retries=1)
            m = json.loads(core._MANIFEST.read_text(encoding="utf-8"))
            check("失败不登记", "probe_fail" not in m)
        finally:
            core.DATA, core._MANIFEST = odata, oman

    print("[6/7] 修复器：隔离/闭包/diff/dry-run")
    import workbench.repair as R
    import workbench.entry.start_site as ss
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        odata, oquar, olog = R.DATA, R.QUAR, R.REPAIR_LOG
        R.DATA, R.QUAR, R.REPAIR_LOG = tmp, tmp / "_quarantine", tmp / "_repair_log.json"
        old = pd.DataFrame({"turnover_rate": np.arange(60, dtype=float)}, index=idx)
        old.to_csv(tmp / "mood_turnover_rate.csv")
        calls = {"n": 0, "plan": None}

        def fake_run(plan, deep=False):
            calls["n"] += 1
            calls["plan"] = [s["key"] for s in plan]
            new = old.copy()
            new.iloc[10, 0] += 1.0                 # 1 行变更
            new.loc[pd.Timestamp("2020-04-01")] = 99.0   # 1 行新增
            new.to_csv(tmp / "mood_turnover_rate.csv")
            return True

        def fake_verify(keys=None, sample=0, no_network=False, per_stock=0, **kw):
            verify_calls.append(dict(kw, sample=sample, per_stock=per_stock))
            verdict = "PASS" if keys else "FAIL"   # 带 keys 的是修复后复检
            return {"entries": {"turnover_rate": {"verdict": verdict, "reasons": ["硬缺口"]}},
                    "per_stock": {}}

        verify_calls, prune_calls = [], []
        oprune = R.prune_quarantine
        R.prune_quarantine = lambda: prune_calls.append(1) or 0
        before_mtime = (tmp / "mood_turnover_rate.csv").stat().st_mtime_ns
        ov, orun = V.run_verify, ss.run_steps
        V.run_verify, ss.run_steps = fake_verify, fake_run
        try:
            out = _repair(dry_run=True, sample=0, per_stock=0)
            check("dry-run 零写入", calls["n"] == 0 and not R.QUAR.exists()
                  and (tmp / "mood_turnover_rate.csv").exists(), str(out)[:100])
            check("dry-run 不 prune", not prune_calls)
            check("dry-run 不执行 L3/不写报告",
                  verify_calls and verify_calls[0].get("sample") == 0
                  and verify_calls[0].get("write") is False, str(verify_calls[:1]))
            check("dry-run 产物 mtime 不变",
                  (tmp / "mood_turnover_rate.csv").stat().st_mtime_ns == before_mtime)
            check("dry-run 闭包含下游", "mood" in out["plan"] and "daily_report" in out["plan"],
                  str(out["plan"]))
            out = _repair(sample=0, per_stock=0)
            check("隔离非删除", R.QUAR.exists() and len(list(R.QUAR.iterdir())) == 1
                  and (tmp / "mood_turnover_rate.csv").exists())
            check("重采走 DAG", calls["n"] == 1 and "turnover" in calls["plan"]
                  and "confirm" in calls["plan"], str(calls["plan"]))
            rec = out["records"][0]
            check("diff 计数正确", rec["diff"].get("added") == 1 and rec["diff"].get("changed") == 1
                  and rec["diff"].get("identical") == 59, str(rec["diff"]))
            check("修复后 PASS", rec["rerun_verdict"] == "PASS" and R.REPAIR_LOG.exists())
        finally:
            V.run_verify, ss.run_steps = ov, orun
            R.prune_quarantine = oprune
            R.DATA, R.QUAR, R.REPAIR_LOG = odata, oquar, olog

    print("[7/7] 探针升级：审计硬缺口判脏")
    with tempfile.TemporaryDirectory() as tmp:
        odata = ss.DATA
        ss.DATA = tmp
        (Path(tmp) / "mood_turnover_audit.json").write_text(
            json.dumps({"hard_gaps": [{"start": "2022-01-04", "end": "2022-02-24", "n": 33}]}),
            encoding="utf-8")
        try:
            step = next(s for s in ss.STEPS if s["key"] == "turnover")
            check("硬缺口计数", ss._audit_hard_gaps(step) == 1)
            ocal, olcd = ss._calendar, ss.last_closed_trade_day
            oprobe = step["probe"]
            ss._calendar = lambda: ["20261126", "20261127"]
            ss.last_closed_trade_day = lambda: "2026-11-27"
            step["probe"] = lambda: "2026-11-27"     # 日期新鲜，但审计有硬缺口
            try:
                plan, rows, _ = ss.build_plan(only=("turnover",), ignore_attempts=True)
                row = next(r for r in rows if r["key"] == "turnover")
                check("日期新鲜仍判脏", row["run"] and any("硬缺口" in x for x in [row["why"]]),
                      str(row))
            finally:
                ss._calendar, ss.last_closed_trade_day = ocal, olcd
                step["probe"] = oprobe
        finally:
            ss.DATA = odata

    print("[8/8] 复审回归：崩溃/出处掩盖/死源保护/缺失补齐/回滚")
    v, r, _ = V.check_l2(dict(key="t", freq="D", start="2020-01-01"), dup, cal, False)
    check("重复日期 L2 不崩溃", v in ("PASS", "WARN"), f"{v} {r}")

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        od, om, orp = V.DATA, V.MANIFEST, V.REPORT
        ocm = core._MANIFEST
        V.DATA, V.MANIFEST, V.REPORT = tmp, tmp / "_manifest.json", tmp / "_verify_report.json"
        core._MANIFEST = tmp / "_manifest.json"
        otd = V.trade_dates
        idx2 = pd.bdate_range("2002-01-04", periods=60)
        V.trade_dates = lambda *a, **k: [d.strftime("%Y%m%d") for d in idx2]
        pd.DataFrame({"date": idx2, "hs300": np.arange(60, dtype=float) + 1000}).to_csv(
            tmp / "mood_hs300.csv", index=False)
        try:
            r1 = V.run_verify(keys=["hs300"], sample=0, no_network=True)
            r2 = V.run_verify(keys=["hs300"], sample=0, no_network=True)
            check("出处未知 WARN 不被掩盖",
                  r1["entries"]["hs300"]["verdict"] == "WARN"
                  and r2["entries"]["hs300"]["verdict"] == "WARN"
                  and not (tmp / "_manifest.json").exists(),
                  str(r2["entries"]["hs300"]["reasons"]))
        finally:
            V.DATA, V.MANIFEST, V.REPORT, V.trade_dates = od, om, orp, otd
            core._MANIFEST = ocm

    import workbench.pipeline.build_fear_greed as fg
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        odata, oquar, olog = R.DATA, R.QUAR, R.REPAIR_LOG
        R.DATA, R.QUAR, R.REPAIR_LOG = tmp, tmp / "_quarantine", tmp / "_repair_log.json"
        old = pd.DataFrame({"turnover_rate": np.arange(60, dtype=float)}, index=idx)
        ov, orun = V.run_verify, ss.run_steps
        opro = fg.qvix_source_ok
        calls = {"n": 0}

        def spy(plan, deep=False):
            calls["n"] += 1
            return True

        ss.run_steps = spy
        try:
            (tmp / "mood_qvix.csv").write_text("date,qvix_300etf\n2020-01-01,20\n", encoding="utf-8")
            V.run_verify = lambda **k: {"entries": {"qvix": {"verdict": "FAIL", "reasons": ["硬缺口"]}},
                                        "per_stock": {}}
            fg.qvix_source_ok = lambda: False
            out = _repair(sample=0, per_stock=0)
            check("死源不可达不隔离", out["skipped_dead"] == ["qvix"] and not R.QUAR.exists()
                  and (tmp / "mood_qvix.csv").exists() and calls["n"] == 0, str(out)[:120])

            V.run_verify = lambda **k: {"entries": {"hs300": {"verdict": "FAIL", "reasons": ["文件缺失"]}},
                                        "per_stock": {}}
            out = _repair(sample=0, per_stock=0)
            check("缺失产物标脏重采", "mood" in out["plan"] and "daily_report" in out["plan"]
                  and not R.QUAR.exists() and calls["n"] == 1, str(out["plan"]))

            old.to_csv(tmp / "mood_turnover_rate.csv")
            V.run_verify = lambda **k: {"entries": {"turnover_rate": {"verdict": "FAIL", "reasons": ["硬缺口"]}},
                                        "per_stock": {}}
            out = _repair(sample=0, per_stock=0)   # spy 不重建文件 → 应回滚
            rec = out["records"][0]
            back = pd.read_csv(tmp / "mood_turnover_rate.csv")
            check("重采未产出回滚隔离件", rec["rerun_verdict"] == "RESTORED"
                  and len(back) == 60 and not list(R.QUAR.iterdir()), str(rec)[:120])
        finally:
            V.run_verify, ss.run_steps, fg.qvix_source_ok = ov, orun, opro
            R.DATA, R.QUAR, R.REPAIR_LOG = odata, oquar, olog

    print("[9/9] L3 覆盖补全：pcr/below_net + 步骤补章")
    oak = bm.ak.option_daily_stats_sse
    try:
        bm.ak.option_daily_stats_sse = lambda date: pd.DataFrame(
            {"未平仓认购合约数": [100, 200], "未平仓认沽合约数": [50, 50]})
        check("pcr_day 公式", abs(bm.pcr_day("20260101") - 100 / 300) < 1e-12)
        bm.ak.option_daily_stats_sse = lambda date: pd.DataFrame(
            {"未平仓认购合约数": [0], "未平仓认沽合约数": [5]})
        check("pcr_day 无效 None", bm.pcr_day("20260101") is None)
    finally:
        bm.ak.option_daily_stats_sse = oak

    import workbench.pipeline.build_below_net as bn
    eb = V.BY_KEY["below_net"]
    locb = pd.Series(np.arange(60, dtype=float) / 10 + 1, index=idx, name="below_net_ratio")
    obf = bn.fetch
    try:
        bn.fetch = lambda: pd.DataFrame({"date": idx, "below_net_ratio": locb.values})
        v, r, d = V.check_l3(eb, locb, 10, False)
        check("below_net full 相符 PASS", v == "PASS" and d["mismatch"] == 0, f"{v} {r}")
        badb = locb.copy()
        badb.iloc[5] += 1.0
        bn.fetch = lambda: pd.DataFrame({"date": idx, "below_net_ratio": badb.values})
        v, r, d = V.check_l3(eb, locb, 10, False)
        check("below_net 不符 FAIL", v == "FAIL" and d["mismatch"] == 1, f"{v} {r}")
    finally:
        bn.fetch = obf

    with tempfile.TemporaryDirectory() as tmp:
        odata, oman = ss.DATA, core._MANIFEST
        ss.DATA, core._MANIFEST = Path(tmp), Path(tmp) / "_manifest.json"
        (Path(tmp) / "mood_breadth.csv").write_text(
            "date,pct_above_ma200\n2020-01-01,50\n", encoding="utf-8")
        try:
            ss._stamp_step_outputs(dict(key="breadth", module="workbench.pipeline.build_breadth"))
            m = json.loads(core._MANIFEST.read_text(encoding="utf-8"))
            check("步骤补章派生序列",
                  m.get("breadth", {}).get("collector") == "workbench.pipeline.build_breadth.main",
                  str(m)[:100])
            core.stamp_manifest("breadth", source="x", collector="real.fetcher")
            ss._stamp_step_outputs(dict(key="breadth", module="workbench.pipeline.build_breadth"))
            m = json.loads(core._MANIFEST.read_text(encoding="utf-8"))
            check("补章不覆盖精确登记", m["breadth"]["collector"] == "real.fetcher")
        finally:
            ss.DATA, core._MANIFEST = odata, oman

    print("[10/10] 期权源索引 daily L3 分派（零网络 mock）")
    import workbench.option_core as oc
    ec = V.BY_KEY["option_src_czce"]
    locc = pd.Series(3.0, index=idx, name="n_records")
    ocz, osse = oc._czce_daily, oc.sse_raw
    try:
        oc._czce_daily = lambda ds: [1, 2, 3]
        v, r, d = V.check_l3(ec, locc, 100, False)
        check("czce 缓存命中相符 WARN 披露", v == "WARN" and d["mismatch"] == 0
              and any("源缓存" in x for x in r), f"{v} {r} {d}")
        oc._czce_daily = lambda ds: [1, 2, 3, 4]
        v, r, d = V.check_l3(ec, locc, 100, False)
        check("czce 计数不符 FAIL", v == "FAIL" and d["mismatch"] == len(idx), f"{v} {r} {d}")
        seen = {}

        def forced(ds, force=False):
            seen["force"] = force
            return [1, 2, 3]

        oc._czce_daily = forced
        v, r, d = V.check_l3(ec, locc, 100, False)
        check("force 签名自适应真重抓 PASS", v == "PASS" and seen.get("force") is True,
              f"{v} {r} {seen}")

        def part(ds):
            if ds == idx[0].strftime("%Y-%m-%d"):
                raise RuntimeError("源故障")
            return [1, 2, 3]

        oc._czce_daily = part
        v, r, d = V.check_l3(ec, locc, 100, False)
        check("单日失败跳过其余照比", d["compared"] == len(idx) - 1, f"{v} {r} {d}")
        oc.sse_raw = lambda ds: [1, 2, 3]
        v, r, d = V.check_l3(V.BY_KEY["option_src_sse"], locc, 100, False)
        check("sse 走 sse_raw 计数口径", d["mismatch"] == 0, f"{v} {r} {d}")
        v, r, d = V.check_l3(V.BY_KEY["option_src_dce"], locc, 100, False)
        check("dce 无历史源 WARN 跳过", v == "WARN" and any("无历史源" in x for x in r),
              f"{v} {r}")
    finally:
        oc._czce_daily, oc.sse_raw = ocz, osse

    print("[11/11] 窗口保留期断言 + L3 bad_days + repair 逐日源缓存隔离")
    erw = dict(key="t", freq="D", start="2020-01-01", retain_window=30)
    v, r, _ = V.check_l2(erw, s, cal, False)
    check("超保留期 WARN", v == "WARN" and any("保留期" in x for x in r), f"{v} {r}")
    v, r, _ = V.check_l2(dict(erw, retain_window=120), s, cal, False)
    check("窗口内不误报", v == "PASS", f"{v} {r}")

    locbad = pd.Series(3.0, index=idx, name="n_records")
    locbad.iloc[7] = 9.0
    ocz2 = oc._czce_daily
    try:
        oc._czce_daily = lambda ds: [1, 2, 3]
        v, r, d = V.check_l3(ec, locbad, 100, False)
        check("bad_days 定位不符日", v == "FAIL"
              and d.get("bad_days") == [idx[7].strftime("%Y-%m-%d")], f"{v} {r} {d}")
    finally:
        oc._czce_daily = ocz2

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        odata, oquar, olog = R.DATA, R.QUAR, R.REPAIR_LOG
        R.DATA, R.QUAR, R.REPAIR_LOG = tmp, tmp / "_quarantine", tmp / "_repair_log.json"
        idxfile = tmp / "option_chain/index_src_czce.csv"
        dayrel = f"option_chain/cache/czce/{idx[7].strftime('%Y%m%d')}.json"
        dayp = tmp / dayrel
        oldi = pd.DataFrame({"n_records": np.arange(60, dtype=float)}, index=idx)
        badds = idx[7].strftime("%Y-%m-%d")

        def reset():
            idxfile.parent.mkdir(parents=True, exist_ok=True)
            oldi.to_csv(idxfile)
            dayp.parent.mkdir(parents=True, exist_ok=True)
            dayp.write_text('[{"a":1}]', encoding="utf-8")
            if R.QUAR.exists():
                for p in R.QUAR.iterdir():
                    p.unlink()

        def fake_verify(keys=None, sample=0, no_network=False, per_stock=0, **kw):
            if keys:
                return {"entries": {"option_src_czce": {"verdict": rerun[0], "reasons": []}},
                        "per_stock": {}}
            return {"entries": {"option_src_czce": {
                        "verdict": "FAIL", "reasons": ["L3 计数不符"],
                        "l3": {"bad_days": [badds]}}},
                    "per_stock": {}}

        rerun = ["PASS"]
        calls = {"n": 0}

        def heal(plan, deep=False):
            calls["n"] += 1
            oldi.to_csv(idxfile)
            return True

        def noop(plan, deep=False):
            calls["n"] += 1
            return True

        ov, orun = V.run_verify, ss.run_steps
        V.run_verify = fake_verify
        try:
            reset()
            ss.run_steps = heal
            out = _repair(dry_run=True, sample=0, per_stock=0)
            check("dry-run 计划含逐日源缓存", out["day_targets"] == [dayrel]
                  and not R.QUAR.exists() and dayp.exists(), str(out)[:150])
            out = _repair(sample=0, per_stock=0)
            rec = out["records"][0]
            dq = (rec.get("day_quarantine") or [{}])[0]
            check("不符日源缓存隔离", not dayp.exists() and dq.get("orig") == dayrel, str(rec)[:150])
            check("隔离别名含交易所路径", dq.get("q", "").startswith(
                f"option_chain_cache_czce_{idx[7].strftime('%Y%m%d')}.json."), str(dq))
            check("只隔离不符日不整目录", len(list(R.QUAR.iterdir())) == 2
                  and "option_chain" in out["plan"], str(out["plan"]))
            check("重采治愈 PASS", rec["rerun_verdict"] == "PASS" and idxfile.exists()
                  and calls["n"] == 1, str(rec)[:150])

            reset()
            rerun[0] = "FAIL"
            out = _repair(sample=0, per_stock=0)
            rec = out["records"][0]
            check("未治愈回滚索引+源缓存", rec["rerun_verdict"] == "RESTORED"
                  and dayp.exists() and dayp.read_text(encoding="utf-8") == '[{"a":1}]'
                  and len(pd.read_csv(idxfile)) == 60 and not list(R.QUAR.iterdir()),
                  str(rec)[:150])

            reset()
            ss.run_steps = noop
            out = _repair(sample=0, per_stock=0)
            rec = out["records"][0]
            check("重采未产出也回滚源缓存", rec["rerun_verdict"] == "RESTORED"
                  and dayp.exists() and idxfile.exists() and not list(R.QUAR.iterdir()),
                  str(rec)[:150])
        finally:
            V.run_verify, ss.run_steps = ov, orun
            R.DATA, R.QUAR, R.REPAIR_LOG = odata, oquar, olog

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
