# -*- coding: utf-8 -*-
"""W4 页面注册表契约：``workbench/pages.py`` 与 nav/readiness/products/模块清单对账。

Phase 0 只读对账；Phase 2 起 readiness 运行时与模块清单已从注册表派生，本测试
同时锁住“运行时确实来自 PageSpec/ModuleSpec”，防止退回两套声明。
零网络、不读 data/（全部断言只依赖源码与声明；readiness 用 None 数据目录）。
运行：python -m tests.pages_contract
"""
from __future__ import annotations

import re
from pathlib import Path

from tests._harness import Suite, patched
from workbench import readiness
from workbench.pages import (
    BUILDABLE_MODULE_IDS,
    BY_KEY,
    GROUPS,
    MODULE_IDS,
    MODULES,
    NAV_GROUPS,
    NAV_ITEMS,
    PAGES,
    READINESS,
    READ_ONLY_MODULE_IDS,
    validate,
)
from workbench.products import BY_KEY as PRODUCTS_BY_KEY

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"

# nav.js 保持手写，这里只解析对账（设计明确不生成 nav）。
NAV_GROUP_RE = re.compile(r'\{\s*title:\s*"([^"]+)"\s*,\s*items:\s*\[(.*?)\]\s*\}', re.S)
NAV_ITEM_RE = re.compile(r'\["([^"]*\.html)", "([^"]*)", "([^"]*)"')

# 已知无数据日期的 gated 页面：扫描时刻快照，readiness 只能按存在判定。
# 必须显式登记（带原因），不允许静默跳过“可判 stale”的检查。
NO_DATE_EXCEPTION = {
    "storage": "storage_report.json 是扫描时刻快照（generated_at），无数据日期",
}


def _brief(obj, limit: int = 240) -> str:
    text = str(obj)
    return text if len(text) <= limit else text[:limit] + "…"


def _parse_nav() -> tuple[str, tuple[tuple[str, tuple[tuple[str, str, str], ...]], ...]]:
    nav_js = (WEB / "nav.js").read_text(encoding="utf-8")
    groups = []
    for match in NAV_GROUP_RE.finditer(nav_js):
        items = tuple(NAV_ITEM_RE.findall(match.group(2)))
        groups.append((match.group(1), items))
    return nav_js, tuple(groups)


def main() -> int:
    s = Suite("pages contract")

    s.section("1/6 页面表结构")
    html_pages = {p.name for p in WEB.glob("*.html")}
    spec_paths = {p.path for p in PAGES}
    s.check("web/ 下 HTML 集合 == PAGES 的 path 集合",
            html_pages == spec_paths,
            f"仅 HTML：{_brief(sorted(html_pages - spec_paths))}；"
            f"仅 PAGES：{_brief(sorted(spec_paths - html_pages))}")
    s.check("key 唯一", len({p.key for p in PAGES}) == len(PAGES),
            _brief([p.key for p in PAGES]))
    s.check("path 唯一", len(spec_paths) == len(PAGES), _brief([p.path for p in PAGES]))
    s.check("每个页面 group 都在 GROUPS 内",
            all(p.group in GROUPS for p in PAGES),
            _brief([(p.key, p.group) for p in PAGES if p.group not in GROUPS]))
    issues = validate()
    s.check("pages.validate() 通过（声明自洽）", not issues, _brief(issues))

    s.section("2/6 产物引用（Product 是数据唯一声明）")
    empty_gated = [p.key for p in PAGES if p.gated and not p.products]
    s.check("gated 页面至少一个 product", not empty_gated, _brief(empty_gated))
    missing_products = [(p.key, k) for p in PAGES for k in p.products
                        if k not in PRODUCTS_BY_KEY]
    s.check("PageSpec.products 全部存在于 PRODUCTS", not missing_products,
            _brief(missing_products))
    artifact_mismatch = [
        (p.key, p.artifact, PRODUCTS_BY_KEY[p.products[0]].file)
        for p in PAGES if p.products and p.artifact != PRODUCTS_BY_KEY[p.products[0]].file
    ]
    s.check("artifact == 主产物文件名", not artifact_mismatch, _brief(artifact_mismatch))
    # gated 页面要能判 stale：主产物必须有日期函数；storage 例外显式登记。
    no_date = [
        p.key for p in PAGES
        if p.gated and p.key not in NO_DATE_EXCEPTION
        and not any(PRODUCTS_BY_KEY[k].date_of is not None for k in p.products)
    ]
    s.check("gated 页面主产物可判日期（storage 例外）", not no_date,
            f"无日期且未登记：{_brief(no_date)}")
    exception_still_needed = all(
        p.products and all(PRODUCTS_BY_KEY[k].date_of is None for k in p.products)
        for p in PAGES if p.key in NO_DATE_EXCEPTION
    )
    s.check("登记的无日期例外仍然成立", exception_still_needed,
            _brief({k: list(BY_KEY[k].products) for k in NO_DATE_EXCEPTION if k in BY_KEY}))
    lag_mismatch = [
        (p.key, p.max_lag_days, PRODUCTS_BY_KEY[p.products[0]].max_lag_days)
        for p in PAGES
        if p.products and PRODUCTS_BY_KEY[p.products[0]].date_of is not None
        and p.max_lag_days != PRODUCTS_BY_KEY[p.products[0]].max_lag_days
    ]
    s.check("max_lag_days 复用 Product 口径", not lag_mismatch, _brief(lag_mismatch))

    s.section("3/6 nav.js 对账（手写导航 vs NAV_ITEMS）")
    nav_js, parsed_groups = _parse_nav()
    parsed_flat = tuple(item for _, items in parsed_groups for item in items)
    expected_groups = tuple(
        (group, tuple((p.path, p.icon, p.title) for p in pages))
        for group, pages in NAV_GROUPS
    )
    s.check("nav.js 分组标题与顺序 == GROUPS",
            tuple(group for group, _ in parsed_groups) == GROUPS,
            _brief([group for group, _ in parsed_groups]))
    s.check("nav.js 条目 (path, icon, title) 顺序 == NAV_GROUPS",
            parsed_groups == expected_groups,
            f"nav={_brief(parsed_groups)}；注册表={_brief(expected_groups)}")
    s.check("nav.js 扁平顺序 == NAV_ITEMS", parsed_flat == NAV_ITEMS,
            f"nav={_brief(parsed_flat)}；NAV_ITEMS={_brief(NAV_ITEMS)}")
    s.check("nav.js 条目数 == 页面数", len(parsed_flat) == len(PAGES),
            f"{len(parsed_flat)} vs {len(PAGES)}")
    s.check("nav.js 只声明一次", nav_js.count("var NAV =") == 1,
            str(nav_js.count("var NAV =")))

    s.section("4/6 readiness 对账（页面集合 + 产物映射 + 运行时派生）")
    gated_pages = {p.key: p.artifact for p in PAGES if p.gated}
    s.check("READINESS 派生视图 == gated 页面", READINESS == gated_pages,
            f"READINESS={_brief(READINESS)}；gated={_brief(gated_pages)}")
    s.check("readiness.PAGES 页面集合 == gated 页面",
            set(readiness.PAGES) == set(gated_pages),
            f"readiness={_brief(sorted(readiness.PAGES))}；gated={_brief(sorted(gated_pages))}")
    s.check("readiness.PAGES 产物映射 == READINESS",
            dict(readiness.PAGES) == READINESS,
            f"readiness={_brief(readiness.PAGES)}；READINESS={_brief(READINESS)}")
    # Phase 2：运行时页面集合由 PageSpec 派生（patch 注册表即改变输出，证明不是旧字典）。
    s.check("readiness.pages_status 页面集合 == gated 页面",
            set(readiness.pages_status(None)) == set(gated_pages),
            _brief(sorted(readiness.pages_status(None))))
    with patched(readiness, PAGE_SPECS=(BY_KEY["mood"],)):
        derived = set(readiness.pages_status(None))
    s.check("readiness 运行时页面集合取自 PageSpec（可替换证明派生）",
            derived == {"mood"}, _brief(sorted(derived)))
    snap = readiness.snapshot([], {}, today="2026-12-09")
    s.check("snapshot.pages 集合 == gated 页面", set(snap["pages"]) == set(gated_pages),
            _brief(sorted(snap["pages"])))
    s.check("snapshot 页面保留旧字段 file/ready",
            all("file" in v and "ready" in v for v in snap["pages"].values()),
            _brief(list(snap["pages"].values())[:1]))
    s.check("snapshot 页面新增 state/as_of/age_days/stale",
            all({"state", "as_of", "age_days", "stale"} <= set(v)
                for v in snap["pages"].values()),
            _brief(list(snap["pages"].values())[:1]))

    s.section("5/6 模块对账（MODULE_IDS vs module_build.ALLOWED_IDS）")
    from workbench.services.module_build import ALLOWED_IDS
    s.check("模块 id 唯一", len({m.id for m in MODULES}) == len(MODULES),
            _brief([m.id for m in MODULES]))
    s.check("可构建模块 == module_build.ALLOWED_IDS",
            set(BUILDABLE_MODULE_IDS) == set(ALLOWED_IDS),
            f"pages={_brief(sorted(BUILDABLE_MODULE_IDS))}；ALLOWED_IDS={_brief(sorted(ALLOWED_IDS))}")
    s.check("MODULE_IDS = 可构建 ∪ 只读",
            MODULE_IDS == BUILDABLE_MODULE_IDS | READ_ONLY_MODULE_IDS,
            _brief(sorted(MODULE_IDS)))
    s.check("只读模块没有 build_step",
            all(m.build_step == "" for m in MODULES if m.id in READ_ONLY_MODULE_IDS),
            _brief([(m.id, m.build_step) for m in MODULES if m.id in READ_ONLY_MODULE_IDS]))
    s.check("sector 页面挂可构建模块",
            BY_KEY["sector"].module == "sector" and "sector" in BUILDABLE_MODULE_IDS,
            f"sector.module={BY_KEY['sector'].module!r}")
    s.check("storage 页面挂只读模块",
            BY_KEY["storage"].module == "storage" and "storage" in READ_ONLY_MODULE_IDS,
            f"storage.module={BY_KEY['storage'].module!r}")

    s.section("6/6 单一事实源（Phase 2：readiness/模块清单已派生）")
    pages_src = (ROOT / "workbench" / "pages.py").read_text(encoding="utf-8")
    s.check("pages.py 无文件写入/删除调用",
            not re.search(r"\.write_text\(|\bopen\(|\.unlink\(|\brmtree\(", pages_src),
            "pages.py 应只做声明")
    s.check("pages.py 不耦合运行时模块",
            not re.search(r"^\s*(?:from|import)\s+workbench\.(?:readiness|entry|services)",
                          pages_src, re.M),
            "pages.py 不应 import readiness/entry/services")
    readiness_src = (ROOT / "workbench" / "readiness.py").read_text(encoding="utf-8")
    s.check("readiness 从 workbench.pages 派生（Phase 2 已切换）",
            "from workbench.pages import" in readiness_src,
            "readiness.py 应 import workbench.pages")
    s.check("readiness 不再硬编码页面产物文件名",
            not re.search(r'"(?:home_summary|mood_data|review_data|sector_crowding|'
                          r'storage_report|daily_report|futures_data|cb_data|'
                          r'option_chain|vix_panel|index_data)\.json"', readiness_src),
            "readiness.py 不应再维护第二份页面→文件清单")
    catalog_src = (ROOT / "workbench/pipeline/build_module_catalog.py").read_text(
        encoding="utf-8")
    s.check("模块清单从 workbench.pages 派生",
            "from workbench.pages import" in catalog_src,
            "build_module_catalog.py 应 import workbench.pages")
    s.check("nav.js 仍手写、不引用 pages.py", "workbench.pages" not in nav_js)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
