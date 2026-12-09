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
        s.check("force 执行四项", out["ran"] and len(out["done"]) == 4, str(out.get("done")))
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
    s.check("总览计数", sec["counts"].get("testable") == 29 and
            sec["counts"].get("unbalanced") == 38, str(sec["counts"]))
    s.check("总览按状态排序", sec["rows"][0]["status"] == "testable" and
            sec["rows"][-1]["status"] != "testable")
    reviewjs = (ROOT / "web" / "review.js").read_text(encoding="utf-8")
    s.check("总览前后端注册", '"verifiability"' in reviewjs and "rvVerifiability" in reviewjs)
    s.check("总览筛选控件", "rvVerifyStatus" in reviewjs and "rvVerifyTable" in reviewjs)


def main() -> int:
    s = Suite("research cards")
    if not (ROOT / "data" / "verifiability.json").exists():
        print("  SKIP  无 data/verifiability.json（CI 正常）")
        return s.finish()

    p = C.build()
    m = p["meta"]
    s.check("available", p.get("available") is True)
    s.check("schema_version", p["schema_version"] == 1)
    s.check("71 序列", m["n_keys"] == len(R.SPECS), f"{m['n_keys']} vs {len(R.SPECS)}")
    s.check("状态计数守恒", sum(m["counts"].values()) == m["n_keys"], str(m["counts"]))
    s.check("状态枚举", set(m["counts"]) <= {"testable", "unbalanced", "low_power", "no_data"},
            str(set(m["counts"])))
    s.check("有赔率组", m["n_odds"] >= 1, str(m["n_odds"]))
    s.check("有 IC 组", m["n_ic"] >= 1, str(m["n_ic"]))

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
    s.check("composite 在表", "composite" in by)

    _overview_case(s, p)

    p2 = C.build()
    s.check("构建确定性", json.dumps(p, sort_keys=True, ensure_ascii=False) ==
            json.dumps(p2, sort_keys=True, ensure_ascii=False))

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

    mood = (ROOT / "web" / "mood.js").read_text(encoding="utf-8")
    daily = (ROOT / "web" / "daily.js").read_text(encoding="utf-8")
    review_html = (ROOT / "web" / "review.html").read_text(encoding="utf-8")
    mood_html = (ROOT / "web" / "mood.html").read_text(encoding="utf-8")
    daily_html = (ROOT / "web" / "daily.html").read_text(encoding="utf-8")
    link_js = (ROOT / "web" / "lib" / "research_link.js").read_text(encoding="utf-8")
    age_js = (ROOT / "web" / "lib" / "research_age.js").read_text(encoding="utf-8")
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
        s.check("降级不写文件", not (Path(empty) / "research_cards.json").exists())
        r = C.publish(data_dir=empty)
        s.check("publish 缺产物不写", r.get("available") is False and
                not (Path(empty) / "research_cards.js").exists())

    _refresh_case(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
