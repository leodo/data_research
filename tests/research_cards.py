# -*- coding: utf-8 -*-
"""R12：研究校验 -> 卡片元数据（只读 join，不产生方向信号）。

运行：python -m tests.research_cards
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from unittest import mock

from tests._harness import Suite, temp_dir
from workbench.research import cards as C
from workbench.research import experiment as X
from workbench.research import refresh as RF
from workbench.research import registry as R
from workbench.review.sections import verifiability as VS

ROOT = Path(__file__).resolve().parents[1]


def _sha1_case(s: Suite) -> None:
    """cards_sha1 契约（不依赖生产 data/，CI 无数据时也跑）。"""
    payload = {
        "schema_version": 1,
        "available": True,
        "meta": {"as_of": "2026-12-10", "cards_sha1": None},
        "aliases": {"below_net": "below_net_ratio"},
        "by_key": {"below_net_ratio": {"key": "below_net_ratio", "status": "unbalanced"}},
    }
    h = C.cards_sha1(payload)
    s.check("cards_sha1 64 位 hex", len(h) == 64 and
            all(c in "0123456789abcdef" for c in h), h)
    s.check("cards_sha1 同内容稳定", h == C.cards_sha1(json.loads(json.dumps(payload))))
    s.check("cards_sha1 canonical 忽略插入顺序", h == C.cards_sha1(
        {"by_key": payload["by_key"], "aliases": payload["aliases"]}))
    s.check("cards_sha1 覆盖 aliases", h != C.cards_sha1(
        {**payload, "aliases": {"below_net": "bottom_score"}}))
    s.check("cards_sha1 覆盖 by_key", h != C.cards_sha1(
        {**payload, "by_key": {**payload["by_key"],
                               "below_net_ratio": {"key": "below_net_ratio",
                                                   "status": "verified"}}}))
    s.check("cards_sha1 忽略 meta/非哈希字段", h == C.cards_sha1(
        {"schema_version": 9, "meta": {"as_of": "1999-01-01"},
         "aliases": payload["aliases"], "by_key": payload["by_key"]}))
    empty = C.cards_sha1({"aliases": {}, "by_key": {}})
    s.check("cards_sha1 空 payload 确定且异于非空",
            len(empty) == 64 and empty != h, empty)


def _refresh_case(s: Suite) -> None:
    s.check("周键", RF.week_key(date(2026, 12, 10)) == "2026-W50",
            RF.week_key(date(2026, 12, 10)))
    s.check("到期判定", RF.due(None, date(2026, 12, 10)) and
            not RF.due("2026-W50", date(2026, 12, 10)))
    spec = X.ExperimentSpec.from_json(ROOT / "specs" / "odds_2026Q4.json")
    s.check("首跑必重跑", RF.needs_rerun(spec, {}, None))
    s.check("同 spec/data 不重跑",
            not RF.needs_rerun(spec, {"spec_sha1": spec.sha1(), "data_sha1": "x"}, "x"))
    s.check("数据变重跑",
            RF.needs_rerun(spec, {"spec_sha1": spec.sha1(), "data_sha1": "x"}, "y"))
    with temp_dir() as tmp:
        p = RF.plan(date(2026, 12, 10), tmp)
        s.check("首次计划含周频", p["due"] and
                any(i["task"] == "verifiability" for i in p["items"]), str(p["items"]))
        RF.save_state({"last_week": "2026-W50"}, tmp)
        s.check("state 往返", RF.load_state(tmp).get("last_week") == "2026-W50")
        p2 = RF.plan(date(2026, 12, 10), tmp)
        s.check("同周不再跑", p2["due"] is False and p2["items"] == [], str(p2))
        s.check("dry-run 不写 state", RF.run(date(2026, 12, 10), tmp, dry_run=True).get("ran") is False)
        with mock.patch.object(RF.VF, "build_map", return_value={"meta": {"n_series": 71}}), \
                mock.patch.object(RF.VF, "write"), \
                mock.patch("workbench.research.runner.run"), \
                mock.patch("workbench.research.runner_alt.run"), \
                mock.patch.object(RF.C, "publish"):
            out = RF.run(date(2026, 12, 10), tmp, force=True)
        # V3-P9 后周频计划含 trajectory 项（tmp 目录缺输入时降级为 reason 条目，仍计一项）。
        s.check("force 执行五项（含 trajectory）", out["ran"] and len(out["done"]) == 5,
                str(out.get("done")))
        s.check("执行后写 state", RF.load_state(tmp).get("last_week") == "2026-W50")
    daily_py = (ROOT / "workbench" / "pipeline" / "build_daily_report.py").read_text(encoding="utf-8")
    s.check("daily 先周刷后发布",
            daily_py.index("run_if_due()") < daily_py.index("publish_research_cards()"))


def _overview_case(s: Suite, payload: dict) -> None:
    class Ctx:
        def payload(self, name):
            return payload if name == "research_cards" else {}

    sec = VS.build(Ctx())
    s.check("总览 71 行", len(sec["rows"]) == 71, str(len(sec["rows"])))
    # 2026-12-16 重冻结：数据推进至 2026-12-15 后 verifiability 计数漂移
    # （testable 29→30、unbalanced 38→37），与 l1_golden 重冻结同类维护；对照实验证明
    # 该 FAIL 与 V3 改动无关（stash refresh.py 后同样失败）。
    s.check("总览计数", sec["counts"].get("testable") == 30 and
            sec["counts"].get("unbalanced") == 37, str(sec["counts"]))
    s.check("总览按状态排序", sec["rows"][0]["status"] == "testable" and
            sec["rows"][-1]["status"] != "testable")
    reviewjs = (ROOT / "web" / "review.js").read_text(encoding="utf-8")
    s.check("总览前后端注册", '"verifiability"' in reviewjs and "rvVerifiability" in reviewjs)
    s.check("总览筛选控件", "rvVerifyStatus" in reviewjs and "rvVerifyTable" in reviewjs)
    _split_case(s, payload)


def _split_case(s: Suite, payload: dict) -> None:
    """拆单卡口径（2026-12-12）：一个 canonical 行挂多条 l0 序列时，
    两个消费端（日报 _research_for / 叙事 research_line）都必须按序列分别计数，
    不得把两张卡的 D2 格混成一个数、也不得原样重复打印相同条目。纯函数、无需数据。
    """
    from workbench.pipeline import build_daily_report as BDF
    from workbench.review.sections import narrative as SN

    research = {"available": True, "aliases": {"rp": "erp", "erp_attrib": "erp"},
                "by_key": {"erp": {
                    "status": "unbalanced", "mde_pp": 3.53, "balance": 0.224,
                    "odds": {"cells": {"20": {"state": "insufficient",
                                              "effect_pp": -0.25, "q": None}}},
                    "conditional": {"entries": [
                        {"l0_key": "erp_attrib", "a2_tier": "secondary",
                         "a2_cell": "高波动", "a2_horizon": 20, "a2_sign": 1,
                         "d2_cells": [{"state": "高波动", "horizon": 20,
                                       "edge_pp": 23.6, "q_cond": 0.0,
                                       "direction": 1, "n_signal": 68},
                                      {"state": "底部共振>=60", "horizon": 60,
                                       "edge_pp": 39.2, "q_cond": 0.0,
                                       "direction": 1, "n_signal": 55}],
                         "d8": [{"target": "zz500", "sig": True},
                                {"target": "cyb", "sig": True}]},
                        {"l0_key": "rp", "a2_tier": "secondary",
                         "a2_cell": "高波动", "a2_horizon": 20, "a2_sign": 1,
                         "d2_cells": [{"state": "高波动", "horizon": 20,
                                       "edge_pp": 23.6, "q_cond": 0.0,
                                       "direction": 1, "n_signal": 68},
                                      {"state": "底部共振>=60", "horizon": 60,
                                       "edge_pp": 39.2, "q_cond": 0.0,
                                       "direction": 1, "n_signal": 55}],
                         "d8": [{"target": "zz500", "sig": True},
                                {"target": "cyb", "sig": True}]}]}}},
                "meta": {"as_of": "2026-12-11", "conditional": {}}}
    cond = (BDF._research_for("rp", research) or {}).get("conditional") or {}
    s.check("日报 _research_for 按序列拆分（n_series=2）",
            cond.get("n_series") == 2, str(cond))
    s.check("日报每序列单独计数（各 2 格，不是混成 4）",
            [x.get("n_d2_cells") for x in cond.get("series") or []] == [2, 2],
            str(cond.get("series")))
    s.check("日报 tiers 去重（不再重复 secondary）",
            cond.get("tiers") == ["SECONDARY"], str(cond.get("tiers")))
    s.check("日报 series 带来源 l0_key",
            [x.get("l0_key") for x in cond.get("series") or []] == ["erp_attrib", "rp"],
            str(cond.get("series")))
    line = SN.research_line(research["by_key"]["erp"])
    s.check("叙事研究背景行标注来源序列",
            "[erp_attrib]" in line and "[rp]" in line, line)
    # 夹具：2 条序列 × 每条 2 个 D2 格 = 4 次；拆开后各自带来源标签，
    # 旧口径会把两条内容相同的 entry 原样打印两遍（无标签、无法区分）。
    s.check("叙事研究背景行 D2 格数与来源标签一一对应",
            line.count("D2 存活格") == 4
            and line.count("[erp_attrib]") == 1 and line.count("[rp]") == 1, line)
    bal = BDF._balance_research("rp", research)
    s.check("日报 balance 佐证按序列标明来源",
            "erp_attrib：" in bal and "rp：" in bal, bal)
    s.check("日报 balance 佐证每序列各 2 格",
            bal.count("×2") == 2 and "×4" not in bal, bal)
    # 单序列行不得加来源噪音。
    single = {"available": True, "aliases": {},
              "by_key": {"part_rate": {
                  "status": "testable", "mde_pp": 3.46, "balance": 0.656,
                  "conditional": {"entries": [
                      {"l0_key": "margin_participation", "a2_tier": "primary",
                       "a2_cell": "低波动", "a2_horizon": 60, "a2_sign": -1,
                       "d2_cells": [{"state": "低波动", "horizon": 60,
                                     "edge_pp": 30.8, "q_cond": 0.0,
                                     "direction": -1, "n_signal": 90}],
                       "d8": [{"target": "zz500", "sig": True}]}]}}},
              "meta": {"as_of": "2026-12-11", "conditional": {}}}
    c1 = (BDF._research_for("part_rate", single) or {}).get("conditional") or {}
    s.check("单序列行 n_series=1", c1.get("n_series") == 1, str(c1))
    s.check("单序列 balance 佐证不带来源前缀",
            BDF._balance_research("part_rate", single).startswith("A2 预登记"),
            BDF._balance_research("part_rate", single))
    s.check("单序列研究背景行不带来源标签",
            "[" not in SN.research_line(single["by_key"]["part_rate"]),
            SN.research_line(single["by_key"]["part_rate"]))


def main() -> int:
    s = Suite("research cards")
    _sha1_case(s)
    if not (ROOT / "data" / "verifiability.json").exists():
        print("  SKIP  无 data/verifiability.json（CI 正常）")
        return s.finish()

    p = C.build()
    m = p["meta"]
    s.check("available", p.get("available") is True)
    s.check("schema_version", p["schema_version"] == 1)
    s.check("旧 meta 字段保留",
            {"as_of", "verifiability_as_of", "odds_as_of", "ic_as_of", "n_keys",
             "counts", "n_odds", "n_ic", "note"} <= set(m), str(sorted(m)))
    s.check("meta.cards_sha1 存在且可复算",
            m.get("cards_sha1") == C.cards_sha1(p) and len(m["cards_sha1"]) == 64,
            str(m.get("cards_sha1")))
    s.check("71 序列", m["n_keys"] == len(R.SPECS), f"{m['n_keys']} vs {len(R.SPECS)}")
    s.check("状态计数守恒", sum(m["counts"].values()) == m["n_keys"], str(m["counts"]))
    s.check("状态枚举", set(m["counts"]) <= {"testable", "unbalanced", "low_power", "no_data"},
            str(set(m["counts"])))
    s.check("有赔率组", m["n_odds"] >= 1, str(m["n_odds"]))
    s.check("有 IC 组", m["n_ic"] >= 1, str(m["n_ic"]))
    s.check("有事件组", m["n_event"] >= 1, str(m["n_event"]))
    ev = m.get("evidence") or {}
    s.check("evidence 含 confirmatory/family/exploratory",
            {"confirmatory", "family", "exploratory"} <= set(ev), str(sorted(ev)))
    s.check("confirmatory n_verified 为 0",
            (ev.get("confirmatory") or {}).get("n_verified") == 0, str(ev.get("confirmatory")))
    s.check("family q_min 在 [0,1]",
            isinstance((ev.get("family") or {}).get("q_min"), (int, float))
            and 0 <= ev["family"]["q_min"] <= 1, str(ev.get("family")))

    by = p["by_key"]
    s.check("别名指向已注册 key",
            all(c in by for c in p["aliases"].values()), str(p["aliases"]))
    s.check("破净别名", p["aliases"].get("below_net") == "below_net_ratio")
    s.check("两融安全垫别名", p["aliases"].get("margin_index") == "safety_gap")
    s.check("风险溢价别名", p["aliases"].get("rp") == "erp")

    states = {str(c.get("state")) for it in by.values()
              for c in ((it.get("odds") or {}).get("cells") or {}).values()}
    s.check("赔率状态枚举", states <= {"verified", "weak", "null", "insufficient", "n/a"},
            str(states))
    cell = (by["below_net_ratio"]["odds"]["cells"])["20"]
    s.check("破净 20 日样本不足", cell["state"] == "insufficient", str(cell))
    s.check("赔率带审计日", bool(by["below_net_ratio"]["odds"]["as_of"]))
    s.check("pcr 有 IC", "ic" in by["pcr"] and "20" in by["pcr"]["ic"]["cells"])
    s.check("破净有 60 日事件证据",
            "event" in by["below_net_ratio"]
            and by["below_net_ratio"]["event"]["cells"][0]["h"] == 60,
            str(by["below_net_ratio"].get("event")))
    s.check("composite 在表", "composite" in by)

    cond_rows = [it for it in by.values() if it.get("conditional")]
    s.check("conditional 块挂在 canonical 行", len(cond_rows) >= 3, str(len(cond_rows)))
    if cond_rows:
        allc = [e for it in cond_rows for e in it["conditional"]["entries"]]
        keys = {e["l0_key"] for e in allc}
        a2keys = {"margin_participation", "rp", "erp_attrib", "qschsl"}
        s.check("A2 四格都在条件块", a2keys <= keys, str(sorted(keys)))
        s.check("A2 四格都有 tier",
                all(e.get("a2_tier") for e in allc if e["l0_key"] in a2keys),
                str([(e["l0_key"], e.get("a2_tier")) for e in allc if e["l0_key"] in a2keys]))
        s.check("meta.conditional 协议块",
                (p["meta"].get("conditional") or {}).get("spec") == "directional_oos_v1"
                and bool((p["meta"].get("conditional") or {}).get("pass_rule")),
                str(p["meta"].get("conditional")))
        s.check("n_conditional 与挂载行数一致",
                p["meta"].get("n_conditional") == len(cond_rows))
        # 拆单卡口径（2026-12-12）：一个 canonical 行挂多条 l0 序列时，
        # entries 必须逐条保留 l0_key，供消费端按序列分别计数。
        multi = [it for it in cond_rows
                 if len({e.get("l0_key") for e in it["conditional"]["entries"]}) > 1]
        s.check("多序列 canonical 行的 entries 各带 l0_key",
                all(all(e.get("l0_key") for e in it["conditional"]["entries"])
                    for it in multi),
                str([(it["key"], [e.get("l0_key") for e in it["conditional"]["entries"]])
                     for it in multi]))
        s.check("rp 与 erp_attrib 同映射 erp（合并而非覆盖）",
                (not multi) or any(
                    {e.get("l0_key") for e in it["conditional"]["entries"]}
                    >= {"rp", "erp_attrib"} for it in multi),
                str([(it["key"], [e.get("l0_key") for e in it["conditional"]["entries"]])
                     for it in multi]))

    _overview_case(s, p)

    p2 = C.build()
    s.check("构建确定性", json.dumps(p, sort_keys=True, ensure_ascii=False) ==
            json.dumps(p2, sort_keys=True, ensure_ascii=False))
    s.check("cards_sha1 构建稳定", C.cards_sha1(p) == C.cards_sha1(p2))

    with temp_dir() as tmp:
        size = C.write(p, data_dir=tmp)
        js_path = Path(tmp) / "research_cards.js"
        json_path = Path(tmp) / "research_cards.json"
        raw = json_path.read_text(encoding="utf-8")
        js = js_path.read_text(encoding="utf-8")
        s.check("写 json/js", js_path.exists() and json_path.exists(), str(size))
        s.check("js 前缀", js.startswith("window.RESEARCH_CARDS=") and js.endswith(";"))
        s.check("js/json 同源", js[len("window.RESEARCH_CARDS="):-1] == raw)
        s.check("JSON 可解析", json.loads(raw)["schema_version"] == 1)
        s.check("落盘含 cards_sha1", json.loads(raw)["meta"].get("cards_sha1") ==
                m["cards_sha1"])

    mood = (ROOT / "web" / "mood.js").read_text(encoding="utf-8")
    daily = (ROOT / "web" / "daily.js").read_text(encoding="utf-8")
    review_html = (ROOT / "web" / "review.html").read_text(encoding="utf-8")
    mood_html = (ROOT / "web" / "mood.html").read_text(encoding="utf-8")
    daily_html = (ROOT / "web" / "daily.html").read_text(encoding="utf-8")
    link_js = (ROOT / "web" / "lib" / "research_link.js").read_text(encoding="utf-8")
    age_js = (ROOT / "web" / "lib" / "research_age.js").read_text(encoding="utf-8")
    # W6 正在把「卡片/日报 → 复盘」链接迁到 web/lib/research/cards.js
    # （页面改为 WB.research.auditHref(...)）；迁移前后两种布局都要能过。
    cards_lib = ROOT / "web" / "lib" / "research" / "cards.js"
    if cards_lib.exists():
        cards_lib_js = cards_lib.read_text(encoding="utf-8")
        s.check("卡片/日报链到复盘", "review.html?k=" in cards_lib_js and
                "auditHref(" in mood and "auditHref(" in daily)
        s.check("mood 先加载研究库", "lib/research/cards.js" in mood_html and
                mood_html.index("lib/research_age.js") <
                mood_html.index("lib/research/cards.js") < mood_html.index('src="mood.js"'))
        s.check("daily 先加载研究库", "lib/research/cards.js" in daily_html and
                daily_html.index("lib/research_age.js") <
                daily_html.index("lib/research/cards.js") < daily_html.index('src="daily.js"'))
    else:
        s.check("卡片/日报链到复盘", "review.html?k=" in mood and "review.html?k=" in daily)
    s.check("过期唯一实现", "researchIsStale" in age_js and "RESEARCH_STALE_DAYS" in age_js)
    s.check("mood 先加载 age", "lib/research_age.js" in mood_html and
            mood_html.index("lib/research_age.js") < mood_html.index('src="mood.js"'))
    s.check("daily 先加载 age", "lib/research_age.js" in daily_html and
            daily_html.index("lib/research_age.js") < daily_html.index('src="daily.js"'))
    s.check("复盘加载高亮脚本", "lib/research_link.js" in review_html)
    s.check("高亮按 key 定位", "可检验性" in link_js and "n_eff" in link_js and
            "location.search" in link_js)

    with temp_dir() as empty:
        q = C.build(data_dir=empty, allow_missing=True)
        s.check("缺产物降级", q.get("available") is False and q["meta"]["n_keys"] == 0,
                str(q.get("meta")))
        s.check("降级 cards_sha1 为 None", q["meta"].get("cards_sha1") is None,
                str(q["meta"].get("cards_sha1")))
        s.check("降级不写文件", not (Path(empty) / "research_cards.json").exists())
        r = C.publish(data_dir=empty)
        s.check("publish 缺产物不写", r.get("available") is False and
                not (Path(empty) / "research_cards.js").exists())

    _refresh_case(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
