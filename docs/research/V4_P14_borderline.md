# V4 P14 — 边缘候选混杂审计（修订版 R1）

> 计划：[RESEARCH_PLAN_V4.md](RESEARCH_PLAN_V4.md) §2 · 门禁 `python -m tests.research_confounder_audit_p14` exit 0
> 产物：`data/research/confounder_audit_p14/audit.{json,md}` · trial_log `T_V4_P14-2026-12-R1`（初版 `T_V4_P14-2026-12` 保留）
> 清单：[CONFOUNDER_AUDIT_CHECKLIST.md](CONFOUNDER_AUDIT_CHECKLIST.md) §二（6 项）/ §三（failure_mode 特异化）· 代码：`workbench/research/confounder_audit_p14.py`

## 候选与最终 failure_mode

| 候选 | failure_mode | 关键依据 |
|---|---|---|
| crowding_share\|h60 | `power_insufficient` | 窗口 like-for-like 同号（−0.0535 → −0.0654），跨行业 z-score 同号（−0.0111），regime 异质披露 |
| crowding_share\|h1 | `power_insufficient` | P15 R1 BH q=0.03 显著但 MDE 灭；窗口/标准化同号；stress 子格符号翻转披露 |
| div20\|h5 | `true_null_candidate` | own_iv 重建后 lag0→5 无衰减、覆盖 pass、regime 无新混杂；iv_term q=0.068 未过 BH |

汇总：data_confounded=0、method_artifact=0、power_insufficient=2、true_null_candidate=1。

## 逐项审计结果

### crowding_share|h60（原 p=0.0533，MDE 门禁边缘）

- item2 有效天占比：expanding min_periods=250 计数有效天 84.1% ≥ 50% → pass。
- item3 窗口敏感性（R1 修正为 like-for-like 秩分位）：expanding250 rank pct mean IC **−0.0535**（n=2316）对比 rolling250 rank pct（min_periods=250）**−0.0654**（n=2316）→ **同号，无翻转**，pass。
- item5 跨截面标准化：行业内时序分位 −0.0535 vs 跨行业当日 z-score（当日 31 行业 demean/std）**−0.0111**（n=2558）→ 同号，量级缩小约 5 倍，pass。
- item6 regime 分层（cn_stress state）：calm −0.0429（n=1839）、watch −0.0901（n=386）、stress **−0.1084**（n=86）、capitulation n=5 不足。压力态显著更强 → 披露为子格异质候选（regime_dependent_candidate），终考可做 state-conditional 复评。
- **判定**：无 data_confounded / method_artifact 触发；原始 p=0.0533 未过 BH、MDE 边缘，归 `power_insufficient`。

### crowding_share|h1（P15 R1，BH q=0.03，IC=−0.0158）

- item2：同上 84.1% pass。
- item3：expanding −0.0158 vs rolling250 rank pct −0.0189 同号 pass。
- item5：跨行业当日 z-score −0.0010 同号（接近 0）pass。
- item6：calm −0.0157、watch −0.0269、stress **+0.0263**（n=86）符号翻转（幅度 0.0263 小于代码中 0.03 提示阈值，item6_verdict 机械为 pass，但已在 notes 与 verdict 中显式披露）。capitulation n=5 不足。
- **判定**：BH 统计显著但 |IC|=0.0158 低于 0.5×MDE=0.0288，实用阈值未过 → `power_insufficient`。

### div20|h5（iv_term 无条件 h5：effect +0.70pp，p=0.017，q=0.068；数据 2019-12-23+）

- 数据源（R1 修正）：`data/own_iv/hs300.csv` 的 `iv` 列 → 对齐 hs300 日历 → `pct_change(20)`，与 `iv_term.build_frame` 的 div20 完全同源。窗口内有效 1673 日，覆盖 63.0%（首值 2020-01-21），≥50% pass。
- item4 lag 敏感性（h5，前瞻 5 日 hs300 收益）：Spearman IC lag0 +0.0569 / lag1 +0.0600 / lag3 +0.0590 / lag5 +0.0574；decay_0_to_5 = 0.009（远 <50%），无衰减、无符号翻转。高减低 20% 尾差：+0.48 / +0.46 / +0.58 / +0.41 pp。→ pass。
- item6 regime 尾差（lag0，h5）：calm +0.12pp（hi/lo 各 277）、watch +0.20pp（45/45）、stress +1.20pp（13/13）、capitulation n 不足。压力态尾差更大但样本很小，仅作披露。
- **判定**：审计未发现可归因的混杂或方法伪影 → `true_null_candidate`（q=0.068 未过 BH；按 §三 true_null 规则锁死，仅监管 regime 切换/微观结构突变等结构性锚点出现时复活；同时终考复评按 P14 计划可评估）。
  注：P14 计划原文要求"假说双过审计 + 新 OOS p<0.05 同号"才升候选卡；当前未到门槛。

## Review 修订（R1，见 [V4_REVIEW_2026-12-17.md](V4_REVIEW_2026-12-17.md)）

1. **初版 `_rolling_pct` 实现错误**：函数名与注释称 rolling rank pct，实际返回 `raw.rolling(250).mean()`（原始量纲均值），与 expanding rank pct（[0,1] 分位）不可比；其 +0.0195 的"正值"由此产生，据此把 crowding_share|h60 误判 `method_artifact` 并给出错误的"窗口符号翻转"叙事。R1 用真正的 rolling250 rank pct（−0.0654）对照，并把跨行业 z-score（−0.0111）纳入 item5；结论改为 `power_insufficient`。
2. **初版 div20 用错变量**：item1/item4 读了 `divergence/events.csv` 的 `div`（市场宽度分歧因子）并 forward-fill，报告"coverage 87.3% / decay 38.3% / IC 0.0399"等；那不是 iv_term 的 div20（own IV 20 日变化）。R1 按 iv_term 定义重建，得到覆盖 63.0%、IC +0.0569→+0.0574、decay 0.009 等正确数字。div20 的 failure_mode 结论（true_null_candidate）恰好不变，但依据全部更换。
3. 结论：初版的 method_artifact=1 / power_insufficient=1 修正为 power_insufficient=2 / method_artifact=0。
