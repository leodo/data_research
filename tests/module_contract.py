# -*- coding: utf-8 -*-
"""模块化首次引导契约：清单边际量、白名单、共享层只读、页面接线。

运行：python -m tests.module_contract
"""
from __future__ import annotations

import ast
from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("module contract")

    s.section("1/4 模块清单")
    from workbench.pipeline.build_module_catalog import MODULES, ASSETS, build
    s.check("sector 模块已注册", any(m["id"] == "sector" for m in MODULES))
    s.check("阈值 500MB", any(m.get("threshold_mb") == 500 for m in MODULES))
    obj = build()
    m = obj["modules"][0]
    s.check("边际量非负", m["marginal_mb"] >= 0, str(m["marginal_mb"]))
    s.check("consent 由边际量或请求数决定",
            m["consent_required"] == ((not m["artifact_ready"]) and (
                m["marginal_mb"] > m["threshold_mb"] or
                m["est_requests"] > m.get("threshold_requests", 10**9))))
    s.check("共享 asset 声明存在",
            all(a["key"] in ASSETS for a in m["assets"]) and len(m["assets"]) >= 2)

    s.section("2/4 服务端白名单")
    from workbench.services.module_build import ALLOWED_IDS, _write_status
    s.check("仅 sector 在白名单", ALLOWED_IDS == {"sector"}, str(ALLOWED_IDS))

    s.section("3/4 共享层只读")
    src = (ROOT / "workbench/pipeline/build_sector_crowding.py").read_text(encoding="utf-8")
    s.check("用 stockcache 读共享层", "stockcache.read" in src)
    s.check("不自己抓行情", "akshare" not in src)
    s.check("不写 mood_*.csv", "mood_" not in src.replace("mood_*.csv", ""))
    s.check("用 write_json_js 出页面产物", "write_json_js" in src)
    modsrc = (ROOT / "workbench/pipeline/build_sector_module.py").read_text(encoding="utf-8")
    s.check("复用 build_crowding 抓取", "build_crowding.fetch_all" in modsrc)

    s.section("4/4 页面接线")
    html = (ROOT / "web/sector.html").read_text(encoding="utf-8")
    s.check("引入 module_gate", "lib/module_gate.js" in html)
    s.check("避免 readiness 双遮罩", "MODULE_GATE_PAGE" in html)
    gate = (ROOT / "web/lib/module_gate.js").read_text(encoding="utf-8")
    s.check("POST build", "/api/module/build" in gate)
    s.check("轮询 status", "/api/module/status" in gate)
    s.check("暂不建立可记住", "mg_declined_" in gate)

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
