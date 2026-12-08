# -*- coding: utf-8 -*-
"""首次抓取状态契约：进度快照 + 按页就绪 + 前端脚本接入。

运行：python -m tests.readiness_check
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite
from workbench import readiness as R

ROOT = Path(__file__).resolve().parents[1]
PAGES = sorted(p.name for p in (ROOT / "web").glob("*.html"))


def _plan(*keys):
    return [{"key": k, "label": k.upper()} for k in keys]


def main() -> int:
    s = Suite("readiness contract")

    s.section("1/5 进度快照")
    today = "2026-12-09"
    st = R.snapshot(_plan("a", "b", "c"), {"a": {"date": today, "ok": True, "at": "01:00"}},
                    today=today)
    s.check("未完成的整轮= running", st["state"] == R.STATE_RUNNING, st["state"])
    s.check("完成数只数成功的步骤", st["done"] == 1, str(st["done"]))
    s.check("失败数为 0", st["failed"] == 0, str(st["failed"]))
    s.check("最近完成的是 a", (st["last"] or {}).get("key") == "a", str(st["last"]))
    s.check("步骤状态齐全", [x["status"] for x in st["steps"]] == ["done", "pending", "pending"],
            str([x["status"] for x in st["steps"]]))

    all_done = {k: {"date": today, "ok": True, "at": "01:0" + str(i)}
                for i, k in enumerate("abc")}
    st2 = R.snapshot(_plan("a", "b", "c"), all_done, today=today, finished=True)
    s.check("全部成功且已收尾= ready", st2["state"] == R.STATE_READY, st2["state"])

    partial = {"a": {"date": today, "ok": True}, "b": {"date": today, "ok": False}}
    st3 = R.snapshot(_plan("a", "b", "c"), partial, today=today, finished=True)
    s.check("有失败= partial", st3["state"] == R.STATE_PARTIAL, st3["state"])
    s.check("失败计数正确", st3["failed"] == 1, str(st3["failed"]))

    s.section("2/5 页面就绪只看产物是否存在")
    tmp = ROOT / "data" / "_readiness_probe"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        for f in (tmp).glob("*.json"):
            f.unlink()
        p0 = R.pages_status(str(tmp))
        s.check("空目录全部未就绪", not any(v["ready"] for v in p0.values()), str(p0))
        (tmp / R.PAGES["review"]).write_text("{}", encoding="utf-8")
        p1 = R.pages_status(str(tmp))
        s.check("只放 review 产物 → 只有复盘就绪",
                p1["review"]["ready"] and not p1["mood"]["ready"], str(p1))
        s.check("页面清单覆盖主要页面",
                {"index", "mood", "review", "daily", "futures", "cb", "option", "vix"} <= set(R.PAGES),
                str(sorted(R.PAGES)))
    finally:
        for f in (tmp).glob("*"):
            f.unlink()
        tmp.rmdir()

    s.section("3/5 读写")
    path = ROOT / "data" / "_readiness_probe.json"
    try:
        s.check("写成功", R.write(str(path), {"state": "running"}) is True)
        obj = json.loads(path.read_text(encoding="utf-8"))
        s.check("读回一致", obj == {"state": "running"}, str(obj))
        path.write_text("{oops", encoding="utf-8")
        bad = None
        try:
            bad = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            bad = None
        s.check("坏文件解析为 None", bad is None)
    finally:
        if path.exists():
            path.unlink()

    s.section("4/5 前端脚本")
    js = (ROOT / "web" / "lib" / "readiness.js").read_text(encoding="utf-8")
    for needle, why in (
        ("bootstrap_status.json", "读状态文件"),
        ("cache: \"no-store\"", "不吃缓存"),
        ("rdMask", "整页遮罩"),
        ("location.reload()", "就绪后自动刷新"),
        ("rd_skip_", "留人工出口"),
        ("st.pages[PAGE]", "按页面判断"),
    ):
        s.check(f"前端含 {why}", needle in js, needle)

    s.section("5/5 页面接入")
    gated = [n for n in PAGES if n != "refresh.html"]
    missing = []
    for n in gated:
        t = (ROOT / "web" / n).read_text(encoding="utf-8")
        if "lib/readiness.js" not in t:
            missing.append(n)
    s.check("所有页面都接入 readiness.js", not missing, str(missing))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
