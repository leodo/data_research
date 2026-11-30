# -*- coding: utf-8 -*-
"""W1a 数据真相专项：日期、审计、最小指标数、缓存合并。

运行：python -m tests.truth_check
"""
from __future__ import annotations

import json
from datetime import date, timedelta

import pandas as pd

from tests._harness import Suite, patched, temp_dir


def weekdays(start: date, end: date) -> list[str]:
    out, d = [], start
    while d <= end:
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
        d += timedelta(days=1)
    return out


def main() -> int:
    s = Suite("truth check")

    s.section("1/4 F01 数据末日")
    from workbench.pipeline import build_mood as bm

    panels = {"rp": {"history": [{"date": "2026-11-27", "value": 1.0}]}}
    s.check("面板末日", bm.last_data_date(panels, {}, {}, None, []) == "2026-11-27")
    s.check("共振板更晚取更晚",
            bm.last_data_date(panels, {}, {}, {"data_date": "2026-11-28"}, []) == "2026-11-28")
    s.check("沪深300参与取最大",
            bm.last_data_date(panels, {}, {}, None, [["2026-11-26", 1.0]]) == "2026-11-27")
    s.check("空输入回退时钟", _fallback_date(bm) == "2026-11-27")

    s.section("2/4 F07 日期覆盖审计")
    from workbench import core

    cal = weekdays(date(2026, 11, 2), date(2026, 11, 30))
    dates = [d for d in cal if d not in ("20261110", "20261111", "20261112")]
    rep = core.audit_presence(dates, cal, label="t")
    s.check("短缺口登记", rep["interpolated"] == ["2026-11-10", "2026-11-11", "2026-11-12"],
            str(rep["interpolated"]))
    s.check("无硬缺口", not rep["hard_gaps"], str(rep["hard_gaps"]))
    rep2 = core.audit_presence(dates[:5] + dates[15:], cal, label="t")
    s.check("长缺口判硬", bool(rep2["hard_gaps"]), str(rep2["hard_gaps"]))
    rep3 = core.audit_presence(dates[:-1], cal, label="t")
    s.check("尾部缺口判硬", any(g.get("tail") for g in rep3["hard_gaps"]),
            str(rep3["hard_gaps"]))

    s.section("3/4 F07 breadth 审计落盘")
    from workbench.pipeline import build_breadth as bb

    with temp_dir("wb_audit_") as tmp:
        with patched(bb, DATA=tmp):
            out = pd.DataFrame({"date": ["2026-11-02", "2026-11-03"],
                                "pct_above_ma200": [50.0, 51.0]})
            bb._write_audit(out, cal)
        ap = tmp / "mood_breadth_audit.json"
        s.check("审计文件存在", ap.exists())
        audit = json.loads(ap.read_text(encoding="utf-8"))
        s.check("mode=presence-only", audit.get("mode") == "presence-only")
        s.check("登记丢日", "20261104" in audit.get("dropped_min_stocks", []),
                str(audit.get("dropped_min_stocks", [])[:5]))

    s.section("4/6 F08 最小面板数")
    s.check("4 个面板通过", bm.ensure_min_panels({str(i): {} for i in range(4)}) is None)
    s.check("3 个面板拒绝", _raises(lambda: bm.ensure_min_panels({str(i): {} for i in range(3)})))

    s.section("5/6 F09 可转债长历史保留")
    from workbench.pipeline import build_cb as bcb

    with temp_dir("wb_cb_") as tmp:
        prev = {"history": {"long": [[1, 2], [3, 4]]}, "long_meta": {"start": "2017-01-01"}}
        (tmp / "cb_data.json").write_text(json.dumps(prev), encoding="utf-8")
        with patched(bcb, DATA=tmp):
            degraded: list[str] = []
            rows, meta = bcb.fallback_long(degraded)
        s.check("沿用上一版 long", rows == [[1, 2], [3, 4]])
        s.check("沿用 long_meta", meta.get("start") == "2017-01-01")
        s.check("degraded 标记", "长历史" in degraded)

    s.section("6/7 F10 zz2000 缓存 TTL")
    import os
    import time
    from types import SimpleNamespace

    from workbench.pipeline import build_fear_greed as fg

    with temp_dir("wb_zz_") as tmp:
        cache = tmp / "zz2000_index_cache.csv"
        pd.Series([1.0, 2.0, 3.0], name="close", index=[
            "2026-11-24", "2026-11-25", "2026-11-26"]).to_csv(cache)
        stale = time.time() - 2 * 86400
        os.utime(cache, (stale, stale))
        fake = SimpleNamespace(index_zh_hist_em=lambda **kw: pd.DataFrame({
            "日期": ["2026-11-26", "2026-11-27"], "收盘": [3.0, 4.0]}))
        with patched(fg, DATA=tmp, ak=fake):
            s1 = fg.fetch_zz2000_index()
        s.check("过期缓存被合并", len(s1) == 4 and s1.index[-1] == "2026-11-27", str(s1.tail(2)))
        s.check("缓存已更新", len(pd.read_csv(cache)) == 4)

        os.utime(cache, (stale, stale))

        def boom(**kw):
            raise RuntimeError("源不可达")

        with patched(fg, DATA=tmp, ak=SimpleNamespace(index_zh_hist_em=boom)):
            s2 = fg.fetch_zz2000_index()
        s.check("源失败用旧缓存而非 ETF", len(s2) == 4 and s2.index[-1] == "2026-11-27",
                str(s2.tail(2)))

    s.section("7/7 F11 get_or_fetch 只增不减")
    from workbench import core

    with temp_dir("wb_get_") as tmp:
        p = tmp / "mood_k.csv"
        old = pd.Series(range(100), index=pd.bdate_range("2026-01-01", periods=100),
                        name="v")
        old.to_csv(p)
        last30 = old.iloc[-30:].copy()
        last30.iloc[-1] = -1.0
        with patched(core, DATA=tmp, FORCE_REFRESH=True,
                     _MANIFEST=tmp / "_manifest.json", _commit_cache="x"):
            out = core.get_or_fetch("k", lambda: last30, retries=1, source="test")
        s.check("旧历史不丢", len(out) == 100 and out.iloc[0] == 0, f"{len(out)}")
        s.check("同日新值覆盖", out.iloc[-1] == -1.0, str(out.iloc[-1]))
        s.check("缓存落盘 100 行", len(pd.read_csv(p)) == 100)
    s.section("8/8 F03 派生序列补章")
    from workbench import core as core2
    from workbench.entry import start_site as ss

    with temp_dir("wb_stamp_") as tmp:
        (tmp / "mood_breadth.csv").write_text("date,x\n2026-11-27,1\n", encoding="utf-8")
        with patched(ss, DATA=str(tmp)), \
                patched(core2, _MANIFEST=tmp / "_manifest.json", _commit_cache="x"):
            ss._stamp_step_outputs({"key": "breadth",
                                    "module": "workbench.pipeline.build_breadth"})
        m = json.loads((tmp / "_manifest.json").read_text(encoding="utf-8"))
        s.check("派生序列补章成功", "breadth" in m, str(list(m))[:120])
        s.check("collector 指向步骤",
                m.get("breadth", {}).get("collector", "").startswith("workbench.pipeline"),
                str(m.get("breadth", {}).get("collector")))
    return s.finish()


def _fallback_date(bm) -> str:
    from workbench import clock as clock_mod
    from workbench.clock import Clock

    fake = Clock(("20261126", "20261127"))
    with patched(clock_mod, clock=lambda: fake):
        return bm.last_data_date({}, {}, {}, None, [])


def _raises(fn) -> bool:
    try:
        fn()
        return False
    except Exception:
        return True


if __name__ == "__main__":
    raise SystemExit(main())
