# 2026Q4 项目改进计划（基线 `029432c`）

> 依据：[项目体检报告](#附录a体检基线)（2026-12-10）与现有设计文档。
> 原则：**先设计、后实现；每批一个可回滚的提交；所有新门禁零网络可复现。**
> 本文是总纲；需要架构决策的部分各有独立设计文档，见 [§3 工作流总览](#3-工作流总览)。

## 0. 一页结论

项目当前是 **7.8/10**：数据纪律、验证方法论、门禁密度属于同类项目上游；短板集中在
**可复现性、预登记强制、回测底座运维、单一事实源、可观测性、前端结构**。

本计划 **不新增指标、不改统计结论、不自动翻 catalog**。目标是把“可信”从
“靠纪律和文档”升级为“靠机器约束和可重放证据”，再用前端/模块化把维护成本降下来。

八个工作流、约 **10–12 周**（单人；AI 协作可压缩实现时间，但评审与门禁不可省）：

| 阶段 | 工作流 | 产出 | 预计 |
|---|---|---|---|
| P0 基线加固（第 1 周） | W3 部分 + W4 部分 + W5 只读 | 文档零漂移、底座/运行状态可见 | 3–4 天 |
| P1 可复现与诚信（第 2–4 周） | W1 + W2 + W5 告警 | 预登记强制、快照重放、失败告警 | 2–3 周 |
| P2 单一事实源与运维（第 5–7 周） | W3 + W4 + W5 守护 | 页面/文档/状态一处注册；底座自动维护 | 2–3 周 |
| P3 前端与模块（第 8–12 周） | W6 + W7 + W8 | 前端可测、模块可裁剪、研究覆盖扩展 | 3–4 周 |

## 1. 目标与非目标

### 1.1 目标（可证伪）

1. **可复现**：任何新的 confirmatory 研究跑批，6 个月后只凭仓库 + 快照即可重放出
   **逐字节一致**的 `odds_audit/ic_audit/event_audit`。
2. **诚信**：spec 变更后不可能静默覆盖上次审计；`verified` 必须同时通过局部 q 与
   **全局试验族 q**；exploratory 永不 `verified`。
3. **可运维**：数据底座（复权/退市/点时行业）有新鲜度状态与自动维护；任一步连续失败
   或整轮失败在**一个调度周期内**可见；`start_site` 退出可自动拉起。
4. **单一事实源**：页面、产品、DAG、文档计数由一处声明派生；加一页只改一处，
   文档漂移由门禁拦截。
5. **前端可控**：首屏载荷有预算、纯函数有单测、关键页面有 fixture 浏览器测试。
6. **模块可裁剪**：新 clone 可只建立“核心包”，其余模块按需 consent；支持离线数据包
   导入/导出。

### 1.2 非目标

- 不为了“翻出 verified”而放宽阈值、增加检验或改口径；0 verified 仍是可接受结论。
- 不引入第二套采集/节流/缓存；所有新采集仍走 `workbench.core`。
- 不把看板与回测合并；不复权看板与复权底座保持物理隔离。
- 不做多用户/远程鉴权；本计划仍是本机单用户工作台（安全边界不变）。
- 不重写前端框架；优先拆分纯函数与组件，不做大爆炸迁移。

## 2. 设计原则（十条不变量）

1. **单一事实源**：页面、产品、序列、模块、状态各只有一处声明，其余是派生视图。
2. **只增不改**：审计、快照、trial_log、归档只追加；修订用新条目，不就地改历史。
3. **PIT 不可妥协**：所有研究/复盘输入在 `as_of` 截断；快照记录 `as_of`。
4. **失败可见**：新增代码不得用静默 `except`；失败必须有状态、日志、告警三件套。
5. **可复现优先**：confirmatory 跑批没有快照就不允许发布 `verified`。
6. **统计诚信**：预登记、族系 FDR、OOS/placebo 是门槛，不是装饰；exploratory 与
   confirmatory 在数据层可分。
7. **渐进迁移**：新结构先以兼容视图并存，旧路径保留一个版本；每步有回滚。
8. **零网络门禁**：所有新测试在无 `data/`、无网络下可跑；联网验证只在本地手动。
9. **可逆**：新调度/新存储/新页面均可用开关或文件回退；不删旧产物。
10. **不自动翻 catalog**：任何自动化只能产出证据，不能改 `SeriesSpec.odds`。

## 3. 工作流总览

| ID | 工作流 | 优先级 | 解决什么 | 设计文档 | 预计 |
|---|---|---|---|---|---|
| W1 | 研究诚信与全局试验族 | P0 | spec 变更静默覆盖；跨 spec 多重检验 | [design/RESEARCH_INTEGRITY](design/RESEARCH_INTEGRITY.md) | 4–6 人日 |
| W2 | 可复现数据快照 | P0 | 缓存可变导致旧审计不可重放 | [design/RESEARCH_SNAPSHOTS](design/RESEARCH_SNAPSHOTS.md) | 4–5 人日 |
| W3 | 回测底座运维 | P0 | 复权/退市/点时行业不在调度、无新鲜度 | [design/BACKTEST_BASE_OPS](design/BACKTEST_BASE_OPS.md) | 3–4 人日 |
| W4 | 单一事实源注册表 | P0 | 四套页面注册表、文档计数漂移、readiness 只看存在 | [design/SINGLE_SOURCE_REGISTRY](design/SINGLE_SOURCE_REGISTRY.md) | 6–8 人日 |
| W5 | 运维可观测与告警 | P0 | 无 watchdog、无告警、模块构建不可控 | [design/OPS_ALERTING](design/OPS_ALERTING.md) | 4–5 人日 |
| W6 | 前端拆分与性能 | P1 | 上千行单文件、无 JS 测试、首屏 3–4MB | [design/FRONTEND_DECOMPOSITION](design/FRONTEND_DECOMPOSITION.md) | 10–15 人日 |
| W7 | 模块化扩面与离线包 | P1 | 只有 sector 一个模块；首下仍 2–3h | [design/MODULE_ROLLOUT](design/MODULE_ROLLOUT.md) | 8–10 人日 |
| W8 | 研究与页面一致性/覆盖 | P1/P2 | 三份副本、赔率只测 6 条、全局 q 缺失 | [design/RESEARCH_COVERAGE](design/RESEARCH_COVERAGE.md) | 持续 |

## 4. 分期路线

### Phase 0：基线加固（第 1 周，3–4 天）

目标：先把“看得见”和“不会漂”做掉，不改变任何数据口径。

1. **W4 的只读部分**
   - 新增 `workbench/pages.py`（PageSpec 主表），先与现有 `readiness.PAGES`/`products`/
     `nav.js` 做**对账测试**，不替换运行时。
   - `tests/doc_stats_check` 改为“文档数字 == 代码实测”，并覆盖 `OPERATIONS`/`INDEX`；
     修正当前 31/28/`R0–R6` 三处漂移（本轮已先修文档与 7 处历史断链，
     `docs_contract` 门禁待实现）。
   - `readiness` 增加 `stale` 字段（产物存在但超过 `max_lag_days`），前端只加提示。
2. **W3 的只读部分**
   - 生成 `data/base_assets_status.json`（adj/delisted/sector_hist 的 as_of/覆盖/滞后），
     存储页展示；**先不接调度**。
3. **W5 的只读部分**
   - 新增 `workbench/ops_status.py` 纯函数，生成 `data/ops_status.json`；
     `GET /api/ops/status` 返回只读快照；告警规则先 dry-run。
4. 出口：`doc_stats` 零漂移、`pages_contract`/`ops_status` 测试绿、页面无行为变化。

### Phase 1：可复现与诚信（第 2–4 周）

按 **W2 → W1 → W5 告警** 的顺序做，因为 W1 的重放验收依赖 W2。

1. **W2 快照**：panel 快照格式、写入/加载/校验、runner 集成、`replay` CLI。
2. **W1 诚信**：spec 注册表/锁定、exploratory、审计归档、全局 FDR 族系。
3. **W5 告警**：`ops_status` 规则化、webhook/本地通知、模块构建日志与进程树 kill。
4. 出口：
   - 改 spec 不锁就 `SystemExit`；`--exploratory` 可跑但 `verified=0`；
   - 新跑批 `manifest.snapshot` 非空，`replay` 逐字节一致；
   - 所有 audit 带 `global_q_min`；
   - 人为制造 2 次连续失败，一个周期内出现 alert。

### Phase 2：单一事实源与运维（第 5–7 周）

1. **W3 调度**：底座周任务/日增量、状态、消费者新鲜度守卫。
2. **W4 全量**：PageSpec 派生 readiness/products/nav 对账、模块注册表、
   `docs_contract` 覆盖所有计数文档。
3. **W5 守护**：`tools/watchdog.py` + Windows Task Scheduler/Linux systemd 示例；
   `/api/health` 与 live 重启检测。
4. 出口：
   - 加一页只改 `pages.py` 一处 + 页面文件；所有计数测试自动通过；
   - 底座状态在存储页可见，回测消费者对 stale 拒绝或显式 override；
   - `start_site` 被杀后 60 秒内重启；告警可见。

### Phase 3：前端、模块、覆盖（第 8–12 周）

1. **W6 前端**：先抽纯函数（research lookup/age/filters/table），node 单测；
   再拆 `mood.js`/`review.js`；最后做载荷预算与 gzip/懒加载。
2. **W7 模块**：ModuleSpec 注册表、core/optional 包、离线 bundle export/import、
   consent 文案与 ETA。
3. **W8 覆盖与一致性**：
   - daily/review payload 带 `research_cards_sha1`，构建后断言一致；
   - 29 条 testable 序列补赔率/IC（按 W1 预登记 + 全局 FDR）；
   - 卡片文案/图例调整（“仅可做检验”）。
4. 出口：首屏 JS 预算达标；JS 纯函数单测覆盖；新 clone 可选“只建核心包”；
   research 三处副本哈希一致。

## 5. 依赖关系

```text
W2 快照 ──► W1 诚信（replay 验收）
   │             │
   │             └──► W8 覆盖（预登记 + 全局 q）
   ├──► W3 底座（快照可复用同一存储/状态模式）
   └──► W5 告警（snapshot/run 状态纳入 ops_status）

W4 注册表 ──► W6 前端（页面/模块清单）
   │      └──► W7 模块（ModuleSpec 复用 PageSpec）
   └──► W5 告警（页面 stale 进入告警）
```

## 6. 验收矩阵

| 工作流 | 命令/证据 | 通过标准 |
|---|---|---|
| W1 | `python -m tests.research_integrity`；改 spec 重跑；`--exploratory` | 未锁 spec 拒绝；exploratory 不 verified；全局 q 存在 |
| W2 | `python -m tests.research_snapshot`；`python -m workbench.research.replay ...` | 快照 roundtrip；篡改拒绝；重放逐字节一致 |
| W3 | `python -m tests.base_assets`；`python -m workbench.entry.base_assets --dry-run` | 状态/新鲜度；stale 消费者拒绝；只增不减 |
| W4 | `python -m tests.pages_contract`；`python -m tests.docs_contract`；`doc_stats_check` | 一处声明；文档零漂移；nav/readiness 对账 |
| W5 | `python -m tests.ops_status`；`python -m tests.watchdog`；故障注入 | 规则 known-answer；告警可见；重启成功 |
| W6 | `node --test`（纯函数）；`tests.frontend_budget`；Playwright smoke | 预算达标；关键页无错；首屏达标 |
| W7 | `python -m tests.module_catalog`；bundle roundtrip | 模块清单完整；离线包可还原 |
| W8 | `python -m tests.research_consistency`；全部 audit | 三处 `research_cards_sha1` 一致；覆盖清单更新 |

所有新门禁必须登记 `AGENTS.md` + `.github/workflows/ci.yml`；新增审计/快照文件进
`DATA_LAYOUT` 的可删性表。

## 7. 健康度 KPI

| KPI | 现状 | 目标（12 周） |
|---|---|---|
| 零网络门禁 | 78/78 | 100% 且新增门禁全部登记 |
| `verify --no-network` | 59/0 | 59/0，新增资产纳入或显式豁免 |
| confirmatory 可重放 | 0% | 100%（新 run） |
| spec 静默覆盖 | 可能 | 0 次 |
| 全局 q 报告 | 无 | 100% audit |
| 回测底座新鲜度 | 无状态 | adj ≤7 天、delisted ≤30 天，消费者可见 |
| 文档计数漂移 | 3 处已发现 | 0（`docs_contract`） |
| 页面首屏 JS | mood 3MB+ECharts 1MB | mood ≤1.5MB；gzip ≤500KB |
| 存储 U 类资产 | 100/224 | <10% |
| 失败 MTTR | 无告警 | <1 个调度周期 |

## 8. 风险与回滚

| 风险 | 表现 | 缓解/回滚 |
|---|---|---|
| 预登记过严拖慢研究 | 研究人员绕过 | `--exploratory` 合法路径；只限制 `verified`，不限制跑 |
| 快照存储膨胀 | 每次 ~0.5–2MB | 去重（同 hash 不写）；保留策略；存储页分级 |
| PageSpec 抽象过度 | 小改动也要改注册表 | 只收口“页面/产品/模块/计数”，不包业务逻辑 |
| 告警噪声 | 每轮重复 | 去重键 + 抑制窗口 + 只升级未确认 |
| 前端拆分回归 | 页面白屏 | 纯函数先测；组件逐页迁移；保留旧脚本开关 |
| 调度改动与 DAG 冲突 | 长任务抢锁 | 底座独立周任务，不进 daily DAG；单实例锁 |
| 模块化改变首次体验 | 用户只建核心包却打不开页面 | core 包必须覆盖 13 页的最小数据；consent 明示缺页 |

## 9. 执行记录（滚动）

| 批次 | 提交 | 范围 | 验收 |
|---|---|---|---|
| W4 Phase 0 | `f61a15f` | PageSpec/NAV/MODULE_IDS + pages_contract + docs_contract（含 37 篇文档链接） | pages/docs/doc_stats/nav/readiness 全绿 |
| W3 Phase 0 | `502db10` | base_assets 只读状态 + 索引；dry-run 0.95s，不写数据 | tests.base_assets 95 checks 全过 |
| W5 Phase 0 | `b4cdc9a` | ops_status + 7 条告警规则（warn 6h 抑制） | tests.ops_status 全过；真实 dry-run 复现 review/option_chain 失败 |
| W2 | `6a75ba2` | 输入快照 + replay；runner 默认 capture | replay 同 git 逐字段一致；快照 ~115KB/次 |
| W1 | `b722088` | 预登记锁/exploratory/审计归档/全局 FDR | 改 spec 拒绝；global_q_min=0.9387；0 verified 不变 |
| Phase 0/1 收尾 | `304edfa`/`423c53c` | CHANGELOG/DATA_LAYOUT/门禁登记 + 全量复跑 | 84 项零网络套件 0 失败、verify 59/0 |
| W4 Phase 2 | `6493151` | readiness 三态切换 + 模块清单派生 + ALLOWED_IDS 派生 | readiness/pages/module/frontend/browser 全绿 |
| W3 Phase 2 | `e219305` | 底座 run_due 调度 + assert_fresh + 存储分级 | base_assets 171 / backtest_guard 59 / storage 54 checks |
| W5 Phase 2a | `fd761f3` | ops_status 落盘 + /api/ops/status + daily 钩子 | ops_status/security_http/security_api 全绿 |
| W5 Phase 2b | `ba90a14` | watchdog + 模块构建日志/进程组/杀树/心跳 | watchdog 37 / module_coldstart 全绿 |
| W1b | `01da3fa` | runner_alt 接锁/归档/快照/全局 FDR | runner_alt 98 checks；global_q_min=0.938667 |
| Phase 2 收尾 | `316e1d2` | CHANGELOG/DATA_LAYOUT/OPERATIONS + 全量复跑 | 86 项零网络套件 0 失败、verify 59/0 |
| W6 Phase A | `8470b05` | 前端 format/research cards 纯函数 + Node 单测 + mood/daily 接入 | node 34 tests、browser 11 页全绿 |
| W5/W6 服务端 | `e077844` | gzip 契约 + /api/health/pages_sig + webhook + module/storage 规则 | web_compress/ops/security 全绿 |
| W7 | `c1c352e` | option/futures/cb/vix 模块 + 离线包 + 页面 module_gate | module_contract/data_bundle 全绿 |
| W8 | `19bed90` | cards_sha1 三处一致 + coverage.json | 生产三处 hash 一致 `81d8a9b2…` |
| Phase 3 收尾 | 本次提交 | 文档/门禁/真实状态重建 | 92 项零网络套件 0 失败、verify 59/0 |
| W6 Phase B1 | `baf7569` | mood.js 拆分 1677→962 行 | differential 2408 checks + 9 状态页面等价 |
| W6 Phase B2 | `8466fa1` | review.js 拆分 1305→344 行 | differential 4 fixture 全等 + browser 22/22 |
| W8b | `c1946b4` | 覆盖扩展 exploratory（odds 48/52、IC 44/44） | 0 verified；主 audit 未动 |
| W6 Phase C | `4720ee5` | mood summary 1.41MB、sector 0.48MB、ECharts 懒加载 | 载荷预算 + 20 项浏览器冒烟 |

**基线锁注意**：`odds_2026Q4` / `odds_2026Q4_alt` 的当前 spec 与旧 audit `spec_sha1`
不一致，registry 只导入 legacy、不自动 confirmatory；正式跑批前需
`python -m workbench.research.lock --spec ...` 或 `--exploratory --reason ...`。
（2026-12-11 已完成：两 spec 均锁为 confirmatory，`64e8519a…` / `12eabbe4…`；
legacy 条目保留为历史证据，幂等再锁返回"已确认"。）

## 10. 不做清单（本计划周期内）

- 不做多用户、登录、权限、云端部署。
- 不重写 Django/FastAPI 后端；仍是标准库 HTTP + 静态页。
- 不引入数据库（SQLite/Postgres）；快照用文件。
- 不自动交易、不接券商、不做盘中实时信号。
- 不为了覆盖而降低 `verified` 标准；不因 0 verified 而改阈值。

## 11. 执行纪律

1. 每个工作流一个设计文档先行评审；实现按 Phase 小批提交，每批附命令/退出码/diff。
2. 每批只动授权范围；并发会话使用独立 worktree/分支，避免今晚这类同树冲突。
3. 文档与代码同批更新；`docs_contract` 未绿不合并。
4. 新增资产/序列必须走六步准入；审计/快照只增不减。
5. 结论必须可证伪：不写“应该更快”，写“mood 首屏 JS 从 X MB 到 Y MB，命令/截图”。

---

## 附录 A：体检基线（2026-12-10）

- 代码：450 个 Python 文件 / 68,457 行；24 个 JS / 约 9,000 行；13 页。
- 结构：33 DAG 步、20 个产品、59 条 REGISTRY、71 条研究序列、16 个复盘章节。
- 数据：1.94 GB / 224 项资产；`U` 未分类 100 项；legacy 双份约 451MB。
- 质量：85 个测试文件、78 道零网络门禁；`ruff workbench tests tools` 全绿；
  `research/` 遗留 58 个 ruff 错误；75 处静默异常、228 处 `except Exception`。
- 验证：`verify --no-network` 59/0；6 组赔率、10 组 IC、6 组事件；0 verified。
- 载荷：`mood_summary.js` 2.99MB + ECharts 1.01MB；`sector_crowding.js` 2.22MB；
  `review_data.js` 180KB。
- 文档：28 篇 / 5,454 行；`OPERATIONS` 31/28 步、`INDEX` R0–R6 已漂移。

## 附录 B：文档地图

| 文档 | 回答 |
|---|---|
| [RESEARCH_INTEGRITY](design/RESEARCH_INTEGRITY.md) | 预登记如何强制？exploratory 如何隔离？全局 FDR 怎么算？ |
| [RESEARCH_SNAPSHOTS](design/RESEARCH_SNAPSHOTS.md) | 快照存什么、怎么哈希、怎么重放、怎么清理？ |
| [BACKTEST_BASE_OPS](design/BACKTEST_BASE_OPS.md) | 复权/退市/点时行业如何调度、如何判新鲜、消费者怎么防旧？ |
| [SINGLE_SOURCE_REGISTRY](design/SINGLE_SOURCE_REGISTRY.md) | 页面/产品/模块/文档计数如何一处声明？readiness 如何判 stale？ |
| [OPS_ALERTING](design/OPS_ALERTING.md) | 运行状态模型、告警规则、watchdog、模块构建加固 |
| [FRONTEND_DECOMPOSITION](design/FRONTEND_DECOMPOSITION.md) | 前端怎么拆、怎么测、怎么压载荷 |
| [MODULE_ROLLOUT](design/MODULE_ROLLOUT.md) | 模块化怎么扩面、离线包怎么设计 |
| [RESEARCH_COVERAGE](design/RESEARCH_COVERAGE.md) | 覆盖怎么扩、三份副本怎么一致、文案怎么统一 |
