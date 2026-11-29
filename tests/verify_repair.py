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

        def fake_verify(keys=None, sample=0, no_network=False, per_stock=0):
            verdict = "PASS" if keys else "FAIL"   # 带 keys 的是修复后复检
            return {"entries": {"turnover_rate": {"verdict": verdict, "reasons": ["硬缺口"]}},
                    "per_stock": {}}

        ov, orun = V.run_verify, ss.run_steps
        V.run_verify, ss.run_steps = fake_verify, fake_run
        try:
            out = R.run_repair(dry_run=True, sample=0, per_stock=0)
            check("dry-run 零写入", calls["n"] == 0 and not R.QUAR.exists()
                  and (tmp / "mood_turnover_rate.csv").exists(), str(out)[:100])
            check("dry-run 闭包含下游", "mood" in out["plan"] and "daily_report" in out["plan"],
                  str(out["plan"]))
            out = R.run_repair(sample=0, per_stock=0)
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

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())