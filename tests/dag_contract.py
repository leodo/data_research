# -*- coding: utf-8 -*-
"""R1-05 DAG/日历契约：option_chain 依赖 mood、trade_dates 节流+原子+调用时日期。

运行：python -m tests.dag_contract
"""
from __future__ import annotations

import json

import pandas as pd
import akshare as ak

from tests._harness import Suite, patched, temp_dir
from workbench import core, verify
from workbench.entry import start_site


def _fake_cal():
    return pd.DataFrame({"trade_date": pd.to_datetime(
        ["2024-01-02", "2024-01-03", "2024-01-04"])})


def main() -> int:
    s = Suite("dag contract")

    s.section("1/4 option_chain 依赖 mood/own_iv")
    steps = {x.key: x for x in start_site.STEPS}
    dep = tuple(getattr(steps["option_chain"], "depends", ()))
    s.check("option_chain 依赖 mood", "mood" in dep, str(dep))
    s.check("option_chain 依赖 own_iv", "own_iv" in dep, str(dep))
    s.check("依赖键都存在", all(k in steps for k in dep), str(dep))

    s.section("1b/4 cn_stress 依赖/探针/审计")
    cs = steps["cn_stress"]
    dep = tuple(getattr(cs, "depends", ()))
    s.check("cn_stress 依赖 mood", "mood" in dep, str(dep))
    s.check("cn_stress 依赖 confirm", "confirm" in dep, str(dep))
    s.check("cn_stress 依赖 own_iv", "own_iv" in dep, str(dep))
    s.check("cn_stress 依赖 margin/breadth/below_net",
            {"margin", "breadth", "below_net"} <= set(dep), str(dep))
    s.check("cn_stress 审计文件已登记", getattr(cs, "audit", None) == "cn_stress_audit.json",
            str(getattr(cs, "audit", None)))
    import importlib
    mod = importlib.import_module(cs["module"])
    s.check("cn_stress 模块可导入", bool(mod))
    s.check("cn_stress 探针可调用", callable(cs["probe"]))

    s.section("2/4 trade_dates 节流/真实 stamp/调用时日期")
    with temp_dir("wb_dag_") as tmp:
        cal = tmp / "_trade_calendar.csv"
        man = tmp / "_manifest.json"
        calls = {"throttle": 0}

        with patched(core, _CAL_CACHE=cal, _MANIFEST=man, FORCE_REFRESH=False,
                     throttle=lambda: calls.__setitem__("throttle", calls["throttle"] + 1),
                     today_tag=lambda: "20240103"):
            with patched(ak, calendar_trade_date_hist_sina=_fake_cal):
                out = core.trade_dates("20240101")
        recorded = json.loads(man.read_text(encoding="utf-8")) if man.exists() else {}
        s.check("节流一次", calls["throttle"] == 1, str(calls))
        s.check("默认 end 用调用时日期", out == ["20240102", "20240103"], str(out))
        s.check("缓存原子落盘", cal.exists() and not list(tmp.glob("*.tmp.*")))
        s.check("真实 stamp 写入 _trade_calendar", "_trade_calendar" in recorded,
                str(list(recorded)[-3:]))
        s.check("_trade_calendar 在显式豁免", "_trade_calendar" in verify.MANIFEST_EXEMPT)
        if "_trade_calendar" in recorded:
            rec = recorded["_trade_calendar"]
            s.check("stamp 字段完整",
                    rec.get("source") and rec.get("collector") and rec.get("start") == "20240102",
                    str(rec))

        s.section("3/4 写失败/抓取失败不破坏旧缓存")
        old = cal.read_bytes()

        def boom(path, text):
            raise OSError("replace down")
        with patched(core, _CAL_CACHE=cal, _MANIFEST=man, FORCE_REFRESH=True,
                     atomic_write_text=boom, today_tag=lambda: "20240103"):
            with patched(ak, calendar_trade_date_hist_sina=_fake_cal):
                out2 = core.trade_dates("20240101")
        s.check("写失败仍用旧缓存", out2 == ["20240102", "20240103"], str(out2))
        s.check("写失败旧字节不变", cal.read_bytes() == old)

        with patched(core, _CAL_CACHE=cal, _MANIFEST=man, FORCE_REFRESH=True,
                     today_tag=lambda: "20240103"):
            with patched(ak, calendar_trade_date_hist_sina=_raise):
                out3 = core.trade_dates("20240101")
        s.check("抓取失败降级旧缓存", out3 == ["20240102", "20240103"], str(out3))

        with temp_dir("wb_dag_empty_") as tmp2:
            with patched(core, _CAL_CACHE=tmp2 / "none.csv", _MANIFEST=tmp2 / "m.json",
                         FORCE_REFRESH=True, today_tag=lambda: "20240103"):
                with patched(ak, calendar_trade_date_hist_sina=_raise):
                    raised = False
                    try:
                        core.trade_dates("20240101")
                    except Exception:
                        raised = True
            s.check("无缓存且抓取失败抛出", raised)

    s.section("4/4 start_site._calendar 跨日刷新")
    import datetime as _dt
    with patched(start_site, _CAL=["20240102"], _CAL_DAY=_dt.date.today().isoformat()):
        with patched(core, trade_dates=_raise):
            s.check("同日复用缓存", start_site._calendar() == ["20240102"])
    with patched(start_site, _CAL=["20240102"], _CAL_DAY="2000-01-01"):
        with patched(core, trade_dates=lambda start: ["20240103"]):
            got = start_site._calendar()
        s.check("跨日刷新", got == ["20240103"], str(got))
        s.check("刷新后记录新日期", start_site._CAL_DAY == _dt.date.today().isoformat(),
                str(start_site._CAL_DAY))
    return s.finish()


def _raise():
    raise RuntimeError("calendar source dead")


if __name__ == "__main__":
    raise SystemExit(main())
