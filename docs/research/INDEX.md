# 研究产物索引（INDEX）

> 本索引把 docs/research/ 阶段文档、data/trial_log.json 条目、data/research/ 产物族、
> research/negative_results_backlog.md 复活条件与 git 提交链一一对齐。
> 维护规则：每完成一个阶段/批次，同步更新本表 + RESEARCH_PLAN_V3.md §5/§7 + trial_log 追加条目。
> 最后同步：2026-12-17T10:10+08:00（trial_log 59 条）。

## 阶段文档 ↔ trial_log ↔ 产物族 ↔ backlog ↔ commit

| 阶段 | 文档 | trial_log id | 产物族目录 | backlog | commit |
|---|---|---|---|---|---|
| P0 golden 重冻结 | RESEARCH_PLAN_V3.md §5 P0 行 | —（维护动作） | tests/fixtures/research/l1_golden.json | — | 510c55f |
| P1 共线剪枝 | V3_P1_cluster.md | T_V3_P1 | data/research/cluster/ | N14 | 510c55f |
| P2 横截面主族 | V3_P2_cross_section.md §P2 | T_V3_P2 | data/research/cross_section/ | N15 | 510c55f |
| P3 可执行性 | V3_P3_executability.md | T_V3_P3 | data/research/executability/ | — | 510c55f |
| P4 regime 正式化 | V3_P4_regime_formal.md | T_V3_P4 | data/research/regime_formal/ | N19 | 510c55f |
| P5 分歧度 | V3_P5_divergence.md | T_V3_P5 | data/research/divergence/ | N16 | 510c55f |
| P6 左尾不对称 | V3_P6_lefttail.md | T_V3_P6 | data/research/lefttail/ | N18 | 510c55f |
| P7 IV 期限结构 | V3_P7_iv_term.md | T_V3_P7 | data/research/iv_term/ | N17 | 510c55f |
| P8 发布滞后敏感性 | V3_P8_lag_sensitivity.md | T_V3_P8 | data/research/lag_sensitivity/ | N20 | 510c55f |
| P9 轨迹自动化 | V3_P9_trajectory.md | V3-P9-2026-W51（自动） | data/research/trajectory/ | — | 510c55f |
| P9 扩展轨 rp/erp 2002-base | V3_P10_bond10_ext.md §4 | —（代码扩展） | data/research/trajectory/（扩展节） | — | 2395872 |
| STOPRULE 修订闭环 | specs/directional_oos_v1.json extra.stop_rule_revision_v1 | T_V3_STOPRULE | data/research/stoprule_revision/ | N19 状态行 | 60e1c13 |
| P2b 行业因子扩展 | V3_P2_cross_section.md §P2b | T_V3_P2B | data/research/cross_section/（panel_v2） | — | 60e1c13 |
| P10 bond10 扩展回 2002 | V3_P10_bond10_ext.md | T_V3_P10 | data/research/bond10_ext/ + data/mood_bond10.csv | — | fb3fc8c |
| P2c 行业估值六步准入 | V3_P2_cross_section.md §P2c | T_V3_P2C | data/research/cross_section/（panel_v3）+ data/mood_industry_pe_sw_*.csv×31 + industry_pe_sw_audit.json + market_pe_sw_a_audit.json | — | de4f0b3 |
| stop_rule 修订演练 | data/research/stoprule_rehearsal/2026-12.md | V3-REHEARSAL-2026-12 | data/research/stoprule_rehearsal/ | — | dfed91f |
| 全量套件 6 红闭环 | RESEARCH_PLAN_V3.md §7 全量套件闭环块 | —（治理动作） | tests/error_budget.py / tests/hygiene_check.py / data/_snapshots/P2_BASE_FINAL/ | — | dfed91f + 968ec9e |

## 总报告与状态文档

| 文档 | 用途 | 最后更新 |
|---|---|---|
| RESEARCH_PLAN_V3.md | 弧级计划 + §5 总报告回填 + §7 证据区 | 2026-12-17（P2c/演练/全量套件闭环回填） |
| DIRECTIONAL_V1_RESULTS.md | 方向性假设终考规格 + P4 补遗三条 | 2026-12-16 |
| research/negative_results_backlog.md | N14–N20 复活条件登记 | 2026-12-16 |
| docs/DATA_LAYOUT.md | 数据目录布局 + 行业 PE 条目登记 | 2026-12-16 |
| README.md | REGISTRY 计数 91 + DAG 34 步 | 2026-12-16 |
| docs/OPERATIONS.md | DAG 步骤登记 industry_val | 2026-12-16 |

## trial_log 完整性披露

- 现 59 条，append-only，历史条目未触碰。
- **已知缺陷（预存在，未修）**：R-20261216-155413 ×2 同秒碰撞——三个 runner（odds/ic/event）同秒追加无 id 去重。
  append-only 历史不动；后续给 runner 追加逻辑加 id 去重时一并处理。
- docs_contract 门禁不校验计划文档新鲜度（P2c 行缺失曾无门禁捕获，本轮人工补齐）；
  建议后续给 docs_contract 加「§5 表行数 == trial_log T_V3_* 条目数」一致性断言。

## 复活候选清单（按证据强度，绑 OOS 触发条件）

1. 低波动下跌态 margin_participation h60（holdout p=0.01 确证级；directional_oos_v1 PRIMARY，终考 2028-12-31）
2. 底部共振态 rp/erp_attrib h60（FDR q=0.0，市场-wide 复现过）
3. crowding_share|h60 行业拥挤反转（train→holdout 同号，raw 边缘 p=0.033）
4. breadth_divergence 状态内宽度发散反转（p=0.0117，假设级）
5. industry_pe_pct_exp（P2c 方向假设 0/2 不符，留复活轨道与 crowding_share 二选一）
6. div20|h5 IV 期限结构 weak 候选（raw p=0.017/q=0.068，需新 OOS ≥120 日同号过 BH）
7. event_h20 分歧度 near-miss（raw p=0.0283/q=0.1133，需新 OOS event_h20 同号过 BH）