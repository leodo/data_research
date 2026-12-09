# -*- coding: utf-8 -*-
"""R12：研究校验 -> 卡片元数据（只读 join，不产生方向信号）。

运行：python -m tests.research_cards
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite, temp_dir
from workbench.research import cards as C
from workbench.research import registry as R

ROOT = Path(__file__).resolve().parents[1]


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

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
