# V4 P17 — 终考预登记整合锁定（v1 + review v1.1）

> 计划：[RESEARCH_PLAN_V4.md](RESEARCH_PLAN_V4.md) §3 · 门禁 `python -m tests.research_final_exam_prereg` exit 0
> 产物：[specs/final_exam_prereg_2028.json](../../specs/final_exam_prereg_2028.json) · trial_log `T_V4_P17-2026-12`（review 补记）
> 关联：[specs/lefttail_promotion_prereg.json](../../specs/lefttail_promotion_prereg.json)（P13）· [CONFOUNDER_AUDIT_CHECKLIST.md](CONFOUNDER_AUDIT_CHECKLIST.md) · [negative_results_backlog.md](negative_results_backlog.md)

## 目的

把所有复活/终考条件在 2026-12-17 预登记完毕，使 2028-12-31 终考成为**干净确证检验**而非新一轮探索。锁定后修改只能追加 append-only chain / 新版本。spec 的 `append_only_chain` 记录 v1 锁定与 v1.1 review 修订两条。

## 三族状态与终考判据

### 1. extreme 极值族

- **已确认**：`cn_stress_bottoms` — P12 R1 botD lift=2.206（命中率 71.8%，train/holdout 2.225/2.151 同号）、botC lift=2.132（69.4%，2.113/2.166 同号）→ 底部择时触发器；终考复评 stress 子格口径 IC + MDE 门禁，过则升一级触发器卡族。
- **无结构**：`cn_stress_tops` — topD lift=0.158（命中率 5.1%），与标签审计顶易底难不对称一致；终考不重复顶部检验。
- **待终考复评（pending）**：
  - divergence_h20：P11 残余 lift 1.677；P12 R1 botC lift 1.561（命中 33%，同号）等弱线索。
  - lefttail_hv_margin：P11 残余 1.471；P12 botC 1.827 / botD 1.939 弱线索。
  - **industry_ret_dispersion**（v1.1 正名，初版误写 dist_high250）：P11 残余 1.443；P12 R1 botD lift=1.349 命中 55.6% p=0.082 但 train/holdout 1.494/0.971 不同号，归弱线索未确认；topC 1.284 同号弱线索。
  - iv_inversion：P11 残余 0.639 <1.2 降级复合候选；P12 topD/topC 弱线索；终考作为 cn_stress 复合组件评估增量。

### 2. continuous 连续族（MDE 全灭冻结）

- P16 R1：D1 队列 0/5 过 MDE 门禁，扫描池冻结永久化。
- frozen candidates：
  - `crowding_share|h60` → **power_insufficient**（v1.1 从 method_artifact 修正）；like-for-like 窗口无翻转、跨行业 z-score 同号；终考可复评 stress 子格。
  - `crowding_share|h1` → power_insufficient；P15 R1 BH q=0.03 同号但 MDE 未过；stress 子格符号翻转披露。
  - `div20|h5` → true_null_candidate；P14 R1 own_iv 重建后无混杂可归因；仅结构性锚点复活。
- 终考行动：仅复评 crowding_share|h1 stress 子格；其余冻结不消耗 BH 名额。

### 3. left_tail 左尾族（功率不足 pending）

- P13 spec v1：终考 2028-12-31；当前 n_state=91 << 目标 500；终考按 state-conditional 不对称比 + per-factor 4-state BH + strict split 同号 + MDE 门禁 0.5× 执行。
- 旁证：P15 R1 Track B 0/12；P14 R1 div20 true_null_candidate。

## backlog N14–N21 复活条件（8 条全含）

| id | failure_mode | 复活/终考条件（摘要） |
|---|---|---|
| N14 | power_insufficient | 样本延长或更高功率检验重测 |
| N15 | ~~data_confounded~~ → revival_candidate + power_insufficient 分轨 | R4 已修复 dist_high250 rolling250 毒化（7日插值，有效天 39.8%→54.2%≥50%）；终考原 spec 完整重跑 train→holdout 同号过 BH 后最终判定；801950 PE 缺口仍硬缺口未修 |
| N16 | power_insufficient | 样本延长重测 |
| N17 | power_insufficient + method_artifact 分轨 | 换 slope 方向锚重测；功率足仍无效则 true_null |
| N18 | power_insufficient | 样本延长重测（asym=4.90 q=0.2189 未显著） |
| N19 | method_artifact 已修复轨 | stop_rule_revision_v1 子格评估 + 剔除 regime 切换年 |
| N20 | not_applicable | m1m2_gap 边界注记，无需复活 |
| N21 | method_artifact 已确认 + data_confounded 次因 | 换跨行业 z-score 口径终考复评；801950 PE 1188日 era 洞仍硬缺口（R2/R3 确认三源均缺、legulegu value5 与 swsresearch PE r=0.095 不可互替）；ind_close 7日缺口已修但 PE 未修 |

## exam_protocol

- strict_split：train ≤ 2023-12-31 / holdout ≥ 2024-01-02，同号必填。
- BH：per-family per-factor 独立，α=0.05；跨 family 不合并。
- MDE 门禁：0.5 × MDE(n_eff)，终考格 |effect| > 阈值才升触发器卡。
- bootstrap：block=20，n_boot=1200，seed `random_seed(V4_FINAL, family, factor, horizon)`。
- verdict_rule：任一格 BH q<0.05 + holdout 同号 + MDE-pass → 升一级触发器卡族；全灭 → 对应 family true_null 锁死仅结构性锚点复活。

## Review 说明

- 初版执行遗漏 P13/P17 的 trial_log 条目；review 已补记入 `data/trial_log.json`，并在测试中断言存在与 failure_mode。
- v1.1 修订：trigger 正名 industry_ret_dispersion；crowding_share|h60 failure_mode 修正为 power_insufficient；notes 更新 P18 R1 结果（混杂源真实存在未修复，维持 N15/N21 data_confounded）。修订写入 `append_only_chain`，不改 v1 锁定事件。
