# 方向性 P(上涨) 研究结果（D1–D5 / directional_v1）

> 回答用户问题：**用这 20 个指标判断沪深300 未来 1/3/5/10/20/60 日涨跌，到底有没有用？**
> 本汇总把 D0→D5 整条研究弧的可证伪证据收敛为一个有效结论。
> 关联：[方向性 V2 设计](../design/RESEARCH_DIRECTIONAL_V2.md)、[因子正确性审计 D0](FACTOR_CORRECTNESS_AUDIT.md)、[研究清单](CHECKLIST.md)、[覆盖结果](COVERAGE_RESULTS.md)、[directional_v1 spec](../../specs/directional_v1.json)。

## 0. 结论摘要（有效结论）

**这些指标不是独立的方向预测器；在「条件化 / 合成」形态下能把 P(上涨) 点估计推入 0.64–0.79 的优秀区间，但经严格样本外验证后衰减到接近随机——至多是一个弱择时倾斜，不足以 promotion 为独立交易信号。`directional_v1` 预登记后 0 verified，这是设计明许可接受的结果。**

分 horizon 的诚实回答：

| horizon | 结论 | 依据 |
|---|---|---|
| **1–5 日** | **≈ 噪声**，不可靠 | 单因子尾部 edge 小且不显著；D1 全 horizon 0/120 存活 FDR |
| **10–20 日** | **弱信号**，条件形态有部分预测力，不足以独立使用 | D2 条件存活集中在 h=20/60；D4 OOS edge 衰减 |
| **60 日** | **最稳健 horizon**：估值（rp/erp）在高波动/底部共振态条件看涨、共振合成把 P(up) 推至 0.64–0.79 | D2 12/320 存活、D4 7/12 持续、D3 共振×高波动 P(up)=0.794 |

**稳健核心**（最值得未来 OOS 确认的信号）：估值因子 **rp / erp_attrib 做多**（高波动 / 底部共振≥60 态）+ **dgz 做空**（confirm=0 态）+ **共振合成**。其中估值簇在 D4 样本外最稳健。

**最终判定**：promotion 门槛不放宽（控价同号 + walk-forward + placebo + 快照 + 全局 q + confirmatory 八项全过才 verified）。当前 D1–D4 均为样本内 / exploratory，**0 verified**；`directional_v1` 已预登记，待**未来新 OOS 样本**确认。

## 1. 证据链（D0→D5，全部零网络、可复现、附 commit + 退出码）

| 阶段 | 内容 | 关键结果 | commit | 测试 |
|---|---|---|---|---|
| **D0** | 因子正确性审计 | 14/20 golden 验证；公式正确 ≠ 因子有效 | `e768d9b`/`9f3f18e`/`6121e03` | `tests.factor_formula_golden` |
| **D1** | 方向性扫描 + BH-FDR | **单因子 0/120 存活**（q_min=0.75）；最佳单因子 dgz h=60 edge +24.1pp（p=0.0117）仍不过 FDR | `cb9dc1f` | `tests.research_directional` |
| **D2** | 条件化 P(上涨) | **12/320 存活条件族 FDR**（q_min=0.0）、联合 11/440；**仅样本内** | `04fe216` | `tests.research_conditional` |
| **D4** | purged walk-forward + 校准 + deflated | OOS 命中 **0.565**、平均 edge +3.8pp、衰减 8.3pp、**deflated 0.503≈随机**、校准过自信（pred 0.669 vs actual 0.492）、**最后一折 2025-08→2026-09 转负 −5.9pp**、7/12 持续 | `f03d8b4` | `tests.research_cv` |
| **D3** | 合成 / 共振正式化 | 通用合成 **0/8** 存活（cluster_equal h=60 P(up)=0.643 edge +10.9pp q=0.174）、弱于单因子 dgz；共振×状态 **0/16**（高波动 h=60 P(up)=0.794 但 n=68 小样本） | `dff9478` | `tests.research_composite` |
| **D5** | directional_v1 预登记 + promotion | 独立 family + spec 锁定（confirmatory）+ global_q 存在（n_tests=320 q_min=0.0，12 格 q<0.05 = D2 存活数）；**0 verified 判定** | `71d3830` | `tests.research_integrity` §13 |

**核心张力**：D2 条件存活（q=0.0）与 D3 共振把 P(up) 点估计推高，但 D4 样本外 deflated≈0.5、D3 通用合成稀释状态条件信号（0/8）——**点估计优秀 ≠ 样本外可交易**。

## 2. 为什么「条件/合成有效、单因子无效」

- **单因子被多重检验淹没**：20 因子 × 6 horizon = 120 格，BH-FDR 后 0 存活（D1）。单因子尾部优势（dgz +24.1pp）在 120 格族系里不显著。
- **状态条件提取真信号**：信号是状态条件的——估值因子在高波动 / 底部共振态才看涨（D2）。条件化把 320 格压到 12 格存活，且存活格 edge 大（+21~+39pp）。
- **合成稀释状态条件**：通用合成（全样本平均）把状态条件信号稀释（D3 0/8）；只有「共振 × 状态」才保住高点估计（高波动 P(up)=0.794），但小样本损失功效。
- **样本外衰减**：D4 purged walk-forward 显示 OOS edge 衰减 8.3pp、deflated 0.503、最后一折转负——样本内 q=0.0 的「极强」信号在样本外回归现实。

## 3. 边界与 caveat（诚实披露）

1. **h=60 方向锚含样本内选择 caveat**：方向锚按全样本 h=60 IC 符号选定；短 horizon 更干净。
2. **D2 存活格 q=0.0 是样本内现象**：p_shift=0.0（强信号循环平移 p）所致；D4 OOS deflated≈0.5 才是样本外真面目。
3. **校准过自信**：预测 P(up) 0.669 vs 实际 0.492（D4）——点估计偏高，使用时须打折。
4. **最近一折转负**：2025-08→2026-09 OOS edge −5.9pp——信号近年衰减，须持续 OOS 监控。
5. **legacy 坏 PE 缓存** `data/mood_all_pe.csv` 不被读取（生产用 `data/mood_all_pe_lg.csv`）。
6. **共振×状态探针**（`runtime/d3_state_conditional.py`）是 gitignored runtime 产物，可复现但未提交。

## 4. 后续（非结论必需）

- **未来 OOS 确认**：`directional_v1` 已预登记 + 锁定，待新 OOS 样本（显式 lock + 全局 FDR）确认；这是设计明指的「未来新 OOS 样本」路径。
- **D0 可选跟进**：6 个供应商/代理因子的语义保真、7 张非矩阵卡片（审计 §6）。
- **治理项**（非本研究弧）：今晚 ~23:00 收敛后刷新 composite 基线快照 + research golden（4 个迁移 red 自愈）；`storage:high` 决策；odds_2026Q4 baseline-lock；W8b promotion。

## 5. 复现命令（零网络）

```
python -m tests.factor_formula_golden     # D0 因子正确性
python -m tests.research_directional      # D1 方向性扫描
python -m tests.research_conditional      # D2 条件化
python -m tests.research_cv               # D4 walk-forward
python -m tests.research_composite        # D3 合成/共振
python -m tests.research_integrity        # D5 预登记诚信（§13 directional_v1）
# 真实数据产物（写 data/research/directional/）：
python -m workbench.research.directional_run
python -m workbench.research.conditional_run
python -m workbench.research.cv_run
python -m workbench.research.composite_run
python -m workbench.research.directional_promote   # D5 audit + family global_q
```
