# -*- coding: utf-8 -*-
"""模块化首次引导契约：模块注册表、清单派生、依赖闭包、多模块构建入口。

W4 Phase 2 起，模块/共享 asset 清单从 ``workbench.pages.MODULES`` 派生；
W7 起扩为 core + optional 模块图（sector/option/futures/cb/vix 可构建，
core/storage/us 只读）。本测试锁住：

1. 注册表自洽（id 唯一、页面/asset/DAG 步存在、validate 无问题）；
2. 清单 == ``pages.MODULES``（字段逐项一致）、入库默认清单 == 冷启动最坏估计；
3. ``requires`` 依赖闭包无环，且与 ``STEPS_RAW.depends`` 推导结果一致；
4. 服务端白名单 == ``BUILDABLE_MODULE_IDS``，多模块入口 == 现有 DAG 模块入口；
5. 边际量/consent 口径（asset 已存在不计入、缺失累加、阈值任一超标触发）；
6. 共享层只读与页面接线（sector 用 stockcache 读、不自己抓行情）。

运行：python -m tests.module_contract
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from tests._harness import Suite, patched
from workbench import pages
from workbench.entry.start_site import BY_KEY as STEPS_BY_KEY
from workbench.pages import (
    BUILDABLE_MODULE_IDS,
    BY_KEY as PAGES_BY_KEY,
    MODULE_IDS,
    MODULES as PAGE_MODULES,
    MODULES_BY_ID,
    READ_ONLY_MODULE_IDS,
    dependency_closure,
    validate,
)
from workbench.products import BY_KEY as PRODUCTS_BY_KEY

ROOT = Path(__file__).resolve().parents[1]

# 模块图结构（W7 设计 §3）：core 是默认必须的共享底座，其余 optional。
CORE_ID = "core"
EXPECTED_BUILDABLE = {"sector", "option", "futures", "cb", "vix"}
EXPECTED_READ_ONLY = {"core", "storage", "us"}


def _brief(obj, limit: int = 300) -> str:
    text = str(obj)
    return text if len(text) <= limit else text[:limit] + "…"


def _expect_value_error(fn) -> bool:
    try:
        fn()
    except ValueError:
        return True
    return False


def _expected_requires() -> dict[str, tuple[str, ...]]:
    """按 STEPS_RAW.depends 独立重算模块间依赖（不读 pages.MODULES.requires）。

    - 某模块步骤依赖的 DAG 步若在本模块 steps 内 → 自满足；
    - 若该步属于另一个可构建模块 → 依赖那个模块；
    - 否则属于核心包（core）。
    """
    owners: dict[str, set[str]] = {}
    for spec in PAGE_MODULES:
        for step in spec.steps:
            owners.setdefault(step, set()).add(spec.id)
    order = [m.id for m in PAGE_MODULES]
    expected: dict[str, tuple[str, ...]] = {}
    for spec in PAGE_MODULES:
        if not spec.steps:
            continue
        own = set(spec.steps)
        deps: set[str] = set()
        for step in spec.steps:
            for dep in STEPS_BY_KEY[step].get("depends", ()):
                if dep in own:
                    continue
                other = owners.get(dep, set()) - {spec.id}
                if other:
                    deps |= other
                else:
                    deps.add(CORE_ID)
        expected[spec.id] = tuple(d for d in order if d in deps)
    return expected


def main() -> int:
    s = Suite("module contract")
    from workbench.pipeline.build_module_catalog import (
        ASSETS, DEFAULT_OUT, MODULES as CATALOG_MODULES, _assemble, build, cold_start,
    )
    from workbench.services.module_build import (
        ALLOWED_IDS, ENTRY_MODULES, build_entries,
    )

    s.section("1/7 模块注册表（pages.MODULES）")
    spec_ids = [m.id for m in PAGE_MODULES]
    s.check("模块 id 唯一", len(spec_ids) == len(set(spec_ids)), _brief(spec_ids))
    s.check("模块图 = core + optional", set(spec_ids) == EXPECTED_BUILDABLE | EXPECTED_READ_ONLY,
            f"实际={_brief(sorted(spec_ids))}")
    s.check("可构建模块集合", set(BUILDABLE_MODULE_IDS) == EXPECTED_BUILDABLE,
            _brief(sorted(BUILDABLE_MODULE_IDS)))
    s.check("只读模块集合", set(READ_ONLY_MODULE_IDS) == EXPECTED_READ_ONLY,
            _brief(sorted(READ_ONLY_MODULE_IDS)))
    s.check("MODULE_IDS = 可构建 ∪ 只读",
            MODULE_IDS == BUILDABLE_MODULE_IDS | READ_ONLY_MODULE_IDS
            and MODULE_IDS == set(spec_ids), _brief(sorted(MODULE_IDS)))
    s.check("pages.validate() 通过（声明自洽）", not validate(), _brief(validate()))
    s.check("core 是默认核心包（无按需构建入口）",
            MODULES_BY_ID[CORE_ID].read_only and not MODULES_BY_ID[CORE_ID].requires,
            _brief(MODULES_BY_ID[CORE_ID]))
    s.check("sector 仍挂可构建模块",
            PAGES_BY_KEY["sector"].module == "sector" and "sector" in BUILDABLE_MODULE_IDS,
            f"sector.module={PAGES_BY_KEY['sector'].module!r}")
    s.check("storage 仍挂只读模块",
            PAGES_BY_KEY["storage"].module == "storage" and "storage" in READ_ONLY_MODULE_IDS,
            f"storage.module={PAGES_BY_KEY['storage'].module!r}")
    wiring = [(m.id, PAGES_BY_KEY[m.pages[0]].module) for m in PAGE_MODULES]
    s.check("页面 module 归属与模块 pages 双向一致",
            all(owner == mid for mid, owner in wiring), _brief(wiring))
    buildable_missing = [
        (m.id, {"pages": bool(m.pages), "assets": bool(m.assets),
                "build_step": bool(m.build_step), "desc": bool(m.desc),
                "threshold_mb": m.threshold_mb > 0,
                "threshold_requests": m.threshold_requests > 0})
        for m in PAGE_MODULES if not m.read_only
        if not (m.pages and m.assets and m.build_step and m.desc
                and m.threshold_mb > 0 and m.threshold_requests > 0)
    ]
    s.check("可构建模块声明 pages/assets/build_step/threshold/desc",
            not buildable_missing, _brief(buildable_missing))

    s.section("2/7 清单从 pages.MODULES 派生（字段逐项一致）")
    catalog_ids = [x["id"] for x in CATALOG_MODULES]
    s.check("清单模块 id == BUILDABLE_MODULE_IDS（顺序同注册表）",
            catalog_ids == [m.id for m in PAGE_MODULES if not m.read_only],
            f"{_brief(catalog_ids)} vs {_brief([m.id for m in PAGE_MODULES if not m.read_only])}")
    s.check("只读模块不进入构建清单", not (set(catalog_ids) & set(READ_ONLY_MODULE_IDS)),
            _brief(sorted(set(catalog_ids) & set(READ_ONLY_MODULE_IDS))))
    by_id = {x["id"]: x for x in CATALOG_MODULES}
    mismatches = []
    for spec in PAGE_MODULES:
        if spec.read_only:
            continue
        page = PAGES_BY_KEY[spec.pages[0]]
        expected = {
            "page": page.path,
            "title": spec.title,
            "artifact": page.artifact,
            "assets": list(spec.assets),
            "build_step": spec.build_step,
            "steps": list(spec.steps),
            "requires": list(spec.requires),
            "threshold_mb": spec.threshold_mb,
            "threshold_requests": spec.threshold_requests,
            "desc": spec.desc,
        }
        got = by_id.get(spec.id) or {}
        for field, value in expected.items():
            if got.get(field) != value:
                mismatches.append((spec.id, field, got.get(field), value))
    s.check("清单条目字段 == pages.MODULES 声明", not mismatches, _brief(mismatches))
    declared_assets = sorted({key for spec in PAGE_MODULES for key in spec.assets})
    s.check("ASSETS key 集合 == 模块声明的 asset", sorted(ASSETS) == declared_assets,
            f"ASSETS={_brief(sorted(ASSETS))}；声明={_brief(declared_assets)}")
    meta_ok = all(
        {"kind", "path", "avg_kb", "label", "note"} <= set(meta)
        and meta["kind"] in {"file", "dir", "tree", "glob"}
        and (meta["kind"] == "file" or int(meta.get("expect_files", 0)) > 0)
        for meta in ASSETS.values())
    s.check("每个 asset 有体积元数据（kind/path/avg_kb/label/note）", meta_ok,
            _brief({k: sorted(ASSETS[k]) for k in ASSETS}))
    default = json.loads(DEFAULT_OUT.read_text(encoding="utf-8"))
    s.check("入库默认清单 == cold_start()（派生清单的最坏估计）", default == cold_start(),
            f"disk={_brief(default)}；cold={_brief(cold_start())}")
    default_ids = [x["id"] for x in default.get("modules", [])]
    s.check("默认清单模块与派生清单一致", default_ids == catalog_ids,
            f"{default_ids} vs {catalog_ids}")
    required_fields = {"id", "page", "title", "artifact", "assets", "build_step",
                       "threshold_mb", "threshold_requests", "desc", "requires", "steps",
                       "artifact_ready", "marginal_mb", "est_requests", "est_minutes",
                       "consent_required"}
    s.check("默认清单字段兼容（含 W7 增量 requires/steps）",
            all(required_fields <= set(m) for m in default["modules"]),
            _brief([sorted(required_fields - set(m)) for m in default["modules"]]))
    cat_src = (ROOT / "workbench/pipeline/build_module_catalog.py").read_text(encoding="utf-8")
    s.check("catalog 源码从 workbench.pages 派生", "from workbench.pages import" in cat_src)
    s.check("catalog 不再手写模块条目",
            '"id": "sector"' not in cat_src and '"id": "option"' not in cat_src)

    s.section("3/7 依赖闭包（requires 按 DAG 实际依赖，且无环）")
    for spec in PAGE_MODULES:
        s.check(f"{spec.id}: requires 均存在",
                all(req in MODULES_BY_ID for req in spec.requires),
                _brief([req for req in spec.requires if req not in MODULES_BY_ID]))
    closures = {m.id: dependency_closure(m.id) for m in PAGE_MODULES}
    s.check("依赖闭包可计算且不含自身",
            all(mid not in closure for mid, closure in closures.items()),
            _brief({k: v for k, v in closures.items() if k in v}))
    expected = _expected_requires()
    declared = {m.id: m.requires for m in PAGE_MODULES if m.steps}
    s.check("requires == STEPS_RAW.depends 推导", declared == expected,
            f"声明={_brief(declared)}；DAG={_brief(expected)}")
    s.check("storage 依赖 sector（STEPS storage.depends）",
            tuple(STEPS_BY_KEY["storage"].get("depends", ())) == ("sector",)
            and MODULES_BY_ID["storage"].requires == ("sector",),
            _brief(MODULES_BY_ID["storage"].requires))
    cycle_a = pages.ModuleSpec(id="cycle-a", title="a", pages=("sector",),
                               requires=("cycle-b",))
    cycle_b = pages.ModuleSpec(id="cycle-b", title="b", pages=("cb",),
                               requires=("cycle-a",))
    with patched(pages, MODULES=(cycle_a, cycle_b),
                 MODULES_BY_ID={"cycle-a": cycle_a, "cycle-b": cycle_b}):
        issues = pages.validate()
        s.check("注入依赖环 → validate 报环", any("环" in issue for issue in issues),
                _brief(issues))
        s.check("注入依赖环 → dependency_closure 抛错",
                _expect_value_error(lambda: pages.dependency_closure("cycle-a")))

    s.section("4/7 服务端白名单与多模块 entry 映射")
    s.check("ALLOWED_IDS == BUILDABLE_MODULE_IDS", ALLOWED_IDS == set(BUILDABLE_MODULE_IDS),
            f"{_brief(sorted(ALLOWED_IDS))} vs {_brief(sorted(BUILDABLE_MODULE_IDS))}")
    s.check("只读模块不在构建白名单", not (ALLOWED_IDS & set(READ_ONLY_MODULE_IDS)),
            _brief(sorted(ALLOWED_IDS & set(READ_ONLY_MODULE_IDS))))
    s.check("ENTRY_MODULES 与白名单一一对应", set(ENTRY_MODULES) == ALLOWED_IDS,
            f"映射={_brief(sorted(ENTRY_MODULES))}")
    entry_mismatch = []
    for spec in PAGE_MODULES:
        if spec.read_only:
            continue
        entries = build_entries(spec.id)
        if not entries:
            entry_mismatch.append((spec.id, "空入口"))
            continue
        missing_mod = [entry for entry in entries
                       if importlib.util.find_spec(entry) is None]
        if missing_mod:
            entry_mismatch.append((spec.id, f"不存在入口 {missing_mod}"))
        if spec.steps and spec.steps[-1] != spec.build_step:
            entry_mismatch.append((spec.id, f"steps 末尾 {spec.steps[-1]} != build_step"))
    s.check("每个可构建模块有可导入的现有模块入口", not entry_mismatch, _brief(entry_mismatch))
    dag_entries = {m.id: tuple(STEPS_BY_KEY[step]["module"] for step in m.steps)
                   for m in PAGE_MODULES if m.steps}
    s.check("option/vix/futures/cb 入口 == DAG 模块路径",
            all(ENTRY_MODULES[mid] == dag_entries[mid]
                for mid in ("option", "vix", "futures", "cb")),
            _brief({mid: (ENTRY_MODULES.get(mid), dag_entries.get(mid))
                    for mid in ("option", "vix", "futures", "cb")}))
    s.check("sector 保留专用包装入口",
            ENTRY_MODULES["sector"] == ("workbench.pipeline.build_sector_module",)
            and STEPS_BY_KEY["sector"]["module"] == "workbench.pipeline.build_sector_crowding",
            str(ENTRY_MODULES["sector"]))
    mod_src = (ROOT / "workbench/pipeline/build_sector_module.py").read_text(encoding="utf-8")
    s.check("sector 专用入口复用 build_crowding", "build_crowding.fetch_all" in mod_src)
    s.check("构建服务复用现有 DAG 模块入口（不新增采集脚本）",
            all(entry.startswith("workbench.") for entries in ENTRY_MODULES.values()
                for entry in entries),
            _brief(ENTRY_MODULES))

    s.section("5/7 边际量 / consent / 阈值口径")
    s.check("sector 模块已注册", any(m["id"] == "sector" for m in CATALOG_MODULES))
    s.check("阈值 500MB（sector 口径不变）",
            by_id["sector"]["threshold_mb"] == 500 and by_id["sector"]["threshold_requests"] == 500,
            str(by_id["sector"]["threshold_mb"]))
    obj = build()
    s.check("build() 覆盖全部可构建模块",
            [m["id"] for m in obj["modules"]] == catalog_ids,
            _brief([m["id"] for m in obj["modules"]]))
    marginal_bad = [(m["id"], m["marginal_mb"], m["assets"])
                    for m in obj["modules"]
                    if m["marginal_mb"] < 0
                    or m["marginal_mb"] != round(sum(a["missing_mb"] for a in m["assets"]), 1)]
    s.check("边际量 == 缺失 asset 的 missing_mb 之和", not marginal_bad, _brief(marginal_bad))
    consent_bad = [m["id"] for m in obj["modules"]
                   if m["consent_required"] != ((not m["artifact_ready"]) and (
                       m["marginal_mb"] > m["threshold_mb"]
                       or m["est_requests"] > m.get("threshold_requests", 10**9)))]
    s.check("consent 由边际量或请求数任一超标决定", not consent_bad, _brief(consent_bad))
    s.check("共享 asset 声明存在且非空", all(m["assets"] for m in obj["modules"]))
    present = {key: {"key": key, "label": "l", "note": "n", "present": True,
                     "missing_units": 0, "missing_mb": 0} for key in ASSETS}
    assembled = _assemble(present, {m["id"]: False for m in CATALOG_MODULES})
    s.check("asset 已存在时不计入边际量/请求数",
            all(m["marginal_mb"] == 0 and m["est_requests"] == 0
                for m in assembled["modules"]),
            _brief(assembled["modules"][:1]))
    cold = cold_start()["modules"]
    s.check("冷启动所有 asset 视为缺失",
            all(not a["present"] for m in cold for a in m["assets"]))
    s.check("冷启动边际量 > 0", all(m["marginal_mb"] > 0 for m in cold),
            _brief([(m["id"], m["marginal_mb"]) for m in cold]))

    s.section("6/7 共享层只读与页面接线")
    src = (ROOT / "workbench/pipeline/build_sector_crowding.py").read_text(encoding="utf-8")
    s.check("用 stockcache 读共享层", "stockcache.read" in src)
    s.check("不自己抓行情", "akshare" not in src)
    s.check("不写 mood_*.csv", "mood_" not in src.replace("mood_*.csv", ""))
    s.check("用 write_json_js 出页面产物", "write_json_js" in src)
    html = (ROOT / "web/sector.html").read_text(encoding="utf-8")
    s.check("引入 module_gate", "lib/module_gate.js" in html)
    s.check("避免 readiness 双遮罩", "MODULE_GATE_PAGE" in html)
    gate = (ROOT / "web/lib/module_gate.js").read_text(encoding="utf-8")
    s.check("POST build", "/api/module/build" in gate)
    s.check("轮询 status", "/api/module/status" in gate)
    s.check("暂不建立可记住", "mg_declined_" in gate)

    s.section("7/7 页面/产物引用一致")
    missing_pages = [(m.id, page_key) for m in PAGE_MODULES for page_key in m.pages
                     if page_key not in PAGES_BY_KEY]
    s.check("模块页面都存在", not missing_pages, _brief(missing_pages))
    missing_products = [
        (page_key, product_key)
        for spec in PAGE_MODULES for page_key in spec.pages
        for product_key in PAGES_BY_KEY[page_key].products
        if product_key not in PRODUCTS_BY_KEY
    ]
    s.check("模块页面产物都在 PRODUCTS 注册", not missing_products, _brief(missing_products))
    asset_pages = [(m.id, page_key) for m in PAGE_MODULES for page_key in m.pages
                   if PAGES_BY_KEY[page_key].module != m.id]
    s.check("模块页面 module 归属一致", not asset_pages, _brief(asset_pages))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
