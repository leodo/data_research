# -*- coding: utf-8 -*-
"""模块化首次引导契约：清单边际量、白名单、共享层只读、页面接线。

W4 Phase 2 起，模块/共享 asset 清单从 ``workbench.pages.MODULES`` 派生：
本测试既保留旧断言（边际量/consent/白名单/只读接线），也锁住“派生清单 == 注册表”
与“入库默认清单 == 冷启动最坏估计”，防止两套声明再次漂移。

运行：python -m tests.module_contract
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite
from workbench.pages import (
    BUILDABLE_MODULE_IDS,
    BY_KEY as PAGES_BY_KEY,
    MODULES as PAGE_MODULES,
    READ_ONLY_MODULE_IDS,
)

ROOT = Path(__file__).resolve().parents[1]


def _brief(obj, limit: int = 300) -> str:
    text = str(obj)
    return text if len(text) <= limit else text[:limit] + "…"


def main() -> int:
    s = Suite("module contract")

    s.section("1/5 模块清单")
    from workbench.pipeline.build_module_catalog import ASSETS, DEFAULT_OUT, MODULES, build, cold_start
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

    s.section("2/5 清单从 pages.MODULES 派生（单一事实源）")
    catalog_ids = {x["id"] for x in MODULES}
    s.check("清单模块 id == BUILDABLE_MODULE_IDS", catalog_ids == set(BUILDABLE_MODULE_IDS),
            f"清单={_brief(sorted(catalog_ids))}；可构建={_brief(sorted(BUILDABLE_MODULE_IDS))}")
    s.check("只读模块不进入构建清单", not (catalog_ids & set(READ_ONLY_MODULE_IDS)),
            _brief(sorted(catalog_ids & set(READ_ONLY_MODULE_IDS))))
    by_id = {x["id"]: x for x in MODULES}
    mismatches = []
    for spec in PAGE_MODULES:
        if spec.read_only:
            continue
        page = PAGES_BY_KEY[spec.pages[0]]
        got = by_id.get(spec.id) or {}
        expected = {
            "page": page.path,
            "title": spec.title,
            "artifact": page.artifact,
            "assets": list(spec.assets),
            "build_step": spec.build_step,
            "threshold_mb": spec.threshold_mb,
            "threshold_requests": spec.threshold_requests,
            "desc": spec.desc,
        }
        for field, value in expected.items():
            if got.get(field) != value:
                mismatches.append((spec.id, field, got.get(field), value))
    s.check("清单条目字段 == pages.MODULES 声明", not mismatches, _brief(mismatches))

    s.section("3/5 共享 asset 集合从 pages.MODULES 派生")
    declared_assets = sorted({key for spec in PAGE_MODULES for key in spec.assets})
    s.check("ASSETS key 集合 == 模块声明的 asset", sorted(ASSETS) == declared_assets,
            f"ASSETS={_brief(sorted(ASSETS))}；声明={_brief(declared_assets)}")
    meta_fields = {"kind", "path", "avg_kb", "label", "note"}
    bad_meta = [k for k in ASSETS if not meta_fields <= set(ASSETS[k])]
    s.check("每个 asset 有体积元数据", not bad_meta, _brief(bad_meta))
    default = json.loads(DEFAULT_OUT.read_text(encoding="utf-8"))
    s.check("入库默认清单 == cold_start()（派生清单的最坏估计）", default == cold_start(),
            f"disk={_brief(default)}；cold={_brief(cold_start())}")
    default_ids = [x["id"] for x in default.get("modules", [])]
    s.check("默认清单模块与派生清单一致", default_ids == [x["id"] for x in MODULES],
            f"{default_ids} vs {[x['id'] for x in MODULES]}")
    cat_src = (ROOT / "workbench/pipeline/build_module_catalog.py").read_text(encoding="utf-8")
    s.check("catalog 源码从 workbench.pages 派生", "from workbench.pages import" in cat_src)
    s.check("catalog 不再手写模块条目", '"id": "sector"' not in cat_src)

    s.section("4/5 服务端白名单")
    from workbench.services.module_build import ALLOWED_IDS
    s.check("仅 sector 在白名单", ALLOWED_IDS == {"sector"}, str(ALLOWED_IDS))

    s.section("5/5 共享层只读与页面接线")
    src = (ROOT / "workbench/pipeline/build_sector_crowding.py").read_text(encoding="utf-8")
    s.check("用 stockcache 读共享层", "stockcache.read" in src)
    s.check("不自己抓行情", "akshare" not in src)
    s.check("不写 mood_*.csv", "mood_" not in src.replace("mood_*.csv", ""))
    s.check("用 write_json_js 出页面产物", "write_json_js" in src)
    modsrc = (ROOT / "workbench/pipeline/build_sector_module.py").read_text(encoding="utf-8")
    s.check("复用 build_crowding 抓取", "build_crowding.fetch_all" in modsrc)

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
