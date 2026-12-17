# 研究产物索引（INDEX）

> 本索引把 docs/research/ 阶段文档、data/trial_log.json 条目、data/research/ 产物族、
> docs/research/negative_results_backlog.md 复活条件与 git 提交链一一对齐。
> 维护规则：每完成一个阶段/批次，同步更新本表 + RESEARCH_PLAN_V3.md §5/§7 + trial_log 追加条目。
> 最后同步：2026-12-17 R4 修复后（trial_log 76 条；data/research/ 24 目录；docs/research/ 31 个 md；V4 P11–P18 交付、R1 修订、P18 R2 修复尝试与 R4 执行；混杂审计四层落地）。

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
| docs_contract 新鲜度断言 | tests/docs_contract.py 5/6 节 | —（门禁动作） | — | — | 7f01e4f |
| P2c 跨截面标准化对照实验 | V3_P2_cross_section.md §P2c 对照实验节 | T_V3_P2C_XSECT_Z-2026-12 | data/research/cross_section/panel_v3_xsect_zscore.{json,md} | N21① 已触发确认 | 待提交 |
| 混杂审计四层（failure_mode schema+门禁断言+backlog 模式化复活条件+对照清单） | docs/research/CONFOUNDER_AUDIT_CHECKLIST.md + tests/docs_contract.py 5/6 节 + negative_results_backlog.md N14-N21 | T_V3_* 全量回填 failure_mode | docs/research/CONFOUNDER_AUDIT_CHECKLIST.md | N14-N21 复活条件模式特异化 | 待提交 |
| V4 P11 触发器登记册与冗余矩阵 | V4_P11_trigger_registry.md | T_V4_P11-2026-12-R1（初版 T_V4_P11-2026-12 保留） | data/research/trigger_registry/ | — | c14b3d8 + R1 |
| V4 P12 顶底标签 lead-lag | V4_P12_leadlag.md | T_V4_P12-2026-12-R1（初版 T_V4_P12-2026-12 保留） | data/research/leadlag_trigger_labels/ | — | 933857e + R1 |
| V4 P13 左尾晋升预登记 | V4_P13_lefttail_prereg.md | T_V4_P13-2026-12（review 补记） | specs/lefttail_promotion_prereg.json | N18 | 42bcc5c |
| V4 P14 边缘候选混杂审计 | V4_P14_borderline.md | T_V4_P14-2026-12-R1（初版保留） | data/research/confounder_audit_p14/ | N15/N17 | 9f3eae8 + R1 |
| V4 P15 短视界扫描 h1/h3/h5 | V4_P15_shorthorizon.md | T_V4_P15-2026-12-R1（初版保留） | data/research/shorthorizon/ | — | 6f16e5c + R1 |
| V4 P16 MDE 准入门禁 | V4_P16_mde_gate.md | T_V4_P16-2026-12-R1（初版保留） | data/research/mde_gate/ + workbench/research/mde_gate.py | — | 3cb4212 + R1 |
| V4 P17 终考预登记锁定 | V4_P17_final_exam.md | T_V4_P17-2026-12（review 补记） | specs/final_exam_prereg_2028.json | N14-N21 | 8f2363e + v1.1 |
| V4 P18 季度混杂扫描 Q4-2026 | V4_P18_confounder_sweep.md | Q-CONFOUNDER-SCAN-2026Q4-R1（初版保留并撤回结论）+ R2 修复尝试 + R4 执行（N15→revival_candidate） | data/research/confounder_sweep_q4_2026/ + data/sw_industries_audit.json | N15/N21 | d5ed4fa + R1/R2/R4 |
| V4 执行结果独立 review | V4_REVIEW_2026-12-17.md | —（治理/复核） | — | — | review 修正 |

## 总报告与状态文档

| 文档 | 用途 | 最后更新 |
|---|---|---|
| RESEARCH_PLAN_V3.md | 弧级计划 + §5 总报告回填 + §7 证据区 | 2026-12-17（P2c/演练/全量套件闭环回填） |
| RESEARCH_PLAN_V4.md | 极值族深化+连续族抢救+终考锁定计划（P11-P18，用户二分法组织） | 2026-12-17（新建） |
| V4_REVIEW_2026-12-17.md | V4 P11–P18 独立复核：5 项分析缺陷 + 2 项流程缺口与 R1 修正记录 | 2026-12-17 |
| DIRECTIONAL_V1_RESULTS.md | 方向性假设终考规格 + P4 补遗三条 | 2026-12-16 |
| docs/research/negative_results_backlog.md | N14–N21 复活条件登记（failure_mode 模式特异化） | 2026-12-17 |
| docs/research/CONFOUNDER_AUDIT_CHECKLIST.md | 混杂审计四层：failure_mode 分类学+前置审计清单+季度扫描协议 | 2026-12-17 |
| docs/DATA_LAYOUT.md | 数据目录布局 + 行业 PE 条目登记 | 2026-12-16 |
| README.md | REGISTRY 计数 91 + DAG 34 步 | 2026-12-16 |
| docs/OPERATIONS.md | DAG 步骤登记 industry_val | 2026-12-16 |
| docs/research/CHECKLIST.md | R0–R17 研究批次清单（docs_contract 校验区间） | 2026-12-10 |
| docs/research/COVERAGE_RESULTS.md | 覆盖率审计结果 | 2026-12-10 |
| docs/research/FACTOR_CORRECTNESS_AUDIT.md | 因子正确性审计 | 2026-12-11 |
| docs/INDEX.md | 顶层研究批次区间索引（R0–R17） | — |

## data/research/ 全目录覆盖表（24 目录，2026-12-17 review 对账）

| 目录 | 内容 | 关联阶段/文档 |
|---|---|---|
| cluster/ | P1 共线剪枝产物 prune/rescan | P1 / V3_P1_cluster.md |
| cross_section/ | P2/P2b/P2c 横截面 panel+holdout+ic_daily | P2/P2b/P2c / V3_P2_cross_section.md |
| executability/ | P3 可执行性审计 audit+cells | P3 / V3_P3_executability.md |
| regime_formal/ | P4 regime 网格 grid+holdout+margin_trajectory | P4 / V3_P4_regime_formal.md |
| divergence/ | P5 分歧度 div+events | P5 / V3_P5_divergence.md |
| lefttail/ | P6 左尾不对称 asym+cells | P6 / V3_P6_lefttail.md |
| iv_term/ | P7 IV 期限结构 audit+termslope | P7 / V3_P7_iv_term.md |
| lag_sensitivity/ | P8 发布滞后衰减 decay | P8 / V3_P8_lag_sensitivity.md |
| trajectory/ | P9 周频轨迹产物（含 rp/erp 扩展节） | P9 / V3_P9_trajectory.md |
| stoprule_revision/ | STOPRULE 修订锁链产物 | STOPRULE / specs/directional_oos_v1.json |
| bond10_ext/ | P10 bond10 扩展审计 | P10 / V3_P10_bond10_ext.md |
| stoprule_rehearsal/ | 修订规则演练产物 2026-12 | 演练 / V3-REHEARSAL-2026-12 |
| audits/ | runner 审计产物 event/ic/odds_2026Q4 + index.json | 周频刷新链 refresh.run |
| coverage_audits/ | 覆盖率审计 stage + ic/odds.json | tests.research_coverage |
| family/ | 家族级产物 directional_v1.json + efficacy_v1.json | DIRECTIONAL_V1_RESULTS.md / L1 efficacy_audit |
| runs/ | runner 逐次运行产物（时间戳目录 20261209-*） | refresh.run 历史 |
| directional/ | 方向性假设校准 calibration + composite | DIRECTIONAL_V1_RESULTS.md |
| snapshots/ | sha 命名快照目录（历史冻结点） | docs/DATA_LAYOUT.md _snapshots 节 |
| trigger_registry/ | V4 P11 五触发器日频面板 + 冗余矩阵 registry.{json,md} | V4_P11_trigger_registry.md |
| leadlag_trigger_labels/ | V4 P12 5 触发器 × 4 顶底标签 lead-lag leadlag_labels.{json,md} | V4_P12_leadlag.md |
| shorthorizon/ | V4 P15 短视界 h1/h3/h5 15 格扫描 panel_v4_h1h3h5.{json,md} | V4_P15_shorthorizon.md |
| confounder_audit_p14/ | V4 P14 三候选混杂审计 audit.{json,md} | V4_P14_borderline.md |
| mde_gate/ | V4 P16 MDE 准入 D1 队列 admission_log.{json,md} | V4_P16_mde_gate.md |
| confounder_sweep_q4_2026/ | V4 P18 Q4-2026 季度混杂扫描 R1 sweep.{json,md} + R2 repair_attempt + R4 repair_r4 | V4_P18_confounder_sweep.md |

## research/ 根目录预 V3 研究笔记（未入 docs/research/，显式登记）

| 文件 | 主题 | 日期 | 状态 |
|---|---|---|---|
| docs/research/cn_stress_phase0.md | A 股压力面板 Phase 0 数据可行性与事件研究 | 2026-12-02 | 预 V3，未迁移 |
| docs/research/margin_retail_indicator_review.md | 两融散户/大户委托结构指标考证 | 2026-12-01 | 预 V3，未迁移 |
| docs/research/tail_signal_study.md | 尾盘 20 分钟期指贴水+期权隐波→次日涨跌（IC 中证500/IM 中证1000） | 2026-12-02 | 预 V3，未迁移 |
| docs/research/negative_results_backlog.md | N14–N20 复活条件登记 | 2026-12-16 | 已索引（见总报告表） |

research/ 根目录另有 ~60 个遗留探针脚本/png/csv（_tail_*.py、cn_stress_*.png 等，11 月–12 月初），
属派生 clutter 非研究结论，清理需单独授权（涉及移动/删除他人历史文件）。

## trial_log 完整性披露

- 现 76 条，append-only。V3 弧 60 条基线 + V4 新增：初版 T_V4_P11/P12/P14/P15/P16-2026-12 与 Q-CONFOUNDER-SCAN-2026Q4；review R1 追加 T_V4_P11/P12/P14/P15/P16-2026-12-R1 与 Q-CONFOUNDER-SCAN-2026Q4-R1（修订版，旧版全部保留）；补记 T_V4_P13-2026-12、T_V4_P17-2026-12（初版执行遗漏）；R2 修复尝试 Q-CONFOUNDER-SCAN-2026Q4-R2（源侧仍缺，N15/N21 维持 data_confounded）；R4 修复执行 Q-CONFOUNDER-SCAN-2026Q4-R4（sw_industries 7日缺口插值，N15→revival_candidate）。
- **已知缺陷（预存在，未修）**：R-20261216-155413 ×2 同秒碰撞——三个 runner（odds/ic/event）同秒追加无 id 去重。
  append-only 历史不动；后续给 runner 追加逻辑加 id 去重时一并处理。
- **V4 修订披露**：初版 V4 契约测试带"删除同 id 条目再 force 重跑"的逻辑，违反 append-only；review 已移除，后续重跑不再改写历史。
  早期重跑刷新过 P11/P12/P14/P15/P16 初版条目的 ts，无法恢复原值；其 id 与结论字段仍为初版值，修订结论见对应 -R1 条目。
- docs_contract 门禁新鲜度断言**已上线**（commit 7f01e4f）：trial_log T_V3_* ↔ PLAN §5/§2 ↔ INDEX 四方对账 +
  重复 id 披露断言；P2c 行缺失盲区已固化。
- 本索引覆盖范围：V3 弧全阶段 + V4 P11–P18 与 review + data/research/ 24 目录全覆盖对账 + docs/research/ 31 个 md 全登记 +
  research/ 根目录预 V3 笔记显式登记。非 V3 的 R0–R17 批次条目见 docs/INDEX.md 顶层区间索引。

## 复活候选清单（按证据强度，绑 OOS 触发条件）

1. 低波动下跌态 margin_participation h60（holdout p=0.01 确证级；directional_oos_v1 PRIMARY，终考 2028-12-31）
2. 底部共振态 rp/erp_attrib h60（FDR q=0.0，市场-wide 复现过）
3. crowding_share|h60 行业拥挤反转（train→holdout 同号，raw 边缘 p=0.033）
4. breadth_divergence 状态内宽度发散反转（p=0.0117，假设级）
5. industry_pe_pct_exp（P2c 方向假设 0/2 不符 → 跨截面标准化对照实验确认 method_artifact：h60 raw PE 跨行业 z-score 符号翻负 −0.0178 与预登记反转一致；换跨行业口径带进终考复评，与 crowding_share 二选一）
6. div20|h5 IV 期限结构 weak 候选（raw p=0.017/q=0.068，需新 OOS ≥120 日同号过 BH）
7. event_h20 分歧度 near-miss（raw p=0.0283/q=0.1133，需新 OOS event_h20 同号过 BH）
