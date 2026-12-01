# -*- coding: utf-8 -*-
"""R5-04 字段契约：summary schema/键；assertShape/15s/单卡边界静态断言。

运行：python -m tests.frontend_contract
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite

DATA = Path(__file__).resolve().parents[1] / "data"
WEB = Path(__file__).resolve().parents[1] / "web"


def _load_js(path: Path):
    s = path.read_text(encoding="utf-8").strip()
    s = s.split("=", 1)[1].rstrip(";")
    return json.loads(s)


def main() -> int:
    s = Suite("frontend contract")
    mood = DATA / "mood_summary.js"
    opt = DATA / "option_summary.js"
    if not mood.exists() or not opt.exists():
        print("  SKIP  summary 不存在")
        return s.finish()
    m = _load_js(mood)
    o = _load_js(opt)
    s.check("mood schema_version", m.get("schema_version") is not None)
    s.check("mood 必需字段", all(k in m for k in ("data_date", "composite", "panels")))
    s.check("mood 降采样有 n_history", all("n_history" in p for p in m["panels"].values()))
    s.check("option schema_version", o.get("schema_version") == 1, str(o.get("schema_version")))
    s.check("option 必需字段", all(k in o for k in ("meta", "chains")))
    s.check("option summary 单日", len(o["chains"]) == 1)
    chart = (WEB / "lib/chart.js").read_text(encoding="utf-8")
    moodjs = (WEB / "mood.js").read_text(encoding="utf-8")
    optjs = (WEB / "option.js").read_text(encoding="utf-8")
    s.check("assertShape 存在", "function assertShape" in chart)
    s.check("mood 单卡 try", "mood chart failed" in moodjs)
    s.check("option 单卡 try", "option card failed" in optjs)
    s.check("option 15s", "15000" in optjs)
    margin = m.get("macro_panels", {}).get("margin_index", {})
    aux = margin.get("auxiliary") or []
    gaps = [x for x in aux if x.get("gap") is not None]
    s.check("margin 副图 gap 逐日完整", len(gaps) > 1000 and len(aux) > len(margin.get("history", [])),
            f"aux={len(aux)} gap={len(gaps)}")
    s.check("margin 副图用 auxiliary.gap", "aux.map(function(x){ return x.gap" in moodjs)
    start = moodjs.find("function renderMarginIndexChart")
    body = moodjs[start:start + 2200] if start >= 0 else ""
    s.check("margin 副图不按降采样 history 映射", "valByDate" not in body)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
