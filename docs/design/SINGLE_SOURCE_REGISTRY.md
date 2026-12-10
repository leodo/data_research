# W4 设计：页面/产品/模块单一事实源

> 关联：[改进计划](../IMPROVEMENT_PLAN_2026Q4.md) · [项目结构](../PROJECT_STRUCTURE.md)
> 状态：Phase 0/2 已实现（PageSpec/契约/readiness 三态/模块派生）；Phase 2 页面运行时已切换

## 1. 问题

同一个“页面”今天在四处声明：

| 位置 | 内容 | 现状 |
|---|---|---|
| `web/nav.js` | 标题/图标/顺序 | 13 页 |
| `workbench/readiness.py` | 页面 → 就绪产物 | 11 页（缺 us/refresh） |
| `workbench/products.py` | 页面产物/日期字段 | 20 项 |
| `tests/doc_stats_check.py` + `README` | 页面/DAG/产物计数 | 硬编码 13/33/20 |

后果：

1. **加一页改 6+ 处**，漏一处就红；今晚多次并发冲突都发生在这几个文件。
2. **文档漂移**：`OPERATIONS.md` 仍写 31/28 步（实际 33）、`INDEX.md` 仍写
   `R0–R6`（实际 R0–R17）、readiness 列表少 2 页；`doc_stats_check` 只校验
   README，拦不住。
3. **readiness 只看“文件存在”**：产物在但落后，页面仍显示 ready。
4. **模块清单只有 sector**：`module_catalog.default.json` 与 `ALLOWED_IDS` 各写一份，
   未来加模块要同步多处。

## 2. 目标与非目标

### 目标

- 新增 `workbench/pages.py`：页面/产物/模块的**唯一声明**；
- `readiness`、`products` 校验、`nav` 契约、`doc_stats`、模块清单全部从它派生或对账；
- 加一页只改 `pages.py` + 页面文件 + 一条测试期望；
- 文档计数由 `tests/docs_contract` 机器校验，不再手改；
- readiness 判 `missing/stale/ready`，前端可区分“没数据”和“数据旧了”。

### 非目标

- 不改页面 DOM/视觉；
- 不生成 `nav.js`（保持手写，测试对账；生成会引入构建步骤）；
- 不把业务逻辑塞进注册表（只声明元数据）；
- 不合并 `products` 与 `pages` 的概念（产品是数据，页面是视图）。

## 3. 不变量

1. 每个 `PageSpec.key` 唯一；`path` 唯一。
2. 每个 `gated` 页面的 `products` 必须存在于 `PRODUCTS` 且至少一个；非 gated 页面
   （如 `refresh`）可为空。
3. `nav.js` 的栏目/顺序/标题必须与 `NAV_ITEMS` 完全一致（集合 + 顺序）。
4. `readiness` 的页面集合 = `PAGES` 中 `gated=True` 的页面。
5. `doc_stats` 的数字只从注册表/代码实测得出，不手写常量。
6. 模块 id 白名单 = `MODULES` 的 id，不另写一套。

## 4. 数据模型

`workbench/pages.py`：

```python
@dataclass(frozen=True)
class PageSpec:
    key: str
    path: str                 # "mood.html"
    title: str                # 导航标题
    group: str                # "工作台" / "市场数据" / "工具指标" / "期权"
    icon: str
    order: int                # 组内顺序
    products: tuple[str, ...] # Product.key
    artifact: str             # readiness 判定的主产物文件名
    max_lag_days: int = 0     # 超过则 stale（交易日/自然日按产品口径）
    gated: bool = True        # 是否参与 readiness 遮罩
    module: str | None = None # 可选模块 id

PAGES: tuple[PageSpec, ...] = (
    PageSpec("index", "index.html", "首页", "工作台", "◈", 10,
             ("home_summary",), "home_summary.json", 1),
    PageSpec("refresh", "refresh.html", "更新说明", "工作台", "◷", 20,
             (), "bootstrap_status.json", 0, gated=False),
    PageSpec("storage", "storage.html", "数据体检", "工作台", "▤", 30,
             ("storage",), "storage_report.json", 1),
    ...
)
```

派生视图：

```python
BY_KEY = {p.key: p for p in PAGES}
NAV_ITEMS = groups in order → tuple[(path, icon, title)]
READINESS = {p.key: p.artifact for p in PAGES if p.gated}
MODULE_IDS = {m.id for m in MODULES}
BUILDABLE_MODULE_IDS = {m.id for m in MODULES if m.build_step}
```

> Phase 0 对账事实：当前 readiness 对 `index` 也遮罩，故 `index.gated=True`；
> `storage` 的 Product 只有 `generated_at`、没有行情日期，作为“无日期例外”显式登记，
> 不强行伪造 `max_lag`。`MODULE_IDS` 含只读模块（storage）；只有
> `BUILDABLE_MODULE_IDS` 与 `module_build.ALLOWED_IDS` 对账。

### 4.1 与 `Product` 的关系

`Product` 仍是数据产物的唯一声明（文件、必需键、日期字段、schema）。`PageSpec`
只引用 `Product.key`；`build_pages` 时校验：

- 每个引用存在；
- 每个 `gated` 页面至少一个产物有日期字段（可判 stale）；
- `artifact` 与某个 product 的 `filename` 一致。

`readiness` 不再维护 `PAGES` 字典；用 `PageSpec` + `Product.date_fn` 计算：

```python
def page_status(page: PageSpec, data_dir, today) -> dict:
    prod = PRODUCTS_BY_KEY[page.products[0]]
    path = data_dir / prod.filename
    if not path.exists():
        return {"state": "missing", ...}
    as_of = prod.date_fn(path)
    age = trading_days_between(as_of, today) if as_of else None
    state = "stale" if age is not None and age > page.max_lag_days else "ready"
    return {"state": state, "as_of": as_of, "age_days": age}
```

> `max_lag_days` 用交易日还是自然日由页面声明；`Product` 已有 `max_lag_days`
> 的语义，复用同一口径，避免两套。

### 4.2 模块

```python
@dataclass(frozen=True)
class ModuleSpec:
    id: str
    title: str
    pages: tuple[str, ...]
    assets: tuple[str, ...]
    build_step: str
    threshold_mb: int
    threshold_requests: int
    desc: str
```

`build_module_catalog.py` 从 `MODULES` 生成默认清单；`module_build.ALLOWED_IDS`
从 `BUILDABLE_MODULE_IDS` 派生。加模块只改一处。

## 5. 文档单一事实源

新增 `tests/docs_contract.py`，只做**数字/集合对账**，不检查文风：

| 文档 | 断言 |
|---|---|
| `README.md` | `"N 个页面"` == `len(PAGES)`；`"DAG N 步"` == `len(STEPS)`；页面表行数 == 页面数 |
| `OPERATIONS.md` | 所有 `\d+ 个步骤`、`\d+ 步`、`全部 \d+ 步` 等于 `len(STEPS)`；readiness 页面列表 == `gated` 页面标题集合 |
| `INDEX.md` | `research/CHECKLIST` 的 `R0–R\d+` 等于 CHECKLIST 最新批次；新增 design 文档链接存在 |
| `FEATURES.md` | `复盘 N 章节` == `len(SECTIONS)`（若出现该短语） |
| `DATA_LAYOUT.md` | `research_cards`/`snapshots`/`base_assets_status` 条目存在（存在性，不查数字） |
| 全 `docs/*.md` + `docs/design/*.md` | 相对链接目标存在（含锚点前的文件）；外部 http 除外 |

实现方式：

- 正则提取，不解析 Markdown AST；每个断言带原文片段用于报错；
- 只覆盖“会随代码变化的数字/集合”，不覆盖叙述；
- 如果某文档暂时不满足，先加 `# docs-contract: ignore <key>` 注释并登记待修，
  不允许静默跳过。

`doc_stats_check` 改为：

```python
d = stats()  # 实测
assert d["pages"] == len(PAGES)
assert d["steps"] == len(STEPS)
assert d["products"] == len(PRODUCTS)
assert d["series"] == len(REGISTRY)
# README 数字与 d 比较，不再硬编码常量
```

这样加页/加步时，测试期望自动跟随，只需要改文档。

## 6. readiness 与前端

`bootstrap_status.json` 增加每页：

```json
{"mood": {"file": "mood_data.json", "state": "ready",
          "as_of": "2026-12-09", "age_days": 0, "stale": false}}
```

前端 `web/lib/readiness.js`：

- `missing` → 保持现有遮罩；
- `stale` → 不遮罩，右下角/页首显示「数据落后 N 天（截至 X）」；
- `ready` → 现有行为。

页面数据本身已带日期；readiness 只做“是否值得提醒”的粗判，不替代卡片日期。

## 7. 迁移步骤

### Phase 0（只读对账，1–2 天）

1. 新增 `workbench/pages.py`，先与现有 `readiness.PAGES`/`products`/`nav.js` 对账；
2. 新增 `tests/pages_contract.py`、`tests/docs_contract.py`；
3. 修正三处文档漂移（31/28、R0–R6、readiness 列表）；
4. 运行时仍用旧常量。

### Phase 2（切换，3–4 天）

5. `readiness` 改用 `PageSpec` + product 日期；
6. `doc_stats_check` 改为动态期望；
7. `module_catalog`/`ALLOWED_IDS` 从 `MODULES` 派生；
8. 删除旧 `PAGES` 字典（保留兼容别名一个版本）。

### 回滚

- `pages.py` 是新增文件；运行时回退只需恢复旧 `readiness.PAGES`；
- 文档测试可单独禁用（不推荐）；
- nav 仍手写，无生成回滚问题。

## 8. 测试清单（`tests/pages_contract.py` + `tests/docs_contract.py`）

1. key/path 唯一；每个 page 至少一个 product；
2. `PageSpec.products` 全部存在；`artifact` 与 product 文件名一致；
3. `gated` 页面都有可判日期字段；
4. `nav.js` 解析出的 `(path, icon, title)` 顺序 == `NAV_ITEMS`；
5. `readiness` 页面集合 == gated 页面；
6. 模块 id 唯一；`BUILDABLE_MODULE_IDS` == `module_build.ALLOWED_IDS`，且
   `MODULE_IDS` = 可构建 ∪ 只读；
7. `doc_stats` 数字 == 实测；
8. `docs_contract`：README/OPERATIONS/INDEX/FEATURES 数字一致；
9. 人为改文档数字 → 测试红（负面对照）；
10. 人为加一个 PageSpec 但不加 html → nav/路径断言红；
11. 人为把一个相对链接改坏 → `docs_contract` 红（本次已修 7 处历史断链）。

## 9. 验收

```bash
python -m tests.pages_contract
python -m tests.docs_contract
python -m tests.doc_stats_check
python -m tests.nav_contract
python -m tests.readiness_check
```

通过标准：加一页只改 `pages.py` + html + 一条 fixture；所有计数测试自动通过；
`OPERATIONS`/`INDEX` 不再漂移。

## 10. 风险

- **正则脆弱**：文档换行/措辞变化会误报；只匹配稳定短语，报错给出原文；
- **抽象过度**：PageSpec 只放元数据，不放业务；出现“页面特例”时用字段而不是
  在注册表写 if/else；
- **迁移期双写**：Phase 0 两套常量并存，必须加对账测试，禁止长期双写；
- **max_lag 口径**：交易日/自然日必须与 Product 一致；用同一个 helper，不各写一套。
