# 文档索引

| 文档 | 内容 |
|---|---|
| [README](../README.md) | 快速开始、目录结构、常用命令 |
| [IMPROVEMENT_PLAN_2026Q4](IMPROVEMENT_PLAN_2026Q4.md) | **2026Q4 改进总纲**：W1–W8 工作流、分期、验收、KPI、风险 |
| [design/RESEARCH_INTEGRITY](design/RESEARCH_INTEGRITY.md) | W1：预登记强制、exploratory 隔离、审计归档、全局 FDR |
| [design/RESEARCH_SNAPSHOTS](design/RESEARCH_SNAPSHOTS.md) | W2：可复现 panel 快照、内容寻址、replay |
| [design/BACKTEST_BASE_OPS](design/BACKTEST_BASE_OPS.md) | W3：复权/退市/点时行业的新鲜度、状态与调度 |
| [design/SINGLE_SOURCE_REGISTRY](design/SINGLE_SOURCE_REGISTRY.md) | W4：页面/产品/模块/文档计数单一事实源、readiness stale |
| [design/OPS_ALERTING](design/OPS_ALERTING.md) | W5：ops_status、告警规则、watchdog、模块构建加固 |
| [design/FRONTEND_DECOMPOSITION](design/FRONTEND_DECOMPOSITION.md) | W6：前端拆分、Node 单测、载荷预算 |
| [design/MODULE_ROLLOUT](design/MODULE_ROLLOUT.md) | W7：core/optional 模块、离线数据包、consent |
| [design/RESEARCH_COVERAGE](design/RESEARCH_COVERAGE.md) | W8：研究覆盖扩展、三处副本文案/哈希一致 |
| [design/RESEARCH_DIRECTIONAL_V2](design/RESEARCH_DIRECTIONAL_V2.md) | W9：方向性端点——P(上涨\|信号)×horizon(1/3/5/10/20/60) 扫描；D1–D5 分期、circular-shift p、Wilson CI |
| [FEATURES](FEATURES.md) | 每日报告/每日复盘/自建IV/VIX/期指/拐点/因子/可转债/暗盘 |
| [REVIEW_DESIGN](REVIEW_DESIGN.md) | 每日复盘子系统：分层架构、PIT 契约、章节插件、口径表、与每日报告的边界（不合并）、v1 边界 |
| [REVIEW_IA_PLAN](REVIEW_IA_PLAN.md) | 每日复盘信息架构收敛（v3 已实施）：重复度量、分类法合并、P0/P1/P2 清单与实测记录 |
| [RESEARCH_ENGINE_DESIGN](RESEARCH_ENGINE_DESIGN.md) | 指标研究引擎：IC/赔率/事件、功效门禁、预登记、五态判定、迁移路线 |
| [research/CHECKLIST](research/CHECKLIST.md) | 研究引擎执行清单：R0–R17 批次、验收、证据与门禁记录 |
| [research/COVERAGE_RESULTS](research/COVERAGE_RESULTS.md) | W8b 覆盖扩展探索性结果（odds 48/52、IC 44/44，0 verified；不做 promotion 的理由） |
| [research/FACTOR_CORRECTNESS_AUDIT](research/FACTOR_CORRECTNESS_AUDIT.md) | D0 因子正确性审计：14/20 因子 golden-value 校验通过，6 个取数/代理分级披露 |
| [research/DIRECTIONAL_V1_RESULTS](research/DIRECTIONAL_V1_RESULTS.md) | D1–D8 方向性 P(上涨) 结果：单因子 0/120、条件 12/320（样本内）、OOS deflated≈0.5、合成 0/8、联立 0/24、状态条件联立 0/8、跨指数复现 8/36（估值/breadth 簇市场-wide、情绪簇疑 hs300 特异）；0 verified，directional_v1 已预登记待未来 OOS |
| [OPERATIONS](OPERATIONS.md) | 首次启动、定时增量、数据校验修复、更新策略、口径局限 |
| [PROJECT_STRUCTURE](PROJECT_STRUCTURE.md) | 代码分层与目录职责 |
| [DATA_LAYOUT](DATA_LAYOUT.md) | data/ 目录、可删性、体积 |
| [DATA_REPAIR_SPEC](DATA_REPAIR_SPEC.md) | 数据采集/修复硬规范 |
| [VERIFY_REPAIR_DESIGN](VERIFY_REPAIR_DESIGN.md) | verify/repair 设计与 L1/L2/L3 |
| [REMEDIATION_PLAN](REMEDIATION_PLAN.md) | 历史：2026-11-30 W0–W6 整改（已完成，37 项/8 批） |
| [remediation/CHECKLIST](remediation/CHECKLIST.md) | 历史：W0–W6 执行清单与证据 |
| [REMEDIATION_PLAN_P2](REMEDIATION_PLAN_P2.md) | 2026-11-30 复审整改：38 项/9 批、批次门禁 |
| [REMEDIATION_DESIGN_P2](REMEDIATION_DESIGN_P2.md) | P2 设计：缓存统一/as-of/原子发布/verify-repair/DAG/安全/前端 |
| [REMEDIATION_PROCESS_P2](REMEDIATION_PROCESS_P2.md) | P2 执行流程、独立审查清单、证据包、回滚与停止条件 |
| [remediation/CHECKLIST_P2](remediation/CHECKLIST_P2.md) | P2 逐项勾选、验收命令、审查记录与批次复盘 |
| [CHANGELOG](../CHANGELOG.md) | 版本/批次变更记录 |
| [research/negative_results_backlog](research/negative_results_backlog.md) | 研究待办：效果不显著、暂未成卡的研究与复活条件 |
| [RESEARCH_VALIDITY_PLAN_V1](RESEARCH_VALIDITY_PLAN_V1.md) | **有效性研究长期计划 V1**：P0 可信度（参数稳健性/walkforward 空转归因/概率校准/t>3 门槛）→ P1 覆盖率（71 序列台账/条件格扩容/复现异常归因）→ P2 方法维度（Granger 领先滞后/体制分层）→ P3 策略化（成本层）；含与 backlog N1–N12 的重叠对照，避免重复劳动 |
| [ODDS_SCOPE_ADMISSION](ODDS_SCOPE_ADMISSION.md) | ODDS_SCOPE 准入决策工作单：18 条 not_in_odds_scope 逐条证据与建议（8 宽度类维持 none/N10；10 条非宽度类待用户逐条拍板）；状态=待拍板 |

## 补充索引（2026-12-18 agent-7 审查：以下 35 篇此前未登记）

| 文档 | 内容 |
|---|---|
| [ETF_SHARE_DESIGN](ETF_SHARE_DESIGN.md) | 宽基 ETF 份额监测设计：35 只/13 组口径、沪市交易所日频+深市 TDX F10 回填、单位换算与季末锚点边界 |
| [FUTURES_MEMBER_BACKTEST_DESIGN](FUTURES_MEMBER_BACKTEST_DESIGN.md) | 期指前20会员净多空回测设计（净持仓/净变化分离、PIT 历史回看） |
| [FUTURES_SECTION_DESIGN](FUTURES_SECTION_DESIGN.md) | 期指持仓栏目设计：席位明细、价仓四象限、中信/国君单列 |
| [MODULE_GATE_DESIGN](MODULE_GATE_DESIGN.md) | 模块冷启动引导设计：catalog default 兜底、consent、降级产物并列语义 |
| [NARRATIVE](NARRATIVE.md) | 叙事层规范：结论前置、口径边界、与事实层的分工 |
| [OPTION_GOVERNANCE_RECTIFICATION](OPTION_GOVERNANCE_RECTIFICATION.md) | 期权治理整改记录：源索引 L1/L2 门禁、SSE 覆盖缺口处置 |
| [OPTION_SECTION_DESIGN](OPTION_SECTION_DESIGN.md) | 期权栏目设计：微笑/持仓/历史回看/盘中快照口径 |
| [REFACTOR_PLAN](REFACTOR_PLAN.md) | 历史重构计划 |
| [remediation/BRANCH_AUDIT](remediation/BRANCH_AUDIT.md) | 分支审计记录 |
| [remediation/PERF_R7-05](remediation/PERF_R7-05.md) | R7-05 性能整改 |
| [research/CONFOUNDER_AUDIT_CHECKLIST](research/CONFOUNDER_AUDIT_CHECKLIST.md) | 混杂审计清单：failure_mode 分类学+前门清单+季度扫描协议 |
| [research/RESEARCH_PLAN_V3](research/RESEARCH_PLAN_V3.md) / [V4](research/RESEARCH_PLAN_V4.md) | V3/V4 研究计划总纲 |
| [research/V3_P1_cluster](research/V3_P1_cluster.md) ~ [V3_P10_bond10_ext](research/V3_P10_bond10_ext.md) | V3 各相位研究报告（聚类/横截面/可执行性/体制正式化/背离/左尾/期限结构/lag 敏感性/轨迹/债券10y 扩展） |
| [research/V4_P11_trigger_registry](research/V4_P11_trigger_registry.md) ~ [V4_P18_confounder_sweep](research/V4_P18_confounder_sweep.md) | V4 各相位研究报告（触发登记/领先滞后/左尾预登记/边缘带/短视界/MDE 门禁/终考/混杂扫描） |
| [research/V4_REVIEW_2026-12-17](research/V4_REVIEW_2026-12-17.md) | V4 总复核（2026-12-17） |
| [research/cn_stress_phase0](research/cn_stress_phase0.md) | cn_stress 相位 0 |
| [research/margin_retail_indicator_review](research/margin_retail_indicator_review.md) | 两融散户指标审查 |
| [research/tail_signal_study](research/tail_signal_study.md) | 尾部信号研究（N18 底共振左尾/右尾对账来源） |
