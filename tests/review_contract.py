# -*- coding: utf-8 -*-
"""每日复盘子系统契约：纯函数口径、PIT 截断、章节插件、归档只增不减、前后端注册对齐。

零网络、不依赖生产 data/：构建链测试用临时空目录，验证「无上游时逐章节降级而不崩」。
运行：python -m tests.review_contract
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite, temp_dir

ROOT = Path(__file__).resolve().parents[1]


def _series(n=80, start="2025-01-01", base=50.0, amp=10.0, seed=7) -> pd.Series:
    rng = np.random.default_rng(seed)
    idx = pd.date_range(start, periods=n, freq="B")
    vals = base + np.cumsum(rng.normal(0, amp / 10, n)) + amp * np.sin(np.arange(n) / 7)
    return pd.Series(vals, index=idx)


def main() -> int:
    s = Suite("review contract")
    from workbench import products
    from workbench.review import analytics as A
    from workbench.review import forecasts as F
    from workbench.review.build import (_archive_index, _archive_snapshot,
                                        build_payload, jsonable)
    from workbench.review.catalog import SPECS
    from workbench.review.contract import (ARCHIVE_NAME, DISCLAIMER, PRODUCT_NAME,
                                           REQUIRED_KEYS, SCHEMA_VERSION, SectionContext,
                                           SeriesSpec)
    from workbench.review.sections import SECTIONS
    from workbench.review.sections.lineage import KEEP_FIELDS

    # ---------------------------------------------------------- 1/8 契约与目录
    s.section("1/8 契约与声明式序列目录")
    s.check("PRODUCT_NAME 与归档名", PRODUCT_NAME == "review_data" and ARCHIVE_NAME == "review")
    s.check("必需键含 sections/source_keys/history_index",
            {"meta", "sections", "source_keys", "narrative", "history_index"} <= set(REQUIRED_KEYS))
    s.check("顶层不再复制序列血缘", "sources" not in REQUIRED_KEYS)
    s.check("catalog 键唯一", len({x.key for x in SPECS}) == len(SPECS), str(len(SPECS)))
    s.check("catalog 文件/字段非空", all(x.file and x.field for x in SPECS))
    s.check("catalog 两轴方向合法", all(x.stance in (-1, 0, 1) and x.odds in (-1, 0, 1)
                                   for x in SPECS))
    s.check("赔率方向必有项目内依据", all(bool(x.evidence) == bool(x.odds) for x in SPECS))
    s.check("赔率只给少数已验证序列", 0 < len([x for x in SPECS if x.odds]) <= 8,
            str(len([x for x in SPECS if x.odds])))
    s.check("catalog 滞后非负", all(x.lag_days >= 0 for x in SPECS))

    # 用户回归点：破净率高分位必须同时是「状态偏冷」和「赔率偏有利」，
    # 不能再被打成单轴的「偏空」；PCR 顺周期方向也要与项目事实卡一致。
    bn = next(x for x in SPECS if x.key == "below_net_ratio")
    pcr = next(x for x in SPECS if x.key == "pcr")
    s.check("破净率状态=-1 / 赔率=+1", bn.stance == -1 and bn.odds == 1)
    s.check("破净率赔率有审计依据", "顶底状态标签审计" in bn.evidence)
    s.check("破净率高分位不被判偏空", A.stance_of(bn, 96.1) == "状态偏冷"
            and A.odds_of(bn, 96.1) == "赔率偏有利")
    s.check("PCR 顺周期：低分位=偏冷但赔率偏有利", pcr.stance == 1 and pcr.odds == -1
            and A.stance_of(pcr, 20.5) == "状态偏冷"
            and A.odds_of(pcr, 20.5) == "赔率偏有利")
    s.check("未验证序列显式标未验证", A.odds_of(next(x for x in SPECS if x.key == "rv20"), 95) == "未验证")
    s.check("无方向序列显式标无方向", A.stance_of(next(x for x in SPECS if x.key == "trin"), 95) == "无方向")
    s.check("章节键唯一且 order 递增",
            len({x.key for x in SECTIONS}) == len(SECTIONS)
            and [x.order for x in SECTIONS] == sorted(x.order for x in SECTIONS))
    s.check("章节 build 可调用", all(callable(x.build) for x in SECTIONS))

    # ---------------------------------------------------------- 2/8 前端/后端注册对齐
    # W6 Phase B2：章节渲染器已拆到 web/lib/review/*.js；RV_ORDER/RV_RENDER 装配仍只查
    # web/review.js，渲染器内容断言聚合「页面脚本 + 拆分库」（静态契约随拆分同步）。
    s.section("2/8 前端渲染注册表与后端章节插件一一对应")
    page_js = (ROOT / "web" / "review.js").read_text(encoding="utf-8")
    lib_dir = ROOT / "web" / "lib" / "review"
    lib_files = sorted(p for p in lib_dir.glob("*.js")
                       if not p.name.endswith(".test.js")) if lib_dir.is_dir() else []
    js = page_js + "\n" + "".join(p.read_text(encoding="utf-8") for p in lib_files)
    m = re.search(r"var RV_ORDER = \[(.*?)\];", page_js, re.S)
    rv_order = re.findall(r'"([a-z_]+)"', m.group(1)) if m else []
    be_keys = [x.key for x in SECTIONS]
    s.check("review 渲染库拆分齐全",
            {"ui.js", "charts.js", "sections.js"} <= {p.name for p in lib_files},
            str([p.name for p in lib_files]))
    s.check("RV_ORDER 可解析", bool(rv_order), str(rv_order))
    s.check("RV_ORDER 覆盖全部后端章节", set(be_keys) <= set(rv_order),
            str(sorted(set(be_keys) - set(rv_order))))
    missing_js = [k for k in be_keys if not re.search(r"\b" + k + r"\s*:\s*rv", page_js)]
    s.check("RV_RENDER 每章节有渲染器（装配表只查 review.js）", not missing_js, str(missing_js))
    # 绑定守卫：装配表里每个渲染器标识符必须在 review.js 有 `rvXxx = S.rvXxx`
    # 局部绑定；漏绑定时浏览器 ReferenceError（trajectory 漏绑即由此守卫抓住）。
    _blk = page_js.split("var RV_RENDER", 1)[-1].split("};", 1)[0]
    rend_ids = set(re.findall(r"\brv[A-Z]\w*", _blk))
    unbound = [x for x in sorted(rend_ids)
               if not re.search(r"\b" + x + r"\s*=\s*S\." + x + r"\b", page_js)]
    s.check("RV_RENDER 装配标识符都有局部绑定", not unbound, str(unbound))
    s.check("渲染器不硬编码未来章节", "RV_RENDER[k] || rvFallback" in page_js)
    s.check("前端两轴 pill 与结构解读", "rvStancePill" in js and "rvOddsPill" in js
            and "rvStructure" in js and "历史同分位坐标" in js)
    # v3：同一段内容只渲染一次——结构主线只在页首摘要，坐标表只在结构章。
    s.check("结构主线不做第二遍渲染", "今日结构主线" not in js)
    s.check("历史同分位坐标只有一张表",
            js.count('<span class="sec-title">历史同分位坐标</span>') == 1)
    s.check("叙事摘要表不再渲染", "这个位置说明了什么" not in js)
    s.check("前端对 v1 归档降级标注", "v1 单轴方向口径" in js and "旧口径" in js)
    s.check("前端展示平凡事件剔除", "剔除的平凡事件" in js and "baseline_note" in js)
    # 2026-12-30 结构层（堆积图/留存比表）拆入 etf 页：复盘只留结论卡，
    # 双口径表述改查 etf_structure.js / etf.html。
    struct_js = (ROOT / "web" / "etf_structure.js").read_text(encoding="utf-8")
    etf_html = (ROOT / "web" / "etf.html").read_text(encoding="utf-8")
    s.check("ETF 份额章节接入堆积图与双口径表",
            "function rvEtfShare" in js and "etf_share: rvEtfShare" in js
            and "chart-rv-etf-share" in js and "同口径留存比" in js
            and "季末锚点留存比" in struct_js and "绝不互除" in etf_html)
    html = (ROOT / "web" / "review.html").read_text(encoding="utf-8")
    for needle in ('src="review.js"', 'src="../data/review_data.js"', 'src="nav.js"',
                   'src="app.js"', 'id="tocBar"', 'class="skip-link"',
                   'role="main"'):
        s.check(f"review.html 含 {needle}", needle in html)
    # 2026-12-18 用户截图逐件定夺：红框标签导航（tocBar 分组行+chips 行）保留；
    # 红圈树形侧列（tocSide）移除——与顶部 chips 行信息重复且占左侧整列空白。
    s.check("review.html 有页内标签导航条且无树形侧列",
            'id="tocBar"' in html and 'id="tocSide"' not in html)
    lib_order = ('src="lib/format.js"', 'src="lib/chart.js"', 'src="lib/ui.js"',
                 'src="lib/review/ui.js"', 'src="lib/review/charts.js"',
                 'src="lib/review/sections.js"', 'src="review.js"')
    s.check("review.html 按依赖顺序加载 lib/review 且先于页面脚本",
            all(x in html for x in lib_order)
            and all(html.index(a) < html.index(b) for a, b in zip(lib_order, lib_order[1:])),
            str([html.index(x) if x in html else -1 for x in lib_order]))
    nav_js = (ROOT / "web" / "nav.js").read_text(encoding="utf-8")
    s.check("nav.js 注册复盘入口", '"review.html"' in nav_js)

    # 每日工作流边界：只收敛入口，绝不合并产物（见 REVIEW_DESIGN.md §12）。
    s.section("附：每日工作流边界（入口收敛，非合并）")
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    daily_js = (ROOT / "web" / "daily.js").read_text(encoding="utf-8")
    css_txt = (ROOT / "web" / "app.css").read_text(encoding="utf-8")
    design = (ROOT / "docs" / "REVIEW_DESIGN.md").read_text(encoding="utf-8")
    daily_py = (ROOT / "workbench" / "pipeline" / "build_daily_report.py").read_text(encoding="utf-8")
    s.check("共享视角切换条唯一事实源", app_js.count("window.dailyViewSwitch") == 1
            and app_js.count('key:"report"') == 1 and app_js.count('key:"review"') == 1)
    s.check("两页都调用共享切换条", 'dailyViewSwitch("report", curDate)' in daily_js
            and 'dailyViewSwitch("review", curDate)' in js)
    s.check("切换条透传并校验 ?d=", "encodeURIComponent(date)" in app_js
            and r"^\d{4}-\d{2}-\d{2}$" in app_js)
    s.check("两页互链", "review.html" in daily_js and "daily.html" in js)
    s.check("复盘无归档日明确降级", "该日尚无复盘归档" in js)
    s.check("侧栏标发布/结算角标", '"发布"' in nav_js and '"结算"' in nav_js
            and "nav-tag" in nav_js)
    s.check("共享样式已登记", ".daily-switch{" in css_txt and ".nav-tag{" in css_txt)
    s.check("分工文案写进两页", "事实层" in app_js and "审计层" in app_js
            and "全指标总览" in js and "全指标总览" in daily_js)
    s.check("日报 docstring 声明台账不可删", "不可删" in daily_py and "事实层" in daily_py)
    s.check("设计文档写明不合并边界", "## 12. 与每日报告的关系：不合并" in design)
    s.check("两份产物仍各自登记（未合并）", {"daily_report", "review"} <= set(products.BY_KEY)
            and products.BY_KEY["review"].file == "review_data.json"
            and products.BY_KEY["daily_report"].file == "daily_report.json")

    # ---------------------------------------------------------- 3/8 分析原语
    s.section("3/8 分析原语：PIT / 异常 / 校准 / 状态 / 基差")
    full = _series(80)
    as_of = pd.Timestamp("2025-04-11")
    tr = A.truncate(full, as_of)
    s.check("truncate 丢弃未来观测", tr.index.max() <= as_of and len(tr) < len(full))
    s.check("truncate 幂等", list(A.truncate(tr, as_of)) == list(tr))
    p_all = A.pit_pct(full)
    s.check("pit_pct 无前视（expanding）",
            abs(float(p_all.iloc[50]) - float(A.pit_pct(full.iloc[:51]).iloc[-1])) < 1e-9)
    s.check("pct_band 分档", [A.pct_band(x) for x in (95, 75, 50, 25, 5)]
            == ["历史高位", "偏高", "中位区间", "偏低", "历史低位"])
    s.check("fnum/signed 过滤非有限", A.fnum(float("nan")) is None and A.signed(None) is None)
    s.check("stance_of 高分位/低分位翻转", A.stance_of(SPECS[0], 95.0) == "状态偏热"
            and A.stance_of(SPECS[0], 5.0) == "状态偏冷"
            and A.stance_of(SPECS[0], 50.0) == "状态中性")
    s.check("stance_of/odds_of 区分口径与位置", A.stance_of(None, 95) == "无方向"
            and A.odds_of(None, 95) == "未验证")
    s.check("history_analogues 不含未来且给占比",
            (lambda a: a["n_total"] >= 0 and a["share"] is not None
             and all(x["date"] <= "2025-05-01" for x in a["items"]))(
                A.history_analogues(full, float(A.pit_pct(full).dropna().iloc[-1]))))

    frame = pd.DataFrame({"x": _series(90, seed=3), "y": _series(90, seed=11)},
                         index=pd.date_range("2025-01-01", periods=90, freq="B"))
    specs = (SeriesSpec(key="x", file="f.csv", field="x", name="X", group="测试"),
             SeriesSpec(key="y", file="f.csv", field="y", name="Y", group="测试"))
    a1 = A.anomaly_scan(frame, specs, pd.Timestamp("2025-05-01"), top=3)
    a2 = A.anomaly_scan(frame, specs, pd.Timestamp("2025-05-01"), top=3)
    s.check("anomaly_scan 确定性", a1 == a2 and len(a1) <= 3)
    fut = frame.copy()
    fut.loc[pd.Timestamp("2026-01-01"), :] = [1e6, -1e6]
    s.check("anomaly_scan 自行 PIT 截断",
            A.anomaly_scan(fut, specs, pd.Timestamp("2025-05-01"), top=3) == a1)
    s.check("pair_divergence 不抛异常", isinstance(A.pair_divergence(
        frame, [("x", "y")], pd.Timestamp("2025-05-01")), list))
    # 截止日不同的两条序列：必须在**共同最后一日**比 Δ，不能拿日频序列的今天
    # 去比月频序列的上一次观测，否则会凭空造出「今日分道」。
    idx = pd.date_range("2025-01-01", periods=90, freq="B")
    rng = np.random.default_rng(5)
    da = rng.normal(0, 1, 90)
    db = da[:85] + rng.normal(0, 0.3, 85)
    da[-5:] = -2.0                       # 只有长序列的最后 5 天转负
    bvals = np.concatenate([np.cumsum(db), [np.nan] * 5])   # b 序列提前结束
    mis = pd.DataFrame({"a": np.cumsum(da), "b": bvals}, index=idx)
    s.check("相关性破裂只用共同最后一日（不误报）", A.pair_divergence(
        mis, [("a", "b")], pd.Timestamp("2025-12-31"), window=60) == [])

    recs = [{"p": 0.1, "y": 0}, {"p": 0.8, "y": 1}, {"p": 0.5, "y": 0}]
    sc = A.score_brier(recs)
    s.check("Brier 分数可复算",
            abs(sc["score"] - sum(A.brier(r["p"], r["y"]) for r in recs) / len(recs)) < 1e-9)
    s.check("Brier 有两条基线", sc["baseline_always50"] == 0.25
            and sc["baseline_rate"] is not None)
    s.check("基率基线标注 in-sample", "in-sample" in sc["baseline_note"])
    s.check("已验证赔率标签与契约一致", A.odds_of(
        SeriesSpec(key="t", file="f.csv", field="t", name="T", group="测试",
                   odds=1, evidence="测试依据"), 95) == "赔率偏有利")
    s.check("calibration_bins 覆盖全部样本",
            sum(b["n"] for b in A.calibration_bins(recs)) == len(recs))
    s.check("空样本不炸", A.score_brier([])["score"] is None)

    states = pd.Series(list("aabbccaabc"),
                       index=pd.date_range("2025-01-01", periods=10, freq="B"))
    tm = A.transition_counts(states)
    s.check("转移矩阵行和≈1", all(abs(sum(v["p"].values()) - 1.0) < 0.01
                              for v in tm["matrix"].values()))
    s.check("转移计数 = n-1", sum(v["total"] for v in tm["matrix"].values()) == tm["n"] - 1)
    s.check("当前状态正确", tm["current"] == "c" and tm["current_run"] == 1)

    s.check("third_friday", A.third_friday(2026, 12) == date(2026, 12, 18))
    s.check("days_to_expiry(IC2612 @12-07)", A.days_to_expiry("IC2612", date(2026, 12, 7)) == 11)
    s.check("days_to_expiry 非法合约", A.days_to_expiry("BAD", date(2026, 12, 7)) is None)
    s.check("annualize_basis", A.annualize_basis(100.0, 73) == 500.0
            and A.annualize_basis(100.0, 0) is None)
    from workbench.review.sections import basis
    sp = basis.cross_style_text("spot", -100.0, -50.0)
    cal = basis.cross_style_text("calendar", -100.0, -50.0)
    im_sp = basis.cross_style_text("spot", -50.0, -100.0)
    s.check("跨品种结论文案随口径分流",
            "近月相对现货" in sp["text"] and "近月期货/现货" in sp["note"]
            and "远月相对近月" in cal["text"] and "远月/近月" in cal["note"]
            and "IC(中证500)" in sp["text"] and "IC(中证500)" in cal["text"]
            and "IM(中证1000)" in im_sp["text"] and "小盘" in im_sp["text"])

    # ---------------------------------------------------------- 4/8 概率台账
    s.section("4/8 观察清单 → 可证伪事件（PIT 基率 / 即时结算）")
    s.check("parse_condition 取首个方向与阈值", F.parse_condition("跌破 30 / 升破 40") == [("<", 30.0)])
    s.check("spec_for 动态阈值", F.spec_for("沪深300 20日低点", "守住 3898.0").threshold == 3898.0)
    s.check("status_class 先判未成立", F.status_class("未成立") == "off"
            and F.status_class("已触发") == "triggered" and F.status_class("接近") == "near")
    s.check("已突破上方不被误判为 off", F.status_class("已突破上方") == "triggered")
    win = pd.Series([10.0] * 20, index=pd.date_range("2025-01-01", periods=20, freq="B"))
    sp = F.ForecastSpec("T", "x", "<", 5.0, horizon=5)
    s.check("未完结窗口返回 None", F.resolve(sp, win, 18) is None)
    s.check("prior 样本不足退回 0.5", F.prior(sp, win, 10)[0] == 0.5)
    s.check("prior 只用已完结窗口", F.prior(sp, win, 10)[1] <= 10 // 5 + 1)
    # 平凡事件：发布时条件已成立，必须剔除而不是拿来刷低 Brier。
    triv = F.ForecastSpec("T", "x", ">=", 8.0, horizon=5)
    s.check("already_true 识别平凡事件", F.already_true(triv, win, 10) is True
            and F.already_true(sp, win, 10) is False)
    idx40 = pd.date_range("2025-01-01", periods=40, freq="B")
    long = pd.Series([30.0] * 40, index=idx40)
    mid = idx40[20].date().isoformat()
    cal_empty = F.calibration(SectionContext(
        frame=pd.DataFrame({"pct_above_ma200": long}), specs=(), lineage=[], raw={},
        turning=pd.DataFrame(), reports={mid: {"observations": [
            {"label": "全A站上200日线占比", "condition": "回到 20% / 40%", "status": "已触发"}]}},
        as_of=pd.Timestamp(mid)))
    s.check("平凡事件不进评分", cal_empty["n"] == 0 and cal_empty["n_trivial"] == 1,
            str({k: cal_empty[k] for k in ("n", "n_trivial", "pending")}))

    reports = {
        "2026-12-04": {"observations": [
            {"label": "综合情绪分", "status": "区间内 (30–40)", "condition": "跌破 30 / 升破 40"},
            {"label": "底部共振度", "status": "未成立", "condition": "回到 60 以上"}]},
        "2026-12-07": {"observations": [
            {"label": "综合情绪分", "status": "区间内 (30–40)", "condition": "跌破 30 / 升破 40"},
            {"label": "底部共振度", "status": "已触发", "condition": "回到 60 以上"}]},
    }
    ctx = SectionContext(frame=pd.DataFrame(), specs=(), lineage=[], raw={},
                         turning=pd.DataFrame(), reports=reports,
                         as_of=pd.Timestamp("2026-12-07"))
    settle = F.settle_observations(ctx)
    s.check("即时结算取上一归档日", settle["prev_date"] == "2026-12-04"
            and settle["cur_date"] == "2026-12-07" and settle["n"] == 2)
    s.check("状态未变判维持", settle["rows"][0]["verdict"] == "维持")
    s.check("状态转为触发", settle["rows"][1]["verdict"] == "转为触发")
    cal = F.calibration(ctx)
    s.check("calibration 无前瞻（未完结记 pending）", cal["pending"] >= 0
            and cal["horizon"] == 5 and isinstance(cal["records"], list))

    # ---------------------------------------------------------- 5/8 失真规则
    s.section("5/8 失真规则命中（普涨日 TRIN 失效）")
    def hy_build(adv_last, lineage=None):
        fr = pd.DataFrame({
            "adv_share": [52.0, adv_last], "trin": [0.9, 0.4],
            "mcc_osc": [0.2, -0.3], "net_pct": [-10.0, -40.0],
        }, index=pd.date_range("2026-12-04", periods=2, freq="B"))
        c = SectionContext(frame=fr, specs=SPECS, lineage=lineage or [], raw={"_eod_pcr": []},
                           turning=pd.DataFrame(), reports={}, as_of=pd.Timestamp("2026-12-07"))
        return hygiene.build(c)

    from workbench.review.sections import hygiene

    hy = hy_build(95.0)
    trin_row = next(r for r in hy["rows"] if r["name"] == "TRIN 双向机械失真")
    s.check("普涨日 TRIN 规则命中", trin_row["hit"] is True and trin_row["level"] == "warn")
    s.check("命中只改读法", "不计入有效维度" in trin_row["action"])
    normal = next(r for r in hy_build(52.0)["rows"] if r["name"] == "TRIN 双向机械失真")
    s.check("普通日 TRIN 不误报", normal["hit"] is False and normal["level"] == "ok")
    s.check("失真卡含已知边界条目", any("曲面历史不足" in r["name"] for r in hy["rows"]))
    s.check("失真卡不删数据只改读法", "不删数据" in hy["method"])
    # 常驻边界（warn 级 hit=True 的「曲面历史不足」）不算今日命中；
    # info 级动态命中（死源缓存 QVIX 当日落后）仍要算，不能用 level 过滤。
    qvix_stale = [{"key": "qvix_300etf", "name": "QVIX 缓存", "as_of": "2026-12-01",
                   "lag_days": 0, "lag_obs": 0, "fresh": True, "missing": False}]
    hy2 = hy_build(52.0, qvix_stale)
    counted = [r["name"] for r in hy2["rows"] if r["hit"] and not r["always"]]
    s.check("动态命中与长期边界互斥", hy["n_always"] >= 3
            and hy2["n_hit"] == len(counted)
            and "死源缓存 QVIX" in counted
            and "期权逐合约曲面历史不足" not in counted)

    # ---------------------------------------------------------- 附：结构坐标表唯一化
    s.section("附：结构坐标表唯一化（合成数据）")
    from workbench.review.sections import structure as st_mod
    idx = pd.date_range("2026-01-05", periods=80, freq="B")
    rng = np.random.default_rng(7)
    frame = pd.DataFrame(
        {k: np.cumsum(rng.normal(0, 1, len(idx))) for k in st_mod.ANCHOR_KEYS}, index=idx)
    ctx = SectionContext(frame=frame, specs=tuple(x for x in SPECS if x.key in st_mod.ANCHOR_KEYS),
                         lineage=[], raw={}, turning=pd.DataFrame(), reports={}, as_of=idx[-1])
    co = st_mod._coordinates(ctx)
    co_keys = [r["key"] for r in co]
    s.check("坐标表覆盖全部锚点", set(st_mod.ANCHOR_KEYS) <= set(co_keys), str(co_keys))
    s.check("坐标表按键去重", len(co_keys) == len(set(co_keys)))
    s.check("坐标表不带散文副本", all("evidence" not in r for r in co))

    # 分类法：group 互斥且穷尽；story 是跨组视图，显式声明取自哪些分组。
    from workbench.review.catalog import STORY_GROUPS
    from workbench.review.sections import evidence as ev_mod
    frame_all = pd.DataFrame(
        {s.key: np.cumsum(rng.normal(0, 1, len(idx))) for s in SPECS}, index=idx)
    ctx_all = SectionContext(frame=frame_all, specs=SPECS, lineage=[], raw={},
                             turning=pd.DataFrame(), reports={}, as_of=idx[-1])
    ev = ev_mod.build(ctx_all)
    s.check("分组计数与证据表行互斥且穷尽",
            sum(g["n"] for g in ev["groups"]) == len(ev["rows"]) == len(SPECS),
            f"{sum(g['n'] for g in ev['groups'])}/{len(ev['rows'])}/{len(SPECS)}")
    s.check("分组不再给组内倾向", all("lean" not in g for g in ev["groups"]))
    s.check("分组名与 catalog 一致",
            {g["group"] for g in ev["groups"]} == {s.group for s in SPECS})
    cs = st_mod._consensus(ctx_all)
    s.check("故事组显式声明取自分组",
            all(isinstance(c.get("groups"), list) and c["groups"] for c in cs))
    s.check("故事组与 catalog.STORY_GROUPS 对齐",
            [c["group"] for c in cs] == [x[0] for x in STORY_GROUPS])

    # ---------------------------------------------------------- 6/8 归档只增不减
    s.section("6/8 归档只增不减 / 快照同源")
    with temp_dir("wb_review_") as tmp:
        base = {"meta": {"generated_at": "2026-12-08 00:00:00"},
                "sections": {"anomalies": {"rows": [{"name": "A"}, {"name": "B"}]},
                             "evidence": {"stance_counts": {"状态偏热": 1, "状态偏冷": 2},
                                          "verified": [{"key": "a"}],
                                          "conflicts": []},
                             "scorecard": {"n_changed": 0},
                             "hygiene": {"n_hit": 1}}}
        idx = tmp / ARCHIVE_NAME / "index.json"
        idx.parent.mkdir(parents=True, exist_ok=True)
        i1 = _archive_index(base, "2026-12-04", idx)
        i2 = _archive_index(base, "2026-12-07", idx)
        s.check("新增日期不删旧日期", [x["date"] for x in i2] == ["2026-12-07", "2026-12-04"])
        s.check("index.json 落盘一致", json.loads(idx.read_text(encoding="utf-8"))["dates"]
                == ["2026-12-07", "2026-12-04"])
        s.check("index 摘要用两轴字段", i2[0].get("hot") == 1 and i2[0].get("cold") == 2
                and "bull" not in i2[0])
        changed = json.loads(json.dumps(base))
        changed["sections"]["anomalies"]["rows"] = [{"name": "C"}]
        i3 = _archive_index(changed, "2026-12-07", idx)
        s.check("同日重跑覆盖当天且不重复", len(i3) == 2 and i3[0]["top"] == ["C"])
        payload = {"meta": {"as_of": "2026-12-07"}, "sections": {"a": {"title": "A"}}}
        _archive_snapshot(tmp, "2026-12-07", payload)
        snap = tmp / ARCHIVE_NAME / "2026-12-07.json"
        s.check("归档快照可解析且与页面同源", json.loads(snap.read_text(encoding="utf-8")) == payload)
        # index.json 损坏不能把回看入口抹成「只有今天」：从归档文件名恢复历史日。
        (tmp / ARCHIVE_NAME / "2026-11-28.json").write_text("{}", encoding="utf-8")
        (tmp / ARCHIVE_NAME / "2026-12-04.json").write_text("{}", encoding="utf-8")
        idx.write_text("{坏掉的 json", encoding="utf-8")
        i4 = _archive_index(base, "2026-12-07", idx)
        s.check("索引损坏时按归档文件名恢复",
                {"2026-11-28", "2026-12-04", "2026-12-07"} <= {x["date"] for x in i4},
                str([x["date"] for x in i4]))
        idx.write_text(json.dumps({"items": [None, "2026-12-01", {"bad": 1},
                                             {"date": "2026-11-28"}]}), encoding="utf-8")
        i5 = _archive_index(base, "2026-12-07", idx)
        s.check("畸形索引项被过滤且不丢有效历史",
                all(isinstance(x, dict) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", x["date"])
                    for x in i5)
                and {"2026-11-28", "2026-12-04", "2026-12-07"} <= {x["date"] for x in i5},
                str([x.get("date") for x in i5]))

    # ---------------------------------------------------------- 7/8 构建链降级 / 产品契约
    s.section("7/8 零网络构建链与产品契约")
    with temp_dir("wb_review_build_") as tmp:
        out = build_payload(as_of="2026-12-07", data_dir=tmp, do_archive=False)
        s.check("必需键齐全", set(REQUIRED_KEYS) <= set(out))
        s.check("schema 版本", out["schema_version"] == SCHEMA_VERSION)
        s.check("as_of 生效", out["meta"]["as_of"] == "2026-12-07")
        s.check("章节齐全且降级隔离", len(out["sections"]) == len(SECTIONS)
                and all("title" in v for v in out["sections"].values()))
        s.check("schema 声明两轴与已验证键", bool(out["meta"]["axes"]["verified_keys"])
                and "stance" in out["meta"]["axes"] and "odds" in out["meta"]["axes"])
        s.check("结构解读章节存在", isinstance(out["sections"]["structure"].get("lines"), list)
                and isinstance(out["sections"]["structure"].get("consensus"), list))
        from workbench.etf_universe import FUNDS as _ETF_FUNDS
        es = out["sections"].get("etf_share") or {}
        s.check("ETF 份额章节空数据降级不崩",
                es.get("title") == "宽基ETF份额" and es.get("stack") == []
                and len(es.get("fund_retention") or []) == len(_ETF_FUNDS)
                and all(x.get("cur_daily_yi") is None for x in es["fund_retention"])
                and es["lineage"]["n_funds"] == len(_ETF_FUNDS)
                and any("不伪造" in x for x in es.get("lines") or []), str(es)[:200])
        traj = out["sections"].get("trajectory") or {}
        s.check("条件格轨迹空数据降级不崩",
                traj.get("title") == "条件格轨迹" and traj.get("available") is False
                and isinstance(traj.get("cells"), list) and bool(traj.get("reason")),
                str(traj)[:200])
        nar = out["sections"].get("narrative") or {}
        s.check("叙事章节空数据降级且无研究背景线",
                # 2026-12-25 CI 无数据适配：build_report 无 mood_hs300.csv 时抛错，章节走
                # degraded 降级路径（无 cards 键属正常降级形态），degraded=True 即视为通过。
                (nar.get("degraded") or isinstance(nar.get("cards"), list))
                and not nar.get("research_note")
                and all("research" not in cc for cc in nar.get("cards") or []),
                str(nar)[:200])
        s.check("血缘 missing 不混进 n_stale",
                out["sections"]["lineage"]["n_stale"] == 0
                and out["sections"]["lineage"]["n_missing"] == out["sections"]["lineage"]["n_total"]
                and out["sections"]["lineage"]["n_fresh"] == 0)
        s.check("证据表两轴汇总齐全", "stance_counts" in out["sections"]["evidence"]
                and "odds_counts" in out["sections"]["evidence"])
        s.check("失真卡长期边界单列", out["sections"]["hygiene"]["n_always"] >= 3)
        s.check("免责声明进叙事", any(DISCLAIMER in x for x in out["narrative"]))
        s.check("v3 顶层只留 source_keys", "sources" not in out
                and isinstance(out.get("source_keys"), list) and len(out["source_keys"]) > 0)
        s.check("source_keys 与血缘逐项一致",
                out["source_keys"] == [x["key"] for x in out["sections"]["lineage"]["sources"]])
        s.check("血缘截止日不晚于 as_of",
                all((x.get("as_of") or "2026-12-07") <= out["meta"]["as_of"]
                    for x in out["sections"]["lineage"]["sources"]))
        s.check("血缘只保留出处与新鲜度", all(
            set(x) == set(KEEP_FIELDS) for x in out["sections"]["lineage"]["sources"]),
            str([sorted(x) for x in out["sections"]["lineage"]["sources"][:1]]))
        s.check("证据表不再重复散文阅读句", all(
            "reading" not in x for x in out["sections"]["evidence"]["rows"]))
        s.check("异常表不再带坐标与散文副本", all(
            not ({"analogues", "note", "evidence"} & set(x))
            for x in out["sections"]["anomalies"]["rows"]))
        s.check("结构坐标表为唯一历史坐标且无散文副本",
                isinstance(out["sections"]["structure"]["coordinates"], list)
                and all("evidence" not in x for x in out["sections"]["structure"]["coordinates"]))
        s.check("四象限条目不含散文副本", all(
            "evidence" not in i for q in out["sections"]["structure"]["quadrants"]
            for i in q.get("items") or []))
        s.check("jsonable 拒绝 NaN/Inf", jsonable({"a": float("nan"), "b": np.float64(1.2)})
                == {"a": None, "b": 1.2})
        s.check("产物落盘", (tmp / "review_data.json").exists() and (tmp / "review_data.js").exists())
        # P0-0：--no-archive 只算不写，避免「产物更新、归档没更新」的不同源状态。
        with temp_dir("wb_review_nopub_") as tmp2:
            build_payload(as_of="2026-12-07", data_dir=tmp2, do_archive=False, publish=False)
            s.check("--no-archive 不写产物也不写归档",
                    not (tmp2 / "review_data.json").exists()
                    and not (tmp2 / "review_data.js").exists()
                    and not (tmp2 / "review").exists())
        from workbench.review import build as B
        calls = []
        orig = B.build_payload
        B.build_payload = lambda **kw: calls.append(kw)
        try:
            B.main(["--no-archive"])
            B.main([])
        finally:
            B.build_payload = orig
        s.check("CLI --no-archive 不发布", len(calls) == 2 and calls[0]["do_archive"] is False
                and calls[0]["publish"] is False)
        s.check("CLI 默认归档并发布", len(calls) == 2 and calls[1]["do_archive"] is True
                and calls[1]["publish"] is True)
        s.check("Product.validate 通过", products.validate("review", data_dir=tmp) == [],
                str(products.validate("review", data_dir=tmp)))
        s.check("validate_step 通过", products.validate_step("review", data_dir=tmp) == [],
                str(products.validate_step("review", data_dir=tmp)))

    # ---------------------------------------------------------- 8/8 站点/DAG/治理接线
    s.section("8/8 站点 / DAG / 治理接线")
    from workbench.entry import start_site as ss
    from workbench.web import server

    step = ss.BY_KEY.get("review")
    s.check("DAG 有 review 步", step is not None)
    if step:
        s.check("模块与探针", step["module"] == "workbench.review.build" and callable(step["probe"]))
        s.check("depends 闭包", set(step["depends"]) <= set(ss.BY_KEY))
        s.check("lag=0", step["lag"] == 0)
    prod = products.BY_KEY.get("review")
    s.check("Product 归属 review 步", prod is not None and prod.step == "review"
            and prod.file == "review_data.json")
    s.check("Product schema 与契约同步", prod is not None and prod.schema == SCHEMA_VERSION)
    s.check("PAGE_MAP 映射复盘页", server.PAGE_MAP.get("/review.html") == "/web/review.html")
    s.check("data/review/ 白名单放行 JSON", server._data_allowed(["review", "2026-12-07.json"])
            and server._data_allowed(["review", "index.json"]))
    s.check("data/review/ 拒绝 CSV 与穿越", not server._data_allowed(["review", "x.csv"])
            and not server._data_allowed(["review", "..", "core.py"]))

    from tests import governance_gate as G
    s.check("治理白名单含 review 目录", not G.scan_perday_cache_writer(
        'ARCHIVE = DATA / "review"\n(ARCHIVE / f"{date}.json").write_text("{}")'))
    s.check("复盘构建模块不被判成源缓存写点", not G.scan_perday_cache_writer(
        (ROOT / "workbench" / "review" / "build.py").read_text(encoding="utf-8")))
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    s.check("CI 与 AGENTS 都跑本契约", "tests.review_contract" in ci and "tests.review_contract" in agents)
    s.check("设计文档存在且写明 PIT", (ROOT / "docs" / "REVIEW_DESIGN.md").exists()
            and "PIT" in (ROOT / "docs" / "REVIEW_DESIGN.md").read_text(encoding="utf-8"))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
