# W7 设计：模块化扩面与离线数据包

> 关联：[改进计划](../IMPROVEMENT_PLAN_2026Q4.md) · [模块门禁设计](../MODULE_GATE_DESIGN.md)
> 状态：核心已实现（模块注册表扩面/离线包/页面接入）；真实按需构建待联网验证

## 1. 问题

当前“模块化首次引导”只落地了 **sector 一个模块**：

- `MODULES` 里只有 sector；`ALLOWED_IDS={"sector"}`；
- 新 clone 除 sector 外仍是**全站 2–3 小时一刀切下载**；
- 没有“核心包 / 可选包”的概念，没有离线数据包导入导出；
- `module_catalog.default.json` 与 `ALLOWED_IDS` 各写一份，未来加模块要同步多处。

这导致“按需建立”的产品叙事与真实体验不一致，也让第一次使用门槛过高。

## 2. 目标与非目标

### 目标

- 定义 **core + optional modules** 的模块图，依赖闭包可计算；
- 每个模块声明：页面、共享 asset、DAG 步、边际体积/请求/耗时、consent 阈值；
- 新 clone 默认只建 core；其他页面显示“可建立”入口；
- 支持 `data_bundle` 导出/导入（离线、带 hash 校验）；
- 模块建立后可增量维护；未建立不阻塞其他页面；
- `ALLOWED_IDS`/默认清单/consent 文案从一处派生。

### 非目标

- 不做账号/权限/多租户；
- 不把已建模块“卸载/删除”（只提示占用，不自动删）；
- 不改变现有全量路径：不选模块时仍可 `--all`；
- 不引入云端下载。

## 3. 模块图

```text
core（默认，必须）
├─ mood / daily / review / index
├─ assets: stock_daily, mood_* 源缓存, factor_matrix ...
└─ steps: 约 20 个

optional:
├─ sector      pages: sector            assets: stock_daily + sw_industry_cons/hist
├─ option      pages: option            assets: option_chain/cache、own_iv
├─ futures     pages: futures           assets: futures_holdings/history
├─ us          pages: us                assets: us_dark（实时，不落 DAG）
├─ cb          pages: cb                assets: cb_history/cache
├─ vix         pages: vix               assets: own_iv + fg
└─ storage     pages: storage           assets: 无（只读扫描）
```

依赖规则：

- 模块可依赖 `core` 或其他模块；
- `sector` 依赖 `core.stock_daily`（共享 asset），但不依赖 core 的全部页面；
- 模块建立 = 其 `build_step` + 依赖 asset；不自动建立无关页面；
- `us` 是实时服务，不走构建；只显示“实时连接”状态。

### 3.1 ModuleSpec

```python
@dataclass(frozen=True)
class ModuleSpec:
    id: str
    title: str
    pages: tuple[str, ...]
    requires: tuple[str, ...]        # 其他 module id
    assets: tuple[str, ...]          # core.ASSETS 的 key
    steps: tuple[str, ...]           # DAG step keys
    threshold_mb: int = 500
    threshold_requests: int = 500
    desc: str = ""
```

派生：

- `ALLOWED_IDS = {m.id for m in MODULES}`；
- `module_catalog.default.json` 由 `build_module_catalog` 生成；
- `module_gate.js` 从 catalog 读取，不在前端硬编码。

## 4. 首次引导 UX

页面打开时：

1. 读 `data/module_catalog.json`；缺失则读 `web/module_catalog.default.json`；
2. 当前页所属模块：
   - `ready` → 正常；
   - `consent_required` → 弹层：边际体积/请求数/预计耗时/依赖哪些共享 asset
     （已存在的 asset 不计入边际量）；
   - `building` → 进度；
   - `declined` → 页面可看空态 + “仍要建立”入口；
3. 用户选择存 `localStorage`（本机）与服务端 `data/module_choices.json`
   （可选，便于下次不重复问）；
4. core 未建立时，所有页面显示“先建立核心包”，并给 1 键建立。

文案要求：

- 不用“下载 330MB”吓人，用**边际量**：“本机已有 stock_daily，新增约 0.2MB / 1 次请求”；
- 明确“建立后可随时增量维护”；
- 明确“暂不建立也可以先看其他页”。

## 5. 离线数据包

`tools/data_bundle.py`：

```bash
python tools/data_bundle.py export --modules core,sector --out data_bundle.tar.gz
python tools/data_bundle.py inspect data_bundle.tar.gz
python tools/data_bundle.py import data_bundle.tar.gz --verify
```

包结构：

```text
data_bundle/
├─ bundle.json          # schema, modules, created_at, git_sha, files[{path,size,sha256}]
├─ data/...             # 按 DATA_LAYOUT 的相对路径
└─ MANIFEST.sha256      # 全部文件 hash
```

规则：

- 导出只读；不打包 `_quarantine`、`_bad`、`.tmp`、运行日志；
- 导入先 `inspect` + 校验 hash，再 `import`；冲突默认**不覆盖**（`--force` 才覆盖）；
- 导入后跑 `workbench.verify --no-network`（可选 `--verify`）；
- 包大小：core 约 1.5–2GB；sector 增量约 2–5MB（共享 stock_daily 时）；
- 安全：拒绝绝对路径/`..`；只允许 `data/` 下路径。

用途：

- 新机器离线还原；
- 团队成员共享同一份数据基线；
- 研究复现时携带最小数据包（配合 W2 快照）。

## 6. 维护语义

- 已建立模块纳入每日增量：模块的 DAG 步 + asset 检查；
- 未建立模块不跑、不报警（但页面显示“可建立”）；
- `data/module_build_status.json` 记录每个模块的 `ready/last_build/error`；
- 存储页显示模块占用；
- 卸载不在本期（只提示 `tools/legacy_cleanup.py`）。

## 7. 测试（`tests/module_catalog.py`）

1. 模块 id 唯一；`requires` 闭包无环；
2. `ALLOWED_IDS` == `MODULE_IDS`；
3. 每个模块的 assets/steps/pages 存在；
4. 默认清单由注册表生成，字段一致；
5. 边际量计算：asset 已存在时不计入；缺失时累加；
6. consent 阈值：MB/requests 任一超标触发；
7. bundle export → inspect → import 到临时目录，hash 一致、文件数一致；
8. bundle 路径穿越（`../`）被拒绝；
9. import 冲突不覆盖，`--force` 覆盖；
10. 未建立模块不阻塞其他页面（catalog 状态）。

## 8. 验收

```bash
python -m tests.module_catalog
python -m tests.module_contract
python -m tests.module_coldstart
python tools/data_bundle.py export --modules sector --out /tmp/bundle.tar.gz
python tools/data_bundle.py inspect /tmp/bundle.tar.gz
```

通过标准：新 clone 默认只建 core 也能打开 index/mood/daily/review；
sector 显示“可建立 + 边际量”；离线包可还原并通过 `verify --no-network`。

## 9. 迁移与风险

- 先把现有 sector 模块保留，新增 `core` 定义与 catalog 派生；
- 再逐个把 option/futures/cb/vix 加进注册表；每次只加声明，不改采集；
- 风险：core 仍然很大（stock_daily 330MB）——这是数据事实，不是模块化能消除；
  文案必须诚实；
- 风险：用户只建 core 却打开 review，review 依赖多上游；用“缺页/缺章节”明确降级，
  不伪造；
- 回滚：`--all` 保留全量路径；catalog 可回退到旧默认文件。
