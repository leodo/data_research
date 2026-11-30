# P2 复审整改设计（2026-11-30 基线）

> 状态：设计稿，待评审后进入实现。
> 上位规范：[AGENTS.md](../AGENTS.md)、[DATA_REPAIR_SPEC.md](DATA_REPAIR_SPEC.md)。
> 配套计划：[REMEDIATION_PLAN_P2.md](REMEDIATION_PLAN_P2.md)；执行清单：[remediation/CHECKLIST_P2.md](remediation/CHECKLIST_P2.md)。
> 本文只解决“怎么修、边界在哪、怎么验收”，不写具体代码；每一项实现前必须先过本文对应设计。

## 0. 目标与边界（D0）

P2 复审（2026-11-30）发现的问题不是“再加功能”，而是三类基础债：

1. **数据一致性**：同一事实在不同产物/页面上不一致，或迁移期双轨写读；
2. **运行可靠性**：失败不显性、写盘非原子、并发/单实例/节流没有系统保证；
3. **交付质量**：首屏过大、导航/可访问性缺口、文档漂移、测试偏静态。

P2 的完成标准不是“问题清单勾完”，而是：

- 每条修复都有**可证伪的验收**（先能复现，后能证明消失）；
- 每条修复都有**回滚路径**（代码开关/旧产物恢复/不删数据的隔离）；
- 每批变更都经过**独立审查**，审查不通过不得进入下一批；
- 修复后**同类问题不能再静默复发**（门禁/契约/预算测试固化）。

**不做**：不换技术栈；不重写指标口径；不删除死源缓存；不为“结构好看”搬 `data/`；不在同一提交混合“搬家/重构/行为修正”。

## 1. 设计原则

| 原则 | 落地要求 |
|---|---|
| 单一事实源 | 路径、交易日历、收盘语义、缓存根、页面产物发布各只有一套实现 |
| 单写者 | 每个缓存目录/产物只有一个模块负责写；读者只读，且通过公共 reader |
| 显式 as-of | 每个产物同时给出 `data_date`（真实最后观测）与 `generated_at`；历史点不得晚于 `data_date` |
| 原子发布 | 页面产物先完整序列化到临时文件，`fsync` 后 `os.replace`；读失败不得覆盖旧文件 |
| 失败显性 | 采集/校验/修复失败必须进日志、进报告、进退出码；禁止“继续跑下游吃旧数据” |
| 只增不减 | 历史缓存合并只增不减；死源缓存源不可达时绝不隔离/覆盖 |
| 可逆 | 数据迁移有开关；代码批次有标签；产物变更前有 canonical 快照 |
| 先测量后优化 | 性能项先有基线（体积/耗时/内存），再改，再对比 |

## 2. D1 逐股缓存统一（P0）

### 2.1 问题

`config.STOCK_CACHE_SOURCE` 默认 `stock_daily`，`build_breadth`/`build_crowding` 写 `stock_daily`；但 `build_arms`、`build_confirm`、`build_breadth_extra`、`build_rsi_breadth` 仍硬编码读 `breadth_prices`/`crowding_amounts`。下一次增量后 legacy 目录停在 11-30，四个派生卡会静默使用旧输入；由于这些步没有 `require_advance`，计划器不会报错。

### 2.2 方案比较

| 方案 | 结论 |
|---|---|
| A. 两套目录继续双写 | 拒绝：写放大、仍可能漂移 |
| B. 所有读者改为 `stockcache.read`，写者只写 `stock_daily` | **采用** |
| C. 用 junction/symlink 把旧目录指向新目录 | 拒绝：Windows 权限/部署复杂，且掩盖迁移问题 |

### 2.3 目标契约

```text
workbench/stockcache.py     唯一逐股缓存读写入口
  read(code) -> DataFrame[date, close, amount, volume]
  write(code, df)           原子写
  merge(code, fresh, cols)  只更新指定列
  codes() / path(code)
所有 pipeline 不得再出现 DATA / "breadth_prices"、DATA / "crowding_amounts"
（迁移工具/兼容测试除外，列入显式白名单）
```

迁移期开关保留：`STOCK_CACHE_SOURCE=legacy|stock_daily`。

- 第一阶段：读者统一走 `stockcache.read`；默认仍 `legacy`，保证行为不变。
- 第二阶段：在临时 `WORKBENCH_DATA` 上做等价验证；默认切 `stock_daily`。
- 第三阶段：旧目录只读保留 30 天，清理前出报告。

### 2.4 实施步骤

1. 给 `stockcache` 增加 `source()`/`root()`，由 `STOCK_CACHE_SOURCE` 决定；旧目录仅作为 legacy 读取源。
2. 改四个读者：`build_arms`、`build_confirm`、`build_breadth_extra`、`build_rsi_breadth`；禁止直接拼目录。
3. 加 AST 门禁：`workbench/pipeline` 中除 `stockcache.py` 外出现 `breadth_prices`/`crowding_amounts` 字面量即失败；迁移工具白名单。
4. 加契约测试：临时目录造 3 只股票、两条日期，验证 `read/merge/append`；再验证四个读者输出只依赖 `stockcache`。
5. 等价验证：同一输入下，分别以 legacy/stock_daily 运行四个步骤，比较产物 canonical hash；若不一致，定位到具体列/日期，不通过不切换。
6. 加“最后日期一致性”检查：四个派生产物的 `data_date` 必须不早于 `mood_breadth.csv`/`mood_crowding.csv` 的末日；不一致 FAIL（放在 `tests/data_governance.py` 或新的 `tests/cache_contract.py`）。

### 2.5 验收

- `rg 'breadth_prices|crowding_amounts' workbench/pipeline` 仅剩白名单；
- 在样本/临时数据上，legacy 与 stock_daily 两路四个产物 canonical hash 完全一致；
- 下一次真实增量后，`mood_arms.csv`、`mood_confirm_limits.csv`、`mood_breadth_extra.csv`、`rsi_breadth.json` 的末日 = `data_date`；
- 回滚：`STOCK_CACHE_SOURCE=legacy`，无需改代码。

## 3. D2 综合分 as-of 与周频标签（P0）

### 3.1 问题

`build_mood.py` 用 `comp.resample("W-FRI").last()` 生成 `composite.history`；11-30 所在周被标到 **2026-12-04**（未来）。`mood_data.composite.score = 36.04` 是 11-30 当日正确值；`daily_report` 用 history 回填到 11-30，得到 11-27 的 34.62；同页 overview 又显示 36.04 / 12-04。

### 3.2 目标语义

```text
composite.history[*].date  = 该周内最后一个真实观测日（不是合成周五）
composite.history[*].partial = 该周是否未完结
composite.score            = data_date 当日综合分
daily_report.snapshot.date = data_date
daily_report.snapshot.composite = 同一 data_date 的综合分
所有 history.date <= data_date
```

### 3.3 方案

- 抽出纯函数 `weekly_view(daily_comp: pd.Series, as_of: date)`：
  - 按 ISO 周分组，取组内最后一个真实日期与分数；
  - 若该周最后日期 < 周五，`partial=true`；
  - 输出按日期升序，且 `date <= as_of`。
- `build_mood` 只调用该函数，不再直接 `resample`。
- `daily_report` 的 `cur` 改为“取 `data_date` 当日综合分”；若当天无点，取 `<= data_date` 最后一点并在 `snapshot` 标 `composite_date`，不得把旧值伪装成当天。
- `mood.js` 的 hero 使用 `composite.score` + `data_date`；图表 x 轴不再出现未来点。
- 过渡开关：`MOOD_COMPOSITE_LABEL=legacy|actual`，默认 `actual`；legacy 仅用于对比，稳定后删除。

### 3.4 测试

1. 周一/周三/周五/节假日四种 as_of，断言最后点日期 ≤ as_of、`partial` 正确；
2. `daily_report.snapshot.composite == mood_data.composite.score`；
3. `daily_report.overview` 综合分行的 `data_date == data_date`；
4. 页面 Playwright：mood 图 x 轴最后一个标签 ≤ data_date；daily hero 与 overview 数值一致。

### 3.5 验收与回滚

- 重建 `mood_data`/`daily_report` 后三条断言全过；
- 回滚：恢复旧产物（`data/_snapshots/P2_BASE`）+ `MOOD_COMPOSITE_LABEL=legacy`；数据不入库，可随时重算。

## 4. D3 原子发布与死源保护（P1）

### 4.1 统一发布契约

- 所有 `data/<name>.json` + `.js` 页面产物必须经 `core.write_json_js` 或新增 `publish_pair`；
- 禁止 `Path.write_text(json.dumps(...))` 直接写页面产物；
- 写入顺序：完整序列化 → 临时文件 → `flush/fsync` → `os.replace`；JSON 与 JS 各自原子，页面只读 JS；
- 大产物（mood/cb/option）序列化一次，json/js 共用同一字符串，避免 5.7MB 算两遍。

### 4.2 死源缓存

- `build_confirm` 的 QVIX：旧缓存读取失败时 **不得写**；抛错/告警并退出该步，保留旧文件；
- `build_fear_greed._write_qvix_cache`：保留“读失败不写”的现有行为，改为原子写；
- 所有死源缓存写入前检查 `dead_source` 守卫；源不可达不隔离。

### 4.3 门禁与测试

- AST 门禁：`pipeline` 中页面产物不得直接 `write_text`；白名单只允许 raw/中间产物。
- 故障注入测试：mock `os.replace` 抛错，验证旧文件仍完整、临时文件清理。
- 目录 fsync（POSIX）可选；Windows 至少 `flush+fsync` 文件。

### 4.4 验收

- `mood_data.js`/`cb_data.js`/`index_data.js`/`confirm_data.js` 均走原子发布；
- 断电/异常注入后旧版本仍可服务；
- 回滚：代码回退；产物恢复 `P2_BASE` 快照。

## 5. D4 verify/repair 的失败语义（P1）

### 5.1 L3 隔离

- `check_l3` 的 `fn()`、`_l3_daily` 全部包 `try/except`；异常记 `WARN`（含异常类型/摘要），不中断其他条目；
- `run_verify` 报告用 `atomic_write_text`；
- `repair` 不允许因单条 L3 异常整轮崩溃。

### 5.2 repair 逐股闭环

- 逐股隔离记录 `{orig, q, rerun}`；重采后逐只检查：
  - 新文件存在且 L1 通过 → PASS；
  - 新文件缺失/FAIL → `shutil.move` 回原位，记录 `RESTORED`；
- `repair` 退出码：有 `RESTORED`/`MISSING` 时非 0，报告列出；
- `--deep` 明确传给 `run_steps(deep=True)`；只对登记序列生效；
- dry-run 日志改为“校验报告/manifest 均不写”，与实际一致。

### 5.3 审计与清单

- `audit_daily_continuity` 插值必须落 `*_audit.json`；verify 路径也写（或显式标 `mode=presence-only` 并有文件）；
- manifest ⊆ REGISTRY：`cb_history`、`futures_rank_src`、`option_cffex_zip`、`option_czce_first_seen`、`option_live`、`own_iv` 六键注册或显式豁免；
- `cb_history`（48MB）登记 L1（行数/起止日）+ 出处；必要时 L2 只查尾部。

### 5.4 测试

- mock fetcher 抛异常：verify 仍产出完整报告；
- 逐股隔离 → 重采失败 → 文件回到原位；
- `--deep` 断言传给 runner；
- manifest/REGISTRY 集合门禁。

## 6. D5 DAG、单实例与节流（P1）

### 6.1 串行失败传播

- `run_steps` 顺序/并行统一维护 `failed` 集合；
- 下游 `depends` 命中失败 → 记 `blocked`，不启动；
- `all_ok=False`，批次退出非 0；
- 测试：`slow` + `dep` 在 `workers=1` 与 `2` 都 blocked。

### 6.2 单实例

- `start_site.main` 第一步取 `data/_run.lock`（`_file_lock` 跨进程），拿不到立即退出 2；
- 写 PID/启动时间到锁文件旁；退出/异常释放；
- 先锁后 `build_plan`/更新，最后 bind 端口；端口被占也干净退出；
- 不在 import 期 `os.chdir`，只在 `main()` 设置 cwd；`DATA` 用 `paths.DATA`。

### 6.3 跨进程节流

- 新增 `workbench/core.py` 的 `global_throttle(min_interval)`：用锁文件 + 时间戳文件做跨进程令牌桶；
- 所有网络请求走 `throttle()`/`global_throttle()`；`--workers>1` 默认仍 1，只有显式 `--unsafe-parallel` 才允许，并在日志/文档标注风险；
- 测试：两个子进程各发 10 次请求，总 span ≥ 19×0.35s。

### 6.4 运维

- run log 保留 30 天；按天/大小切分；
- `last_update.ok=false` 在控制台 + `data/_alerts.log` 留痕；可选 Windows 事件日志；
- `tools/backup_small_products.py` 备份 <10MB 产物到 `data/_backup/`；
- `tools/data_stats.py` 增加 legacy/backup/log 分类；
- `hygiene_check` 扩展 `.log/.err/.png/.bak` 预算。

## 7. D6 静态服务与安全（P1）

### 7.1 目标

- 只服务白名单目录：`/web`、`/data`、`/vendor`、`/reports`；
- 禁止 `.git`、`.workbuddy`、`workbench`、`tests`、`archive`、点文件、目录列表；
- `/data` 只读 GET；不提供写方法；
- Host 仅允许 `localhost`/`127.0.0.1`（防 DNS rebinding）；
- API CORS 从 `*` 改为同源白名单；500 不回传异常文本，只回 request id。

### 7.2 实现

- 自定义 `SafeHTTPRequestHandler`：`translate_path` 先 URL-decode、`resolve()`，再检查是否在 `ALLOWED_ROOTS` 下；拒绝符号链接逃逸；
- `list_directory` 覆盖为 404；
- `PAGE_MAP` 保持 302；静态资源走白名单；
- 测试：`/.git/config`、`/data/`、`/../`、编码穿越、Host 伪造、`/workbench/core.py` 全部 404/403。

### 7.3 回滚

- 安全限制只影响 HTTP 服务；失败可临时用 `--legacy-static` 启动（仅本地调试），默认关闭。

## 8. D7 前端交付、导航与可访问性（P1/P2）

### 8.1 首屏预算

目标（本地无压缩基线，压缩后按 1/3 估）：

| 页面 | 当前 | 目标 |
|---|---:|---:|
| mood | 7.6MB / 22 资源 | ≤3.0MB 首屏；其余按需 |
| option | 10.5MB（含 state 3.1MB） | ≤3.0MB；state ≤300KB |
| futures | 1.3MB | ≤1.5MB（保持） |
| daily | 1.05MB | ≤1.5MB |

手段：

1. `mood_data.js` 拆 `mood_summary.js`（综合分/当前面板/顺序）+ `mood_history/<panel>.json`（区间按需）；首屏只画综合分与当前值，卡片进入视口再加载历史。
2. `option_chain.js` 拆 `option_index.js`（meta/targets/当日摘要）+ `option_chain/<target>/<date>.json`；按标的/到期月懒加载。
3. `/api/option/state` 支持 `codes`/`expiry` 过滤，只回当前视图；轮询用 `since` 增量或 ETag。
4. 开发服务器支持 gzip/br（`Accept-Encoding`），构建时预压缩；CI 加预算断言（Playwright `transferSize`）。

### 8.2 导航单一来源

- 新建 `web/nav.js`（或 `app.js` 内 `NAV`）作为唯一栏目表：key、分组、顺序、图标；
- 侧栏/顶栏由同一表生成；删除 9 份手写侧栏；
- 首页卡片补 option；futures/cb 分组顺序统一；
- 移动端 `scrollIntoView({inline:"center"})` 当前项。

### 8.3 可访问性

- 每页 `<main id="main">` + skip link；
- ECharts 容器加 `role="img"`/`aria-label`，并提供关键数据表/摘要；
- 表头排序改 `<button>` 或 `tabindex=0` + Enter/Space；
- modal 加 `role="dialog"`/`aria-modal`/焦点陷阱/Esc；
- 浅色主题 `--text-3`、`--brand` 提到 ≥4.5:1；图表文字同步。

### 8.4 生命周期与健壮性

- 统一 `chartRegistry`：注册/销毁/resize/主题订阅；RSI 卡接入；option resize 只绑一次；
- 盘中轮询用 `setOption(..., {notMerge:false})` 保留缩放；
- 数据 schema 加 `schema_version`；前端 `assertShape` 失败只坏一张卡，不整页 loading；
- `ensureDay` 加 15s AbortSignal + 状态码检查。

## 9. D8 架构与性能（P2）

- `build_mood` 拆 `mood_sources.py` / `mood_panels.py` / `build_mood.py`；保持 `METRIC_BUILDERS` 注册表不变，产物逐字节一致（除生成时间）。
- `build_cb.main` 拆 `load/publish`；48MB `history.csv` 追加写 + 原子替换，不再每日全表重写。
- 15:30/交易日语义收敛到 `clock`；`build_futures`/`build_option_chain`/`snapshot` 改调用。
- 重试收敛到 `core.retry`（或 `core.fetch` 包装），`option_core` 日档至少 2 次重试。
- 依赖方向：`verify/repair` 不反向 import `workbench.entry`；`start_site` 的“补章”逻辑下沉到 `verify/stamp` helper；`factor_utils` 不再 re-export `DATA`/`write_json_js`（或明确标注为研究层兼容层）。
- `pct_rank` 先测 25 面板 × 6000 行耗时；若 >2s 再优化（rolling rank/近似），不为优化而改口径。
- `build_futures` 500 个 history 只在窗口变化/新增日写；旧快照可 gzip；页面按需读。
- `build_own_iv` 的 k-chart sqlite 改为可选环境变量 `KCHART_BARS`，不存在则跳过；绝不写外部仓库。
- CFFEX zip 下载后 `zipfile.ZipFile` 校验，失败不落缓存；写临时文件 + 原子替换。

## 10. D9 测试、CI 与发布（P1/P2）

### 10.1 测试金字塔

| 层 | 内容 | 进 CI |
|---|---|---|
| 单元 | core/stockcache/clock/atomic/weekly_view/reader | 是 |
| 契约 | 产物 schema、manifest⊆REGISTRY、缓存末日一致 | 是 |
| 集成 | WORKBENCH_DATA 临时目录跑 verify/repair/runner | 是 |
| HTTP | smoke + 安全用例（目录/穿越/Host/CORS） | 是 |
| 浏览器 | Playwright 6 页 + 390px + 预算/控制台 | 可选 job（可手动触发） |
| 数据值级 | `verify --sample` 联网 L3 | 本地手动，不进 CI |

### 10.2 CI 变更

- 增加 `verify --no-network`（用 `tests/fixtures` 的 `WORKBENCH_DATA`）、`smoke`、`futures_history_gate`；
- `warn_budget`/`hygiene_check` 在无数据时明确 skip（打印原因）或失败，不假装通过；
- pip cache、锁定 ruff 版本、`permissions: contents: read`、`concurrency`；
- 覆盖率（至少 workbench/core、stockcache、verify、repair、verify/repair 关键路径）；
- 依赖审计（pip-audit 可选 job），不阻塞主流程但出报告。

### 10.3 发布

- 每个 batch 一个分支/tag；PR 模板含“设计/验收/回滚/证据”四段；
- CHANGELOG 按 Unreleased → 版本；每次合并前更新；
- 清理/归档落后分支；`plan_shadow` 用 `git merge-base` 动态找旧提交，找不到则 skip 并说明。

## 11. 设计与实现的分界（D11）

本文通过评审后，**每项实现前**还要在 `CHECKLIST_P2` 写：

- 该项的设计引用（D1–D9 的具体小节）；
- 复现命令/失败用例；
- 最小改动范围（禁止顺手重构）；
- 验收命令（目标测试 + 全套门禁）；
- 回滚步骤（代码/数据/开关）。

没有这五项，不进入实现。
