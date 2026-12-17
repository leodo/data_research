# V4 P13 — 左尾候选晋升预登记（v1）

> 计划：[RESEARCH_PLAN_V4.md](RESEARCH_PLAN_V4.md) §1 · 门禁 `python -m tests.research_lefttail_prereg` exit 0
> 产物：[specs/lefttail_promotion_prereg.json](../../specs/lefttail_promotion_prereg.json) · trial_log `T_V4_P13-2026-12`
> 前置证据：[V3_P6_lefttail.md](V3_P6_lefttail.md)（asym=4.90, q=0.2189, N18）

## 预登记内容

- **family**：left_tail；primary factors = margin_participation、qschsl、dgz；secondary = rp、erp_attrib。
- **方向锚**：margin_participation/qschsl/dgz = −1，rp/erp_attrib = +1（与 `data/research/lefttail/asym.json` 交叉校验一致）。
- **endpoint**：P(fwd20 ≤ −5% | state, 崩盘侧尾档) 与 P(fwd20 ≥ +5% | state, 上涨侧尾档) 的不对称比；主口径 edge_state（状态内增量），edge_full（全样本基础率对照）。horizon=20、left_thr=−0.05、right_thr=+0.05、tail_q=0.20。
- **states**：高波动(RV20 分位≥70)、底部共振≥60、低波动(RV20 分位<30)、上涨(60 日动量>0)。
- **当前证据**：asym_ratio_best_cell=4.90，q_best_cell=0.2189 > α=0.05 → **不显著**；trial_log 记为 `power_insufficient`。

## 功率目标（诚实披露）

| 项 | 值 |
|---|---:|
| 功率指标 | n_state = stress + capitulation 状态日累计 |
| 目标 | ≥ 500 |
| 当前（P14 R1 regime split） | 91 日（stress 86 + capitulation 5） |
| 达标 | **否** |

按 `CONFOUNDER_AUDIT_CHECKLIST.md` §三，`power_insufficient` 的复活/终考条件是样本延长至 n_state≥500 或换更高功率检验；终考日 2028-12-31。当前无结论（不是 true_null，也不是确认）。

## 终考规格（exam_spec）

- 检验：state-conditional 左尾不对称比 + 每因子 4-state 独立 BH（q<0.05）。
- 严格切分：train ≤ 2023-12-31 / holdout ≥ 2024-01-02，同号要求。
- bootstrap：block=20，n_boot=1200，seed scheme `random_seed(V4_P13, factor, state, tail)`。
- MDE 门禁：|edge_state| > 0.5 × MDE(n_eff) 才升触发器卡。
- 判定：任一格 BH q<0.05 + holdout 同号 + MDE-pass → 升左尾风险压缩触发器卡；全灭 → left_tail true_null 锁死（仅结构性锚点复活）。

## 旁证与保留

- P15 R1 短视界扫描 Track B（div20/margin_participation/qschsl/dgz × h1/h3/h5）0/12 过 BH：左尾因子的市场时序短视界预测力全灭。
- P14 R1 审计把 div20|h5（iv_term q=0.068）定为 true_null_candidate：own_iv 重建后 lag0→5 无衰减、无混杂可归因。
- 二者佐证左尾族短视界不支持"择时"，但**不替代**终考对 P6 状态条件不对称比的检验——P13 仍维持 pending。
- 左尾 asym 的量纲（尾部收益差）与连续 IC 不同，P16 队列中 margin_participation|lefttail 的 expected_effect_pp=4.90 仅作占位，非标准 IC 比较。
- 本 spec 为 append-only 锁定：后续修订只能新增 chain 条目/新版本，不得改写 v1 字段。review 阶段补记了 trial_log 条目（初版执行遗漏）。
