# -*- coding: utf-8 -*-
"""首次抓取状态契约：进度快照 + 页面三态就绪（missing/stale/ready）+ 前端脚本接入。

W4 Phase 2 起：
- 页面集合/主产物从 ``workbench.pages.PAGES`` 派生，readiness 不再维护第二份清单；
- 页面条目保留旧字段 ``file``/``ready``，新增 ``state``/``as_of``/``age_days``/``stale``；
- ``stale`` 不遮罩（只有 ``missing`` 遮罩），前端只在右下角提示「数据落后 N 天（截至 X）」。

零网络；产物只写测试临时目录。
运行：python -m tests.readiness_check
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite, patched, temp_dir
from workbench import readiness as R
from workbench.pages import BY_KEY, PAGES as PAGE_SPECS, READINESS

ROOT = Path(__file__).resolve().parents[1]
WEB_PAGES = sorted(p.name for p in (ROOT / "web").glob("*.html"))
TODAY = "2026-12-09"


def _plan(*keys):
    return [{"key": k, "label": k.upper()} for k in keys]


def _write(tmp: Path, page_key: str, payload) -> None:
    page = BY_KEY[page_key]
    (tmp / page.artifact).write_text(json.dumps(payload), encoding="utf-8")


def main() -> int:
    s = Suite("readiness contract")

    s.section("1/7 进度快照")
    today = TODAY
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

    st4 = R.snapshot(_plan("a"), {}, today=today, latest_trade_day=today)
    s.check("快照带 latest_trade_day（前端判最新的基准）",
            st4.get("latest_trade_day") == today, str(st4.get("latest_trade_day")))
    s.check("未注入时 latest_trade_day 为 None（旧部署兼容）",
            R.snapshot([], {}, today=today).get("latest_trade_day") is None)

    s.section("2/7 页面集合从 workbench.pages 派生（单一事实源）")
    gated_keys = {p.key for p in PAGE_SPECS if p.gated}
    s.check("readiness.PAGES 页面集合 == gated 页面", set(R.PAGES) == gated_keys,
            f"readiness={sorted(R.PAGES)}；gated={sorted(gated_keys)}")
    s.check("readiness.PAGES 产物映射 == pages.READINESS", R.PAGES == READINESS,
            f"{R.PAGES} vs {READINESS}")
    s.check("pages_status 页面集合 == gated 页面", set(R.pages_status(None)) == gated_keys,
            str(sorted(R.pages_status(None))))
    s.check("页面清单覆盖主要页面",
            {"index", "mood", "review", "daily", "futures", "cb", "option", "vix"} <= set(R.PAGES),
            str(sorted(R.PAGES)))
    with patched(R, PAGE_SPECS=(BY_KEY["mood"],)):
        subset = R.pages_status(None)
    s.check("运行时页面集合取自 PageSpec（可替换证明派生）", set(subset) == {"mood"},
            str(sorted(subset)))
    s.check("非 gated 页面不参与 readiness", not ({"refresh", "us"} & set(R.pages_status(None))),
            str(sorted(R.pages_status(None))))

    s.section("3/7 三态判定：missing / stale / ready")
    with temp_dir() as tmp:
        p0 = R.pages_status(str(tmp), today=TODAY)
        s.check("空目录全部未就绪", not any(v["ready"] for v in p0.values()), str(p0))
        s.check("空目录全部 missing", all(v["state"] == "missing" for v in p0.values()),
                str([(k, v["state"]) for k, v in p0.items()]))
        s.check("missing 无 as_of/age_days 且不计 stale",
                all(v["as_of"] is None and v["age_days"] is None and v["stale"] is False
                    for v in p0.values()),
                str(p0))

        _write(tmp, "review", {})
        p1 = R.pages_status(str(tmp), today=TODAY)
        s.check("只放 review 产物 → 只有复盘就绪",
                p1["review"]["ready"] and not p1["mood"]["ready"], str(p1))
        s.check("无日期产物的 ready 页面按 ready 处理（不判 stale）",
                p1["review"]["state"] == "ready" and p1["review"]["as_of"] is None, str(p1["review"]))

        _write(tmp, "mood", {"data_date": "2026-12-08"})
        p2 = R.pages_status(str(tmp), today=TODAY)
        mood = p2["mood"]
        s.check("新鲜产物 → ready", mood["state"] == "ready" and mood["ready"] is True
                and mood["stale"] is False, str(mood))
        s.check("as_of/age_days 由 Product 日期函数算出",
                mood["as_of"] == "2026-12-08" and mood["age_days"] == 1, str(mood))

        _write(tmp, "review", {"meta": {"as_of": "2026-11-01"}})
        p3 = R.pages_status(str(tmp), today=TODAY)
        s.check("review 数据日期落后 → stale", p3["review"]["state"] == "stale"
                and p3["review"]["stale"] is True, str(p3["review"]))

        _write(tmp, "mood", {"data_date": "2026-11-20"})
        p4 = R.pages_status(str(tmp), today=TODAY)
        mood = p4["mood"]
        s.check("落后超页面阈值 → stale", mood["state"] == "stale" and mood["stale"] is True,
                str(mood))
        s.check("stale 仍 ready=不遮罩", mood["ready"] is True, str(mood))
        s.check("age_days 按自然日计算", mood["age_days"] == 19, str(mood))
        s.check("阈值口径来自 pages 声明",
                mood["age_days"] > BY_KEY["mood"].max_lag_days,
                f"age={mood['age_days']} lag={BY_KEY['mood'].max_lag_days}")

        _write(tmp, "storage", {"assets": [], "summary": {}, "levels": {},
                                "generated_at": "2026-01-01 00:00:00"})
        storage = R.pages_status(str(tmp), today=TODAY)["storage"]
        s.check("storage 无日期例外：存在即 ready",
                storage["state"] == "ready" and storage["ready"] is True
                and storage["as_of"] is None and storage["stale"] is False, str(storage))

        (tmp / BY_KEY["mood"].artifact).write_text("{oops", encoding="utf-8")
        bad = R.pages_status(str(tmp), today=TODAY)["mood"]
        s.check("产物在但日期解析失败仍 ready（只粗判不遮罩）",
                bad["ready"] is True and bad["state"] == "ready" and bad["as_of"] is None,
                str(bad))

    s.section("4/7 快照页面字段：旧字段保留 + 新增三态")
    with temp_dir() as tmp:
        _write(tmp, "mood", {"data_date": "2026-11-20"})
        snap = R.snapshot(_plan("mood"), {}, today=TODAY, data_dir=str(tmp))
        pages = snap["pages"]
        s.check("快照页面集合 == gated 页面", set(pages) == gated_keys, str(sorted(pages)))
        mood = pages["mood"]
        s.check("旧字段 file/ready 保留",
                mood["file"] == "mood_data.json" and mood["ready"] is True, str(mood))
        s.check("新增 state/as_of/age_days/stale",
                mood["state"] == "stale" and mood["as_of"] == "2026-11-20"
                and mood["age_days"] == 19 and mood["stale"] is True, str(mood))
        s.check("缺失页面条目也有三态",
                pages["review"]["state"] == "missing" and pages["review"]["ready"] is False,
                str(pages["review"]))
        s.check("快照顶层 state 未被页面三态污染", snap["state"] == R.STATE_RUNNING,
                snap["state"])
        s.check("快照可 JSON 序列化", json.loads(json.dumps(snap))["pages"]["mood"]["state"]
                == "stale")

    s.section("5/7 读写")
    with temp_dir() as tmp:
        path = tmp / "_readiness_probe.json"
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

    s.section("6/7 前端脚本")
    js = (ROOT / "web" / "lib" / "readiness.js").read_text(encoding="utf-8")
    for needle, why in (
        ("bootstrap_status.json", "读状态文件"),
        ("cache: \"no-store\"", "不吃缓存"),
        ("rdMask", "整页遮罩"),
        ("location.reload()", "就绪后自动刷新"),
        ("rd_skip_", "留人工出口"),
        ("st.pages[PAGE]", "按页面判断"),
        ("page.state === \"stale\"", "识别 stale 三态"),
        ("rdStale", "stale 提示元素"),
        ("数据落后 ", "提示落后天数"),
        ("（截至 ", "提示数据截至日期"),
        ("pointer-events:none", "提示不拦截点击"),
        ("latest_trade_day", "读取最新交易日基准"),
        ("rdMarkFresh", "判定/标记最新日期"),
        ("rdHideLegacyTopDate", "隐藏页面自带的旧 #topDate 避免双徽标"),
        ("el.style.display = \"none\"", "旧标签确实被隐藏"),
        ("el.style.display !== \"none\"", "隐藏后不再给旧标签打 data-asof"),
        ("data-fresh", "给标签加醒目样式钩子"),
        ("rdIsFresh", "顶栏与卡片共用最新判定"),
        ("querySelectorAll(\"[data-asof]\")", "扫描全站日期标签"),
        ("MutationObserver", "异步渲染的卡片也能被标记"),
        ("function rdBadge", "全站统一顶栏徽标"),
        ("wbDateBadge", "统一徽标元素 id"),
        ("function rdBuilding", "构建中状态判定"),
        ("rdBuilding(st)", "徽标先判构建中再显示日期"),
        ("更新中 ", "构建中显示进度"),
        ("function rdMinDailyCardAsOf", "取页内日频卡片最早末日"),
        ("[data-asof][data-freq='daily']", "只统计日频卡片，周/月频天然滞后不参与"),
        ("cardMin < asOf", "日频卡片落后于综合口径时压住最新标"),
        ("is-partial", "部分卡片滞后用中性提示而非最新绿标"),
        ("_badgeSig", "徽标签名缓存避免观察器自触发死循环"),
        ("st.state === \"ready\" ? 60000 : POLL_MS", "收尾后低频轮询仍感知下一轮"),
        ("var GATED = !!window.MODULE_GATE_PAGE", "门控页仍做日期标记"),
        ("if (GATED) return;", "门控页不叠加全站遮罩"),
    ):
        s.check(f"前端含 {why}", needle in js, needle)
    css = (ROOT / "web" / "app.css").read_text(encoding="utf-8")
    s.check("公共样式含 data-fresh 醒目规则", "#topDate.data-fresh" in css
            and "::after" in css and "var(--pos)" in css)
    s.check("公共样式含统一徽标四态", ".wb-badge.is-building" in css
            and ".wb-badge.is-fresh" in css and ".wb-badge.is-partial" in css
            and ".wb-badge.is-stale" in css)
    # 卡片标签带频率属性：徽标靠它区分日频真实落后 vs 周/月频天然滞后
    ui_js = (ROOT / "web" / "lib" / "mood" / "ui.js").read_text(encoding="utf-8")
    s.check("staleTag 输出 data-freq 频率标记", "data-freq=" in ui_js)
    s.check("频率缺省按日频", 'freq||"daily"' in ui_js)

    s.section("7/7 页面接入")
    gated = [n for n in WEB_PAGES if n != "refresh.html"]
    missing = []
    for n in gated:
        t = (ROOT / "web" / n).read_text(encoding="utf-8")
        if "lib/readiness.js" not in t:
            missing.append(n)
    s.check("所有页面都接入 readiness.js", not missing, str(missing))
    mood_html = (ROOT / "web" / "mood.html").read_text(encoding="utf-8")
    s.check("情绪面板无遗留硬编码构建时间标签",
            "buildStamp" not in mood_html and "段头配色" not in mood_html)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
