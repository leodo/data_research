# -*- coding: utf-8 -*-
"""内核原语测试：retry / atomic_write / write_json_js。

运行：python -m tests.core_check
"""
from __future__ import annotations

import json
import os
import time

import pandas as pd

from tests._harness import Suite, patched, temp_dir
from workbench import core


def main() -> int:
    s = Suite("core check")

    s.section("1/7 retry")
    calls = {"n": 0, "retries": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("boom")
        return "ok"

    out = core.retry(flaky, attempts=3, base=0, on_retry=lambda i, e: calls.__setitem__(
        "retries", calls["retries"] + 1))
    s.check("第 3 次成功", out == "ok" and calls["n"] == 3)
    s.check("on_retry 次数", calls["retries"] == 2, str(calls["retries"]))
    s.check("耗尽后抛出", _raises(lambda: core.retry(_boom, attempts=2, base=0)))
    s.check("attempts<1 至少一次", _raises(lambda: core.retry(_boom, attempts=0, base=0)))

    s.section("2/7 atomic_write_text")
    with temp_dir("wb_core_") as tmp:
        p = tmp / "x.json"
        core.atomic_write_text(p, '{"a":1}')
        s.check("写入成功", p.read_text(encoding="utf-8") == '{"a":1}')
        core.atomic_write_text(p, '{"a":2}')
        s.check("覆盖成功", json.loads(p.read_text(encoding="utf-8"))["a"] == 2)
        s.check("无 tmp 残留", not list(tmp.glob("*.tmp.*")))

    s.section("3/7 write_json_js")
    with temp_dir("wb_core_") as tmp:
        core.write_json_js("demo", {"b": 2, "a": 1}, "DEMO", data_dir=tmp)
        js = (tmp / "demo.json").read_text(encoding="utf-8")
        jj = (tmp / "demo.js").read_text(encoding="utf-8")
        s.check("js 是 window 包装", jj == "window.DEMO=" + js + ";", jj[:40])
        s.check("sort 无关但内容合法", json.loads(js) == {"a": 1, "b": 2})
        s.check("NaN 拒绝", _raises(lambda: core.write_json_js(
            "bad", {"x": float("nan")}, "BAD", data_dir=tmp)))

    s.section("4/7 序列读写兼容两种布局")

    with temp_dir("wb_core_") as tmp:
        s1 = pd.Series([1.0, 2.0], index=pd.to_datetime(["2026-11-27", "2026-11-30"]),
                       name="turnover_rate")
        idx = tmp / "index.csv"
        s1.to_csv(idx)
        s.check("索引格式可读", list(core.read_series(idx, "turnover_rate")) == [1.0, 2.0])
        out = tmp / "date.csv"
        core.write_series(out, s1, value_col="turnover_rate")
        head = out.read_text(encoding="utf-8").splitlines()[0]
        s.check("写出 date 列", head == "date,turnover_rate", head)
        s.check("date 格式可读", list(core.read_series(out, "turnover_rate")) == [1.0, 2.0])

    s.section("5/6 force_refresh 动态判断")
    from unittest.mock import patch


    with patched(core, FORCE_REFRESH=None), patch.dict(os.environ, {"WORKBENCH_FORCE_REFRESH": "1"}):
        s.check("env 1 为真", core.force_refresh() is True)
    with patched(core, FORCE_REFRESH=None), patch.dict(os.environ, {"WORKBENCH_FORCE_REFRESH": "0"}):
        s.check("env 0 为假", core.force_refresh() is False)
    with patched(core, FORCE_REFRESH=True):
        s.check("测试覆盖优先", core.force_refresh() is True)

    s.section("6/7 坏缓存：merge/get_or_fetch 不覆盖")

    with temp_dir("wb_core_") as tmp:
        p = tmp / "mood_bad.csv"
        p.write_bytes(b"")
        fresh = pd.Series([1.0], index=pd.to_datetime(["2026-11-30"]), name="bad")
        raised = False
        try:
            core.merge_series(p, fresh)
        except core.CacheCorrupt:
            raised = True
        s.check("merge_series 抛 CacheCorrupt", raised)
        before = p.read_bytes()
        calls = {"n": 0}

        def fetcher():
            calls["n"] += 1
            return fresh

        with patched(core, DATA=tmp):
            out = core.get_or_fetch("bad", fetcher, merge=True)
        s.check("get_or_fetch 返回 None", out is None, str(out))
        s.check("坏缓存未被覆盖", p.read_bytes() == before)
        s.check("坏缓存不触发 fetch", calls["n"] == 0, str(calls["n"]))

    s.section("7/7 os.replace 故障：旧文件可服务")
    with temp_dir("wb_core_") as tmp:
        p = tmp / "page.js"
        p.write_text("window.X=old;", encoding="utf-8")

        def boom(src, dst):
            raise OSError("simulated replace failure")
        with patched(core.os, replace=boom):
            raised = False
            try:
                core.atomic_write_text(p, "window.X=new;")
            except OSError:
                raised = True
        s.check("replace 失败抛出", raised)
        s.check("旧版本仍可读", p.read_text(encoding="utf-8") == "window.X=old;")
        s.check("失败无 tmp 残留", not list(tmp.glob("*.tmp.*")))

    s.section("8/8 get_or_fetch 日期门控")
    with temp_dir("wb_gof_") as tmp:
        with patched(core, DATA=tmp, stamp_manifest=lambda *a, **k: None,
                     force_refresh=lambda: False, log=lambda *a, **k: None):
            def write(key, dates, hours_ago=2.0):
                p = core.cache_path(key)
                core.write_series(p, pd.Series(range(len(dates)), index=pd.to_datetime(dates)),
                                  value_col=key)
                t = time.time() - hours_ago * 3600
                os.utime(p, (t, t))
                return p

            calls = {"n": 0}

            def fetch():
                calls["n"] += 1
                return pd.Series([9.0], index=pd.to_datetime(["2026-12-04"]))

            # 1) 新鲜 + 数据已覆盖应有日期 → 不抓
            write("demo", ["2026-12-02", "2026-12-03"], 2)
            out = core.get_or_fetch("demo", fetch, expected="2026-12-03")
            s.check("已覆盖不重抓", calls["n"] == 0 and
                    out.index.max() == pd.Timestamp("2026-12-03"), f"calls={calls['n']}")

            # 2) 数据落后但未到重抓间隔 → 不抓
            core.get_or_fetch("demo", fetch, expected="2026-12-04", retry_hours=3)
            s.check("落后但冷却中不重抓", calls["n"] == 0, str(calls["n"]))

            # 3) 数据落后且到间隔 → 重抓并合并历史
            p = core.cache_path("demo")
            t = time.time() - 5 * 3600
            os.utime(p, (t, t))
            out = core.get_or_fetch("demo", fetch, expected="2026-12-04", retry_hours=1)
            s.check("落后且到间隔重抓", calls["n"] == 1 and
                    out.index.max() == pd.Timestamp("2026-12-04") and len(out) == 3,
                    f"calls={calls['n']} last={out.index.max()} n={len(out)}")

            # 4) expected=None → 老行为，不因日期重抓
            calls["n"] = 0
            write("demo2", ["2026-12-03"], 2)
            out2 = core.get_or_fetch("demo2", fetch, retry_hours=0)
            s.check("expected=None 保持旧行为", calls["n"] == 0 and
                    out2.index.max() == pd.Timestamp("2026-12-03"), str(calls["n"]))

            # 5) 抓取失败 → 旧缓存降级，不抛
            calls["n"] = 0

            def fail():
                calls["n"] += 1
                raise RuntimeError("upstream down")

            write("demo3", ["2026-12-03"], 5)
            out3 = core.get_or_fetch("demo3", fail, expected="2026-12-04", retries=2)
            s.check("失败降级用旧缓存", out3 is not None and
                    out3.index.max() == pd.Timestamp("2026-12-03") and calls["n"] == 2,
                    f"calls={calls['n']}")

            # 6) callable expected 生效
            calls["n"] = 0
            write("demo4", ["2026-12-03"], 5)
            out4 = core.get_or_fetch("demo4", fetch, expected=lambda: "2026-12-04", retry_hours=1)
            s.check("callable expected 生效", calls["n"] == 1 and
                    out4.index.max() == pd.Timestamp("2026-12-04"), str(calls["n"]))

            # 7) force_refresh 优先于日期门控
            calls["n"] = 0
            with patched(core, force_refresh=lambda: True):
                core.get_or_fetch("demo", fetch, expected="2026-12-04")
            s.check("force_refresh 优先", calls["n"] == 1, str(calls["n"]))

        # 8) 环境开关可整体关闭日期门控
        os.environ["WORKBENCH_NO_DATE_REFRESH"] = "1"
        try:
            with patched(core, DATA=tmp, stamp_manifest=lambda *a, **k: None,
                         force_refresh=lambda: False, log=lambda *a, **k: None):
                calls["n"] = 0
                core.write_series(core.cache_path("demo5"),
                                  pd.Series([1.0], index=pd.to_datetime(["2026-12-03"])),
                                  value_col="demo5")
                core.get_or_fetch("demo5", fetch, expected="2026-12-04", retry_hours=0)
                s.check("WORKBENCH_NO_DATE_REFRESH 可关闭", calls["n"] == 0, str(calls["n"]))
        finally:
            os.environ.pop("WORKBENCH_NO_DATE_REFRESH", None)

    s.section("9/10 guarded_write_frame")
    # guarded_write_frame：B 类整表写盘（覆盖度守卫 + 只增不减 + 原子写）
    with temp_dir("wb_guard_") as tmp:
        p = tmp / "demo.csv"
        old = pd.DataFrame({"v": [1.0, 2.0, 3.0]},
                           index=pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03"]))
        old.index.name = "date"
        out = core.guarded_write_frame(p, old, label="demo")
        s.check("首次写入返回表", out is not None and len(out) == 3)
        s.check("写出 date 首列", p.read_text(encoding="utf-8").splitlines()[0] == "date,v")
        # 末日倒退 → 保留旧缓存
        back = pd.DataFrame({"v": [9.0]}, index=pd.to_datetime(["2026-01-02"]))
        s.check("末日倒退保留旧缓存", core.guarded_write_frame(p, back, label="demo") is None
                and len(pd.read_csv(p, index_col=0, parse_dates=True)) == 3)
        # 中间缺日补齐 + 同日覆盖
        new = pd.DataFrame({"v": [10.0, 4.0]},
                           index=pd.to_datetime(["2026-01-02", "2026-01-04"]))
        out2 = core.guarded_write_frame(p, new, label="demo")
        got = pd.read_csv(p, index_col=0, parse_dates=True)
        s.check("只增不减合并", len(got) == 4 and got.iloc[1]["v"] == 10.0
                and got.iloc[2]["v"] == 3.0, str(got))
        s.check("空表不写", core.guarded_write_frame(p, old.iloc[0:0], label="demo") is None
                and len(pd.read_csv(p, index_col=0, parse_dates=True)) == 4)
        s.check("无 tmp 残留", not list(tmp.glob("*.tmp.*")))
        # 旧缓存读失败 → 拒绝覆盖，返回 None 且原文件不动
        bad = tmp / "bad.csv"
        bad.write_text("date,v\n2026-13-45,1.0\n", encoding="utf-8")
        s.check("读失败拒绝覆盖", core.guarded_write_frame(bad, old, label="demo") is None
                and bad.read_text(encoding="utf-8") == "date,v\n2026-13-45,1.0\n")

    s.section("10/10 控制台时间戳")
    import io
    import re
    from workbench import logstamp

    buf = io.StringIO()
    st = logstamp.stamp_stream(buf)
    st.write("第一行\n第二行\n")
    text = buf.getvalue()
    s.check("普通行逐行加戳",
            len(re.findall(r"^\[\d{2}-\d{2} \d{2}:\d{2}:\d{2}\] ", text, re.M)) == 2, repr(text))

    buf2 = io.StringIO()
    st2 = logstamp.stamp_stream(buf2)
    st2.write("\r进度 10%")
    st2.write("\r进度 100%")
    st2.write("\n")
    s.check("进度条回车不加戳",
            buf2.getvalue().startswith("\r") and "[" not in buf2.getvalue(), repr(buf2.getvalue()))

    buf3 = io.StringIO()
    st3 = logstamp.stamp_stream(buf3)
    st3.write("a")
    st3.write("b\n")
    s.check("半行拼接只加一次戳", buf3.getvalue().count("[") == 1 and buf3.getvalue().endswith("ab\n"),
            repr(buf3.getvalue()))

    s.check("重复包装幂等", logstamp.stamp_stream(st) is st)
    raw = io.StringIO()
    os.environ["WORKBENCH_NO_LOG_TS"] = "1"
    try:
        s.check("WORKBENCH_NO_LOG_TS 可关闭", logstamp.stamp_stream(raw) is raw)
    finally:
        os.environ.pop("WORKBENCH_NO_LOG_TS", None)
    return s.finish()


def _boom():
    raise RuntimeError("boom")


def _raises(fn) -> bool:
    try:
        fn()
        return False
    except Exception:
        return True


if __name__ == "__main__":
    raise SystemExit(main())
