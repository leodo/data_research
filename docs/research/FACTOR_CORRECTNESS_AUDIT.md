# 因子正确性审计（D0 / FACTOR_CORRECTNESS_AUDIT）

> 回答一个前置问题：**因子计算对不对？** 若因子算错，下游一切验证（IC、方向扫描、合成）都失效。
> 本审计在相信 D1 方向性扫描结果之前，先对因子公式与数据源做一轮可证伪校验。
> 关联：[方向性 V2 设计](../design/RESEARCH_DIRECTIONAL_V2.md)、[golden 测试](../../tests/factor_formula_golden.py)、[研究清单](CHECKLIST.md)、[覆盖结果](COVERAGE_RESULTS.md)。

## 0. 结论摘要

- **20 个研究因子（`data/factor_matrix.csv` 主轨）中，14 个通过 golden-value 校验**：公式与规范定义 / 结构恒等式精确一致，或能被独立复算重现（多数 `max|diff| = 0` 或 `corr = 1.000000`）。
- **其余 6 个为供应商原样字段或代理指标**：公式风险低（简单比率 / 设计即代理），但「正确性」取决于供应商字段语义或代理保真度，无法在仓内独立复算——分级披露（§4）。
- **未发现最高风险自算日频因子的计算错误。** D1 方向性扫描（dgz h=60 尾部 +24.1pp 等）建立在已验证的公式之上。
- 校验载体：[`tests/factor_formula_golden.py`](../../tests/factor_formula_golden.py)（零网络、只读 `data/`、可复现、CI 安全），分三阶段提交：`e768d9b`（阶段1）、`9f3f18e`（阶段2）、`6121e03`（阶段3）。

**重要边界**：公式正确 ≠ 因子有效。本审计回答「算得对不对」；「有没有用」（IC / 尾部优势 / 方向命中率）是另一问——`efficacy_v1` 当前 0 个通过 FDR，方向性尾部优势为中等且 h=60 单元带 in-sample 选向 caveat（§5）。

## 1. 校验方法

按因子来源分三层，风险从高到低：

| 层 | 定义 | 校验手段 |
|---|---|---|
| **自算类** | 仓内公式从公开数据计算 | golden-value：解析金值 + 结构恒等式 + 独立复算 vs 生产值 |
| **取数类** | 供应商原样字段或简单比率 | 同步核对 + 值域 + 字段语义对照官方释义 |
| **代理类** | 用可得指数 / 基金代理目标量 | 保真度为设计属性，记录口径差异 |

golden 测试结构：
- **S1–S4 合成解析**（总跑，CI 安全）：规范定义的已知答案——RSI 全涨=100 / 全跌=0、EMA(常数)=常数、TRIN=(涨/跌)÷(涨额/跌额)、宽度族恒等式。
- **R1–R12 真实数据**（`data/` 存在才跑，缺失则优雅 SKIP，故 CI 无 `data/` 时仍绿）：生产卡片 / 中间 CSV 是否满足恒等式、能否被独立复算。

容差（均为「公式正确、残差属存储/插值/舍入」的判别界，公式错误会是 O(1) 量级）：
`TOL_EXACT=1e-3`（恒等式）、`TOL_TRIN=1e-2`（CSV 4 位小数舍入，极端宽度日小比值放大）、`TOL_BELOW_NET=2e-2`（早期 2 位小数 + 后期 ratio 与分量各自插值）、`TOL_RSI=1.0`、`TOL_RP=0.5pp`。

## 2. 逐因子校验结果

### 2.1 已通过 golden 校验（14 / 20）

| 因子 | 名称 | 精度 | 公式 / 口径 | 数据源 | D0 校验证据 | 风险 |
|---|---|---|---|---|---|---|
| `hs300_rsi` | 沪深300 RSI14 | 自算 | Wilder RSI(14)，alpha=1/14 | 新浪 sh000300 收盘 | 独立 Wilder 复算 vs 卡片：corr=1.000000，mean\|d\|=0.0003，max=0.109（n=5970，预热边界） | 低 |
| `rp` | A股风险溢价 | 精确 | 全A盈利收益率(100/PE) − 10年国债 | 乐咕 stock_market_pe_lg（月频）+ 东财 bond_zh_us | 复算 vs 卡片：max\|d\|=0.0000，corr=1.0（n=4204） | 低（月频 PE ffill 见 §3） |
| `erp_attrib` | ERP 股债归因 | 自算 | erp=100/PE−bond10（同 rp 底座）；illusion_gap=pct_rank(erp)−pct_rank(ep) | 同 rp | erp==rp 卡片精确（max\|d\|=0，n=4234）；illusion_gap corr=0.999999（残差属 CSV 4 位小数秩抖动） | 低 |
| `dgz` | 低估指数行业 | 近似 | 申万31行业各自 expanding(250) 分位 <30% 的个数 | akshare index_hist_sw（31 个一级行业指数收盘） | 独立复算 vs 卡片 **6016/6016 行精确**（max\|d\|=0，行业=31） | 低（价格分位代理估值，见 §3） |
| `qschsl` | 全市场换手率 | 精确 | (沪成交额+深成交额)÷(沪总市值+深总市值)×100% | 上交所每日成交概况 + 深交所每日证券概况（rebuild_turnover） | 卡片==turnover_rate 同步（n=2902）+ 值域 (0,15)% 占比>99% | 低 |
| `below_net` | 破净率 | 自算 | 破净个股数 ÷ 全A上市公司数 ×100% | akshare stock_a_below_net_asset_statistics | ratio==asset/total×100，max\|d\|=7.15e-03（容差 2e-2，精度+插值伪影） | 低 |
| `breadth_ma200` | 站上200日线占比 | 自算 | 收盘>自身MA200 个股数 ÷ 有效股票数 ×100% | 新浪全A列表 + 个股收盘 | pct==n_above/n_stocks×100 精确（max\|d\|<1e-3） | 低 |
| `nhnl` | 新高新低差 | 自算 | 创60日新高占比 − 创60日新低占比 | data/breadth_prices 5547 只未复权收盘 | nh_nl==new_high−new_low 精确；adv+dec≤100 | 低 |
| `adv_ratio` | 上涨家数占比 | 自算 | 收盘>前收个股占比（%） | 同上 | ad_diff==adv_ratio−dec_ratio 精确；ad_line 逐行增量==ad_diff | 低 |
| `arms` | 阿姆氏指标 TRIN | 自算 | (涨家/跌家) ÷ (涨额/跌额)；trin_vol 同构用成交量 | breadth_prices + crowding_amounts | ad_ratio==n_adv/n_dec 精确；trin/trin_vol 残差≤1e-2（4 位小数舍入） | 低（A股 TRIN 系统偏差，见 §3） |
| `mcclellan` | 麦克莱伦摆动 | 自算 | net_pct=(涨−跌)/有效数×100；mcc_osc=EMA19−EMA39；mcc_sum=cumsum | 逐股涨跌家数 | net_pct 精确；mcc_osc==EMA19−EMA39(net_pct) 精确；mcc_sum==cumsum 精确 | 低（19/39 vs 经典 19/41，见 §3） |
| `breadth_score` | 市场宽广度综合 | 自算 | 6 维（MA200/MA60 占比、NH-NL、adv_ratio、mom20_ratio、ma_bull）expanding(20) 分位等权均值（≥4 维） | mood_breadth.csv + mood_breadth_extra.csv | 6 维复算 vs 生产：max\|d\|=5e-5，corr=1.000000（n=2823） | 低 |
| `margin_growth` | 融资余额60日增速 | 取数 | (融资余额 / 60日前 − 1)×100% | akshare stock_margin_account_info | ==（margin_bal/shift(60)−1)×100 精确（max\|d\|=1.4e-14，n=3387） | 低 |
| `margin_index` | 两融担保比例·安全垫缺口 | 取数 | safety_gap=750日滚动中枢 − 当前平均维持担保比例 | 东财两融 + 新浪综指 | safety_gap==mid_750−maintenance_ratio 精确（max\|d\|=6e-14，n=3128） | 低 |

### 2.2 供应商原样字段 / 代理（6 / 20，分级披露）

| 因子 | 名称 | 层 | 口径 | 为何无法仓内独立复算 | 风险 |
|---|---|---|---|---|---|
| `etf300_ratio` | 头部300ETF占沪深300流通市值比 | 取数+自算 | 三只头部300ETF(510300/510310/510330) 份额×单位净值之和 ÷ 沪深300流通市值 | `mood_etf_ratio.csv` 仅存 ratio 单列；份额/净值/流通市值分量在上游快照（mood_etf_shares_raw.csv 等），逐日重建成本高 | 中（净值/份额时效） |
| `margin_turnover` | 两融交易额占A股成交额 | 取数 | 东财 RPTA_WEB_MARGIN_DAILYTRADE 的 TRADE_AMT_RATIO 原样字段 | 供应商直接给出比率，仓内无分子/分母独立复算 | 低（原样字段） |
| `margin_participation` | 两融账户参与率 | 取数 | 参与交易投资者数 ÷ 两融投资者总数 ×100（part_rate 原样字段） | 同上，供应商字段 | 低 |
| `magic` | 神奇指标 | 代理 | 沪深300价格指数 ÷ 中债综合财富指数 归一化比价 | 原站用沪深300**全收益** vs 偏债基金指数；此处用可公开指数代理，口径差不可在仓内消除 | 中（代理口径差） |
| `pgjj_zsy` | 正收益偏股基金占比 | 代理 | 上证基金指数(sh000011) 近1年收益率为正天数占比（252日滚动） | 原站用全市场偏股基金全样本；公开源无法精确复刻 | 中 |
| `zzpgnh` | 股基滚动年化收益 | 代理 | 上证基金指数相对 3 年前(732 交易日)的年化收益 | 原站用偏股型基金全样本，此处用基金指数代理 | 中 |

> 取数类的「正确性」= 供应商字段语义是否如释义（对照官方/原站公开释义）；代理类的「正确性」= 保真度，属设计属性而非公式错误。三者公式均简单（比率 / 滚动收益），无复杂计算可错。

## 3. 已记录的口径偏差（非错误）

1. **mcclellan EMA19/39 vs 经典 EMA19/41**：本仓 `build_arms.py` 用 MCC_FAST=19 / MCC_SLOW=39；经典 McClellan Oscillator 为 19/41。已记录偏差，非笔误。golden 测试 R5 按 19/39 复算精确一致。
2. **dgz 价格分位代理估值**：dgz 用申万行业**价格**的全历史 expanding 分位 <30% 计数「低估行业」，是估值的**近似代理**（proxy_flags=近似）。行业价格低分位 ≠ 基本面低估，但作为情绪/位置信号有效。
3. **rp / erp 月频 PE ffill 到日频**：全A平均市盈率是月频（乐咕），ffill 到日频参与计算。陈旧 PE 在月末跳变有风险；缓解=全历史重采 + 校验（`mood_all_pe_lg.csv`）。
4. **A股 TRIN 系统偏差**：`build_arms.py` 记录——A股涨跌停/流动性结构使 TRIN 在恐慌/亢奋日失真（与美股不同），解释其 IC 时需带此 caveat。
5. **legacy 坏 PE 缓存**：`data/mood_all_pe.csv`（创业板/科创板 PE 90.51 bug）为历史坏缓存，**不读**；生产用 `mood_all_pe_lg.csv`。golden R6/R11 用后者。
6. **below_net ratio 与分量独立插值**：`build_below_net.py` 中 ratio 走连续性审计插值、asset 走线性插值、total 走 ffill，三者日期处理不同 → 恒等式在插值日有 ≤0.02pp 残差（非公式错误）。golden R7 用 TOL_BELOW_NET=2e-2 覆盖。

## 4. 数据源检查与清洗层（回答「数据源是否做过检查清洗」）

因子公式正确只是一半；输入数据的质检由多层门禁承担（详见 [DATA_REPAIR_SPEC](../DATA_REPAIR_SPEC.md) 与 AGENTS.md 数据硬规则）：

- **范围校验**：`workbench.verify` REGISTRY 对每条序列做值域 / 类型检查。
- **连续性门禁**：`core.audit_daily_continuity` 对照官方交易日历审计日频序列，硬缺口判脏重采，插值必须登记审计 json（不得静默填值）。
- **修复工具链**：`workbench.repair` 隔离不删除 + 走同一套采集函数重采 + 门禁 diff 验收；禁止手写 / AI 生成数值填缓存。
- **复权与 PIT 契约**：`tests.adj_contract`（复权口径）、`tests.point_in_time`（时点可见性）、`build_factor_matrix.py` 的 `pit_check`（PIT 变换回放）与 `prod_track_sync`（生产轨同步）。
- **死源孤本保护**：`mood_qvix.csv` 等不可达源缓存禁删 / 禁隔离 / 合并只增不减。
- **值级 L3 抽样**：`verify --sample`（联网节流）留本地手动跑，**CI 不覆盖值级漂移**——这条边界按 AGENTS.md 显式披露，不误读为全保证。

## 5. 对下游（D1 方向性扫描）的影响

- D1 扫描（`data/research/directional/scan.{json,md,csv}`，as_of 2026-12-10）的显著结果——dgz h=60 尾部 P(up) +24.1pp（p_shift=0.012）、qschsl h=60 +14.5pp（p=0.033）、margin_participation h=60 +15.1pp（p=0.057）、h=1 nhnl/adv_ratio/mcclellan +4pp——**建立在 §2.1 已验证的公式之上**，不因计算错误而失效。
- **多重检验校正（BH-FDR，2026-12-11 加，commit `cb9dc1f`）**：对方向性扫描全部 120 格（20 因子 × 6 horizon）做 BH-FDR（`directional.apply_directional_fdr`，与常驻审计单因子族同一 `factor_utils.bh_fdr` 口径）→ **raw_sig=5、fdr_sig=0、q_min=0.75**（as_of 2026-12-11）。上述 raw 显著格（dgz/qschsl h=60、nhnl/adv_ratio/mcclellan h=1、adv_ratio h=5）**全部被消灭**，5 个 ≈ 全 null 期望（120×0.05=6）。**结论：单因子方向性信号经不起多重检验**——印证设计稿 §1.3「单因子 60 检验 FDR 全灭、信号在条件与组合里」。**这不动摇 §2.1 的公式正确性**（公式对 ≠ 因子有效，此处正是「有效」一问答否）；信号需到条件层（D2）与合成层（D3）寻找。`scan.md` 已含 FDR 汇总段与 q 列；`tests.research_directional` §9 覆盖 BH 正确性（known-answer + 全 null 期望）。
- **caveat 保留**：h=60 单元的方向锚（多/空）取自同一审计 h=60 IC 符号，带 in-sample 选向成分；更短 horizon 更干净。方向命中率 ≠ IC 强度（dgz ic60=−0.0275 弱 IC 但 h=60 尾部 +24.1pp，说明 IC 量级与方向命中是两问）。
- **期望管理**（不放宽）：1–5d ~50–52%、10–20d 52–55%、20–60d 条件/合成 55–60% 为优秀；in-sample >65% 应怀疑过拟合；`efficacy_v1` 0 个通过 FDR 是可接受基线，新族 `directional_v1` 不并入。

## 6. 未验证 / 待办（诚实披露）

- **6 个取数/代理因子**（§2.2）：etf300_ratio / margin_turnover / margin_participation 可做同步+值域核验但无独立复算源；magic / pgjj_zsy / zzpgnh 为代理，保真度需全样本基金数据才能量化——**未做**。
- **非矩阵卡片 7 个**：`fx_fe`、`pcr`、`a_pb`、`fund_position`、`m1m2`、`repurchase`、`holder_change` 不在 `factor_matrix.csv` 的 20 因子内（公式 / 来源已记录于卡片 source 字段）；若纳入研究需按 §1 方法补验——**未做**。
- **代理保真度量化**：magic/pgjj_zsy/zzpgnh 与真实目标量（全收益指数 / 全样本偏股基金）的相关性——需补数据源，**未做**。
- **值级 L3 抽样**：CI 不覆盖，本地手动跑，**周期性待办**。

## 7. 复现

```bash
# 全绿（exit 0，ALL PASS）；data/ 缺失时 R1-R12 优雅 SKIP，S1-S4 仍跑
python -m tests.factor_formula_golden
```

- 已登记：AGENTS.md 提交前必跑套件 + `.github/workflows/ci.yml` gate 循环。
- 提交：`e768d9b`（阶段1 RSI/宽度/arms/mcclellan/rp）、`9f3f18e`（阶段2 dgz/breadth_score/below_net/qschsl）、`6121e03`（阶段3 erp_attrib/margin）。
- 审计为**只读**：不改任何数据数值，符合 AGENTS.md 规则 3。
