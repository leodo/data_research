# -*- coding: utf-8 -*-
"""内核原语测试：retry / atomic_write / write_json_js。

运行：python -m tests.core_check
"""
from __future__ import annotations

import json

from tests._harness import Suite, temp_dir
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
    import pandas as pd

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
    import os
    from unittest.mock import patch

    from tests._harness import patched

    with patched(core, FORCE_REFRESH=None), patch.dict(os.environ, {"WORKBENCH_FORCE_REFRESH": "1"}):
        s.check("env 1 为真", core.force_refresh() is True)
    with patched(core, FORCE_REFRESH=None), patch.dict(os.environ, {"WORKBENCH_FORCE_REFRESH": "0"}):
        s.check("env 0 为假", core.force_refresh() is False)
    with patched(core, FORCE_REFRESH=True):
        s.check("测试覆盖优先", core.force_refresh() is True)

    s.section("6/7 坏缓存：merge/get_or_fetch 不覆盖")
    import pandas as pd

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
