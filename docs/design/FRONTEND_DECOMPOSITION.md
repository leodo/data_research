# W6 设计：前端拆分、测试与性能

> 关联：[改进计划](../IMPROVEMENT_PLAN_2026Q4.md) · [复盘设计](../REVIEW_DESIGN.md)
> 状态：Phase A/B/C 已实现（mood 1677→962 行、review 1305→344 行；mood_summary 1.41MB、sector 0.48MB；ECharts 懒加载 + JS 预算）

## 1. 问题

- `web/mood.js` **1,647 行**、`review.js` **1,252 行**、`us.js` 1,158 行、`futures.js`
  955 行；全部是 IIFE + 全局函数，页面之间靠 `window.*` 约定。
- 没有 ESLint、没有 JS 单测；`tools/check_web.py` 只查重名函数/空 catch/超长内联。
- 浏览器冒烟是**本地可选**（无 data 时 SKIP），CI 不跑；前端回归靠人眼。
- 初始载荷：`mood_summary.js` **2.99MB** + `echarts.min.js` **1.01MB**；
  `sector_crowding.js` **2.22MB**；`review_data.js` 180KB。SimpleHTTPServer 不压缩。
- 同一逻辑重复：`esc/fmt`、表格过滤、徽章、日期窗口在 mood/daily/review 各写一遍。

## 2. 目标与非目标

### 目标

- 先把**纯函数**抽出来并单测（不依赖 DOM），再拆页面控制器；
- 关键页面（mood/daily/review/sector）在 CI 有 fixture 浏览器冒烟；
- 首屏有预算：mood ≤1.5MB JS（gzip ≤500KB）、sector 首屏 ≤600KB；
- 共享组件：表格、筛选、徽章、日期、research 查询；
- 保持零构建（无 webpack/vite 必需），静态页可直接跑。

### 非目标

- 不引入 React/Vue/Svelte；
- 不做 SSR；
- 不重写全部页面；按页面逐个迁移；
- 不改变页面信息架构（≤2 处视觉调整）。

## 3. 目标结构

```text
web/lib/
├─ core/
│  ├─ format.js        # esc/fmt/signed/pct（从现有复制，唯一实现）
│  ├─ dom.js           # qs/on/delegate/safeHtml
│  ├─ table.js         # 表头/行/筛选/搜索（data-* 约定）
│  └─ fetch.js         # 可选 JSON 加载（未来）
├─ research/
│  ├─ cards.js         # research_cards 查询/state 标签/颜色
│  ├─ age.js           # 现有 research_age.js
│  └─ link.js          # 现有 research_link.js
├─ pages/
│  ├─ mood/            # 按块拆：data/panels/charts/detail/replay
│  ├─ review/          # 按 section 拆：narrative/evidence/audit/...
│  └─ daily/           # overview/observations/foot
```

约定：

- 每个文件一个 IIFE，向 `window.WB` 命名空间挂载（避免新增全局函数）；
- 纯函数文件同时支持 `module.exports`（Node 测试）：
  ```js
  (function (root, factory) {
    if (typeof module === "object") module.exports = factory();
    else root.WB = root.WB || {}, root.WB.age = factory();
  })(this, function () { ... });
  ```
- 页面脚本只做“取数 → 调 lib → 渲染”，不再复制业务判断。

## 4. 迁移顺序（按风险从低到高）

### Phase A：纯函数（3–5 天）

1. `research_age.js`/`research_link.js` 已有，补 Node 测试；
2. 抽 `research/cards.js`：`lookup(cards, key)`、`stateLabel`、`badgeTone`、
   `staleOf`；
3. 抽 `core/format.js`：`esc/fmt/signed/pct`；
4. `mood.js`/`daily.js` 改为调用 lib，删重复实现；
5. `tests/frontend_unit.py`：若 `node` 存在，跑 `node --test web/lib/**/*.test.js`；
   不存在 SKIP（与 Playwright 同策略）。

### Phase B：页面控制器（5–8 天）

1. `mood.js` 拆为 `pages/mood/data.js`（D 解析）、`panels.js`（卡片 HTML）、
   `charts.js`（ECharts）、`detail.js`（详情/回放）、`replay.js`；`mood.js` 只留装配。
2. `review.js` 按 `RV_RENDER` 的 section 拆为 `pages/review/*.js`；注册表保留。
3. `daily.js` 类似，优先拆 `overview/observations`。
4. 每拆一个，跑 `browser_smoke` + 截图对比（人工或像素阈值，先人工）。

### Phase C：性能（3–5 天）

1. **HTTP 压缩**：`SiteHandler` 对 `.js/.json/.html/.css/.svg` 支持 gzip
   （`Accept-Encoding`），优先读预压缩 `.gz`，无则内存压缩 + `Cache-Control`；
2. **ECharts 懒加载**：首屏不阻塞；图表进入视口/详情展开再加载；
3. **mood 摘要**：默认只带最近 250–500 点；详情/全历史按需读 `mood_data.js`
   （已有 legacy 全量）；
4. **sector 分段**：按行业拆 `sector_<ind>.js` 或 JSON，首屏只加载摘要 + 选中行业；
5. **表格**：71 行不需要虚拟化；但 review 大表按需渲染（折叠章节内延迟）。

## 5. 性能预算

| 页面 | 当前 | 预算（12 周） | 测量 |
|---|---:|---:|---|
| mood 首屏 JS | ~4.0MB | ≤1.5MB（gzip ≤500KB） | Playwright `response.body` 总和 |
| sector 首屏 JS | 2.2MB | ≤600KB（gzip ≤200KB） | 同上 |
| review 首屏 | 180KB | ≤300KB | 同上 |
| LCP（本地） | 未测 | <1.5s（1440px） | Playwright performance |
| 控制台错误 | 0 | 0 | browser_smoke |

`tests.frontend_budget` 扩展为读构建产物大小 + 页面引用清单；超预算即红。
预算数字是**目标**，实现后可上调一次并记录理由。

## 6. 测试

- **Node 单测**：`web/lib/**/*.test.js`，覆盖纯函数（age/lookup/label/format/filter）；
- **静态契约**：`check_web` 保留；新增“页面只能通过 `WB` 命名空间新增函数”的检查；
- **浏览器冒烟**：`tests/browser_smoke.py` 已有 11 页；增加 sector/storage，
  用 fixture 数据或跳过（CI 无 data 时 SKIP 不红）；
- **视觉差异**：先做关键页截图人工对比；不引入像素阈值库。

## 7. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 拆分导致全局顺序/未定义 | 每次只搬一个函数；`node --check` + browser_smoke |
| `window.WB` 与旧全局冲突 | 新代码只写 `WB`；旧代码保留一个版本；`check_web` 查重 |
| gzip 改变行为/缓存 | 只对文本；`Vary: Accept-Encoding`；本地无影响 |
| ECharts 懒加载首图慢 | 详情/首屏图优先；失败回退同步加载 |
| 预算过紧 | 预算可一次性上调并写理由，不允许静默超 |

回滚：每个页面拆分独立提交；`mood.js` 旧版保留到新页面验收后一周；lib 是新增
文件，删除引用即回退。

## 8. 验收

```bash
node --test web/lib
python -m tests.frontend_unit
python -m tests.browser_smoke
python -m tests.frontend_budget
```

通过标准：纯函数单测覆盖 ≥80%（lib 行）；关键 4 页无 JS 错误；首屏预算达标；
`mood.js`/`review.js` 行数各降 50% 以上；无新增全局函数（除 `WB`）。
