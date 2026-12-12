# ODDS_SCOPE 准入决策工作单（18 条 not_in_odds_scope）

> 生成：2026-12-12。状态：**待用户逐条拍板**（本工作单不替用户决定）。
> 关联：E1/E2 发现 18 条 `not_in_odds_scope`；`catalog.ODDS_SCOPE` 是
> **需求分级**（产品是否需要赔率断言），不是可测性。

## 0. 为什么不能一次性登记

`odds_scope()` 未登记默认返回 `none`。E1 把它们归为 `not_in_odds_scope`
（「六步准入第 1 步未做」）——但对**状态量**而言 `none` 本就是正确分级，
并非「漏做」。故正确形态是逐条判断「产品是否需要赔率断言」，而非批量登记。

`ODDS_SCOPE` 三级语义（`workbench/review/catalog.py`）：
- `strong` = 产品有赔率断言 / 需审计结论（进 odds 审计、卡片带 odds 块）；
- `weak` = 只有方向先验（登记但不进 odds 审计）；
- `none` = 状态量，不适用（不登记）。

## 1. 宽度类 8 条 → 建议全部维持 `none`（高置信）

**依据 N10**（`research/negative_results_backlog.md`）：「宽度指标只在状态内
可用，不能给单一方向……已写进卡片边界，不做独立卡」。全 A 站上 200 日的
上/下分层极差 0.838，是**状态分层**而非方向信号。

| key | 组 | 产品层证据 | 建议 | 置信 |
|---|---|---|---|---|
| adv_amt_ratio | 宽度 | N10 | none | 高 |
| breadth_score | 宽度 | N10；structure.py 展示值 | none | 高 |
| mcc_osc | 宽度 | N10 | none | 高 |
| mom20_ratio | 宽度 | N10 | none | 高 |
| net_pct | 宽度 | N10 | none | 高 |
| pct_above_ma60 | 宽度 | N10 | none | 高 |
| trin | 宽度 | N10 | none | 高 |
| up_vol_share | 宽度 | N10 | none | 高 |

> 这 8 条**无需任何登记动作**（默认即 none）。本表只为把「 considered none」
> 与「漏做」区分开，写进决策记录。

## 2. 非宽度类 10 条 → 逐条待用户拍板

**共同证据**：`narrative.py`（方向性文本生成器）对这 10 条**零提及**——
产品当前没有对它们生成方向/赔率断言。它们多在复盘章节/前端**展示数值**，
但「展示值」≠「赔率断言」。

| key | 组 | 产品层证据 | 初步读法 | 需用户回答 |
|---|---|---|---|---|
| stress_fast | 压力 | vix.js 压力阈值；cn_stress 稳定性注记（2015-20 命中 30% vs 2021-26 75%） | weak 候选（压力→谨慎的方向先验，但稳定性差） | 产品要不要对它下方向判断？ |
| stress_level | 压力 | vix.js 阈值；structure.py | weak 候选（同上） | 同上 |
| stress_slow | 压力 | vix.js | weak 候选（同上） | 同上 |
| m1m2_gap | 宏观 | 仅 catalog.SPECS，无章节/前端展示 | none 倾向（不展示、narrative 沉默） | 产品要不要展示并下方向判断？ |
| term_spread | 宏观 | vix.js（与 aaa_spread 同列 bp 展示） | weak 候选（期限利差是经典宏观方向先验） | 要不要登记为方向先验？ |
| divergence | 杠杆 | confirm_cards.js「情绪-价格底背离」卡 | weak 候选（背离卡已有方向读法） | 该卡是否构成方向断言？ |
| idx_chg20 | 杠杆 | capital.py three_way；confirm_cards.js | weak 候选（20 日动量方向先验） | 要不要登记为方向先验？ |
| downside_share | 波动率 | volatility.py 展示 | none 倾向（宽度类状态量，近 N10 逻辑） | 是否按状态量处理？ |
| vol_ratio20 | 价格 | confirm_cards.js「20 日量能比」 | none 倾向（量比状态量） | 产品要不要下方向判断？ |
| pgjj_zsy | 资金 | mood.js「基金赚钱效应的完整周期」 | none 倾向（情绪状态量，且不在 SPECS） | 要不要按情绪方向先验登记？ |

## 3. 拍板后我会做什么

- 用户判 `strong`/`weak` 的条目 → 写进 `catalog.ODDS_SCOPE` + 补契约测试 +
  更新 docs；`weak` 不进 odds 审计，`strong` 进。
- 用户判 `none` 的条目 → 不登记，但在本工作单「决议记录」写明 considered。
- 重跑 `tests.research_ledger` / `tests.research_cards` / `tests.review_contract`
  确认 18 条的 scope 归类与产物一致；追加 trial_log 条目。

## 4. 决议记录（待填）

> 用户逐条拍板后在此记录最终分级与日期。当前：**待拍板**。
