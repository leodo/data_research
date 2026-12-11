# W9 设计：方向性预测端点重构（指数涨跌 @ 1/3/5/10/20/60 日）

> 关联：[改进计划](../IMPROVEMENT_PLAN_2026Q4.md) · [W1 诚信](RESEARCH_INTEGRITY.md) · [W2 快照](RESEARCH_SNAPSHOTS.md) · [W8 覆盖](RESEARCH_COVERAGE.md)
> 状态：设计稿（待预登记）。本方案把研究端点从「单指标 IC（幅度排序）」重构为「**状态 × 指标/合成 → P(上涨)**（方向分类）」，horizon 对齐到 1/3/5/10/20/60 日，并补齐分类验证（purged CV + 校准 + deflated 命中率）。
> 性质：confirmatory 轨道改造 + 新 family（`directional_v1`）；不放宽任何 α/MDE/最小效应门槛。

## 1. 问题

使用方的真实目标是「用指标判断指数**次日/3/5/10/20/60 日涨跌**」。当前研究与该目标有三处错位：

1. **端点错位（最关键）**：主检验是 IC（因子与未来收益的 Spearman rank 相关，衡量「幅度排序」能力）；目标是「涨跌」= 方向分类 = P(上涨)。二者是不同端点。
2. **horizon 错位**：常驻审计测 20/60/120 日（`efficacy_audit.json` meta.horizons）；目标需要 1/3/5/10/20/60。**1/3/5/10 日完全没测**。
3. **用法形态错位**：目标隐含「单指标预测涨跌」；但证据（8 个条件格在最严联合 FDR 下存活、单因子 60 检验 FDR 全灭）表明**信号在条件与组合里，不在单指标里**。

同时，「肉眼有效但回测无效」的根源是：人眼在时序图上加叙事的能力远超校正后的统计能力（raw 显著 2/60 ≈ 全 null 下期望 3/60）。这不是方法失灵，而是需要把「正确用法形态」显式化。

## 2. 目标与非目标

### 目标（可证伪）

- 主端点改为 **P(上涨)/命中率 vs 基准概率**（带 Wilson CI），horizon 覆盖 1/3/5/10/20/60 日；
- 「**状态 × 指标 → P(上涨)**」成为一等输出（8 状态条件化正式化）；
- 合成/共振信号正式化为通用模块，走同一端点与验证；
- 补齐分类验证：purged/embargoed walk-forward CV + 校准（Brier/可靠性图）+ deflated 命中率；
- 新预登记 family `directional_v1`，promotion 仍走五态判定，**0 verified 仍可接受**。

### 非目标

- 不追求「次日方向水晶球」（1–5 日命中率天花板 ~50–52%）；
- 不为翻 verified 放宽 α/MDE/min_effect；
- 不事后把 exploratory 结果并入 `efficacy_v1`（W8b 规则）；
- 不删除 IC 端点（保留为次要，幅度信息仍有用）；
- 不做只测 in-sample 的「有效」。

## 3. 成熟方法论对标（本方案的依据）

| 方法论 | 结论 | 在本方案的落点 |
|---|---|---|
| **López de Prado《Advances in Financial ML》** | 有效市场方向预测 **OOS 命中率 51–54% 即现实**；金融时序信噪比极低，漂亮指标=过拟合/泄漏；需 purged/embargoed 滚动验证 | D4 验证框架；§5 预期管理阈值 |
| **Welch & Goyal 2008 (RFS)** | 30 年来预测股权溢价的变量 IS/OOS 都差、不稳定，「本不能帮投资者成功择时」 | §5 预期管理；不期待强预测 |
| **Park & Irwin 2007 技术分析综述** | 文献汗牛充栋，IS 多正、OOS 弱；OOS 仅少数系统显著 | 「肉眼有效」是常态，OOS 打折是规律 |
| **Harvey–Liu–Zhu 2016** | 新因子需 t>3 才可信（多重检验校正） | D4 deflated 命中率；引擎已有 BH-FDR/family |
| **A股实盘择时（芦哲月度择时模型，2026-10）** | 融资余额（逆向）+ 期货净持仓（逆向）+ PCR（顺势）**合成评分**做**月度**择时，训练集胜率 55.91%/59.14% | D3 合成评分形态；§5 胜率基准 |
| **事件研究 / 条件概率（P(up\|state)）** | 指标在极端状态下的条件概率偏离基准 | D2 条件化正式化 |
| **校准（Brier/可靠性图）** | P(上涨)=0.6 是否真的 60% 上涨 | D4 校准指标 |

参考链接：[Welch & Goyal 2008](https://academic.oup.com/rfs/article-abstract/21/4/1455/1565737)、[López de Prado（KTH 综述引述）](https://kth.diva-portal.org/smash/get/diva2:2083415/FULLTEXT01.pdf)、[Park & Irwin / JoTA #71](https://cmtassociation.org/wp-content/uploads/2021/11/JoTA-Issue-71.pdf)、[散户 ML 管道批判](https://zenodo.org/records/21473704)、[芦哲月度择时](https://cj.sina.com.cn/articles/view/2709618637/a1817fcd1901hv6s)。

## 4. 设计（五个阶段，挂到真实组件）

### D1 端点与 horizon 重构（P(上涨) 为主端点）

- **复用**：`workbench.research.stats.wilson_ci`（二项 Wilson 区间，已有）、`n_eff(n, h)`（任意 horizon 的独立窗口数，已有）、`block_boot_p`（重叠/自相关校正，已有）；常驻审计已输出分档胜率 `q_win`/分档收益 `q_ret60`。
- **新增**：
  - 主端点 = `P(上涨 | 指标档位/信号)` vs **基准概率**（样本期指数上涨频率），差值带 Wilson CI；
  - horizon 网格加入 **1/3/5/10** 日（标签 = 未来 h 日指数涨跌，`universe.load_benchmark("hs300")` 已提供基准价）；
  - 输出「命中率随 horizon 的**衰减曲线**」（1→60），把「短 horizon 必然衰减」变成显式产物而非借口。
- **保留**：IC 为次要端点（不删）。
- **验收**：零网络合成因子矩阵 → P(上涨)/CI/衰减曲线可算且边界正确（`wilson_ci` k=0/k=n）；`doc_stats_check`/`doc_stats` 同步。

### D2 条件用法正式化（状态 × 指标 → P(上涨)）

- **复用**：现有 8 状态（上涨/下跌/高波动/低波动/底部共振≥60/<60/confirm≥1/=0）与 `conditional_fdr`/`joint_fdr` 机器（`efficacy_audit.json` 已算 160 格）；`registry` 登记状态定义。
- **新增**：
  - 条件端点从 IC 改为 **P(上涨)**：输出「状态 × 指标 → P(上涨) + CI + 基准偏离 + 联合 FDR」；
  - 状态定义进 registry（新 `StateSpec` 或复用 SeriesSpec），零网络可复现、可审计。
- **依据**：引擎最强证据全在条件层（高波动态两融拥挤/RSI 逆向、底部共振态 ERP 正向）；「肉眼有效」实为「条件有效」。
- **验收**：零网络合成数据复现条件 P(上涨) 表；与现有 `conditional_fdr` 逐格对齐。

### D3 合成/共振信号正式化

- **复用**：「底部共振」雏形（已是合成信号且条件显著）；`pooling.py`/`factor_utils` 的分位/z-score 原语。
- **新增**：通用**合成评分模块**——每指标先转年内分位/z-score，再投票/加权合成；合成信号走同一 P(上涨) 端点 + D4 验证 + D5 promotion。
- **多重性控制**：合成方式（选哪些指标、怎么加权）本身是隐性试验族 → 登记 `experiment_log`，用聚类数估计有效检验数（序贯检验注记已存在）。
- **依据**：单指标弱、组合有效；芦哲实盘用合成评分（资金维度占 30%）做月度择时，胜率 55–59%。
- **验收**：零网络合成多因子 → 合成 → P(上涨)；与单指标基线对比表。

### D4 分类验证框架（purged CV + 校准 + deflated 命中率）

- **复用**：现有 walk-forward（`verdict.decide` 的 `wf_pass`）、placebo（`placebo_ok`）、快照重放（`snapshot_ok`）、BH-FDR/family。
- **新增**：
  - **purged + embargoed** 滚动 CV：重叠标签下，删除训练集中标签窗口与测试窗重叠的样本，边界加 embargo（López de Prado）——当前 walk-forward 无显式 purging/embargo，这是新工作；
  - **校准**：Brier score + 可靠性图（P(上涨)=0.6 是否真 60% 上涨）；
  - **deflated 命中率**：按有效试验数折减命中率（呼应 Harvey–Liu–Zhu 与引擎 BH-FDR）；
  - **现实阈值显式化**：OOS 命中率 51–54% = 良好；in-sample >65% 先触发过拟合/泄漏排查。
- **验收**：零网络合成序列——泄漏验证 vs purged 验证的命中率差显著（证明泄漏可被检出）；校准指标边界正确。

### D5 预登记与 promotion（`directional_v1` family）

- **复用**：`lock.py`（预登记锁）、`family.py`（全局 FDR）、`verdict.decide`（五态）、`snapshot.py`/`replay.py`（可复现）。
- **新增**：独立 family `directional_v1`（**不并入 `efficacy_v1`**，W8b 规则），预登记条件 + 合成假设；用**未来新 OOS 样本**、显式 lock、全局 FDR。
- **promotion 门槛**（不放宽）：verified 需 P(上涨) 端点 q<α + |基准偏离|≥min_effect_pp + 控价同号 + walk-forward 通过 + placebo 通过 + 快照 + 全局 q + confirmatory。
- **验收**：`tests.research_integrity`（未锁 spec 拒绝、exploratory 不 verified）；`directional_v1` family 文件生成；`global_q` 存在。

## 5. 预期管理（避免重蹈「肉眼有效」）

| horizon / 形态 | 现实命中率 | 依据 |
|---|---|---|
| 1–5 日方向 | ~50–52%（噪声主导） | [散户 ML 批判](https://zenodo.org/records/21473704)（次日≈抛硬币）；López de Prado 51–54% |
| 10–20 日 | 52–55% | 同上 |
| 20–60 日 + 条件/合成 | **55–60% 即优秀** | 芦哲实盘 55.91%/59.14%（月度、合成） |
| 任何 in-sample >65% | 先怀疑过拟合/泄漏 | López de Prado；Welch–Goyal（预测器 30 年不稳定） |

**核心心态**：指标的正确产出不是「会涨/会跌」，而是「**在什么状态下 P(上涨) 偏离基准多少、置信区间多宽**」。引擎五态判定（`verdict.py`）已把「null ≠ 证明无效」编码进语言。

## 6. 验收矩阵（零网络，全部进 AGENTS.md 套件）

| 阶段 | 测试 | 断言 |
|---|---|---|
| D1 | `tests.research_directional`（新） | 合成矩阵 → P(上涨)/CI/衰减曲线可算；`wilson_ci` 边界；horizon 网格含 1/3/5/10 |
| D2 | `tests.research_directional`（扩） | 条件 P(上涨) 表复现；与 `conditional_fdr` 对齐；StateSpec 登记 |
| D3 | `tests.research_composite`（新） | 合成评分 → P(上涨)；单指标基线对比；experiment_log 登记 |
| D4 | `tests.research_cv`（新） | 泄漏 vs purged 命中率差显著；Brier/可靠性图边界；deflated 折减 |
| D5 | `tests.research_integrity`（扩） | `directional_v1` 未锁拒绝；exploratory 不 verified；`global_q` 存在 |

## 7. 依赖关系与落地顺序

```
D1（端点+horizon）──┬─→ D2（条件化）──┐
                    └─→ D3（合成）  ──┼─→ D5（预登记 family）
                      D4（验证框架）──┘
```

- D1 是地基（端点与 horizon 不对齐，其余无从谈起）；
- D2/D3 可并行（都依赖 D1 的 P(上涨) 端点）；
- D4 与 D2/D3 并行推进（验证框架独立）；
- D5 收尾（条件 + 合成假设齐备后预登记）。

## 8. 与现有资产的关系（复用 vs 新增）

| 能力 | 现状 | 本方案 |
|---|---|---|
| 五态判定 / 功效门禁 / Wilson CI / n_eff / block bootstrap | **已有**（`verdict.py`/`power.py`/`stats.py`） | 复用 |
| 8 状态条件检验 / 联合 FDR | **已有**（`efficacy_audit.json`） | D2 端点改 P(上涨) |
| 分档胜率 `q_win`/`q_ret60` | **已有**（常驻审计输出） | D1 提升为主端点 |
| 底部共振（合成雏形） | **已有** | D3 通用化 |
| 快照重放 / walk-forward / placebo / lock / family | **已有** | 复用 |
| horizon 1/3/5/10 | **缺** | D1 新增 |
| P(上涨) 主端点 + 基准偏离 | **缺**（现为 IC 主、胜率附） | D1 新增 |
| 校准（Brier/可靠性图） | **缺** | D4 新增 |
| purged/embargoed CV | **缺**（walk-forward 无显式 purging） | D4 新增 |
| 合成评分模块 | **缺**（仅底部共振雏形） | D3 新增 |
| `directional_v1` family | **缺** | D5 新增 |

## 9. 一页结论

- **需求没错，形态要改**：指标不是「单指标涨跌水晶球」，而是「状态过滤 + 合成评分 + 概率表达」。
- **方法不必推倒**：引擎机械件大半就位（五态/功效/CI/条件/胜率/快照/walk-forward），改造集中在「端点改 P(上涨) + horizon 对齐 + 条件/合成正式化 + 补分类验证」。
- **预期要校准**：20–60 日条件/合成命中率 55–60% 即优秀；1–5 日 ≈ 噪声；in-sample >65% 先怀疑过拟合。
- **0 verified 仍可接受**：promotion 门槛不放宽；条件 + 合成假设用未来 OOS 预登记确认。
