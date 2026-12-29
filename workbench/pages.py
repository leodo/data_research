# -*- coding: utf-8 -*-
"""页面/模块注册表：W4 Phase 0 的单一事实源声明（只读对账，不切换运行时）。

设计见 ``docs/design/SINGLE_SOURCE_REGISTRY.md`` 与 ``docs/design/MODULE_ROLLOUT.md``。
Phase 0 只新增本文件：导航仍手写在 ``web/nav.js``、页面就绪仍由
``workbench/readiness.py`` 判定、数据产物契约仍在 ``workbench/products.py``；
``tests.pages_contract`` 把本表与这三套旧来源逐项对账，禁止长期双写（Phase 2 才切换运行时）。

W7 起 ``MODULES`` 扩为 core + optional 模块图：``core`` 是默认必须的共享底座（由
start_site 维护，没有独立按需构建入口），``sector/option/futures/cb/vix`` 是可构建
optional 模块，``storage/us`` 是只读模块（纯扫描 / 实时服务）。模块的 ``requires``
只表达**模块之间的真实依赖**（按 ``workbench.entry.start_site.STEPS_RAW`` 的
``depends`` 推导，``tests.module_contract`` 逐条重算对账），不为了“看起来完整”乱连边。

约定
----
1. ``PAGES`` 只存元数据：key/path/title/group/icon/order/products/artifact/module。
   业务逻辑、DOM、构建步骤一律不进注册表。
2. ``products`` 只引用 ``workbench.products.PRODUCTS`` 的 key（Product 仍是数据产物的
   唯一声明）；``artifact`` 必须等于主产物的文件名，gated 页面用它判 readiness。
3. ``max_lag_days`` 直接复用主产物的同名口径，不另立第二套阈值。
4. ``MODULES`` 只声明模块归属；``BUILDABLE_MODULE_IDS`` 必须等于
   ``workbench.services.module_build.ALLOWED_IDS``；只读模块（core/storage/us）没有
   build_step，不触发模块构建。每个页面必须且只能归属一个模块。
5. ``ModuleSpec.steps`` 是该模块实际触发的 DAG 步序列（``prereq_steps`` + 自己的
   ``build_step``），用于和 ``module_build.ENTRY_MODULES`` 对账，不承载采集逻辑。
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
             max_lag_days=_lag("home_summary"), gated=True, module="core",
             # 注意：设计文档示例把 index 记为 gated=False，但当前
             # readiness.PAGES 仍用 home_summary.json 给首页加遮罩。Phase 0 以运行时
             # 事实为准；Phase 2 切换 readiness 时再决定首页是否放开。
             ),
    # status 文件不是 Product（不描述行情、不进 REGISTRY），只给 refresh 页展示；
    # 因此 refresh 的 artifact 允许不对应任何 Product。
    PageSpec(key="refresh", path="refresh.html", title="更新说明", group="工作台",
             icon="◷", order=20, products=(), artifact="bootstrap_status.json",
             gated=False, module="core"),
    PageSpec(key="storage", path="storage.html", title="数据体检", group="工作台",
             icon="▤", order=30, products=("storage",), artifact="storage_report.json",
             max_lag_days=_lag("storage"), gated=True, module="storage"),

    # ------------------------------------------------ 市场数据
    PageSpec(key="futures", path="futures.html", title="期指持仓", group="市场数据",
             icon="⇄", order=10, products=("futures",), artifact="futures_data.json",
             max_lag_days=_lag("futures"), module="futures"),
    PageSpec(key="futures_premium", path="futures_premium.html", title="期指升贴水",
             group="市场数据", icon="⇅", order=15, products=("futures_premium",),
             artifact="futures_premium_data.json", max_lag_days=_lag("futures_premium"),
             module="futures"),
    # etf 读独立产物 data/etf_day.js（build_etf_day 构建），不属任何 Product；
    # 份额/收盘复用核心包缓存，故归 core 模块、门禁豁免。
    PageSpec(key="etf", path="etf.html", title="宽基 ETF", group="市场数据", icon="▣",
             order=17, products=(), artifact="etf_day.js", gated=False, module="core"),
    # us 是 Hyperliquid 实时服务（WebSocket + 5 秒快照），没有落盘产物，
    # 因此不参与 readiness，也不占用 Product；模块为只读实时模块。
    PageSpec(key="us", path="us.html", title="暗盘行情", group="市场数据", icon="◭",
             order=20, products=(), artifact="", gated=False, module="us"),
    PageSpec(key="cb", path="cb.html", title="可转债", group="市场数据", icon="◎",
             order=30, products=("cb",), artifact="cb_data.json",
             max_lag_days=_lag("cb"), module="cb"),

    # ------------------------------------------------ 工具指标
    PageSpec(key="indicators", path="indicators.html", title="恐贪指数", group="工具指标",
             icon="⚑", order=10, products=("index",), artifact="index_data.json",
             max_lag_days=_lag("index"), module="core"),
    PageSpec(key="mood", path="mood.html", title="情绪面板", group="工具指标", icon="◉",
             order=20, products=("mood",), artifact="mood_data.json",
             max_lag_days=_lag("mood"), module="core"),
    PageSpec(key="daily", path="daily.html", title="每日报告", group="工具指标", icon="▦",
             order=30, products=("daily_report",), artifact="daily_report.json",
             max_lag_days=_lag("daily_report"), module="core"),
    PageSpec(key="review", path="review.html", title="每日复盘", group="工具指标",
             icon="◫", order=40, products=("review",), artifact="review_data.json",
             max_lag_days=_lag("review"), module="core"),
    PageSpec(key="sector", path="sector.html", title="板块韭菜浓度", group="工具指标",
             icon="◧", order=50, products=("sector", "sector_emflow"),
             artifact="sector_crowding.json",
             max_lag_days=_lag("sector"), module="sector"),
    PageSpec(key="vix", path="vix.html", title="VIX 面板", group="工具指标", icon="∿",
             order=60, products=("vix_panel",), artifact="vix_panel.json",
             max_lag_days=_lag("vix_panel"), module="vix"),

    # ------------------------------------------------ 期权
    PageSpec(key="option", path="option.html", title="波动率曲面", group="期权", icon="⌥",
             order=10, products=("option_chain",), artifact="option_chain.json",
             max_lag_days=_lag("option_chain"), module="option"),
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
    """一个模块：声明它覆盖哪些页面、依赖哪些共享 asset、由哪些 DAG 步建立。

    字段语义（W7 扩面，见 ``docs/design/MODULE_ROLLOUT.md``）：

    - ``build_step``：模块自己的产物 DAG 步；空 = 只读模块（core 由 start_site 全量维护、
      storage 纯扫描、us 实时连接），没有独立按需构建入口。
    - ``prereq_steps``：建立该模块前按序执行的共享 DAG 步（如 option 先补 own_iv）。
    - ``requires``：模块之间真实依赖的 other module id（``core`` 是共享底座的图根）。
      按 DAG ``depends`` 推导，禁止为了“看起来完整”乱连边。
    - ``steps``：``prereq_steps + (build_step,)`` 的派生视图 = 模块实际触发的 DAG 步。
    - ``assets``：共享 asset key（``build_module_catalog.ASSETS``），用于边际量/consent
      评估与离线数据包打包。
    """

    id: str
    title: str
    pages: tuple[str, ...]
    assets: tuple[str, ...] = ()
    build_step: str = ""       # 空 = 只读模块，不触发模块构建
    prereq_steps: tuple[str, ...] = ()
    requires: tuple[str, ...] = ()
    threshold_mb: int = 500
    threshold_requests: int = 500
    desc: str = ""

    @property
    def steps(self) -> tuple[str, ...]:
        """模块建立时按序触发的 DAG 步（共享 asset 生产步 + 自己的产物步）。"""
        return self.prereq_steps + ((self.build_step,) if self.build_step else ())

    @property
    def read_only(self) -> bool:
        """无 build_step 的模块只能被展示/扫描，不能通过模块构建接口建立。"""
        return not self.build_step


# 模块图（core + optional）：``requires`` 只表达模块间真实依赖，来源是
# ``workbench.entry.start_site.STEPS_RAW`` 的 ``depends``（tests.module_contract 逐条重算）。
# 只读模块不能通过 /api/module/build 建立：
#   - core 由 start_site 按每日增量维护（避免和全局运行锁打架）；
#   - storage 是纯扫描派生页；us 是实时 WebSocket 服务，不落 DAG。
MODULES: tuple[ModuleSpec, ...] = (
    ModuleSpec(
        id="core", title="核心包",
        pages=("index", "refresh", "indicators", "mood", "daily", "review", "etf"),
        assets=("stock_daily", "mood_sources", "factor_matrix"),
        desc="默认核心包：全市场逐股日线、情绪源缓存与因子矩阵，覆盖首页/恐贪/情绪/"
             "日报/复盘页面；由站点每日增量统一维护，不单独走按需构建入口。",
    ),
    ModuleSpec(id="sector", title="板块韭菜浓度", pages=("sector",),
               assets=("stock_daily", "sw_industry_cons", "em_sector_flow"),
               build_step="sector", requires=(), threshold_mb=500, threshold_requests=500,
               desc="申万一级行业的交易拥挤/追涨代理分 + 成交额占比自身两年分位 + 三因子分解 + 涨停连板家数，日频可回看；共享核心包的逐股日线。"),
    ModuleSpec(id="option", title="波动率曲面", pages=("option",),
               assets=("option_chain", "own_iv"), build_step="option_chain",
               prereq_steps=("own_iv",), requires=("core",),
               desc="期权合约链/微笑/持仓与自建 IV；DAG 步依赖核心包的情绪数据（mood），"
                    "建立前先补 own_iv 缓存。"),
    ModuleSpec(id="futures", title="期指持仓", pages=("futures", "futures_premium"),
               assets=("futures_holdings", "futures_history"), build_step="futures_premium",
               prereq_steps=("futures",),
               desc="中金所前 20 会员净多空与逐日回看快照（持仓页）+ 四品种升贴水/换月划算度"
                    "（升贴水独立页）；独立数据链，不依赖其他模块；建立时先跑 futures 持仓步再算升贴水。"),
    ModuleSpec(id="cb", title="可转债", pages=("cb",),
               assets=("cb_cache",), build_step="cb",
               desc="中证转债指数/等权指数/双低/强赎/新债；独立数据链，不依赖其他模块。"),
    ModuleSpec(id="vix", title="VIX 面板", pages=("vix",),
               assets=("own_iv", "fg"), build_step="vix_panel",
               prereq_steps=("own_iv", "fg"),
               desc="自建 IV 与指数 RV20 合成的 VIX 面板；建立时先补 own_iv 与恐贪指数"
                    "（fg）共享数据。"),
    ModuleSpec(id="us", title="暗盘行情", pages=("us",), assets=("us_dark",),
               desc="Hyperliquid 暗盘实时行情（WebSocket + 5 秒快照），仅页面打开时按需连接；"
                    "不落 DAG、无按需构建入口。"),
    ModuleSpec(id="storage", title="数据体检", pages=("storage",),
               requires=("sector",),
               desc="只读扫描 data/ 的占用与可清理性分级，无采集、无构建步骤。"),
)

MODULE_IDS: frozenset[str] = frozenset(m.id for m in MODULES)
BUILDABLE_MODULE_IDS: frozenset[str] = frozenset(m.id for m in MODULES if not m.read_only)
READ_ONLY_MODULE_IDS: frozenset[str] = MODULE_IDS - BUILDABLE_MODULE_IDS
MODULES_BY_ID: dict[str, ModuleSpec] = {m.id: m for m in MODULES}


def dependency_closure(module_id: str) -> tuple[str, ...]:
    """返回模块依赖闭包（不含自身，近→远）。

    未知模块或依赖环一律 ``ValueError``；这是 ``requires`` 的唯一解析入口，
    ``tests.module_contract`` 用独立实现重算对账。
    """
    if module_id not in MODULES_BY_ID:
        raise ValueError(f"未知模块 {module_id!r}")
    out: list[str] = []
    done: set[str] = set()

    def visit(mid: str, path: tuple[str, ...]) -> None:
        spec = MODULES_BY_ID.get(mid)
        if spec is None:
            raise ValueError(f"模块 {module_id!r} 依赖未知模块 {mid!r}")
        for req in spec.requires:
            if req in path:
                raise ValueError(f"模块依赖存在环：{' → '.join((*path, req))}")
            if req in done:
                continue
            visit(req, path + (req,))
            if req not in out:
                out.append(req)
            done.add(req)

    visit(module_id, (module_id,))
    return tuple(out)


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
        else:
            # W7 起模块图覆盖全部页面：页面不归属模块会让“按模块建立”漏页。
            issues.append(f"{page.key}: 未归属任何模块")

    for module in MODULES:
        if not module.pages:
            issues.append(f"模块 {module.id}: 未声明任何页面")
        for page_key in module.pages:
            if page_key not in BY_KEY:
                issues.append(f"模块 {module.id}: 引用未知页面 {page_key!r}")
        if module.build_step and module.build_step in module.prereq_steps:
            issues.append(f"模块 {module.id}: build_step {module.build_step!r} 同时出现在 prereq_steps")
        if len(set(module.prereq_steps)) != len(module.prereq_steps):
            issues.append(f"模块 {module.id}: prereq_steps 有重复：{module.prereq_steps}")
        if not module.read_only and not module.assets:
            issues.append(f"模块 {module.id}: 可构建模块必须声明 assets")
        for req in module.requires:
            if req == module.id:
                issues.append(f"模块 {module.id}: 依赖自身")
            elif req not in MODULES_BY_ID:
                issues.append(f"模块 {module.id}: 依赖未知模块 {req!r}")

    # 页面→模块必须双向一致且每个页面只归属一个模块。
    owners: dict[str, list[str]] = {}
    for module in MODULES:
        for page_key in module.pages:
            owners.setdefault(page_key, []).append(module.id)
    for page_key, module_ids in owners.items():
        if len(module_ids) > 1:
            issues.append(f"页面 {page_key} 被多个模块声明：{module_ids}")
        elif page_key in BY_KEY and BY_KEY[page_key].module != module_ids[0]:
            issues.append(
                f"{page_key}: PageSpec.module={BY_KEY[page_key].module!r} "
                f"与声明它的模块 {module_ids[0]!r} 不一致")

    # requires 闭包必须可解析且无环。
    for module in MODULES:
        try:
            dependency_closure(module.id)
        except ValueError as e:
            issues.append(str(e))
    return issues
