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
  source() -> "legacy" | "stock_daily"
  read(code, columns=("close","amount","volume")) -> DataFrame[date, ...]
      stock_daily: 读 data/stock_daily/<code>.csv 四列
      legacy:      breadth_prices/<code>.csv(date,close)
                 + crowding_amounts/<code>.csv(date,amount)
                 按 date outer merge；volume 缺失为 NaN（只读兼容）
  write(code, df, columns=("close","amount","volume"))  原子写
      stock_daily: 四列
      legacy:     按 columns 分别写回两个旧目录（仅迁移期）
  merge(code, fresh, columns)  只更新指定列
  codes()                      当前主源的代码列表

读者（arms/confirm/breadth_extra/rsi_breadth/breadth/crowding）不得直接拼旧目录；
白名单：stockcache 本身、verify.check_per_stock、迁移/兼容测试。
```

迁移期开关：`STOCK_CACHE_SOURCE=legacy|stock_daily`、`STOCK_CACHE_DUAL=0|1`。**legacy 必须能读、能写、能回滚**，不能只是“读旧目录的 close”而丢掉 amount。

- **阶段 1（迁移窗口）**：**保持 `stock_daily` 为主源**，`STOCK_CACHE_DUAL=1` 时每次写入同时同步 legacy；迁移窗口 `config.STOCK_CACHE_DUAL` 默认 `"1"`，`start_site` 也 `setdefault`。这样现有主路径不变，legacy 仍跟到最新，回滚到 legacy 不会读到冻结档。
- **阶段 2（切换）**：`stockcache_audit` 通过后，`STOCK_CACHE_DUAL=0`；legacy 不再写，作为只读备份；主源仍是 `stock_daily`。
- **阶段 3（清理）**：`verify.check_per_stock` 已切 `stockcache`；legacy 只读保留 30 天，出报告后清理。

> 不接受“阶段 1 只写 legacy、stock_daily 停更”的迁移方式：那会让回滚读到旧档，也会让阶段 2 切换时丢新日期。

### 2.4 实施步骤

1. 给 `stockcache` 增加 `source()/root()`、按 `columns` 读取、legacy 双目录适配器、按 `columns` 写回 legacy；`volume` 在 legacy 下是 NaN（reader 必须容忍）。
2. 增加 `STOCK_CACHE_DUAL`：`write/append_snapshot` 在 dual=1 时同时写主源与另一套。**副源失败必须让该步失败**（返回非 0 / 抛错），并写 `dual_degraded=true`；不允许“只告警继续”，否则另一套会静默缺日。写入顺序为“先副源、后主源”，保证失败后主源仍停在旧日、下次可重试。迁移窗口 `config.STOCK_CACHE_DUAL` 默认 `"1"`，`start_site.main` 也 `setdefault`；阶段 2 改为 `"0"` 并删除该默认。测量双写耗时（5580 只/日）。
3. 改四个读者 + 两个写者：`build_arms`、`build_confirm`、`build_breadth_extra`、`build_rsi_breadth`、`build_breadth`、`build_crowding`；读者按需 `columns=("close",)`/`("amount",)`/两者。
4. AST 门禁按**调用**判定：只扫四个读者模块，禁止 `pd.read_csv/glob` 直接指向 `breadth_prices`/`crowding_amounts`；写者/`verify.check_per_stock`/迁移工具显式白名单。不要用全 pipeline 字符串扫描（`build_mood` 的描述性文案会误报）。
5. 契约测试：临时目录造 3 只股票、两条日期；分别以 legacy/stock_daily/dual 跑 `read/merge/write`，验证 legacy 缺 volume、两模式列/值正确、dual 两边一致。
6. 等价验证：同一输入下，分别以 legacy/stock_daily 运行四个步骤，比较产物 canonical hash；若不一致，定位到具体列/日期，不通过不切换。legacy 模式必须能通过，否则回滚契约不成立。
7. 加“最后日期一致性”检查：四个派生产物的 `data_date` 必须不早于 `mood_breadth.csv`/`mood_crowding.csv` 的末日；不一致 FAIL（`tests/cache_contract.py`）。
8. 加 `stockcache_audit`：dual 模式下抽样 100 只，检查 `stock_daily` 与 legacy 的 close/amount 同日逐值一致、两边最后日期一致；**任何一项不通过禁止阶段 2 切换**。
9. 在 legacy 清理前，把 `verify.check_per_stock` 改为 `stockcache.read`（或保留只读 legacy 适配器），否则清理后逐股校验空转。

### 2.5 验收

- 四个读者不再直接读旧目录；写者/校验器的旧目录访问在显式白名单；
- dual 模式下 legacy 与 stock_daily 的 close/amount 同日逐值一致（抽样 100 只 + 末日）；
- 在样本/临时数据上，legacy 与 stock_daily 两路四个产物 canonical hash 完全一致；legacy 模式可读 close+amount；
- 下一次真实增量后，`mood_arms.csv`、`mood_confirm_limits.csv`、`mood_breadth_extra.csv`、`rsi_breadth.json` 的末日 = `data_date`；
- `verify.check_per_stock` 在 legacy 清理后仍能工作（或明确保留只读 legacy 路径）；
- 回滚：`STOCK_CACHE_SOURCE=legacy` + `STOCK_CACHE_DUAL=1`，两边均未停更；回滚后重新切回 stock_daily 不丢日期。

## 3. D2 综合分 as-of 与周频标签（P0）

### 3.1 问题

`build_mood.py` 用 `comp.resample("W-FRI").last()` 生成 `composite.history`；11-30 所在周被标到 **2026-12-04**（未来）。`mood_data.composite.score = 36.04` 是 11-30 当日正确值；`daily_report` 用 history 回填到 11-30，得到 11-27 的 34.62；同页 overview 又显示 36.04 / 12-04。

### 3.2 目标语义

```text
composite.history 是“周频视图”：
  - 已完结周：date = ISO 周五（周期标签，可能是节假日），partial=false
  - 最后一周：date = 该周实际最后交易日，partial 由官方日历判断
      · 本周还有晚于 as_of 的交易日 → partial=true
      · 周五休市且周四已是本周最后交易日 → partial=false
  - 任何 date <= as_of（= data_date）
composite.score            = comp.loc[as_of]（与 history 末点同源）
daily_report.snapshot.date = data_date
daily_report.snapshot.composite = 同一 data_date 的综合分
daily_report.meta.data_date == mood_data.data_date
```

**历史兼容性决策（实测后回退）**：先试过“全部周用真实最后交易日”，实测 `mood_data` 有 **364 个周标签**从周五变为实际末日（远多于预估的 34 个短周），`daily_report` 有 52 处字段变化。这个改动会重写近 30% 的周标签和下游 hub/analog 统计，超出 P2 的“修当前周未来日期”目标。因此最终选择：

- **已完结周保留 ISO 周五周期标签**，历史点的 `date/score` 与旧产物一致；新增 `partial` 字段（结构差异，允许），不能据此声称逐字节相同；
- **只有最后一周用真实末日**，从而 `max(history.date) <= data_date`，不再出现 12-04；
- 当前短周（如 06-18 周五休市）用 06-18、`partial=false`；下一周再看时它成为历史周，回填为周五 06-19。这是一次性单点 relabel，`daily_report` 最多影响 1 天，必须在 diff 中单独列出；
- `confirm` 只在 rerun 时验证；若其触发日变化，同样限定在该单点并审查。

### 3.3 方案

- 抽出纯函数 `weekly_view(daily_comp: pd.Series, as_of: date, calendar: Sequence[date])`：
  - 已完结周：取组内最后一个真实交易日分数，`date = Timestamp.fromisocalendar(year, week, 5)`（周五周期标签），`partial=false`；
  - 最后一周：`date = 实际最后交易日`；`partial = 本周存在晚于 as_of 的交易日`（官方日历；周五休市且周四已是最后交易日 → false）；
  - 输出按日期升序，且 `date <= as_of`。
- `build_mood` 只调用该函数；`composite.score = float(comp.loc[as_of])`，不再用 panels 当前值另算一个“当前分”；若 `as_of` 无点，取 `comp[comp.index <= as_of].iloc[-1]`，写 `composite.meta.score_date`，UI 必须显示该日期，不得伪装成 `as_of`；若 `comp` 为空或计算失败，**抛错/不发布**，而不是写半成品。
- `daily_report` 的 `cur` 取 `data_date` 当日综合分；若当天无点，取 `<= data_date` 最后一点并写 `composite_date`，但 `snapshot.date` 只能是 `composite_date`，不得把旧值标成当天。
- `mood.js` hero 使用 `composite.score` + `(composite.date || data_date)`；两者不同时显示“综合分截至 / 面板数据至”；图表 x 轴不再出现未来点；`history[-1].date == composite.date` 时，`history[-1].score == composite.score` 必须成立。
- 回滚不靠运行时开关：保留 `P2_BASE_FINAL` 快照与 `MOOD_COMPOSITE_LABEL` **不实现**（避免“文档有开关、代码没有”的假回滚）；回滚用产物快照 + 代码 revert。
- 影响面清单：`build_daily_report`（hub/analog/overview）、`build_confirm`（背离触发日）、`mood.js`（hero/图表）、`daily.js`；diff 只允许“最后周点 + 其单日影响”，任何历史点变化都停止。

### 3.4 测试

1. `as_of` 为周一/周三/周五/节假日，断言最后点日期 ≤ as_of、`partial` 正确；
2. 周五休市：`as_of=2026-06-18`（06-19 休市，下一交易日 06-22）→ 最后点 06-18、`partial=false`；`as_of=2026-06-17` → `partial=true`；`as_of=2026-06-22` → 上一周 06-19（周五周期标签，`partial=false`）、当前周 06-22（`partial=true`）；
3. 当前短周 `as_of=2024-02-08` → 02-08；下一周 `as_of=2024-02-19` → 上一周回填 02-09（周五）；
4. 真实产物：除最后一点外，`history` 的日期/分数与 `P2_BASE_FINAL` 完全一致；最后一点 12-04→11-30、分数不变；
5. `daily_report.snapshot.composite == mood_data.composite.score`；
6. `daily_report.overview` 综合分行的 `data_date == data_date`；`daily_report.meta.data_date == mood_data.data_date`；
7. `history[-1].date == data_date` 时 `history[-1].score == composite.score`；
8. 数据级断言通过后，页面 Playwright 检查 x 轴末日 ≤ data_date、daily hero 与 overview 一致；Playwright 不是 W1 的阻塞项，可在 R8-02 统一跑。

### 3.5 验收与回滚

- 重建 `mood_data`/`daily_report` 后 1–7 全过；diff 只允许最后周点/单日影响，历史点不得变化；
- 回滚：恢复旧产物（`data/_snapshots/P2_BASE_FINAL`）+ 代码 revert；数据不入库，可随时重算。

## 4. D3 原子发布与死源保护（P1）

### 4.1 统一发布契约

- 所有 `data/<name>.json` + `.js` 页面产物必须经 `core.write_json_js` 或新增 `publish_pair`；
- 禁止 `Path.write_text(json.dumps(...))` 直接写页面产物；
- 写入顺序：完整序列化 → 临时文件 → `flush/fsync` → `os.replace`；JSON 与 JS 各自原子，页面只读 JS；
- 大产物（mood/cb/option）序列化一次，json/js 共用同一字符串，避免 5.7MB 算两遍。

### 4.2 死源/坏缓存保护

- `build_confirm` 的 QVIX：旧缓存读取失败时 **不得写**；抛错/告警并退出该步，保留旧文件；
- `build_fear_greed._write_qvix_cache`：保留“读失败不写”的现有行为，改为原子写；
- `core.merge_series`：旧缓存读失败不得 `return fresh` 后让 `get_or_fetch` 覆盖；抛 `CacheCorrupt`（或返回 `None` 并让 `get_or_fetch` 跳过写入），保留旧文件并告警；
- `get_or_fetch`：只有“旧缓存可读或不存在”时才允许写；写前再确认目标仍是同一路径；
- 所有死源缓存写入前检查 `dead_source` 守卫；源不可达不隔离；
- `verify.check_l3` 的死源探测加节流/缓存（同一轮只探一次）。

### 4.3 门禁与测试

- AST 门禁：`pipeline` 中页面产物不得直接 `write_text`；白名单只允许 raw/中间产物。
- 故障注入测试：mock `os.replace` 抛错，验证旧文件仍完整、临时文件清理。
- 坏缓存测试：旧缓存写坏 + fetcher 成功，断言 `get_or_fetch`/`merge_series` **不覆盖**旧文件（sha256 不变），并给出可读告警。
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
- manifest ⊆ REGISTRY：`cb_history`、`futures_rank_src`、`option_cffex_zip`、`option_czce_first_seen`、`option_live`、`own_iv` 六个**数据键**（不含 `_schema`）注册或显式豁免；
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

- 新增 `core.try_lock(path)`：Windows `msvcrt.LK_NBLCK`、POSIX `LOCK_NB`，非阻塞；拿不到立即返回失败（不能复用现有阻塞式 `_file_lock`，否则第二个实例会挂起）。
- `start_site.main` 第一步取 `data/_run.lock`，拿不到打印“已有实例”并退出 2；
- `serve.py` 同样取锁（或明确“静态服务可多开但更新器单实例”，二选一写进文档）；两个入口共用同一锁语义。
- 写 PID/启动时间到锁文件旁；退出/异常释放；
- 先锁后 `build_plan`/更新，最后 bind 端口；端口被占也干净退出；
- 不在 import 期 `os.chdir`，只在 `main()` 设置 cwd；`DATA` 用 `paths.DATA`；`serve.py` 同样处理。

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
- **`/data` 做文件级白名单，不只挡目录列表**（按页面实际 fetch 清单生成，避免新增页面 404）：
  - 允许：顶层 `*.js`、`*.json`；`daily_reports/*.json`（`daily.js:69`）；`futures_history/*.json`；`option_chain/cache/eod/*.json`；`mood_history/*.json`（R5 新增）；`option_chain/history/<target>/*.json`（R5 新增）；
  - 拒绝：`*.csv` 源缓存（`mood_qvix.csv`、`stock_daily/*.csv`、`futures_holdings/cache/*`、`cb_cache/history.csv` 等）、`*_before_*.json`、`_manifest.json`、`_verify_report.json`、日志/隔离目录；
  - `/data/` 目录本身 404；白名单用“页面 URL 清单”驱动，新增 fetch 必须同步测试；
- `/data` 只读 GET；不提供写方法；
- Host 仅允许 `localhost`/`127.0.0.1`（防 DNS rebinding）；
- API CORS 从 `*` 改为同源白名单；500 不回传异常文本，只回 request id。

### 7.2 实现

- 自定义 `SafeHTTPRequestHandler`：`translate_path` 先 URL-decode、`resolve()`，再检查是否在 `ALLOWED_ROOTS` 下；拒绝符号链接逃逸；
- `/data` 在目录白名单之外再做 **glob/后缀白名单**（见 7.1），命中才返回；
- `list_directory` 覆盖为 404；
- `PAGE_MAP` 保持 302；静态资源走白名单；
- 测试：`/.git/config`、`/data/`、`/data/mood_qvix.csv`、`/data/stock_daily/000001.csv`、`/data/_manifest.json`、`/../`、编码穿越、Host 伪造、`/workbench/core.py` 全部 404/403；页面实际引用的 `data/*.js`、`data/daily_reports/2026-11-30.json`、`futures_history/2026-11-30.json`、`option_chain/cache/eod/2026-11-30.json`、R5 新增的 `mood_history/*.json`、`option_chain/history/<target>/<date>.json` 仍 200。

### 7.3 回滚

- 安全限制只影响 HTTP 服务；失败可临时用 `--legacy-static` 启动（仅本地调试），默认关闭。

## 8. D7 前端交付、导航与可访问性（P1/P2）

### 8.1 首屏预算

**预算口径必须写清**（否则“压缩后达标”会掩盖解析量）：

| 页面 | 当前 decoded | 目标 decoded | 目标 transfer（gzip/br 后） |
|---|---:|---:|---:|
| mood | 7.6MB / 22 资源 | ≤3.0MB | ≤1.2MB |
| option | 10.5MB（含 state 3.1MB） | ≤3.0MB | ≤1.2MB |
| futures | 1.3MB | ≤1.5MB | ≤0.6MB |
| daily | 1.05MB | ≤1.5MB | ≤0.6MB |

CI/Playwright 同时记录 `decodedBodySize` 与 `transferSize`；只改压缩不改拆分不算达标。

**兼容边界**：`mood_data.json/js`、`option_chain.json/js` 是 `workbench/products.py` 登记产物，**不重命名**。拆分采用“新增汇总入口 + 旧完整产物保留”：

1. 新增 `mood_summary.js`（综合分/当前面板/顺序）作为页面首屏入口；`mood_data.js` 继续生成，供旧页面/对比使用，逐字节一致（除 generated_at）。
2. 新增 `mood_history/<panel>.json`（区间按需）；页面按卡片懒加载。
3. 新增 `option_index.js`（meta/targets/当日摘要）+ `option_chain/history/<target>/<date>.json`；`option_chain.js` 保留兼容。
4. `products.py`、`tests/products_check`、`frontend_check`、页面 `<script src>` 同步登记新入口；旧产物契约不变。
5. 过渡开关：`WEB_SPLIT_PAYLOAD=0|1`（服务端注入或页面读 query），默认 0 直到 R5 验收通过；回滚只需关开关。
6. `/api/option/state` 支持 `codes`/`expiry` 过滤，只回当前视图；轮询用 `since`/ETag；目标 ≤300KB。
7. 开发服务器支持 gzip/br（`Accept-Encoding`），构建时预压缩；CI 预算断言同时看 decoded/transfer。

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

## 11. 设计与实现的分界（D10）

本文通过评审后，**每项实现前**还要在 `CHECKLIST_P2` 写：

- 该项的设计引用（D1–D9 的具体小节）；
- 复现命令/失败用例；
- 最小改动范围（禁止顺手重构）；
- 验收命令（目标测试 + 全套门禁）；
- 回滚步骤（代码/数据/开关）。

没有这五项，不进入实现。
