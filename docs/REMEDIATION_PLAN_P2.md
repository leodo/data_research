# P2 复审整改计划（2026-11-30 基线）

> 状态：待执行。基线：`a058f1e`（2026-11-30，main 已推送）。
> 依据：2026-11-30 项目复审（设计/结构/数据治理/代码质量/前端/测试/文档/安全/性能）。
> 配套：[REMEDIATION_DESIGN_P2.md](REMEDIATION_DESIGN_P2.md)（怎么修）、[remediation/CHECKLIST_P2.md](remediation/CHECKLIST_P2.md)（逐项证据）。
> 上位规范：[AGENTS.md](../AGENTS.md)、[DATA_REPAIR_SPEC.md](DATA_REPAIR_SPEC.md)。
> 原则：**先设计后实现；先复现后修复；一批一主题；每批可回滚；每项独立审查。**

## 0. 一页纸

### 0.1 目标

把复审发现的问题收敛到“**数据可信、失败可见、写入可恢复、交付可验收**”四条主线上，而不是继续加功能。

### 0.2 成功标准

1. 同一事实在所有产物/页面只有一个 as-of 与一个数值；
2. 任何采集/校验/修复失败都能在日志、报告、退出码中被看见，且不会让下游吃旧数据；
3. 页面产物发布是原子的；死源/历史缓存不会被覆盖；
4. 每个修复都有测试、有回滚、有独立审查证据；
5. CI 覆盖与本地门禁一致，关键契约测试进入 CI。

### 0.3 不做什么

- 不换技术栈、不引入数据库/Web 框架/前端框架/Docker；
- 不改指标公式与投资结论，只修“同一事实的表示/时点/写读路径”；
- 不删除死源缓存（`mood_qvix.csv`、`fear_greed_qvix_*.csv`），不整表重写历史；
- 不为了结构好看搬 `data/`、不重命名已登记产物；
- 不在同一提交里混合“搬家/重构/行为修正”。

## 1. 基线事实（2026-11-30）

| 项 | 数值 |
|---|---|
| 代码 | Python 119 文件约 23k 行；JS 19 文件约 6.4k 行 |
| DAG / 契约 | `STEPS=28`、`REGISTRY=50`、`PRODUCTS=16` |
| 数据 | 快照前 `data/` 约 1.57GB / 29,729 文件；P2 快照后约 1.62GB / 29.9k（`tools/data_stats.py` 实测）；option_chain 456MB、stock_daily 328MB、legacy 逐股 449MB |
| 首屏 | mood 7.6MB / 22 资源；option 10.5MB（含 API state 3.1MB） |
| 本地门禁 | 零网络套件 + `verify --no-network`（50 序列 0 FAIL）全绿 |
| CI | 最新 run #4 成功；此前 #2/#3 失败；CI 未跑 verify/smoke/futures gate |

## 2. 级别与门禁

| 级别 | 定义 | 处理时限 | 审批 |
|---|---|---|---|
| **P0** | 用户可见错误数据、同一事实两个值、会导致后续数据静默失效 | 立即，阻塞其他功能 | 设计评审 + 独立复核 |
| **P1** | 静默陈旧/不可逆损失风险、安全暴露、运行死路 | 本阶段 | 独立复核 |
| **P2** | 可维护性、性能、体验、文档债 | 本阶段收尾 | 抽查复核 |

**每项 Definition of Done（DoD）**：

- [ ] 设计引用（D1–D9 的具体小节）
- [ ] 复现用例/失败测试（先红后绿）
- [ ] 最小实现（不夹带无关重构）
- [ ] 目标测试 + 全套零网络门禁 + 相关数据门禁通过
- [ ] 数据安全：无手写数值；旧产物可恢复；回滚命令实测
- [ ] 证据包：命令、退出码、before/after hash/diff、截图（UI 项）
- [ ] 独立审查 PASS（P0/P1 必须；P2 抽查）
- [ ] 文档/CHANGELOG 同步；清单勾选并写证据

## 3. 批次划分

| 批次 | 主题 | 项数 | 出口条件 |
|---|---|---:|---|
| **R0** | 基线与护栏 | 2 | 基线快照/标签/分支建立；审查模板可用；全套门禁绿 |
| **R1** | 数据一致性 | 5 | 逐股缓存单轨；综合分单一 as-of；原子发布；死源保护 |
| **R2** | verify/repair 恢复力 | 4 | L3 不中断；逐股隔离可回滚；manifest 全登记；E2E 绿 |
| **R3** | DAG/单实例/节流/运维 | 5 | 串行失败阻塞；单实例；跨进程节流；日志/告警/备份 |
| **R4** | 静态服务与安全 | 3 | docroot 白名单；CORS/错误收敛；依赖审计 |
| **R5** | 前端性能 | 4 | mood/option 首屏 ≤3MB；state ≤300KB；生命周期统一 |
| **R6** | 导航/可访问性/文档 | 5 | 导航单一来源；AA 关键项；文档数字可生成 |
| **R7** | 架构/代码质量/性能 | 6 | 上帝模块拆分；语义收敛；产物逐字节一致 |
| **R8** | 测试/CI/发布 | 4 | CI 覆盖 verify/smoke/futures；浏览器冒烟；发布模板 |

**批次顺序**：R0 → R1 → R2 → R3 → R4 → R5 → R6 → R7 → R8。  
R1/R2 是 P0/P1，不得被前端或重构插入打断；R5/R6 可与 R7 部分并行，但必须等 R1 的数据契约稳定。

## 4. 完整 backlog（38 项）

> “来源”列对应复审条目：P0/P1/P2 = 本次复审优先级；A=数据、B=DAG/运维、C=前端、D=测试/文档、E=架构/代码。
> 注意：来源标签（A/B/C/D/E）是复审分类，**设计编号（D0–D10）是方案编号**，两者不是一回事；不要把“来源 D1=CI”与“设计 D1=逐股缓存”混读。
> 每项在 `CHECKLIST_P2.md` 有独立验收与证据栏；本表只给范围与验收摘要。

### R0 基线与护栏（2）

| ID | 级别 | 问题/动作 | 来源 | 验收摘要 | 设计 |
|---|---|---|---|---|---|
| R0-01 | P0前置 | 建基线：分支 `remediation/2026-12-p2`、tag `p2-baseline-2026-11-30`、canonical 快照覆盖 16 产物（含 home_summary）、当前门禁全绿 | 复审“基线” | 两次 snapshot 一致；16/57；tag 指向 a058f1e | D0 |
| R0-02 | P1 | 审查模板/证据包/回滚清单落地；无设计不得开工 | 复审“流程” | `CHECKLIST_P2` 可用；审查表可填 | D0/D10 |

### R1 数据一致性（5）

| ID | 级别 | 问题/动作 | 来源 | 验收摘要 | 设计 |
|---|---|---|---|---|---|
| R1-01 | **P0** | 逐股缓存单轨：`STOCK_CACHE_DUAL=1` 严格双写（副源失败即步骤失败）、读者改 `stockcache.read`、legacy 适配 close+amount、`verify.check_per_stock` 迁移、AST 只扫读者；`stockcache_audit` 通过后切 stock_daily | A1 | dual 两边同日一致；四产物 hash 一致；回滚不丢日期 | D1 |
| R1-02 | **P0** | 综合分 as-of：已完结周保留周五周期标签、仅最后一周用真实末日（日历判 partial）；`composite.score=comp.loc[data_date]`；daily 同源；禁未来日期；失败不落半成品；新建 `tests/composite_contract.py` | A2 | `max(history.date)<=data_date`；mood=daily=history[-1]；除末点外历史点不变 | D2 |
| R1-03 | P1 | 死源保护：QVIX/`merge_series` 读失败不写；原子替换；源不可达不隔离；L3 死源探测缓存 | A3 | 故障注入：旧文件完整；坏缓存不被新数据覆盖 | D3 |
| R1-04 | P1 | 原子发布清单扩全：mood/cb/fear_greed/confirm/confidence/rsi_breadth/horizon_profile/turning_meta/futures history/option audit/daily archive/etf audit/own_iv；序列化一次 | A4 | 注入 `os.replace` 失败，旧版本可服务；AST 门禁 | D3 |
| R1-05 | P2 | 日历/审计/依赖：`trade_dates` 走 throttle+stamp；`_CAL_CACHE` 原子；插值落 audit；`option_chain depends=mood`；去 import-time TODAY | A8/A9 | audit 文件存在；DAG 依赖检查；跨日测试 | D3/D5 |

### R2 verify/repair 恢复力（4）

| ID | 级别 | 问题/动作 | 来源 | 验收摘要 | 设计 |
|---|---|---|---|---|---|
| R2-01 | P1 | L3 异常包裹：`fn()`/`_l3_daily` 异常记 WARN；verify 报告原子写 | A5 | mock 抛错仍出完整报告；不中断其他序列 | D4 |
| R2-02 | P1 | repair 逐股闭环：重采后逐只复检，失败回原位；`--deep` 透传；dry-run 文案一致；隔离名防同秒碰撞 | A6 | 隔离→重采失败→文件恢复；退出码非 0 | D4 |
| R2-03 | P1 | manifest⊆REGISTRY：6 个数据键（不含 `_schema`）注册/豁免；`cb_history` 加 L1 | A7 | 集合门禁 0 数据键差异；cb_history 可校验 | D4 |
| R2-04 | P1 | verify/repair E2E：新建 `tests/verify_repair_e2e.py` + `tests/cache_contract.py`，临时 `WORKBENCH_DATA`，覆盖 L1/L2/L3/隔离/回滚/deep | D2 | 新增测试进 CI；不污染生产 data | D4/D9 |

### R3 DAG/运维（5）

| ID | 级别 | 问题/动作 | 来源 | 验收摘要 | 设计 |
|---|---|---|---|---|---|
| R3-01 | P1 | 串行失败传播：顺序模式也维护 failed 集合并跳过下游；补测试 | B1 | `slow+dep` 在 workers=1/2 都 blocked | D5 |
| R3-02 | P1 | 单实例与路径：`try_lock` 非阻塞；start_site/serve.py 统一；去 import 期 `os.chdir`；用 `paths.DATA`；`step_state/last_update` 原子写 | B2 | 双开第二个退出 2；`WORKBENCH_DATA` 生效；状态文件不截断 | D5 |
| R3-03 | P1 | 跨进程节流：锁文件+时间戳令牌桶；`--workers>1` 受控/默认 1 | B3 | 两进程 10 请求 span≥19×0.35s | D5 |
| R3-04 | P2 | 可观测性：日志保留/切分、`_alerts.log`、`tools/backup_small_products.py`、优雅停止、serve/start 对齐（option API）、子进程输出落日志、健康检查 | B5 | 失败有告警；日志不无限增长；serve/start 行为一致 | D5 |
| R3-05 | P2 | 数据卫生：legacy 30 天清理策略、stray `.log/.err/.png/.bak` 预算、`_snapshots/us_dark/own_iv` 大目录预算、`data_stats` 分类 | B5 | hygiene 门禁扩展；体积报告可读 | D5 |

### R4 安全（3）

| ID | 级别 | 问题/动作 | 来源 | 验收摘要 | 设计 |
|---|---|---|---|---|---|
| R4-01 | P1 | 静态 docroot + `/data` 文件级白名单：禁 `.git/.workbuddy/workbench/tests/archive`、点文件、目录列表、CSV/备份/报告；Host 校验；新建 `tests/security_http.py` | B4 | `.git`/`/data/mood_qvix.csv`/`/data/stock_daily/*`/Host 用例 404/403；页面资源仍 200 | D6 |
| R4-02 | P2 | API 收紧：CORS 同源白名单；500 不回异常文本；`hours` 参数边界/缓存键限制 | B4 | 跨源请求被拒；异常无堆栈 | D6 |
| R4-03 | P2 | 依赖安全：requests≥2.32.4；requirements 加 hash（可选）；ruff 锁定；Actions 固定 SHA/`permissions`；可选 pip-audit | B6 | 版本/权限检查通过；审计报告可看 | D6/D9 |

### R5 前端性能（4）

| ID | 级别 | 问题/动作 | 来源 | 验收摘要 | 设计 |
|---|---|---|---|---|---|
| R5-01 | P1 | mood/option 首屏拆分：新增 summary/history/index，旧完整产物保留不重命名；`WEB_SPLIT_PAYLOAD` 开关；gzip/br；decoded+transfer 双预算 | C1 | decoded ≤3MB、transfer ≤1.2MB；回滚开关可用 | D7 |
| R5-02 | P1 | option state 瘦身：`codes/expiry` 过滤、增量/ETag；≤300KB | C1 | 单次响应 ≤300KB；轮询不重绘 | D7 |
| R5-03 | P2 | 图表生命周期：统一 registry；RSI dispose/resize/主题；option resize 单次；轮询 setOption | C5 | 主题切换不花；无重复监听/实例 | D7 |
| R5-04 | P2 | 字段健壮性：schema_version + assertShape + 15s AbortSignal + 每卡错误边界；`indicators` 等 innerHTML 的 esc 覆盖 | C6 | 缺字段只坏一张卡；超时不永久 loading；无未转义插值 | D7 |

### R6 导航/可访问性/文档（5）

| ID | 级别 | 问题/动作 | 来源 | 验收摘要 | 设计 |
|---|---|---|---|---|---|
| R6-01 | P1 | 导航单一来源：9 页侧栏/顶栏同表；首页补 option；futures/cb 顺序统一；移动端当前项滚入 | C2 | 9 页顺序一致；390px 当前项可见 | D7 |
| R6-02 | P2 | A11y：`main`/skip link、图表 aria/摘要、表头键盘排序、modal dialog/focus、浅色对比 ≥4.5、窄屏表格滚动提示 | C4 | axe/人工清单通过；对比度达标 | D7 |
| R6-03 | P2 | CSS/布局抽取：公共 layout/nav 单份；内联样式预算；`app.css` 注释修正 | C3 | 9 页公共样式只有一份；无重复 | D7 |
| R6-04 | P1 | 文档单一事实源：新建 `tools/doc_stats.py`；Python 3.12、9 页、28 步、50 序列、数据体积由脚本实测；README 拆分/修正“无后端”；旧命令/构建戳 | D4/D5 | 数字由脚本生成；CI 校验；README 不再混发布日志 | D9 |
| R6-05 | P2 | 陈旧展示/信息密度：`composite_v2` 三选一（重算/移除/标注 as-of 并收紧 `products.max_lag`）；US 标时区；日报告标题与内容一致；mood 详读默认折叠/页间互链 | C7/C8/C9 | 页面无未标日期的旧值；时区明确；默认首屏不过密 | D7 |

### R7 架构/代码质量/性能（6）

| ID | 级别 | 问题/动作 | 来源 | 验收摘要 | 设计 |
|---|---|---|---|---|---|
| R7-01 | P2 | `build_mood` 拆分：sources/panels/orchestrate；注册表不变 | E1 | 产物除 generated_at 逐字节一致 | D8 |
| R7-02 | P2 | `build_cb` 拆分；48MB history 追加写/原子替换 | E1/E5 | 不再全表重写；产物一致 | D8 |
| R7-03 | P2 | 公共语义/依赖收敛：15:30 收敛 clock；重试收敛 core；option_core 加重试；去 entry↔verify 反向依赖 | E2/E3 | 全仓只 1 份收盘语义；verify/repair 不 import entry | D8 |
| R7-04 | P2 | 工程债：直接写盘/print/类型/ruff 范围；`force_refresh` 去 sys.argv；去 import side effects | E4/E6 | ruff 扩展通过；无 import 副作用 | D8 |
| R7-05 | P2 | 性能/体积热点：pct_rank、futures 500 快照、mood 序列化两次、cb 全表、option_chain/us_dark/own_iv 体积；先测后改 | E5 | 基线/after 对比；口径不变；体积报告 | D8 |
| R7-06 | P2 | 外仓/坏源：k-chart 路径改环境变量；CFFEX zip 校验/原子写 | E7/B8 | 无硬编码外仓；坏 zip 不落缓存 | D8 |

### R8 测试/CI/发布（4）

| ID | 级别 | 问题/动作 | 来源 | 验收摘要 | 设计 |
|---|---|---|---|---|---|
| R8-01 | P1 | CI 补齐：`verify --no-network`（fixtures）、smoke、futures gate；pip cache；ruff 锁定；permissions；超时/跳过语义 | D1 | CI 与本地关键门禁一致；远端绿 | D9 |
| R8-02 | P2 | 浏览器冒烟：6 页 + 390px + 控制台/预算；可选 job | D1 | 手动/定时可跑；截图产物 | D9 |
| R8-03 | P2 | 测试质量：去全局 monkeypatch、plan_shadow 动态 commit、tautology 清理、覆盖率 | D2/D3 | 测试隔离；无硬编码旧提交 | D9 |
| R8-04 | P2 | 发布纪律：CHANGELOG/版本/tag、PR 模板、分支清理、CODEOWNERS（可选） | D6 | 每批有 tag/记录；落后分支归档 | D9 |

## 5. 执行波次

| 波次 | 内容 | 预期 |
|---|---|---|
| **W1（P0）** | R0 + R1-01/02 + R2-01/02（只做与 P0 相关的最小部分） | 数据不再分叉/不再出现未来日期；verify/repair 不再整轮崩 |
| **W2（P1 可靠性）** | R1-03/04 + R2-03/04 + R3-01/02/03 + R4-01 + R8-01 | 失败可见、写入可恢复、单实例/节流/安全 |
| **W3（前端/交付）** | R5 + R6 + R3-04/05 | 首屏 ≤3MB、导航统一、a11y、文档数字可生成 |
| **W4（重构/性能）** | R7 + R8-02/03/04 | 上帝模块拆分、性能基线、发布纪律 |

**硬门禁**：W1 未通过独立复核，不得进入 W2；R1/R2 未全部完成，不得做 R7 的行为重构（可以并行做只读测试）。

## 6. 变更治理（摘要）

完整流程见 [REMEDIATION_PROCESS_P2.md](REMEDIATION_PROCESS_P2.md)。

1. **设计**：P0/P1 先补 `DESIGN` 小节与备选方案；没有设计不写代码。
2. **复现**：先加失败测试/只读探针，证明问题存在；修复后同一用例转绿。
3. **实现**：一项一提交；只改该项范围；不夹带格式/搬家。
4. **验证**：目标测试 + 全套零网络门禁 + 相关数据门禁；UI 加 Playwright/截图。
5. **审查**：P0/P1 由独立 reviewer（另起 subagent，只读）按清单复核；P2 抽查。
6. **证据**：命令、退出码、before/after hash、截图、回滚实测，写入 CHECKLIST。
7. **合并**：批次分支 → 审查 PASS → 合并/打 tag；CI 绿后才算完成。

## 7. 风险与回滚

| 风险 | 缓解 |
|---|---|
| 改缓存读者导致产物漂移 | 先 legacy 默认；同输入 legacy/stock_daily canonical hash 对比；开关回退 |
| 改综合分 as-of 影响历史图表 | 保留旧产物快照；只允许末点/单日 diff；历史点逐项对比 |
| 原子写改造引入性能/兼容问题 | 小步替换；注入测试；旧版本可回滚 |
| repair 改动导致数据空洞 | 先 dry-run；样本隔离/回滚演练；不删除，只移动 |
| 单实例/节流影响启动体验 | 明确退出码/提示；`--workers` 默认 1；压测 |
| 前端拆分导致页面白屏 | 先做 summary 兼容层；逐页灰度；Playwright 首屏/390 |
| 重构导致指标变化 | 先做 byte-identical 对比；只搬代码不改公式；不通过不合并 |

**全局回滚**：`git revert <batch>`；数据用 `data/_snapshots/P2_BASE_FINAL` + `tools/diff_products.py`；缓存开关 `STOCK_CACHE_SOURCE=legacy`（不实现 `MOOD_COMPOSITE_LABEL`）。

## 8. 中断恢复

新会话先读：

1. 本文件 → 看当前批次/未完成项；
2. [remediation/CHECKLIST_P2.md](remediation/CHECKLIST_P2.md) → 看勾选与证据；
3. `git status` / `git log --oneline -5` / `git tag --list 'p2-*'`；
4. `python -m tests.governance_gate` + `python -m workbench.verify --no-network` 确认基线未漂移。

从未勾选项继续；继续前先写“本轮目标/不做/验收”，避免上下文丢失。

## 9. 附录：复审发现 → P2 追踪矩阵

> 目的：证明复审中的每条实质发现都有落点；不是“只挑了重要的修”。  
> A=数据、B=DAG/运维/安全、C=前端、D=测试/CI/文档、E=架构/代码/性能。

| 复审发现 | P2 落点 |
|---|---|
| A1 逐股缓存写读分叉 | R1-01 |
| A2 综合分周频未来日期 / mood 36.04 vs daily 34.62 | R1-02 |
| A3 QVIX 死源读失败覆盖 | R1-03 |
| A4 主产物/回看/审计非原子写 | R1-04 |
| A5 L3 无异常包裹 / verify 报告中途丢失 | R2-01 |
| A6 repair 逐股无回滚、deep 未透传、dry-run 文案矛盾 | R2-02 |
| A7 manifest⊆REGISTRY 漂移 / cb_history 无 L1 | R2-03 |
| A8 插值仅日志“已登记” / 审计文件缺失 | R1-05 |
| A9 日历不节流/不盖章、option_chain 依赖未声明、TODAY import 固化 | R1-05 |
| A10 composite_v2 陈旧、构建戳 11-21、旧命令 | R6-04/R6-05 |
| B1 串行 DAG 失败不阻塞 | R3-01 |
| B2 单实例竞态、DATA 硬编码、import 期 chdir | R3-02 |
| B3 workers>1 跨进程节流失效 | R3-03 |
| B4 静态 docroot 暴露仓库根/目录列表/点文件/Host | R4-01 |
| B5 日志/告警/备份/调度/数据卫生 | R3-04/R3-05 |
| B6 依赖 CVE/Actions 权限/ruff 未锁 | R4-03 |
| B7 build_own_iv 外部 k-chart 路径/sqlite | R7-06 |
| B8 CFFEX zip 只按大小判断/非原子 | R7-06 |
| C1 mood/option 首屏 7.6/10.5MB、state 3.1MB、无 gzip | R5-01/R5-02 |
| C2 导航三套顺序、首页缺 option、移动端当前项不可见 | R6-01 |
| C3 9 页内联 CSS/侧栏复制、app.css 注释过时 | R6-03 |
| C4 无 main/skip、canvas 无 aria、排序仅 click、对比度 3.36/3.41 | R6-02 |
| C5 RSI 无 dispose/resize/主题、option resize 累积/轮询重置 | R5-03 |
| C6 字段缺失白屏、ensureDay 无超时 | R5-04 |
| C7 US 时区未标、日报告命名/内容不一致 | R6-05 |
| C8 mood 详读默认全开、信息密度高 | R6-05 |
| C9 因子报告只在首页、页面互链弱 | R6-01/R6-05 |
| D1 CI 缺 verify/smoke/futures、无覆盖率/浏览器 | R8-01/R8-02 |
| D2 HTTP 入口/串行失败/repair E2E/双实例/穿越无测试 | R2-04/R3-01/R3-02/R4-01 |
| D3 静态断言/tautology/global monkeypatch/plan_shadow 硬编码 | R8-03 |
| D4 Python 3.13 vs 3.12、6 vs 9 页、27/28/29/50/56 漂移 | R6-04 |
| D5 README 199 行发布日志/无后端表述/文档重复 | R6-04 |
| D6 分支/ tag/ CHANGELOG/ PR 模板/ CODEOWNERS | R8-04 |
| E1 build_mood 1819 行 / build_cb.main 330 行 | R7-01/R7-02 |
| E2 15:30 三份/重试六套/option_core 无重试 | R7-03 |
| E3 entry↔verify/repair 反向依赖、factor_utils re-export | R7-03 |
| E4 50 处直接写/57 处 print/ruff 仅 F,E9/无类型/force_refresh sys.argv | R7-04 |
| E5 1.57GB/首屏/pct_rank/48MB 全表/500 快照/序列化两次 | R5-01/R7-05 |
| E6 import 期 chdir/TODAY 固化/路径双源 | R3-02/R1-05/R7-04 |
| E7 k-chart 外部路径/CFFEX zip | R7-06 |

**未纳入本计划的“非问题/已接受”**：纯风格偏好（如单双引号）、既有个人研究脚本的命名习惯、需要换技术栈才能解决的大重构（如引入前端框架）。如需处理，单独立项，不夹带。

## 10. 验收口径

最终验收不是“38 项全勾”，而是：

- [ ] P0/P1 全部 PASS 且有独立审查记录；
- [ ] `verify --no-network` 50 序列 FAIL 0；
- [ ] 本地全套零网络门禁 + CI 关键步骤绿；
- [ ] mood/option 首屏预算达标；
- [ ] 所有页面无未来日期、无同日两值；
- [ ] `data/` 无未解释的新增/删除；legacy 清理有报告；
- [ ] 文档数字由脚本生成/校验，无已知漂移；
- [ ] 回滚演练至少 1 次（代码 + 数据开关）。
