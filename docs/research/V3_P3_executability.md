# V3/P3 可执行性审计：终考预期折扣表（as_of 2026-12-16）

> 阶段文档，配套产物：[audit.json](../../data/research/executability/audit.json) /
> [audit.md](../../data/research/executability/audit.md) / [cells.csv](../../data/research/executability/cells.csv) /
> [trial_entry.json](../../data/research/executability/trial_entry.json)（id=T_V3_P3）。
> 实现：[workbench/research/executability_run.py](../../workbench/research/executability_run.py)；
> 测试：[tests/research_executability.py](../../tests/research_executability.py)（exit 0）。

## 0. 预登记节（跑批前锁定，不挑选）

- **对象**：[specs/directional_oos_v1.json](../../specs/directional_oos_v1.json) 四格
  （低波动|margin_participation h60 sign−1、高波动|rp h20 sign+1、高波动|erp_attrib h20 sign+1、
  上涨|qschsl h60 sign−1；状态口径逐字对照 `extra.cell_definitions`）+ D2 十二存活格
  （[conditional.json](../../data/research/directional/conditional.json) `q_cond<0.05` 程序化提取，
  见 [DIRECTIONAL_V1_RESULTS.md](../../docs/research/DIRECTIONAL_V1_RESULTS.md) §1-§5）。共登记 16 行。
- **重叠披露**：四个 spec 格全部同时是 D2 存活格（同 key×state×horizon×方向逐字唯一匹配，
  测试断言）——16 行清单 = 12 唯一格 + 4 双源重叠行，不隐藏重复。
- **机器**：复用 `conditional_directional_scan` / `signal_up_rate`（与 D2 同一套，不造第二套）；
  尾档 20%（与 D2 `tail_q=0.2` 一致）；`up_full` 在全量 close 上算再按状态掩码过滤（spec decision_rules 口径）。
- **成本口径**：10bp 往返 = 0.10pp（与 `workbench.research.cost_layer` BASELINE_BP 同口径，
  backlog §1 经济门槛一致）。
- **判据**：纯描述层，不设显著性门槛。开盘口径 |edge| 缩水 >50% → 标「终考功效预期下调」。
- **窗口**：factor_matrix 生产口径 2016-01-11 → 2026-12-15；状态掩码用 mood_data hs300_close
  长历史（2002 起）warmup（expanding min_periods=250），与 D2/audit_efficacy 同口径。

## 1. 16 格清单（程序化提取，非手抄；测试逐元组对账）

登记顺序：spec 四格在前，D2 存活十二格在后；「来源」列标双源重叠。

| # | 因子 | 状态 | h | 方向 | 名义edge(pp) | 来源 |
|---|---|---|---|---|---|---|
| 1 | margin_participation | 低波动(RV20分位<30) | 60 | 空 | +28.32 | 终考spec+D2 |
| 2 | rp | 高波动(RV20分位>=70) | 20 | 多 | +23.61 | 终考spec+D2 |
| 3 | erp_attrib | 高波动(RV20分位>=70) | 20 | 多 | +23.61 | 终考spec+D2 |
| 4 | qschsl | 上涨(60日动量>0) | 60 | 空 | +24.81 | 终考spec+D2 |
| 5 | rp | 底部共振>=60 | 60 | 多 | +39.22 | D2 |
| 6 | erp_attrib | 底部共振>=60 | 60 | 多 | +39.22 | D2 |
| 7 | dgz | confirm=0 | 60 | 空 | +30.76 | D2 |
| 8 | breadth_ma200 | 高波动(RV20分位>=70) | 60 | 多 | −28.53 | D2 |
| 9 | margin_participation | 上涨(60日动量>0) | 60 | 空 | +27.69 | D2 |
| 10 | qschsl | 底部共振<60 | 60 | 空 | +21.12 | D2 |
| 11 | margin_participation | 底部共振<60 | 60 | 空 | +21.36 | D2 |
| 12 | magic | 高波动(RV20分位>=70) | 20 | 空 | +21.76 | D2 |

注：清单实际 16 行（#1-#4 与 D2 存活格重叠，audit.json/cells.csv 逐行登记含 source 标签）；
上表按唯一格压缩展示。rp==erp_attrib 状态内同值（D0/D7 共线披露），#2/#3、#5/#6 数值相同非录入错误。

## 2. 终考预期折扣表（唯一格，按 |名义 edge| 降序）

| 因子 | 状态 | h | 名义edge(pp) | 扣10bp成本后(pp) | t+1进场口径(pp)* | 缩水(|edge|) | 标记 | 高风险日% | 涨跌停% | 流动性门槛% |
|---|---|---|---|---|---|---|---|---|---|---|
| rp | 底部共振>=60 | 60 | +39.22 | +39.12 | +39.76 | −1.4% | — | 7.4% | 0% | 0% |
| erp_attrib | 底部共振>=60 | 60 | +39.22 | +39.12 | +39.76 | −1.4% | — | 7.4% | 0% | 0% |
| dgz | confirm=0 | 60 | +30.76 | +30.66 | +28.75 | 6.5% | — | 9.7% | 0% | 0% |
| breadth_ma200 | 高波动(RV20分位>=70) | 60 | −28.53 | −28.63 | −24.12 | 15.5% | — | 20.6% | 0% | 0% |
| margin_participation | 低波动(RV20分位<30) | 60 | +28.32 | +28.22 | +27.84 | 1.7% | — | 3.8% | 0% | 1.0% |
| margin_participation | 上涨(60日动量>0) | 60 | +27.69 | +27.59 | +26.10 | 5.7% | — | 4.3% | 0% | 1.1% |
| qschsl | 上涨(60日动量>0) | 60 | +24.81 | +24.71 | +24.67 | 0.6% | — | 2.2% | 0% | 1.1% |
| rp | 高波动(RV20分位>=70) | 20 | +23.61 | +23.51 | +21.64 | 8.3% | — | 10.0% | 0% | 0% |
| erp_attrib | 高波动(RV20分位>=70) | 20 | +23.61 | +23.51 | +21.64 | 8.3% | — | 10.0% | 0% | 0% |
| magic | 高波动(RV20分位>=70) | 20 | +21.76 | +21.66 | +21.18 | 2.7% | — | 19.1% | 0% | 0% |
| margin_participation | 底部共振<60 | 60 | +21.36 | +21.26 | +20.84 | 2.4% | — | 4.9% | 0% | 0.7% |
| qschsl | 底部共振<60 | 60 | +21.12 | +21.02 | +21.08 | 0.2% | — | 2.4% | 0% | 0.7% |

\* t+1 进场口径 = t+1 收盘进场代理（无开盘价降级，见 §3）；缩水 = (|名义| − |t+1进场|)/|名义|，
负值 = 进场口径反而更强（rp/erp 底部共振格）。高风险日 = 信号日 |t+1 收盘对收盘 ret|≥2%（开盘跳空降级代理）。

**缩水 >50% 的格（终考功效预期下调）：0 个。** 全部 12 唯一格缩水区间 −1.4% ~ 15.5%。

## 3. 降级披露（显式，不编造）

1. **开盘口径**：`index_data.json` `indices.hs300.history` 仅 date+value、无开盘价
   （已 inspect 确认）→ 开盘进场口径降级为 **t+1 收盘进场**（前瞻窗整体后移 1 日：
   `close.shift(-(h+1))/close.shift(-1) − 1`，0/1 指标与 `directional.forward_up` 同构）。
   开盘进场特有的隔夜跳空分量不可观测，仅以 |t+1 收盘对收盘 ret|≥2% 高风险日代理披露。
   **含义**：真实开盘进场还要承担 t 收盘→t+1 开盘的跳空成本/风险，本表未计入；
   高风险日比例（2.2%~20.6%）是该分量的上界语境。
2. **流动性门槛**：`mood_data.json` 无全市场成交额历史 → 降级用 `factor_matrix`
   `qschsl__raw`（**全市场换手率**，生产口径，efficacy_audit 因子名确认）做门槛：
   信号日换手率 < 全样本中位 50% 的比例（实测 0~1.1%，换手率罕见跌破中位一半）。
   hs300 收盘水平代理并列入档（`close_level_proxy_ratio`，指数水平非成交额，预期退化为 ≈0，仅语境）。
3. **名义 edge 来源与漂移**：spec 四格无存储 edge（仅 min_effect_pp=5.0），名义 edge 取
   同格 D2 `conditional.json` 存储值（as_of **2026-12-11**）；当前矩阵 as_of **2026-12-15**，
   复算核对 max|Δ|=**0.21pp**（逐格 `edge_drift_pp` 入档）。spec sign 与审计方向锚
   （efficacy_audit h=60 IC 符号）4/4 一致；spec 状态口径与 D2 状态名归一化后逐字唯一匹配。
4. **涨跌停代理**：hs300 指数级 |日ret|≥9.8% 在信号窗内全格 0 次——如实报低比例不修饰；
   个股级涨跌停风险不在本指数口径审计范围。

## 4. 摘要与判定

- 名义 edge 范围：**−28.53 ~ +39.22 pp**；扣 10bp 成本后：**−28.63 ~ +39.12 pp**
  （成本仅削 0.10pp，对 20-40pp 量级格几乎无感——与 cost_layer「成本临界值才是信息量所在」结论一致）。
- t+1 收盘进场缩水：−1.4% ~ 15.5%（最大 breadth_ma200 高波动 h60 反向格；PRIMARY 低波动 margin
  仅 1.7%，qschsl 上涨格 0.6%）。**无格触发 50% 缩水标记。**
- **判定：终考功效预期无需下调。** 执行折扣层（成本+进场时点+流动性+涨跌停）对现有格几乎无损耗；
  终考的真实风险在样本外衰减与 regime 依赖（D4 deflated≈0.5、严格切分 0/12 存活、上涨态反转、
  B2 regime shift），不在可执行性层——这与 directional_oos_v1 预登记 note 的三线证据一致。
- 语境（不改判定）：高波动态格高风险日比例（10-21%）显著高于低波动/上涨态格（2-4%），
  与高波动 regime 的跳跃风险一致；流动性门槛在底部共振态略高（0.7-1.1%）。

## 5. 复现（零网络）

```
python -m workbench.research.executability_run   # 计算 + 落盘 data/research/executability/
python -m tests.research_executability           # exit 0（16 格对账/成本公式/掩码边界日/流动性门槛/内部一致性）
python -m tests.research_golden                  # exit 0（L1 parity 不受本阶段影响）
python -m tests.governance_gate                  # exit 0（新模块无采集/盖章义务）
```