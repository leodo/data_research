# -*- coding: utf-8 -*-
"""页面/模块注册表：W4 Phase 0 的单一事实源声明（只读对账，不切换运行时）。

设计见 ``docs/design/SINGLE_SOURCE_REGISTRY.md``。Phase 0 只新增本文件：导航仍手写在
``web/nav.js``、页面就绪仍由 ``workbench/readiness.py`` 判定、数据产物契约仍在
``workbench/products.py``；``tests.pages_contract`` 把本表与这三套旧来源逐项对账，
禁止长期双写（Phase 2 才切换运行时）。

约定
----
1. ``PAGES`` 只存元数据：key/path/title/group/icon/order/products/artifact。
   业务逻辑、DOM、构建步骤一律不进注册表。
2. ``products`` 只引用 ``workbench.products.PRODUCTS`` 的 key（Product 仍是数据产物的
   唯一声明）；``artifact`` 必须等于主产物的文件名，gated 页面用它判 readiness。
3. ``max_lag_days`` 直接复用主产物的同名口径，不另立第二套阈值。
4. ``MODULES`` 只声明模块归属；``BUILDABLE_MODULE_IDS`` 必须等于
   ``workbench.services.module_build.ALLOWED_IDS``；只读模块（storage）没有
   build_step，不触发模块构建。
"""
from __future__ import annotations

from dataclasses import dataclass

from workbench.products import BY_KEY as PRODUCTS_BY_KEY

# 导航分组顺序 == web/nav.js 的分组顺序。nav.js 继续手写（设计明确不生成导航）。
GROUPS: tuple[str, ...] = ("工作台", "市场数据", "工具指标", "期权")


@dataclass(frozen=True)
class PageSpec:
    """一个页面：只声明元数据，不承载业务逻辑。"""

    key: str
    path: str                  # "mood.html"，相对 web/
    title: str                 # 导航标题
    group: str                 # GROUPS 之一
    icon: str
    order: int                 # 组内顺序（升序）
    products: tuple[str, ...]  # Product.key；gated 页面至少一个
    artifact: str              # readiness 判定的主产物文件名
    max_lag_days: int = 0      # 复用主产物 Product.max_lag_days
    gated: bool = True         # 是否参与 readiness 遮罩
    module: str | None = None  # 可选模块 id（MODULES 的 id）


def _lag(product_key: str) -> int:
    """页面滞后阈值 = 主产物 Product.max_lag_days；无数据日期的产物按 0 处理。"""
    product = PRODUCTS_BY_KEY[product_key]
    return product.max_lag_days if product.date_of is not None else 0


PAGES: tuple[PageSpec, ...] = (
    # ------------------------------------------------ 工作台
    PageSpec(key="index", path="index.html", title="首页", group="工作台", icon="◈",
             order=10, products=("home_summary",), artifact="home_summary.json",
             max_lag_days=_lag("home_summary"), gated=True,
             # 注意：设计文档示例把 index 记为 gated=False，但当前
             # readiness.PAGES 仍用 home_summary.json 给首页加遮罩。Phase 0 以运行时
             # 事实为准；Phase 2 切换 readiness 时再决定首页是否放开。
             ),
    # status 文件不是 Product（不描述行情、不进 REGISTRY），只给 refresh 页展示；
    # 因此 refresh 的 artifact 允许不对应任何 Product。
    PageSpec(key="refresh", path="refresh.html", title="更新说明", group="工作台",
             icon="◷", order=20, products=(), artifact="bootstrap_status.json",
             gated=False),
    PageSpec(key="storage", path="storage.html", title="数据体检", group="工作台",
             icon="▤", order=30, products=("storage",), artifact="storage_report.json",
             max_lag_days=_lag("storage"), gated=True, module="storage"),

    # ------------------------------------------------ 市场数据
    PageSpec(key="futures", path="futures.html", title="期指持仓", group="市场数据",
             icon="⇄", order=10, products=("futures",), artifact="futures_data.json",
             max_lag_days=_lag("futures")),
    # us 是 Hyperliquid 实时服务（WebSocket + 5 秒快照），没有落盘产物，
    # 因此不参与 readiness，也不占用 Product。
    PageSpec(key="us", path="us.html", title="暗盘行情", group="市场数据", icon="◭",
             order=20, products=(), artifact="", gated=False),
    PageSpec(key="cb", path="cb.html", title="可转债", group="市场数据", icon="◎",
             order=30, products=("cb",), artifact="cb_data.json",
             max_lag_days=_lag("cb")),

    # ------------------------------------------------ 工具指标
    PageSpec(key="indicators", path="indicators.html", title="恐贪指数", group="工具指标",
             icon="⚑", order=10, products=("index",), artifact="index_data.json",
             max_lag_days=_lag("index")),
    PageSpec(key="mood", path="mood.html", title="情绪面板", group="工具指标", icon="◉",
             order=20, products=("mood",), artifact="mood_data.json",
             max_lag_days=_lag("mood")),
    PageSpec(key="daily", path="daily.html", title="每日报告", group="工具指标", icon="▦",
             order=30, products=("daily_report",), artifact="daily_report.json",
             max_lag_days=_lag("daily_report")),
    PageSpec(key="review", path="review.html", title="每日复盘", group="工具指标",
             icon="◫", order=40, products=("review",), artifact="review_data.json",
             max_lag_days=_lag("review")),
    PageSpec(key="sector", path="sector.html", title="板块韭菜浓度", group="工具指标",
             icon="◧", order=50, products=("sector",), artifact="sector_crowding.json",
             max_lag_days=_lag("sector"), module="sector"),
    PageSpec(key="vix", path="vix.html", title="VIX 面板", group="工具指标", icon="∿",
             order=60, products=("vix_panel",), artifact="vix_panel.json",
             max_lag_days=_lag("vix_panel")),

    # ------------------------------------------------ 期权
    PageSpec(key="option", path="option.html", title="波动率曲面", group="期权", icon="⌥",
             order=10, products=("option_chain",), artifact="option_chain.json",
             max_lag_days=_lag("option_chain")),
)

BY_KEY: dict[str, PageSpec] = {p.key: p for p in PAGES}


def _group_pages(group: str) -> tuple[PageSpec, ...]:
    return tuple(sorted((p for p in PAGES if p.group == group), key=lambda p: p.order))


# 导航派生视图：分组 → 组内页面；NAV_ITEMS 是扁平 (path, icon, title) 三元组序列。
NAV_GROUPS: tuple[tuple[str, tuple[PageSpec, ...]], ...] = tuple(
    (group, _group_pages(group)) for group in GROUPS
)
NAV_ITEMS: tuple[tuple[str, str, str], ...] = tuple(
    (p.path, p.icon, p.title) for _, pages in NAV_GROUPS for p in pages
)
# readiness 派生视图：gated 页面 → 主产物文件名（Phase 0 只用于对账，Phase 2 才替换
# workbench.readiness 里的旧 PAGES 字典）。
READINESS: dict[str, str] = {p.key: p.artifact for p in PAGES if p.gated}


@dataclass(frozen=True)
class ModuleSpec:
    """一个模块：声明它覆盖哪些页面、依赖哪些共享 asset、由哪个 DAG 步建立。"""

    id: str
    title: str
    pages: tuple[str, ...]
    assets: tuple[str, ...] = ()
    build_step: str = ""       # 空 = 只读模块，不触发模块构建
    threshold_mb: int = 500
    threshold_requests: int = 500
    desc: str = ""

    @property
    def read_only(self) -> bool:
        """无 build_step 的模块只能被展示/扫描，不能通过模块构建接口建立。"""
        return not self.build_step


# 与 workbench/pipeline/build_module_catalog.MODULES 的现有声明对齐（Phase 0 只读）；
# storage 是纯派生只读页面，不属于可构建模块，登记为只读模块以便模块清单完整。
MODULES: tuple[ModuleSpec, ...] = (
    ModuleSpec(id="sector", title="板块韭菜浓度", pages=("sector",),
               assets=("stock_daily", "sw_industry_cons"), build_step="sector",
               threshold_mb=500, threshold_requests=500,
               desc="申万一级行业的交易拥挤/追涨代理分，日频，可回看。"),
    ModuleSpec(id="storage", title="数据体检", pages=("storage",),
               desc="只读扫描 data/ 的占用与可清理性分级，无采集、无构建步骤。"),
)

MODULE_IDS: frozenset[str] = frozenset(m.id for m in MODULES)
BUILDABLE_MODULE_IDS: frozenset[str] = frozenset(m.id for m in MODULES if not m.read_only)
READ_ONLY_MODULE_IDS: frozenset[str] = MODULE_IDS - BUILDABLE_MODULE_IDS
MODULES_BY_ID: dict[str, ModuleSpec] = {m.id: m for m in MODULES}


def _duplicates(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value in seen and value not in out:
            out.append(value)
        seen.add(value)
    return out


def validate() -> list[str]:
    """校验声明内部一致性，返回问题列表；空列表 = 通过。不读文件、不联网。"""
    issues: list[str] = []

    for label, values in (
        ("key", [p.key for p in PAGES]),
        ("path", [p.path for p in PAGES]),
        ("组内 order", [f"{p.group}#{p.order}" for p in PAGES]),
        ("模块 id", [m.id for m in MODULES]),
    ):
        dup = _duplicates(values)
        if dup:
            issues.append(f"{label} 重复：{dup}")

    for page in PAGES:
        if page.group not in GROUPS:
            issues.append(f"{page.key}: 分组 {page.group!r} 不在 GROUPS")
        if not page.icon:
            issues.append(f"{page.key}: icon 为空")
        if page.order <= 0:
            issues.append(f"{page.key}: order 必须为正数")
        if page.gated and not page.products:
            issues.append(f"{page.key}: gated 页面必须有至少一个 product")
        for product_key in page.products:
            if product_key not in PRODUCTS_BY_KEY:
                issues.append(f"{page.key}: 引用未知产物 {product_key!r}")
        product_files = [PRODUCTS_BY_KEY[k].file for k in page.products
                         if k in PRODUCTS_BY_KEY]
        if product_files and page.artifact not in product_files:
            issues.append(
                f"{page.key}: artifact {page.artifact!r} 不等于任何 product 文件名 {product_files}")
        if page.module is not None:
            module = MODULES_BY_ID.get(page.module)
            if module is None:
                issues.append(f"{page.key}: 引用未知模块 {page.module!r}")
            elif page.key not in module.pages:
                issues.append(f"{page.key}: 不在模块 {page.module} 的 pages 声明里")

    for module in MODULES:
        if not module.pages:
            issues.append(f"模块 {module.id}: 未声明任何页面")
        for page_key in module.pages:
            if page_key not in BY_KEY:
                issues.append(f"模块 {module.id}: 引用未知页面 {page_key!r}")
    return issues
