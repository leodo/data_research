# V3/P8 发布滞后敏感性（IC 衰减表）

- **阶段**：RESEARCH_PLAN_V3.md §P8（Wave 1，最便宜阶段）
- **执行日**：2026-12-16；数据 as_of = 2026-12-15（factor_matrix.csv hs300 末日）
- **产物**：`data/research/lag_sensitivity/{decay.json,decay.md}`；本阶段文档；`data/research/lag_sensitivity/trial_entry.json`（id=T_V3_P8，Wave 3 合并进 trial_log）
- **代码**：`workbench/research/lag_sensitivity.py`（纯派生层，零网络，复用 panel/factor_utils 机器）
- **测试**：`tests/research_lag_sensitivity.py`（exit 0）

## 1. 预登记（跑批前锁死）

规格来源：RESEARCH_PLAN_V3.md §P8。实现层预登记决策（规格未锁死处，先声明后执行）：

1. **目标序列**：registry `SPECS` 中 `lag>0 或 publish_lag>0` 的全部序列，不挑选。实测 **20 条**（与 registry 注释「lag>0 的 20 条」及 pit_audit.json `n_declared_lag_gt0=20` 对账一致）。
2. **三轨定义**（同一对齐基线上的平移）：
   - **lag=0（现状口径）**：`panel.Panel.load(as_of=收盘末日)` + `align(hs300 收盘日历)` 的原样结果。publish_lag>0 的三条（bond10/shibor_3m/fund_position）在 `load_series` 内已按交易日历回退截断，即当前研究层实际使用口径。
   - **lag=声明值**：对齐后序列整体平移 `spec.lag` 个交易日（`signal.shift(k)`，as_of 日取 k 日前信号值）。对 publish_lag>0 的三条，这是「现状截断基线再平移 lag 日」= 相对原始数据累计 lag+publish_lag 日延迟——规格字面口径，如实披露。
   - **lag=声明值+1**：再多吃一天发布延迟的敏感性轨。
3. **IC 口径**：Spearman(signal_track[t], close[t+h]/close[t]−1)，`factor_utils.spearman`（min_n=30，与常驻审计/方向性扫描同口径）；未来收益定义与 `workbench/research/tests/ic.py::l1_parity` 一致（`hs.shift(-h)/hs - 1`）。
4. **衰减率** = (IC_lag0 − IC_lag声明) / IC_lag0；**近零分母阈值 |IC_lag0| < 0.02 → n/a 不做除法**（阈值为实现层自选，规格只说「近零时标 n/a」）。衰减率按 horizon 分别报告。
5. **标记规则**：任一 horizon（h=20 或 h=60）衰减率 > **0.30** → 「收盘口径高估」候选注记。负衰减（滞后后 |IC| 变大或反号增强）不标记，如实报告。
6. **族系**：纯描述层，无 BH、无显著性判定（规格锁死）。

## 2. 目标序列清单（20 条，与 registry 对账）

| key | 名称 | freq | lag | publish_lag | 来源文件 | 字段 |
|---|---|---|---|---|---|---|
| margin_bal | 两融余额 | D | 1 | 0 | mood_margin.csv | margin_bal |
| trade_amt_ratio | 两融交易额占比 | D | 1 | 0 | mood_margin.csv | trade_amt_ratio |
| part_rate | 两融账户参与率 | D | 1 | 0 | mood_margin.csv | part_rate |
| maintenance_ratio | 维持担保比例 | D | 1 | 0 | mood_margin.csv | maintenance_ratio |
| safety_gap | 两融安全垫缺口 | D | 1 | 0 | mood_margin.csv | safety_gap |
| divergence | 杠杆/价格背离 | D | 1 | 0 | mood_margin.csv | divergence |
| idx_chg20 | 指数 20 日变化 | D | 1 | 0 | mood_margin.csv | idx_chg20 |
| mnt_chg20 | 两融 20 日变化 | D | 1 | 0 | mood_margin.csv | mnt_chg20 |
| etf_ratio | 头部 300ETF 占比 | D | 1 | 0 | mood_etf_ratio.csv | ratio |
| etf_share_total | 宽基ETF份额合计 | D | 1 | 0 | etf_share_total.csv | total_yi |
| etf_share_index | 宽基ETF份额·沪深300组 | D | 1 | 0 | etf_share_index.csv | hs300 |
| fund_position | 基金股票仓位 | W | 5 | 5 | mood_fund_position.csv | position |
| holder_net12 | 股东净增持(滚动12月) | M | 45 | 0 | mood_holder_change.csv | net_amt_roll12 |
| repurchase12 | 回购实施额(滚动12月) | M | 45 | 0 | mood_repurchase.csv | done_amt_roll12 |
| bond10 | 10 年国债 | D | 1 | 1 | mood_bond10.csv | bond10 |
| aaa_spread | AAA5Y 信用利差 | D | 1 | 0 | mood_aaa_spread.csv | aaa_spread |
| term_spread | 期限利差 | D | 1 | 0 | mood_term_spread.csv | term_spread |
| shibor_3m | SHIBOR 3M | D | 1 | 1 | mood_shibor_3m.csv | shibor_3m |
| below_net_ratio | 破净率 | D | 1 | 0 | mood_below_net.csv | below_net_ratio |
| m1m2_gap | M1-M2 剪刀差 | M | 45 | 0 | mood_m1m2.csv | gap |

无缺失序列（20/20 加载成功，status 全 ok）。

## 3. 三轨 IC 与衰减表

完整逐格表见 [decay.md](../../data/research/lag_sensitivity/decay.md)（与 decay.json 同源生成）。关键数字：

### 3.1 衰减 >30% 候选（2 条，均为月频 lag=45）

| key | 名称 | lag | IC0 h20 | IC声明 h20 | 衰减 h20 | IC0 h60 | IC声明 h60 | 衰减 h60 |
|---|---|---|---|---|---|---|---|---|
| **m1m2_gap** | M1-M2 剪刀差 | 45 | +0.1860 | +0.0268 | **+85.6%** | +0.0923 | +0.0793 | +14.1% |
| **repurchase12** | 回购实施额(滚动12月) | 45 | −0.1199 | −0.0758 | **+36.8%** | −0.0993 | −0.1415 | −42.5% |

- **m1m2_gap**：h=20 轨 IC 从 +0.186 塌到 +0.027（衰减 85.6%）——收盘口径下的 M1-M2 剪刀差 20 日预测力几乎全部来自「信号比数据日早见 45 个交易日」的发布滞后红利；按真实发布时点对齐后信号趋近于零。这是本阶段最强发现：**该指标的收盘口径显著高估**。
- **repurchase12**：h=20 衰减 36.8%（−0.120→−0.076，同向减弱）；但 h=60 反向衰减 −42.5%（−0.099→−0.142，滞后后 |IC| 变大）。方向随 horizon 翻转，月频 lag=45 平移对该序列不是单调衰减——注记为候选但不过度解读。

### 3.2 其余序列要点

- **日频 lag=1 组（14 条）**：衰减普遍在 ±11% 内（margin_bal +0.9%/+1.3%、etf_ratio +0.0%/+0.2%、mnt_chg20 −10.7%/−0.1%、below_net_ratio +7.9%/+4.8%）。1 日发布滞后对这组序列的 IC 影响可忽略——「收盘口径高估」风险集中在月频长 lag 组。
- **fund_position（W，lag=5，publish_lag=5）**：h20 衰减 +16.4%、h60 +4.2%，未过线但为日频组最大；周频净值回归测算值（catalog 注记「非真实持仓」），滞后敏感性与其数据质量注记叠加，进候选观察不进标记名单。
- **holder_net12（M，lag=45）**：h20 负衰减 −26.5%（滞后后 IC 增强 0.161→0.204），h60 +18.8%。不标记；与 repurchase12 同属「按公告日归档」组，行为不一致说明 lag=45 统一平移对月频序列是粗口径。
- **n/a 衰减率（近零分母）**：safety_gap（h20/h60）、divergence（h20）、bond10（h60）、divergence h60 为 −8.2% 有值但 IC0=−0.052 未近零——如实报告，不参与标记。

## 4. 判定（一句话）

发布滞后敏感性整体温和：日频 lag=1 组衰减可忽略；**m1m2_gap 在 h=20 上衰减 85.6%、repurchase12 衰减 36.8%**，两条月频 lag=45 序列标「收盘口径高估」候选注记——m1m2_gap 的收盘口径 IC 基本是发布滞后红利，真实发布时点下趋近无效；repurchase12 方向随 horizon 翻转，候选不过度解读。

## 5. 诚实披露

- publish_lag>0 三条的 lag=声明轨是「现状截断基线再平移 lag 日」（累计 lag+publish_lag 延迟），与规格字面一致；若改为「原始序列平移 lag 日」口径，bond10/shibor_3m 的 lag=声明轨会与 lag=0 轨重合（截断已吃掉 1 日），衰减率退化为 0——当前口径更保守。
- 月频序列 lag=45 交易日 ≈ 2 个自然月的平移对「按公告日归档」序列是粗代理（公告日归档的真实滞后逐条不同，catalog 已注记）；holder_net12 与 repurchase12 的同组不同行为即为证据。
- 对齐用 freq 默认 ffill 上限（D:1/W:6/M:25），月频序列平移后尾部 25 日内的填充值参与 IC——与现状口径机器一致，不单独处理。
- 纯描述层无 BH：20 条 × 2 horizon 逐序列报告，无族系多重检验问题；但 m1m2_gap 的 85.6% 衰减是在全样本（2016-2026）上算的，holdout 侧（2024+）已被 D4 走查污染的风险同样适用。
- 零网络、可重复执行同 hash 结果；`python -m workbench.research.lag_sensitivity` 一次跑批落盘。