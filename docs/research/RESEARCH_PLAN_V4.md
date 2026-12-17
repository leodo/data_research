# RESEARCH_PLAN_V4 — 极值族深化 + 连续族抢救 + 终考锁定（2026-12-17 起）

> 上位规范：[AGENTS.md](../../AGENTS.md) / [DATA_REPAIR_SPEC.md](../DATA_REPAIR_SPEC.md)
> 前置弧：[RESEARCH_PLAN_V3.md](RESEARCH_PLAN_V3.md)（P1–P10 + STOPRULE + P2B/P2C + xsect 对照实验，trial_log 60 条）
> 混杂审计：[CONFOUNDER_AUDIT_CHECKLIST.md](CONFOUNDER_AUDIT_CHECKLIST.md)（failure_mode 四层机制已落地）
> 本计划组织原则：用户二分法——**极值类指标**（仅极值/状态触发时有效，对应市场阶段顶底）vs **非极值类指标**（连续预测 1/3/5/20/60 日涨跌）。V3 证据支持该二分：连续族 BH 全灭于功率天花板（效应 0.02~0.06 vs MDE 0.15~0.23），极值/状态族是唯一有证实结构的家族（左尾 4/4、底部共振 p=0.005、stop_rule 子格 +22.52pp、event_h20 边缘）。

## 0. 总览表

| 阶段 | 轨 | 假设 | 状态 | 门禁 |
|---|---|---|---|---|
| P11 触发器登记册与冗余矩阵 | A 极值 | 5 类极值触发器是同一压力信号的部分冗余投影 | ☑ 部分证伪：触发器非冗余投影，条件结构各异（R1 修订：第 4 触发器正名 industry_ret_dispersion=31 行业日收益横截面 std 的 expanding pct，非 P2 dist_high250 因子；两两 lift 修正为对称 P(AB)/(P(A)P(B))） | tests.research_trigger_registry=0 |
| P12 顶底标签 lead-lag 验证 | A 极值 | 极值触发器领先/滞后审计顶底标签 ≥5 天且命中率 >55% | ☑ 部分证实：cn_stress 领先底部（botD lift=2.206 同号/botC lift=2.132 同号，2 候选），对顶部无结构（topD lift=0.158）；R1 候选加 train/holdout 同号硬条件后 industry_ret_dispersion botD（显著+命中55.6% 但 holdout 0.971 不同号）降弱线索；顶底不对称吻合审计报告 | tests.research_leadlag_labels=0 |
| P13 左尾候选晋升预登记 | A 极值 | asym=4.90 (q=0.2189) 在 n_state≥500 时过 BH | ☑ v1 锁定：power_target n_state=91<<500 met=false 功率不足诚实披露；P15 Track B 市场时序全灭+P14 div20 true_null_candidate 双重佐证；终考 2028-12-31 | tests.research_lefttail_prereg=0 |
| P14 边缘候选混杂审计 | B 连续 | crowding_share\|h60 与 div20\|h5 过 5 项审计 | ☑ R1 修正完成：h60/h1→power_insufficient（like-for-like rolling250 rank pct 与 expanding 同为负 −0.0654/−0.0535，跨行业 z-score −0.0111 同号；初版误把 rolling mean 当 rank pct 得假符号翻转判 method_artifact，已撤回）；div20\|h5→true_null_candidate（按 iv_term 定义从 own_iv 重建，lag0→5 IC +0.0569→+0.0574 无衰减；初版误用 divergence/events.csv） | tests.research_confounder_audit_p14=0 |
| P15 短视界定向扫描 h1/h3/h5 | B 连续 | 短视界反转 IC 超 MDE，连续族最后未封死角 | ☑ R1 补齐预登记 15 格（Track A crowding_share 3 + Track B div20/margin_participation/qschsl/dgz 12）：仅 crowding_share h1 BH q=0.03 同号（IC=-0.0158），MDE 门禁 0/3；Track B 0/12（div20 h5 IC+0.060 p=0.13 未过 BH，margin_participation/qschsl/dgz 全灭）→ 边缘候选，连续族抢救不成立 | tests.research_shorthorizon=0 |
| P16 MDE 门禁与扫描池冻结 | B 连续 | 无 MDE 预检的新因子入池浪费 BH 功效 | ☑ 完成：D1 队列 5 候选 0/5 过 MDE 门禁（预期效应 1.58-5.35pp 全低于阈值 2.72-20.52pp），连续族扫描池冻结永久化，全路由极值族/延迟池 | tests.research_mde_gate=0 |
| P17 终考预登记锁定 | C 治理 | 复活条件全预登记使 2028-12-31 终考为干净确证检验 | ☑ v1 锁定 + v1.1 review 修订：整合 P11-P16 + backlog N14-N21 全 8 条；extreme 族 cn_stress 底部确认/顶部无结构，continuous 族 MDE 全灭冻结（h60/h1 power_insufficient、div20 true_null_candidate；R1 修正 h60 误判 method_artifact），left_tail 功率不足 pending n_state≥500；trigger 正名 industry_ret_dispersion；exam_protocol strict_split+BH+MDE 0.5×+block20 锁定 | tests.research_final_exam_prereg=0 |
| P18 季度混杂扫描执行 | C 治理 | 修混杂源重跑能 surfacing 可恢复信号 | ☑ Q4-2026 R1 复核→R2 修复尝试→R3 补充探针→**R4 修复执行**：801950 PE 硬缺口 2017-01-23~2021-12-10 n=1188 仍 present（源侧 era 洞不可填）；sw_industries 7 日系统缺口线性插值 218 日后 dist_high250 h20 有效 IC 天 1058→1439（39.8%→54.2%≥50%）→ **N15 升级 revival_candidate**；N21 维持 data_confounded（PE 缺口未修）。门禁 ALL PASS | tests.research_confounder_sweep_q4=0 |

## 1. Track A：极值族深化

### P11 触发器登记册与冗余矩阵

**假设（预登记）**：cn_stress slow/fast、左尾格、event_h20 分歧、IV 期限结构倒挂、dist_high250 五类极值触发器在状态日上两两条件重叠显著（同一压力信号的不同投影），独立增量有限。
**方法**：状态日对齐生产矩阵口径（stop_rule 监控口径）；两两条件重叠 lift（条件于最强触发器后的残余 lift）+ 触发器指标偏相关；登记册每触发器记录：状态日数、效应量、holdout 表现、与其他触发器冗余度。基线锚：P5 已披露 cn_stress×event_h20 lift=1.68。
**口径**：状态日点时对齐（P8 lag 纪律：publish_lag 全量应用）；块 bootstrap block=20。
**门禁**：tests.research_trigger_registry（新）：登记册 5 触发器齐全、冗余矩阵对称、lift 计算与手算对账。
**产物**：`data/research/trigger_registry/registry.json`+`.md`、`docs/research/V4_P11_trigger_registry.md`、trial_log T_V4_P11。
**复活/降级条件**：条件于最强触发器后残余 lift <1.2 → 五触发器降级为单一复合触发器（登记册记冗余结构）；互补（残余 lift ≥1.5）→ 保留独立，终考分别验收。

### P12 顶底标签 lead-lag 验证（极值族核心前提，最高优先）

**假设（预登记）**：极值触发器相对 [顶底状态标签审计-20261129](../../reports/顶底状态标签审计-20261129.md) 审计标签有可检测的领先/滞后结构：触发器领先标签 ≥5 天且 ±k 天命中率 >55%。这正面验证用户分类法核心前提「极值≈阶段顶底」。
**方法**：复用 research_leadlag 基础设施；逐触发器×标签类型（顶/底）计算 lead/lag 分布、±k 天命中率、严格切分 train/holdout 同号；触发器发射时间戳点时对齐（发布滞后口径）。
**口径**：审计标签为 ground truth（标签源偏差披露）；命中率二项检验块 bootstrap。
**门禁**：tests.research_leadlag_labels（扩展既有 leadlag 测试）：每触发器 lead-lag 分布非空、命中率计算与手算对账、train/holdout 同号断言。
**产物**：`data/research/leadlag_trigger_labels/`、`docs/research/V4_P12_leadlag.md`、trial_log T_V4_P12。
**复活/证伪条件**：领先 ≥5 天且命中率 >55% → 升择时触发器卡（语义=阶段顶底进入信号）；无 lead-lag 结构 → 极值族顶底前提证伪，pivot 至纯风险压缩语义（止损/仓位触发器），P11 登记册相应重分类。

### P13 左尾候选晋升预登记

**假设（预登记）**：高波动×margin 过热左尾 asym=4.90（raw p=0.0233, q=0.2189, N18）是真实风险压缩触发器；在状态日累计 ≥500 达 BH 功率时过 q<0.05。
**方法**：现在预登记功率目标与终考通过/失败判据；挂进 P9 周频轨迹自动化累积状态日；终考 2028-12-31 干净确证检验（非重扫）。
**口径**：左尾格定义按 P6（高波动状态 × margin_participation 过热尾）；stop_rule_revision_v1 子格口径。
**门禁**：tests.research_lefttail_prereg：预登记 spec 存在、功率目标显式、failure_mode=power_insufficient 绑定。
**产物**：`specs/lefttail_promotion_prereg.json`、`docs/research/V4_P13_lefttail_prereg.md`、trial_log T_V4_P13。
**复活/终考条件**：终考 q<0.05 → 升风险压缩触发器卡；q≥0.05 且 n_state≥500（功率足）→ 降级 true_null（混杂已排除仍无效）；n_state<500 → 延长累积不结论。

## 2. Track B：连续族抢救（冻结新扫描，只做存量）

### P14 边缘候选混杂审计

**假设（预登记）**：crowding_share|h60（双 horizon holdout 同号，raw p=0.0533, N15）与 div20|h5（q=0.068，预登记方向 4/4 同号，N17）通过 CONFOUNDER_AUDIT_CHECKLIST 5 项审计。
**方法**：逐候选过 5 项：连续性审计/插值毒化/expanding 窗口敏感性/lag 发布对齐/跨截面语义对照。div20|h5 需验证专属 lag 敏感性（P8 的 85.6% 衰减是 m1m2_gap 非 div20，不可挪用）。
**口径**：审计产物落 data/research/borderline_audit/；每项审计结果显式 pass/fail + failure_mode 重分类。
**门禁**：tests.research_borderline_audit：两候选审计记录齐全、5 项逐项有结论、failure_mode 与审计结果一致。
**产物**：`data/research/borderline_audit/`、`docs/research/V4_P14_borderline.md`、trial_log T_V4_P14。
**复活条件**：双过审计 + 新 OOS raw p<0.05 同号 → 升候选卡；任一项 fail → 按审计结果重分类 failure_mode（data_confounded→修复源重跑 / method_artifact→换口径重测）。

### P15 短视界定向扫描 h1/h3/h5（连续族最后未封死角）

**假设（预登记）**：A 股散户主导高换手，短视界（1/3/5 日）反转 IC 显著大于长视界；crowding_share 与 div20 因子在 h1/h5 超 MDE。V3 连续族几乎全测 h20/h60，短视界是空白带。
**方法**：定向扫描 2 边缘候选 + 左尾因子（margin_participation, qschsl）× h{1,3,5}；严格切分；短视界族系独立 BH（与 h20/h60 族分开）；块 bootstrap block=5（短视界适配，非 20）。
**MDE 门禁前置（P16 联动）**：先算 h1/h5 下 n_eff 调整 MDE；预期效应 < MDE×0.5 的候选不进扫描，直接归极值族或递延池。
**口径**：逐日横截面 Spearman 同 V3 生产口径；发布滞后 lag=1 全量应用。
**门禁**：tests.research_shorthorizon：短视界族系 BH 独立、block=5 显式、MDE 门禁前置断言、train/holdout 同号记录。
**产物**：`data/research/shorthorizon/panel_v4_h1h3h5.json`+`.md`、`docs/research/V4_P15_shorthorizon.md`、trial_log T_V4_P15。
**复活/证伪条件**：任一格过 BH + holdout 同号 → 升短视界择时触发器卡；全灭 → 连续族全视界宣告耗尽，pivot 纯极值族 + 风险管理产品，P16 冻结扫描池永久化。

### P16 MDE 门禁与扫描池冻结

**假设（预登记）**：无 MDE 预检的新连续因子入池浪费 BH 功效（V3 教训：120 格 BH 零，效应 0.02~0.06 vs MDE 0.15~0.23）。
**方法**：cross_section_run 池准入实现 MDE 门禁：因子入池前算当前 n_eff 下 MDE(horizon)，预期效应 < MDE×0.5 → 路由极值族或递延池（不消耗 BH 族系名额）。D1 族新扫描冻结（q_min 0.765-0.801 已耗尽）。
**口径**：MDE 计算复用 workbench.research.stats.mde_ic + n_eff；门禁阈值 0.5 显式登记 spec。
**门禁**：tests.research_mde_gate：门禁函数单测、低于阈值路由断言、冻结名单与 backlog 一致。
**产物**：`workbench/research/mde_gate.py`、`docs/research/V4_P16_mde_gate.md`、trial_log T_V4_P16。

## 3. Track C：治理与终考锁定

### P17 终考预登记锁定

**假设（预登记）**：所有复活条件（backlog N14-N21 + P11-P16）现在预登记完毕，使终考 2028-12-31 为干净确证检验而非新一轮探索。
**方法**：汇总全部复活条件进 `specs/final_exam_prereg_2028.json`：每条目 failure_mode 特异通过/失败判据 + 功率目标 + 锁定口径 + 样本门槛。locked-spec append-only 链纪律执行（新开修订条目，不就地改）。
**门禁**：tests.research_final_exam_prereg：spec 覆盖 N14-N21 全条目、failure_mode 枚举一致、功率目标显式、口径锁定哈希登记。
**产物**：`specs/final_exam_prereg_2028.json`、`docs/research/V4_P17_final_exam.md`、trial_log T_V4_P17。

### P18 季度混杂扫描执行（审计层运维化）

**假设（预登记）**：季度扫描 data_confounded/method_artifact 条目、修混杂源重跑，能 surfacing 可恢复信号（P4 整格→子格 ad-hoc 发现证明机制有效）。
**方法**：首轮 Q4-2026：① 修复 801950 源侧缺失（乐咕乐股行业 PE 或 SW API 补采，core.throttle ≥0.35s 纪律）后重跑 P2C 跨行业口径；② 修复 dist_high250 rolling250 毒化（点时归属 22% 缺口补采）后重跑 N15 原 spec；③ 扫描结果追加 trial_log Q-CONFOUNDER-SCAN-2026Q4。
**口径**：修数只走工具链（workbench.verify/repair）；补采盖章 stamp_collected；连续性审计对照官方交易日历。
**门禁**：tests.research_confounder_sweep_q4：扫描记录齐全、修复源盖章、重跑产物与 trial_log 条目对账。
**产物**：`data/research/confounder_scan_2026Q4/`、trial_log Q-CONFOUNDER-SCAN-2026Q4、docs/research/V4_P18_confounder_sweep.md。

## 4. 执行顺序与依赖

```
P12（顶底 lead-lag，最高信息量）──验证极值族核心前提
  ├─ pass → P11（登记册冗余矩阵）→ P13（左尾预登记）
  └─ fail → 极值族 pivot 纯风险压缩语义，P11 重分类
P14（边缘候选审计）──→ P15（短视界扫描，候选清单由审计结果定）
P16（MDE 门禁）──独立，P15 前置依赖
P17（终考锁定）──依赖 P11-P16 预登记全部完成
P18（季度扫描）──Q4-2026 首轮独立启动，之后季度循环
```

**优先级排序**：P12 > P11 > P15 > P14 > P13 > P16 > P17 > P18。
P12 最先因为它是用户分类法核心前提（极值≈顶底）的直接验证，信息量最高且复用既有 leadlag 基础设施成本低。

## 5. 全局证伪/成功判据

**极值族 pivot 整体证伪条件**（三条同时成立；2026-12-17 P12 R1 结果更新，同版 review 修订）：
1. P12 无 lead-lag 结构（触发器不领先审计顶底标签）→ **已部分证伪**：cn_stress 领先 botD lift=2.206（命中率 71.8%，train/holdout 同号 2.225/2.151）、botC lift=2.132（69.4%，同号 2.113/2.166）；对顶部无结构（topD lift=0.158）。顶底不对称与审计报告自身发现吻合（顶部易识别底部难）。industry_ret_dispersion×botD 显著（lift=1.349，命中率 55.6%，p=0.082）但 train/holdout 不同号（1.494/0.971），R1 归弱线索未确认。10 弱线索（divergence/lefttail/industry_ret_dispersion/iv 多组合 lift>1 或未过同号/命中率门槛）。
2. P15 短视界全灭（连续族全视界耗尽）→ **边缘存活但抢救不成立**：15 格扫描仅 crowding_share h=1 BH q=0.03 同号（反转 IC=-0.0158），MDE 门禁 0/3 passing（效应量低于实用阈值）；Track B div20/margin_participation/qschsl/dgz 0/12 过 BH（div20 h5 IC=+0.060 p=0.13 未过门禁且 holdout 符号不同）。连续族短视界非严格全灭，但无实用 MDE-passing 格，降级为边缘候选轨道并入 P14 审计；
3. P13 终考 left-tail true_null（功率足仍无效）→ **预登记已锁定 v1，终考待 2028-12-31**：当前 power_target n_state=91<<500 met=false 功率不足；P15 Track B 0/12 + P14 R1 div20|h5 true_null_candidate 双重佐证左尾短视界无效。终考执行时若 n_state≥500 仍 true_null 则条件3成立。
→ 三条全成立时 pivot 至纯风险管理产品；当前条件1部分证伪、条件2连续族未过 MDE（实用意义接近耗尽）、条件3待终考；**cn_stress 底部择时触发器保留**，pivot 未触发。

**极值族成功条件**：P12 lead-lag 确认 + P13 终考过 BH + P11 登记册显示触发器互补 → 极值族升为一级研究家族，终考后产出择时触发器卡族。

**连续族抢救成功条件**：P14 双过审计 + P15 任一格过 BH holdout 同号 → 连续族保留短视界/边缘候选轨道；否则冻结永久化。

## 6. 基础设施联动（已落地，无需新建）

- **周频轨迹自动化（P9）**：左尾状态日累积、触发器登记册周频更新挂接点。
- **failure_mode schema（层1）**：所有 V4 trial 条目强制 failure_mode + confounder_detail，docs_contract 门禁已上线。
- **混杂审计清单（层4）**：P14 逐候选执行；P18 季度扫描协议已文档化。
- **trial_log append-only**：V4 全部条目追加不改历史；当前 75 条（含 review 修订追加的 P11/P12/P14/P15/P16 R1、Q-CONFOUNDER-SCAN-2026Q4-R1/R2 修复尝试及补记的 P13/P17；初版条目全部保留）。
- **终考 2028-12-31**：P17 预登记锁定后为干净确证检验。

## 7. 证据区（执行后回填）

| 阶段 | trial_log id | 产物路径 | 门禁退出码 | 回填日期 |
|---|---|---|---|---|
| P11 | T_V4_P11-2026-12-R1（初版 T_V4_P11-2026-12） | data/research/trigger_registry/registry.{json,md} | 0 | 2026-12-17 |
| P12 | T_V4_P12-2026-12-R1（初版 T_V4_P12-2026-12） | data/research/leadlag_trigger_labels/leadlag_labels.{json,md} | 0 | 2026-12-17 |
| P13 | T_V4_P13-2026-12（review 补记） | specs/lefttail_promotion_prereg.json | 0 | 2026-12-17 |
| P14 | T_V4_P14-2026-12-R1（初版 T_V4_P14-2026-12） | data/research/confounder_audit_p14/audit.{json,md} | 0 | 2026-12-17 |
| P15 | T_V4_P15-2026-12-R1（初版 T_V4_P15-2026-12） | data/research/shorthorizon/panel_v4_h1h3h5.{json,md} | 0 | 2026-12-17 |
| P16 | T_V4_P16-2026-12-R1（初版 T_V4_P16-2026-12） | data/research/mde_gate/admission_log.{json,md} + workbench/research/mde_gate.py | 0 | 2026-12-17 |
| P17 | T_V4_P17-2026-12（review 补记） | specs/final_exam_prereg_2028.json | 0 | 2026-12-17 |
| P18 | Q-CONFOUNDER-SCAN-2026Q4-R1（初版 Q-CONFOUNDER-SCAN-2026Q4 撤回） | data/research/confounder_sweep_q4_2026/sweep.{json,md} | 0 | 2026-12-17 |
| P18 修复尝试 | Q-CONFOUNDER-SCAN-2026Q4-R2 | data/research/confounder_sweep_q4_2026/repair_attempt_2026-12-17.{json,md} | 0 | 2026-12-17 |
| P18 R4 修复执行 | Q-CONFOUNDER-SCAN-2026Q4-R4 | data/research/confounder_sweep_q4_2026/repair_r4_2026-12-17.{json,md} + data/sw_industries_audit.json | 0 | 2026-12-17 |

*研究层计划，append-only；不构成投资建议。执行顺序与证伪判据显式预登记，终考 2028-12-31 干净确证。*
