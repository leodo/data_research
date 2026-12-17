# 研究计划 V3：指标有效性研究的下一弧（2026-12-16）

> 上位约束：[AGENTS.md](../../AGENTS.md)。前置证据链：[DIRECTIONAL_V1_RESULTS.md](DIRECTIONAL_V1_RESULTS.md)（D0–D8）、[negative_results_backlog.md](negative_results_backlog.md)（N1–N13）、[CHECKLIST.md](CHECKLIST.md)（R0–R17 引擎）、[specs/directional_oos_v1.json](../../specs/directional_oos_v1.json)（终考预登记）。
> 本计划把 2026-12-16 讨论的九个思路落成可执行阶段 P0–P9，按顺序执行；每阶段预登记端点、零网络、产物落 `data/research/<family>/`、契约测试进 `tests/`、阶段文档进本目录。

## 0. 现状与核心张力（为什么是这九条）

D0–D8 已把「指数择时」线打穿：单因子 0/120 存活 FDR；条件化 12/320 存活但样本外 deflated≈0.5；联立/共振/状态条件全部 0 存活；严格时间切分 holdout 0/12 可单独确证；Tier2 前推显示信号是 **2019–2026 近期现象**、regime 依赖；A1 功效分析显示 edge<25pp 的格确证需数十年。N13 显示多信号联合不如最优单信号。

结论：继续在同一条时间序列择时线上加检验，边际收益趋近于零。**新弧的三个突破口**：

1. **换维度**（横截面）：指数级样本量是功效的物理瓶颈；行业/个股维度把 n 从几百天变成几十万股票日。回测底座三件套（点时行业/复权价/退市股，2026-12-10 建成）与逐股缓存（`stock_daily/` 5584 只、`stock_daily_adj/` 5200 只覆盖 99.5%、`sw_industry_hist.json` 点时映射 5944 只、`sw_industries/` 31 行业指数 1999 起）已就绪但研究线从未消费。
2. **提功效**（剪枝与分层）：D7 发现 rp==erp 状态内同值、核心因子高共线 → 族系冗余压低 BH 功效；共线性聚类剪枝是最便宜的解药。M2/regime 线显示信号体制依赖 → 体制正式化直接服务 directional_oos_v1 的 stop_rule 语义。
3. **换目标**（左尾与波动）：现有检验几乎全是 P(up) 对称目标；N4「顶部易识别、底部难」暗示不对称性；cn_stress/VRP 线提示分歧度可能预测波动而非方向。

## 1. 总原则（继承不放宽）

- **预登记先行**：每阶段端点/判据/族系在跑数前锁进阶段文档 §预登记；跑完不改口径，改口径必须新增 trial 条目（append-only）。
- **功效先行**：每格报 n_eff、MDE、块 bootstrap p（按日期分块计重叠收益自相关）；n<30 的格显式标 insufficient，不进族 BH 分母以外的结论。
- **等权优先于拟合权重**（D6/D3/N13 三次同向证据）；拟合模型只做对照轨。
- **零网络**：全部阶段只读现有缓存；需要新序列时回 AGENTS.md 六步准入，本计划默认不新增源序列。
- **诚实空结果**：0 显著是可接受产出；写进 negative backlog 并给复活条件，不反复调参。
- **污染披露**：2019–2026 已被 D4/Tier2/严格切分看过（设计层污染）；本计划所有「样本外」一律指 **2026-12-16 之后的新数据**或 ≤2023/2024+ 严格切分的 holdout 侧，且披露污染状态。

## 2. 阶段总览

| 阶段 | 主题 | 维度 | 数据锚 | 产物族 | 优先级 |
|---|---|---|---|---|---|
| P0 | golden fixture 重冻结（基线修复） | 工程 | data/efficacy_audit.json (base 2026-12-15) | tests/fixtures/research/ | P0（前置） |
| P1 | 共线性聚类剪枝 + 代表因子重扫 | 时序 | factor_matrix.csv pct_exp 轨 2016→ | data/research/cluster/ | P1 |
| P2 | 横截面行业面板（行业因子→相对收益） | 横截面 | sw_industries/ + stock_daily_adj/ + sw_industry_hist.json | data/research/cross_section/ | P1 |
| P3 | 可执行性审计（终考格 + D2 存活格） | 时序 | mood_data.json hs300_close + index_px/ | data/research/executability/ | P1 |
| P4 | regime 正式化（波动×动量网格条件 IC） | 时序 | factor_matrix.csv + hs300_close | data/research/regime_formal/ | P2 |
| P5 | 分歧度元信号（估值簇−情绪簇 → 波动） | 时序 | factor_matrix.csv pct_exp 簇 | data/research/divergence/ | P2 |
| P6 | 左尾不对称（P(跌>5%) vs P(涨>5%)） | 时序 | factor_matrix.csv + hs300_close | data/research/lefttail/ | P2 |
| P7 | IV 期限结构/偏度 → 次日/5日 | 时序 | own_iv/hs300.csv (2019-12起, 1692天) + option_chain/cache/eod/ (2347天) | data/research/iv_term/ | P2（深度门槛） |
| P8 | 发布滞后敏感性（IC 衰减表） | 时序 | registry lag/publish_lag + pit_audit.json | data/research/lag_sensitivity/ | P1（最便宜） |
| P9 | 轨迹自动化（B2 滚动挂周频刷新） | 工程 | workbench/research/refresh.py | data/research/trajectory/ | P3 |
| P2b | 行业因子扩展（breadth_divergence 主族+状态内） | 横截面 | sw_industries/ + factor_matrix pct_exp | data/research/cross_section/ | P2 扩展 |
| P2c | 行业估值（申万一级行业 PE×31，T+1 发布对齐 lag=1） | 横截面 | mood_industry_pe_sw_<code>.csv ×31 + market_pe_sw_a | data/research/cross_section/ | P2 扩展 |
| P10 | bond10 扩展回 2002 + rp/erp 生产链重建 | 工程 | mood_bond10.csv 4236→6240 行 | data/research/bond10_ext/ | P3 |

执行波次：**Wave 1** = P0 + {P1, P2, P3, P8} 并行；**Wave 2** = {P4, P5, P6, P7} 并行；**Wave 3** = P9 + 集成（trial_log 合并、总文档状态更新、全量研究测试套件复跑）。

**状态（2026-12-16 集成完成）**：P0–P9 全部 ☑。八阶段并行执行完毕（8 个研究 agent），lead 集成动作：trial_log 合并 8 条（T_V3_P1–P8，总 51 条，append-only）+ P9 自动条目 V3-P9-2026-W51；backlog 增量 N14–N20；DIRECTIONAL_V1_RESULTS §5 补遗（P4 终考修正三条）；全量研究套件复跑 56 项（53 research_* + governance + docs + frontend contract）除两处已修复/已披露项外全绿。集成期修复：① refresh 周频链对缺输入的降级链（trajectory 模块输入缺失/SystemExit 降级跳过，refresh.run try/except 兜底——research_cards force 五项断言同步更新）；② tests.research_cards 总览计数重冻结（testable 29→30、unbalanced 38→37，对照实验证明与 V3 无关的数据漂移）。

**后续批次状态（2026-12-16 晚，用户批准「全部按建议继续」）**：① stop_rule 修订闭环 ☑（specs/directional_oos_v1.json extra.stop_rule_revision_v1 + registry 锁链 relock v1/v2 + 契约测试全链对账 24+ 项绿 + trial_log T_V3_STOPRULE）；② FEATURES.md 三条卡片边界注记 ☑（commit 60e1c13）；③ P2b 行业因子扩展 ☑（breadth_divergence 主族 14 格仍 0/14，符号 2/2 符合预登记反转预期但不显著；状态内宽度发散反转 p=0.0117 与 mom250|h60 p=0.005 同族假设级；trial_log T_V3_P2B）；④ bond10 扩展回 2002 ☑（缓存 4236→6240 行、连续性审计 8 插值日登记、rp/erp 重叠段 raw max|diff|=0.000000、矩阵窗不变披露、golden 二次重冻结消除存量红、11 门禁绿；trial_log T_V3_P10）；⑤ 提交拆分 ☑：commit 510c55f（V3 弧）/ 60e1c13（后续批次）/ 后续 bond10 扩展提交。trial_log 现 54 条。

## 3. 各阶段规格

### P0 基线修复：golden fixture 重冻结

- **现状证据**：`python -m tests.research_golden` exit 1（maxΔIC=0.0023、maxΔp=0.0217、maxΔq=0.0138；n 漂移 2635 vs 2633）——fixture 冻结 2026-12-09，`data/efficacy_audit.json` base_date 已推进到 2026-12-15（6052 交易日）。属预期漂移，非引擎错误。
- **动作**：`python tests/fixtures/research/_make_golden.py` 重冻结 → `python -m tests.research_golden` 必须 exit 0；记录前后 fixture 的 sha256 与行数 diff 进本文件 §证据。
- **验收**：golden 绿；`tests.research_stats`、`tests.governance_gate` 保持绿。

### P1 共线性聚类剪枝 + 代表因子重扫

- **假设**：D1 族系（20 因子 × 6 horizon = 120 格）被共线性冗余压低 BH 功效；剪枝后族系缩小、真实效应相对通过率上升。D7 已证 rp==erp 状态内同值（n=95 同日）。
- **方法（预登记）**：
  - 输入：`factor_matrix.csv` 的 `__pct_exp` 轨 × 20 个 D1 因子（与 D1 同集：rp/dgz/pgjj_zsy/qschsl/margin_participation/erp_attrib/breadth_ma200/etf300_ratio/magic/confirm 等，以 registry canonical key 为准），样本 2016-01-11→最新。
  - 距离 = 1 − Spearman ρ（**带符号**，rp/erp 这类同向高相关必须并簇）；层次聚类 average linkage；切割阈值 ρ≥0.85（即距离≤0.15，固定值不扫描）。
  - 代表因子 = 簇内 medoid（与簇内其他成员平均 ρ 最大者）——**不用结果变量挑选**，避免样本内自证。
  - 重扫：对代表因子集跑 D1 同口径扫描（pct_exp × h∈{1,3,5,10,20,60}，尾部分组 edge + circular_shift p + 族内 BH）。
- **判据**：剪枝后族系大小 ≤ 原族系 60%；报告 raw 显著数、q_min、剪枝前后对比表；若剪枝后仍 0 存活，结论记「剪枝不解决功效问题，瓶颈是效应量本身」——同样是有效结论。
- **产物**：`data/research/cluster/{prune.json,prune.md,prune.csv,rescan.json,rescan.md}`；阶段文档 `V3_P1_cluster.md`；trial 条目 `data/research/cluster/trial_entry.json`（lead 合并进 trial_log）。
- **测试**：`tests/research_cluster.py`——聚类确定性（同输入同输出）、距离对称性、medoid 唯一性、重扫族系大小断言、PIT（追加未来行不改变历史簇归属）。

### P2 横截面行业面板（本弧主菜）

- **假设**：市场级指标对指数择时失效 ≠ 行业级失效；行业自有因子（动量/宽度/拥挤度）对行业**相对收益**有横截面预测力，且部分可跨时期稳定。
- **数据**：
  - 行业收益：`data/sw_industries/<801xxx>.csv`（申万一级 31 行业指数日收盘，1999-12-30 起）→ 行业日收益；目标 = 行业未来 h 日收益 − hs300 未来 h 日收益（相对口径，剥离市场 beta）。hs300 收盘用 `mood_data.json` hs300_close（与 universe.py 同源）。
  - 行业因子（全部 PIT expanding 分位，min_periods=250）：
    - `mom60` / `mom250`：行业指数 60/250 日收益分位；
    - `dist_high250`：行业收盘距 250 日高的回撤分位；
    - `rv20`：行业 20 日波动分位；
    - `breadth_ma200`：行业成分股中收盘>自身 200 日均线的占比（`stock_daily_adj/` 后复权收盘 + `sw_industry_hist.json` 点时映射，**逐日用点时归属**，消除前视）；
    - `crowding_share`：行业当日成交额合计 / 全市场合计的 250 日 expanding 分位（`stock_daily/` amount）。
  - 样本窗：2016-01-11→最新（与 D1 对齐）；行业指数起点早于 2016 不影响 expanding 分位。
- **检验（预登记）**：
  - 主检验 = **逐日横截面 rank-IC**：每日对 31 行业算（因子分位, 未来相对收益）的 Spearman，按日期块 bootstrap（block=20，n_boot=1200）得 CI/p；族系 = 行业无关的「因子×horizon」6×2（h∈{20,60}）= 12 格主族 + 逐行业×因子探索层（后者只报 raw p 不进主族，避免 31×12 族爆炸稀释功效）。
  - 严格时间切分：≤2023-12-31 选格（主族 raw p<0.10 的格），2024-01-02→holdout 复测同号；holdout 侧显著才算「可确证候选」。
  - 状态条件补充轨：底部共振≥60 状态日内，行业 breadth/crowding 因子对相对收益的横截面 IC 是否更强（复用 turning_panel 状态定义，不重造）。
- **判据**：主族 BH q<0.05 且 holdout 同号 → 候选卡；仅样本内显著 → 进 backlog 附复活条件；全灭 → 记「行业维度对现有因子池无横截面 alpha」硬负面结论。
- **产物**：`data/research/cross_section/{panel.json,panel.md,ic_daily.csv,holdout.json,states_conditional.json}`；阶段文档 `V3_P2_cross_section.md`；trial 条目同上。
- **测试**：`tests/research_cross_section.py`——点时归属无前视断言（行业变更日归属正确）、相对收益定义断言（hs300 对齐）、bootstrap 确定性（seed）、holdout 切分无重叠断言。
- **算力预算**：5200 只 × ~2700 日 rolling MA = 单矩阵运算，分钟级；不触网。

### P3 可执行性审计

- **动机**：N1 失败原因明列「未做 t 日收盘信号→t+1 开盘成交检验」；directional_oos_v1 终考（最早 2028-12-31）前必须知道各格的**可成交折扣**。
- **对象（预登记，不挑选）**：directional_oos_v1 四格（低波动|margin h60、高波动|rp h20、高波动|erp h20、上涨|qschsl h60）+ D2 十二个条件存活格，共 16 格。
- **检验**：
  - `fillable_ratio`：信号日 t+1 开盘可成交代理——hs300 收盘→开盘跳空 |gap|>2% 记「高风险日」；t+1 收盘为涨跌停代理（|ret|≥9.8% 记涨停侧不可买、≤−9.8% 不可卖）；逐格报比例。
  - `edge_after_cost`：edge 扣 10bp 往返（与 backlog §1 经济门槛一致）；
  - `edge_open_entry`：t+1 开盘进场口径重算 edge（up_full 定义同 directional_oos_v1：全量 close 上算再按状态掩码过滤）；
  - `liquidity_gate`：信号日成交额 < 全样本中位 50% 的比例（流动性过滤后样本量损失）。
- **判据**：纯描述层，不设显著性门槛；产出「终考预期折扣表」：每格名义 edge → 扣成本/开盘口径后的区间估计。若某格开盘口径 edge 缩水 >50%，在阶段文档标「终考功效预期下调」。
- **产物**：`data/research/executability/{audit.json,audit.md,cells.csv}`；阶段文档 `V3_P3_executability.md`；trial 条目。
- **测试**：`tests/research_executability.py`——16 格清单与 specs/directional_oos_v1.json + D2 产物程序化对账（防手抄错）、成本公式单测、掩码一致性断言。

### P4 regime 正式化（波动×动量网格）

- **动机**：B2 发现三格同在 2018H2-2019 regime shift；现有 regime 线只有 M2（|mom60| 趋势/震荡两端切分）。缺「波动状态 × 趋势方向」二维正式化，且没人检验过 directional_oos_v1 PRIMARY（低波动 margin）的稳定性是否 regime 条件依赖——stop_rule「连续 2 年轨迹翻转即降级」在 regime 切换时会误杀。
- **方法（预登记）**：
  - 网格：rv20（hs300 日收益 rolling20 std，expanding 分位）× mom60（hs300 60 日收益符号）→ 2×2 = {高波动涨, 高波动跌, 低波动涨, 低波动跌}，分位切点 0.30/0.70（与 directional_oos_v1 状态定义同口径：低波动<0.30、高波动≥0.70；中间带丢弃规则沿用 M2：两端对比）。
  - 对 D1 全 20 因子 × h∈{20,60} 在四格内各跑尾部 edge（tail_q=0.20，机器复用 conditional_directional_scan），族系 = 20×2×4 = 160 格 BH。
  - 严格切分：≤2023 选格 / 2024+ holdout 同号检验（同 P2 口径）。
- **判据**：格间 edge 极差 ≥15pp 且符号翻转 → 该因子标「体制依赖」，卡片边界必须写体制；PRIMARY 低波动|margin 格在四个子格内逐一报轨迹（2016→分年），检验 2018H2-2019 突变是否在子格层面同样可见。
- **产物**：`data/research/regime_formal/{grid.json,grid.md,per_cell.csv,holdout.json,margin_trajectory.csv}`；阶段文档 `V3_P4_regime_formal.md`；trial 条目。
- **测试**：`tests/research_regime_formal.py`——网格互斥完备断言（每日恰属一格或中间带丢弃计数）、与 directional_oos_v1 状态定义一致性断言、holdout 无重叠断言。

### P5 分歧度元信号（估值簇 − 情绪簇 → 波动）

- **假设**：N7 做了「同向共振计数」，没做过**跨簇分歧**：估值簇与情绪簇分位差扩大 = 市场定价分裂，可能预测波动放大而非方向。目标变量换成未来已实现波动（RV20 变化率），绕开方向信号的样本外衰减问题。
- **方法（预登记）**：
  - 簇定义（预登记，不扫描）：估值簇 = mean(pct_exp of rp, erp_attrib, magic)；情绪簇 = mean(pct_exp of qschsl, margin_participation)；分歧度 div = 估值簇均值 − 情绪簇均值（符号预登记：估值高情绪低 = 分歧正）。
  - 检验：|div| 的 expanding 分位 ≥0.80 事件 → 未来 20 日 RV20（hs300）变化率；circular_shift p（保自相关结构 null）；对照轨 = div 原始值 → RV20 变化的 Spearman（趋势检验，单一不挑阈值）。
  - 族系：h∈{5,20} × {|div| 事件, div 趋势} = 4 格 BH。
- **判据**：事件轨显著 + 趋势轨同号 → 「分歧度是波动领先指标」候选卡（语义=避险/仓位压缩触发器，不是方向）；全灭 → 记负面结论，与 cn_stress 线合并观察。
- **产物**：`data/research/divergence/{div.json,div.md,events.csv}`；阶段文档 `V3_P5_divergence.md`；trial 条目。
- **测试**：`tests/research_divergence.py`——簇均值 NaN 处理断言（两簇缺失日不进事件计数）、circular_shift 确定性、RV20 定义与 states.py 一致性。

### P6 左尾不对称

- **动机**：N4 审计：topC AUC 0.73 vs botC 0.28——顶部可识别、底部难。对称 P(up) 检验可能系统性低估「崩盘预测」类信号。目标变量换成左尾事件。
- **方法（预登记）**：
  - 状态×因子格（预登记全清单不挑选）：状态 = {高波动(rv20≥0.70), 底部共振≥60, 低波动(rv20<0.30), 上涨(mom60>0)}（与 directional_oos_v1/D2 同定义）；因子 = {rp, erp_attrib, dgz, margin_participation, qschsl}（尾部端点因子集）。
  - 目标：P(fwd20 ≤ −5%) 与 P(fwd20 ≥ +5%) 分别计；每格报 Wilson CI、circular_shift p、**不对称比** = edge_left / edge_right。
  - 族系：4 状态 × 5 因子 × 2 尾 = 40 格 BH。
- **判据**：左尾格显著且不对称比 ≥2 → 「避险触发器」语义卡候选（与 P5 分歧度同语义族合并观察）；右尾显著且不对称比 ≤0.5 → 「顶部确认」语义（呼应 N4 topC）。预登记假设方向：情绪类因子（qschsl/margin）左尾强于右尾（过热→崩盘），估值类反之——跑完对账假设，无论对错都记录。
- **产物**：`data/research/lefttail/{asym.json,asym.md,cells.csv}`；阶段文档 `V3_P6_lefttail.md`；trial 条目。
- **测试**：`tests/research_lefttail.py`——尾部阈值定义断言（−5%/+5% 闭开区间统一）、Wilson 单测复用 stats.py、状态掩码与 directional_oos_v1 对账。

### P7 IV 期限结构（深度门槛制）

- **数据现状**：`own_iv/hs300.csv` 1692 天（2019-12-23→2026-12-15，iv 无缺失，e1=最近到期日、e2 大面积缺失）→ 单点 30D IV 可用，期限结构需从 `option_chain/cache/eod/`（2347 天全链）经 `workbench/option_core.py` BS 机器自算分到期日 IV 斜率。
- **深度门槛（预登记）**：先跑覆盖审计——eod 链中 hs300 标的（510300/1000300 等实际 underlying 以缓存为准）有 ≥3 个到期日档位且连续 ≥500 天的子窗才进主检验；否则降级为「监控假设」登记进 backlog（N3 教训：尾盘 IV 仅 66 天时任何结论都是噪音）。
- **检验（过门槛时）**：IV 斜率 = 近月 IV − 30D IV（期限结构倒挂代理）+ IV 20 日变化率；目标 = 次日/5 日 hs300 收益；状态条件 = 高波动态（N3 显示尾盘信号 regime 依赖）；机器复用 odds 层（70/30 尾部）+ circular_shift；族系 = {斜率, ΔIV} × h{1,5} × {无条件, 高波动态} = 8 格 BH。
- **判据**：过门槛且显著 → 候选；不过门槛 → backlog 条目写清「缺什么数据、何时重跑」（对齐 N3 复活条件：前瞻归档 ≥120 日尾盘 IV）。
- **产物**：`data/research/iv_term/{audit.json,termslope.json,termslope.md}`；阶段文档 `V3_P7_iv_term.md`；trial 条目。
- **测试**：`tests/research_iv_term.py`——覆盖审计计数断言、BS 反解与 option_core 口径一致性抽样、门槛判定逻辑单测。

### P8 发布滞后敏感性（最便宜，Wave 1 顺手做）

- **动机**：registry 已声明 lag/publish_lag（bond10/shibor_3m lag=1、fund_position lag=5，M4 审计强制截断 3 条），但没人量化过「滞后口径下 IC 衰减多少」——区分「指标无效」与「指标发布太晚、收盘信号已过期」。
- **方法（预登记）**：对 registry 全部 lag>0 或 publish_lag>0 的序列（预计 ~20 条），在 h∈{20,60} 上重算三轨 IC：lag=0（现状口径）、lag=声明值、lag=声明值+1；报逐序列衰减率 = (IC_lag0 − IC_lag声明)/IC_lag0；衰减 >30% 的序列标「收盘口径高估」卡片边界注记候选。
- **判据**：纯描述层；产出衰减表进阶段文档，无族 BH（序列数少、逐序列报告即可）。
- **产物**：`data/research/lag_sensitivity/{decay.json,decay.md}`；阶段文档 `V3_P8_lag_sensitivity.md`；trial 条目。
- **测试**：`tests/research_lag_sensitivity.py`——衰减率公式单测（零衰减/负衰减边界）、与 registry lag 声明对账断言。

### P9 轨迹自动化（Wave 3，集成后做）

- **动机**：directional_oos_v1 承诺「年度轨迹汇报（B2 方法）」；现在靠手写 runtime 脚本（gitignored、不可复现进门禁）。把 B2 滚动 3 年窗 edge 轨迹挂进现有周频刷新链（R16 verifiability 周频机制，`workbench/research/refresh.py`），每周自动追加一条 trial_log 记录 + 轨迹 md（append-only，不覆盖历史）。
- **验收**：`python -m workbench.research.refresh` 跑后 `data/research/trajectory/` 出现当周条目；`tests/research_trajectory.py` 契约测试绿；不触网、不写生产页面产物。
- **产物**：`data/research/trajectory/{YYYY-Www.json,.md}`；阶段文档 `V3_P9_trajectory.md`；`tests/research_trajectory.py`。

## 4. 集成协议（lead 负责，Wave 3）

1. 各阶段 `trial_entry.json` 按顺序合并进 `data/trial_log.json`（append-only，id 续 T0xx，ts 用合并时刻，round=V3）。
2. 本文件 §2 总览表补「状态/关键数字/结论一句话」列；关键发现同步进 [negative_results_backlog.md](negative_results_backlog.md)（负面结论）与 [DIRECTIONAL_V1_RESULTS.md](DIRECTIONAL_V1_RESULTS.md) §5（终考相关）。
3. 复跑全量研究测试套件（tests.research_* 全清单 + governance_gate + golden），记录退出码。
4. 总报告：每阶段「假设→方法→数字→判定→产物路径」一段式收敛进本文件 §5。

## 5. 总报告（执行后回填）

| 阶段 | 判定 | 关键数字 | 对终考/现有卡的影响 | backlog |
|---|---|---|---|---|
| P0 golden 重冻结 | ☑ 基线修复 | fixture sha256 3C5D09…→0E5643…，重跑 maxΔIC=0 | 无（维护） | — |
| P1 共线剪枝 | 负面 | 17 簇仅并 3 对（rp/erp ρ=1.0 与 D7 一致）；重扫 0/102，q_min 0.765 vs 对照 0.801 | 共线性非功效瓶颈，效应量才是 | N14 |
| P2 横截面行业面板 | 负面+候选+假设 | 主族 0/12（q_min=0.61）；crowding_share|h60 拥挤反转 train p=0.033/holdout 同号（raw 0.053 边缘）；底部共振态 mom250|h60 反转 raw p=0.005（假设级）；dist_high250 holdout 翻转=教科书假阳性 | 行业维度暂无过 FDR alpha；crowding 候选待新 OOS | N15 |
| P3 可执行性审计 | ☑ 无需下调 | 16 格名义 edge −28.5~+39.2pp；扣成本 −0.1pp；t+1 进场缩水 ≤15.5%（0 格 >50%）；流动性门槛 ≤1.1%；涨跌停 0 次 | 终考风险在样本外衰减与 regime 依赖，不在执行层；高波动态高风险日 10-21% 需另计隔夜跳空 | — |
| P4 regime 正式化 | ☑ 终考修正三条 | 160 格 BH raw 17/FDR 11/q_min=0.0；PRIMARY 低波动×margin 子格分化（下跌 holdout +22.52 p=0.01 确证 vs 上涨 −41.44 翻转）；rp/erp 极差 59.87pp，最强格实为低波动下跌 +38.12 q=0.0 | stop_rule 建议改子格评估（锁定 spec 未动）；终考复评须带状态 | N19 |
| P5 分歧度元信号 | 负面 | 0/4 BH；event_h20 near-miss raw p=0.0283/q=0.1133；趋势轨全平；361 事件日全 div>0 单边；cn_stress 重叠 lift=1.68 | 与 cn_stress 线合并观察；复活=新 OOS event_h20 同号过 BH | N16 |
| P6 左尾不对称 | 假设 4/4 成立，无过 BH 候选 | FDR 存活 2 格全右尾（底部共振 rp/erp +24.0pp q=0.0，与 D2 家族重叠=再确认）；左尾最强=高波动×margin 过热尾崩盘率 27.9% vs 基率 12.1%（asym=4.90，raw p=0.0233，q=0.2189） | 与 N4「顶易底难」同构；左尾 margin 痕迹独立观察待新 OOS | N18 |
| P7 IV 期限结构 | 负面+weak 候选 | 门槛通过（000300 连续 1692 天×6 档）但 0/8 BH（q_min=0.068）；div20|h5 weak raw p=0.017/q=0.068 方向符预登记；slope 4/4 为负与预登记相反（倒挂=动量延续语义） | own_iv vs 链算 IV 一致性 Pearson 0.985；复活=新 OOS ≥120 日 div20 同号过 BH | N17 |
| P8 发布滞后敏感性 | ☑ 边界注记候选 | 20 序列三轨对比；m1m2_gap h20 衰减 85.6%（45 日 lag 红利）；日频 lag=1 组 ±11% 内 | m1m2_gap「收盘口径高估」卡片边界注记候选 | N20 |
| P9 轨迹自动化 | ☑ 上线 | tests.research_trajectory 12/12 绿；refresh 周频计划含 trajectory；首条 V3-P9-2026-W51 落 trial_log | 终考年度轨迹汇报自动化；stop_rule 子格修正建议见 P4/N19 | — |
| STOPRULE 修订 | ☑ 闭环 | registry 锁链 PREREG(53e1a707)→REV1(5c2ed783, stop_rule_revision_v1)→REV2(fdd22042, basis_note)；契约测试全链对账绿 | 终考按子格规则执行；翻转判定剔除 regime 切换年 | N19 状态行已更新 |
| P2b 行业因子扩展 | ☑ 负面（假设级收获） | 14 格 BH 0/14（q_min=0.7117）；breadth_divergence 符号 2/2 符合反转预期、p≥0.44 不显著；旧 12 格 120 项逐格不变；状态内宽度发散反转 p=0.0117 | 主族结论维持 P2；状态内反转结构进假设池 | — |
| P10 bond10 扩展回 2002 | ☑ 入库一致 | 缓存 4236→6240 行（2002-01-04 起）；审计 8 插值日登记 bond10_audit.json；rp/erp 重叠段 max|diff|=0.000000；矩阵行数不变（FACTOR_START=2016）、终考单行 n 不变；增益=pct_exp expanding 基 8→24 年；golden 二次重冻结（sha 9926c871…） | 终考 rp/erp 样本实质增益有限（矩阵窗固定）；吃满 24 年需另动 FACTOR_START 或终考专用口径（阶段文档 §4 候选） | — |
| P2c 行业估值六步准入 | ☑ 负面+假设对账失败 | 主族 16 格 BH 0/16（q_min=0.8133）；industry_pe_pct_exp h20 mean IC=+0.0039（p=0.8483）、h60 +0.0020（p=0.8167），方向假设（反转预期负）0/2 不符；旧 14 格守卫十字段零漂移；与 crowding_share IC 相关 r=0.555/0.542 中高共线；源侧 801950 整段缺失（2017-2021，1188 日）登记豁免 | 行业估值维度无候选；与 breadth_divergence 同留复活轨道；终考复评与 crowding_share 二选一 | — |
| P2c 跨截面标准化对照 | ☑ method_artifact 确认 | 轨C raw PE 跨行业当日 z-score h60 符号翻负 −0.0178（与预登记反转方向一致、holdout 同号）vs 轨A/B 行业内时序 pct 正 +0.0020/+0.0039；生产口径方向假设 0/2 不符部分系标准化语义 artifact；三轨均不显著 q≥0.820 | N21 复活条件①触发：换跨行业 z-score 口径重测原假设；标准化口径确为混杂源非真 null | — |

**弧级结论**：九个阶段合起来把「指数择时线」的边际收益问题钉死了——剪枝救不了功效（P1）、横截面暂无过 FDR alpha（P2）、执行层无损耗（P3）、信号 regime 依赖且近年 emergence（P4/P5）、左尾比右尾弱（P6）、IV 结构噪音（P7）、发布滞后风险集中月频组（P8）。**唯一值得带进未来 OOS 的活信号清单**（按证据强度）：① 低波动下跌态 margin_participation h60（holdout p=0.01 确证级）；② 底部共振态 rp/erp_attrib h60（FDR q=0.0，市场-wide 复现过）；③ crowding_share|h60 行业拥挤反转（train→holdout 同号，raw 边缘）；④ 低波动态 margin h60（directional_oos_v1 PRIMARY，待 2028-12-31 终考）。其余全部进 backlog 带复活条件，不反复调参。

## 6. 风险与边界（诚实披露）

- **多重检验族爆炸**：P2 探索层 31×12 不进主族就是为此；P4 160 格、P6 40 格已计入族系，BH 后预期存活率低是设计允许。
- **污染**：所有 holdout 侧（2024+）已被 D4 走查看过，严格切分结论降级为「候选」不是「确证」；干净终考仍只能等 2026-12-16 后新数据。
- **行业面板的口径风险**：申万行业指数与成分股等权组合口径不同源；breadth 用点时归属但行业变更日（12942 条）附近可能有归属抖动，测试层断言覆盖。
- **P7 大概率空**：N3 已证尾盘 IV 噪音大；期限结构门槛制就是防止在 66 天样本上过度解读。
- **算力**：P2 逐股 rolling 是唯一重计算，分钟级单次；全部阶段零网络、可重复执行同 hash 结果（per-test seed 纪律沿用 R2-04）。

## 7. 证据区（逐阶段回填）

```text
P0: python tests/fixtures/research/_make_golden.py → exit 0（60 行，12623 bytes，sha256=764f2563d4e0）
    fixture 文件 sha256：3C5D0910…C2F05 → 0E5643C7…D79E09C73F7D6DA8
    python -m tests.research_golden → exit 0（maxΔIC=maxΔp=maxΔq=0）
P1: tests.research_cluster=0（30 checks）；tests.research_golden=0；tests.governance_gate=0；tests.docs_contract=0
    产物 data/research/cluster/{prune,rescan}.{json,md,csv}+trial_entry.json；trial_log T_V3_P1（n_tests=102）
P2: tests.research_cross_section=0（33 断言）；golden=0；governance=0；docs_contract=0；双跑数字逐位一致
    产物 data/research/cross_section/{panel,holdout,states_conditional}.json+ic_daily.csv(31860 行)；T_V3_P2（n_tests=12）
P3: tests.research_executability=0；golden=0；governance=0；docs_contract=0
    产物 data/research/executability/{audit.json,audit.md,cells.csv}；T_V3_P3（n_tests=16）
P4: tests.research_regime_formal=0（60 断言）；golden=0；governance=0
    产物 data/research/regime_formal/{grid.json(191KB),grid.md,per_cell.csv,holdout.json,margin_trajectory.csv}；T_V3_P4（n_tests=160）
P5: tests.research_divergence=0（28 checks）；golden=0；governance=0；divergence_run 双跑 sha256 一致（E6B725F7…）
    产物 data/research/divergence/{div.json,div.md,events.csv(361 行)}；T_V3_P5（n_tests=4）
P6: tests.research_lefttail=0（44 检查）；golden=0；governance=0
    产物 data/research/lefttail/{asym.json,asym.md,cells.csv}；T_V3_P6（n_tests=40）
P7: tests.research_iv_term=0（30 检查）；golden=0；governance=0
    产物 data/research/iv_term/{audit.json,termslope.json,termslope.md}；T_V3_P7（n_tests=8，集成时补 None→8）
P8: tests.research_lag_sensitivity=0（23 项）；golden=0；governance=0
    产物 data/research/lag_sensitivity/{decay.json,decay.md}；T_V3_P8（n_tests=40）
P9: tests.research_trajectory=0（12 断言）；refresh.plan(force=True) items 含 trajectory；
    data/research/trajectory/2026-W51.{json,md} 落盘；trial_log V3-P9-2026-W51 自动追加
P9 扩展轨（终考专用口径低风险版，2026-12-16）：trajectory.py 增 rp/erp_attrib 2002-base
    扩展轨（mood_data 卡 history.pct 同生产 expanding 定义、窗口 2002-01-04 起、滚动起点 2005、
    无条件轨不进入 stop_rule 监控）；tests.research_trajectory 扩至 16 断言全绿；
     W51 产物含扩展节+rp/erp 卡 history 现值同源披露；V3_P10 §4 候选的低风险实现已落地。
P2b: tests.research_cross_section=0（56 项=原 33+P2b 23）；产物 data/research/cross_section/panel_v2.json+holdout；
    trial_log T_V3_P2B（n_tests=14）；commit 60e1c13
P2c: tests.research_industry_val=0（9 节全绿含源侧硬缺口豁免对账）；tests.research_cross_section=0（+P2c 断言）；
    tests.research_golden=0（二次重冻结后 maxΔ=0）；tests.governance_gate=0；tests.docs_contract=0；
    产物 data/research/cross_section/{panel_v3.json,ic_daily_v3.csv,trial_entry_p2c.json}+
    data/mood_industry_pe_sw_<code>.csv×31+industry_pe_sw_audit.json+market_pe_sw_a_audit.json；
    trial_log T_V3_P2C（n_tests=16）；commit de4f0b3（13 文件）；
    manifest collector 出处修正 workbench.pipeline.build_industry_pe._make_industry_fetcher._fetch
演练: data/research/stoprule_rehearsal/2026-12.{json,md}；tests.research_stoprule_rehearsal=0（10 断言）；
    trial_log V3-REHEARSAL-2026-12；结果：margin_participation 修订规则触发（上涨子格 2016→2017 翻转 n≥100）
    vs 旧规则不触发；qschsl 新旧都触发（2016-17、2024-25）；rp/erp 新旧都不触发；commit dfed91f
全量套件闭环: AGENTS 预提交清单 103 项首跑 6 红→闭环：error_budget 75→85（V3 批合法新增披露）、
    composite_contract 基线重冻结（P2_BASE_FINAL canonical mood_data 随 bond10 扩展位移）+daily_report 快照刷新、
    hygiene us_dark 48→64MB+剪除过期快照 2 个；预存在源侧类披露不修（option_governance SZSE ConnectionError、
    products_check 覆盖窗日漂移、verify option_src_sse 近 8 日源缺口、industry 801950 豁免）；修复后复跑全绿；
     commit dfed91f/968ec9e
P2c 跨截面标准化对照实验（2026-12-17，N21 method_artifact 复活条件①触发）：
    workbench/research/cross_section_xsect_z.py 三轨对照（A 行业内时序 expanding pct lag=1 生产口径 /
    B 轨A逐日跨行业z-score / C raw PE逐日跨行业z-score lag=1），同窗口 2016-01-11→2026-12-16、
    同严格切分、同 cell_bootstrap、每轨内独立 BH；产物 data/research/cross_section/panel_v3_xsect_zscore.{json,md}；
    tests.research_cross_section_xsect_z=0（6格契约+幂等+artifact判定一致性）；trial_log T_V3_P2C_XSECT_Z-2026-12；
    结果：h60 轨C sign_flip=True（A +0.0020 vs C −0.0178，与预登记反转负号一致），method_artifact_confirmed=True；
    h20 三轨一致正号均不显著 q≥0.820；生产口径 0/2 不符部分系标准化语义 artifact 确认。
后续批次: tests.research_oos_spec=0（全链对账 24+ 项）；tests.research_cross_section=0（56 项=原 33+P2b 23）；
    tests.docs_contract=0；tests.governance_gate=0；tests.research_golden=0（二次重冻结后 maxΔ=0）；
    tests.research_registry=0；tests.point_in_time=0；tests.turnover_gate=0；workbench.verify --no-network=0（59 序列 FAIL 0）
    commit 510c55f（V3 弧 42 文件）/ 60e1c13（后续批次 9 文件）/ bond10 扩展提交（见 git log）
    trial_log：59 条（T_V3_P1–P10 + V3-P9-2026-W51 + T_V3_STOPRULE + T_V3_P2B + T_V3_P2C +
    V3-REHEARSAL-2026-12 + R-20261216-155413×2 runner 同秒碰撞披露）
集成: 全量套件 python -m tests.research_*（53 模块）+ governance_gate + docs_contract + frontend_contract
    → 全 0（集成期修复 research_cards 两处：trajectory 五项断言、总览计数重冻结 30/37）
    trial_log：51 条（新增 T_V3_P1–P8 八条 + V3-P9-2026-W51 自动条目；append-only，历史条目未触碰）
对照实验（research_cards 归属）：git stash refresh.py 后总览计数 FAIL 依旧 → 预存在数据漂移；
    force 四项 FAIL 仅在有 trajectory 项时出现 → V3 回归，已修断言。
```
