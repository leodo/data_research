# V3 P2 横截面行业面板（行业因子 → 行业相对收益）

> 上位约束：[AGENTS.md](../../AGENTS.md)；计划：[RESEARCH_PLAN_V3.md](RESEARCH_PLAN_V3.md) §P2；
> 状态定义参照：[DIRECTIONAL_V1_RESULTS.md](DIRECTIONAL_V1_RESULTS.md) §5；数据目录：[DATA_LAYOUT.md](../DATA_LAYOUT.md)。
> 实现：`workbench/research/cross_section.py` + `cross_section_run.py`；测试：`tests/research_cross_section.py`。零网络。

## §预登记（跑数前锁定，2026-12-16；跑完不改口径，改口径须新增 trial 条目）

### 假设

市场级指标对指数择时失效（D1–D8）≠ 行业级失效。行业自有因子（动量/宽度/拥挤度）对行业**相对收益**（剥离 hs300 beta）有横截面预测力，且部分可跨时期稳定。

### 数据与日历

- 主日历 = `universe.load_benchmark('hs300')` 的日期索引（注册表 `mood_confirm.csv` hs300 列，缺失时回退 `mood_data.json` hs300_close——两者同源实测同日 max|diff|=0）；样本窗 **2016-01-11 → 最新**（与 D1 对齐）。
- 行业收益：`data/sw_industries/<801xxx>.csv`（表头 `日期,<code>`，申万一级 31 行业指数日收盘）reindex 到主日历（**不 ffill**；缺失日该行业当日不进横截面）。
- 目标（相对口径）：`rel_fwd(i,t,h) = ind_close(t+h)/ind_close(t) − 1 − hs_close(t+h)/hs_close(t) + 1 项`，即行业未来 h 日收益 − hs300 未来 h 日收益，h ∈ {20, 60}，同主日历对齐。
- 点时行业归属：`data/sw_industry_hist.json`，语义 = `build_sector_hist.IndustryAt.at`（每股按 start_date 升序，取 ≤ t 的最后一条记录的行业码；null=旧口径不可映射→剔除）。**注意**：`prefix_to_industry` 是申万行业码前 2 位→801 一级码的映射，已在 hist 构建时逐条应用（`ind = prefix_map.get(c6[:2])`），不存在「股票代码前缀兜底」；无 hist 记录的股票当日归属缺失、剔除并计入覆盖率披露。
- breadth_ma200 成分价：`data/stock_daily_adj/`（后复权收盘，文件名带 sh/sz/bj 前缀，取后 6 位与 hist 对齐）；crowding_share 成交额：`data/stock_daily/`（amount 列）。adj 与 daily 覆盖不一致时 breadth 以 adj 为准并披露。

### 因子（全部 PIT expanding 分位，min_periods=250）

每个行业 i 的原始值 v(i,t) → 分位 `pct(i,t) = expanding(250).rank(pct=True)`：t 日值在 {≤t 的有限值} 中的分位，窗口只含 ≤t（PIT），有限值不足 250 个 → NaN。六因子原始值：

| 因子 | 原始值定义 |
|---|---|
| mom60 | ind_close/ind_close.shift(60) − 1 |
| mom250 | ind_close/ind_close.shift(250) − 1 |
| dist_high250 | ind_close/ind_close.rolling(250).max() − 1（距 250 日高的回撤，≤0） |
| rv20 | ind_close.pct_change().rolling(20).std() |
| breadth_ma200 | 当日点时归属该行业的成分股中 close_adj > 自身 rolling(200) MA 的占比；行业-日有效成分数 <10 → 该日该行业 NaN（预登记阈值） |
| crowding_share | 行业当日成交额合计 / 全市场当日成交额合计（stock_daily amount 有限值；分母=全市场当日有限 amount 合计，不受归属缺失影响；分子剔除归属缺失股票） |

breadth/crowding 同样过 expanding(250) 分位（统一口径，预登记；不做跨行业当日截面分位替代）。

### 主检验与主族

- **逐日横截面 Spearman**：每日对有效行业对（pct 与 rel_fwd 同时有限）≥**20** 个的行业算 Spearman（`factor_utils.spearman`，min_n=20）；不足 20 → 该日该格 IC=NaN，不进 bootstrap 序列。
- **块 bootstrap**：对逐日 IC 序列做移动块 bootstrap，`stats.block_boot`（block=**20**，n_boot=**1200**，statistic=均值，双侧 null=0），seed = `stats.random_seed('V3_P2','mean',factor,h)`——无全局 RNG。报 observed/CI95/se/p/p_floor。
- **主族 = 因子×horizon = 6×2 = 12 格**，族内 BH（`factor_utils.bh_fdr`），**q<0.05** 为显著线。每格报 n_days（有限 IC 天数）、n_eff=n_days/h、MDE（`stats.mde_ic`）。

### 严格时间切分

- 训练窗 ≤ **2023-12-31**：同口径 bootstrap（seed=random_seed('V3_P2','train',f,h)），选格 = 训练 raw p<**0.10**。
- holdout = **2024-01-02 → 最新**：全部 12 格复测（seed=random_seed('V3_P2','holdout',f,h)），报 mean IC/p；**同号**（train 与 holdout 均值符号一致且均非零）→ 可确证候选。holdout 侧 2024+ 已被 D4/Tier2 看过（设计层污染），结论降级为「候选」。

### 逐行业探索层（不进主族）

31 行业 × 6 因子 × 2h = 372 格：行业 i 的 pct 序列 vs 自身 rel_fwd 序列做时序 Spearman（obs 要求 ≥250 有限对，min_n=250）；p 用 block_boot（block=20，n_boot=400，statistic=Spearman min_n=50，seed=random_seed('V3_P2','ind',i,f,h)）。只报 raw p top10，明确不进主族、不做族 BH。

### 状态条件补充轨

状态 = `workbench.research.states.compute_states` 的「底部共振>=60」掩码（turning_panel.history 对齐主日历 ffill(limit=5)，与 D2 同口径，不重造）。对 12 格：状态日均值 IC vs 非状态日均值 IC，差值的块 bootstrap（两子集各自按 block=20 重采样块，n_boot=1200，seed=random_seed('V3_P2','state',f,h)，双侧 null=0）。补充轨报 raw p 不做 FDR；报状态日天数以披露功效。

### 判据

- 主族 BH q<0.05 且 holdout 同号 → 候选卡；
- 仅样本内显著（q<0.05、holdout 不同号或无号）→ 进 backlog 附复活条件；
- 全灭 → 记「行业维度对现有因子池无横截面 alpha」硬负面结论。

### 覆盖率披露义务

点时归属缺失比例（adj 宇宙逐日）、hist 无 adj 文件股票数、行业指数窗内日历覆盖、breadth 行业-日 <10 成分计数、crowding 金额缺失日、801960/801970/801980 晚起点（2021-07-30）导致 expanding 分位晚就绪、申万行业指数与成分股等权口径差异说明。

### 算力与纪律

5200 只 × ~2700 日 rolling200 矩阵化单次分钟级；零网络；同 seed 同结果可复现；空结果合法。

## §结果（2026-12-16 回填；跑批 as_of 13:20，重跑数字完全一致=确定性验证）

窗口 2016-01-11→2026-12-15（2655 交易日 × 31 行业指数）；目标=行业未来 h 日收益−hs300 未来 h 日收益。
产物：`data/research/cross_section/{panel.json,panel.md,ic_daily.csv,holdout.json,states_conditional.json,trial_entry.json}`。

### 主族 12 格（BH q<0.05 存活 **0/12**，q_min=0.61）

| 因子 | h | mean IC | CI95 | p | q | n_days | n_eff | MDE |
|---|---|---|---|---|---|---|---|---|
| crowding_share | 60 | **−0.0535** | [−0.0978, 0.0010] | **0.0533** | 0.6100 | 2316 | 38.6 | 0.4378 |
| crowding_share | 20 | −0.0375 | [−0.0785, 0.0055] | 0.1017 | 0.6100 | 2354 | 117.7 | 0.2558 |
| dist_high250 | 60 | +0.0293 | [−0.0281, 0.0807] | 0.3583 | 0.9040 | 1035 | 17.2 | 0.6304 |
| dist_high250 | 20 | +0.0264 | [−0.0325, 0.0772] | 0.4467 | 0.9040 | 1058 | 52.9 | 0.3770 |
| breadth_ma200 | 60 | −0.0162 | [−0.0627, 0.0274] | 0.4967 | 0.9040 | 2120 | 35.3 | 0.4564 |
| mom250 | 20 | +0.0150 | [−0.0356, 0.0582] | 0.5717 | 0.9040 | 2091 | 104.5 | 0.2711 |
| rv20 | 20 | −0.0094 | [−0.0492, 0.0315] | 0.6767 | 0.9040 | 2113 | 105.7 | 0.2697 |
| breadth_ma200 | 20 | −0.0064 | [−0.0525, 0.0348] | 0.6683 | 0.9040 | 2159 | 108.0 | 0.2669 |
| mom60 | 20 | −0.0048 | [−0.0495, 0.0372] | 0.7533 | 0.9040 | 2277 | 113.8 | 0.2600 |
| rv20 | 60 | −0.0095 | [−0.0522, 0.0344] | 0.7533 | 0.9040 | 2088 | 34.8 | 0.4596 |
| mom250 | 60 | −0.0077 | [−0.0562, 0.0440] | 0.8333 | 0.9091 | 2052 | 34.2 | 0.4633 |
| mom60 | 60 | +0.0024 | [−0.0462, 0.0427] | 0.9467 | 0.9467 | 2239 | 37.3 | 0.4448 |

最强格 = **crowding_share|h=60**（成交额份额分位越高 → 未来 60 日相对 hs300 越差，拥挤反转方向；raw p=0.0533 边缘、CI95 上界恰触 0、BH 后 q=0.61 不过线）。

### 严格切分（train ≤2023-12-31 raw p<0.10 选格 4 个；holdout 2024-01-02+ 同号 2 个）

| 因子 | h | train mean IC | train p | 选格 | holdout mean IC | 同号 | 候选卡 |
|---|---|---|---|---|---|---|---|
| crowding_share | 60 | −0.0629 | 0.0333 | ✅ | −0.0295 | ✅ | ✅ |
| crowding_share | 20 | −0.0435 | 0.0833 | ✅ | −0.0227 | ✅ | ✅ |
| dist_high250 | 60 | +0.0921 | 0.0150 | ✅ | −0.0453 | ❌（翻转） | — |
| dist_high250 | 20 | +0.0839 | 0.0317 | ✅ | −0.0392 | ❌（翻转） | — |

crowding_share 双 horizon train→holdout 同号（负向拥挤反转），但主族 BH 未过 → 按预登记判据进 **backlog 候选**（复活条件：未来新 OOS 全窗 raw p<0.05 且同号维持；holdout 2024+ 已被 D4/Tier2 看过，候选≠确证）。dist_high250 train 显著 holdout 翻转——教科书式样本内假阳性，记负面证据。

### 状态条件补充轨（底部共振>=60，窗内 512 天；raw p 不做 FDR）

唯一 raw p<0.05：**mom250|h=60**——状态日 IC=−0.1256 vs 其余日 +0.0204，差值 −0.1461，bootstrap p=**0.005**（n_state=396）。即底部共振态内，长动量分位高的行业显著跑输 hs300 相对（反转）；其余日无此效应。次强：mom250|h=20 差值 −0.0684（p=0.09）、breadth_ma200|h=60 差值 −0.0618（p=0.14）。12 格不做 FDR 后仍仅 1 格过 0.05，状态轨信号强度与 D7「状态内共线、折端点退化」一致，列为假设不升级。

### 探索层 top10（372 格，raw p<0.05 共 77 格，不进主族）

| 行业 | 因子 | h | rho | p（floor=0.0025） |
|---|---|---|---|---|
| 801010 | mom250 | 60 | −0.3285 | 0.0000 |
| 801030 | mom250 | 60 | +0.3032 | 0.0000 |
| 801050 | mom250 | 60 | +0.2626 | 0.0000 |
| 801120 | rv20 | 20 | +0.2921 | 0.0000 |
| 801120 | rv20 | 60 | +0.3771 | 0.0000 |
| 801130 | dist_high250 | 20 | −0.2800 | 0.0000 |
| 801140 | crowding_share | 60 | −0.2291 | 0.0000 |
| 801180 | mom250 | 60 | −0.2949 | 0.0000 |
| 801180 | dist_high250 | 20 | −0.3294 | 0.0000 |
| 801180 | dist_high250 | 60 | −0.6321 | 0.0000 |

逐行业时序相关方向杂乱（801010 负 vs 801030 正同为 mom250|h60），无一致行业级结构；77/372 raw p<0.05 与 BH 期望假阳性率（~5%×372≈19 格）相比高出 4 倍，提示行业层确有弱信号但被多重检验稀释——与主族 0/12 自洽。

### 覆盖率披露

- **点时归属缺失**：adj 宇宙（5200 只）窗内逐日平均缺失率 **22.0%**（最大 51.8%）；daily 宇宙（5584 只）平均 **25.2%**。构成：上市前无记录（PIT 正确行为）+ 旧口径 null 记录（12942 条中 1468 条 null）+ hist 未覆盖代码。归属缺失股票当日剔除。adj 宇宙无 hist 记录股票 0 只；读取失败文件 adj/daily 均 0。
- **行业指数日历覆盖**：801960/801970/801980 窗内覆盖仅 45.2%（起点 2021-07-30），其余 ≥99%；逐因子 expanding(250) 分位首个就绪日期 2017-01→2023-04 不等（见 panel.json）。
- **rolling 毒化**：sw_industries 散布缺失日（2016-2021 约 1%/年·行业、2022 约 2.5%、2026 约 3%）毒化其后 250 交易日 rolling(250).max()（默认 min_periods=250 满窗要求）→ **dist_high250 有效 IC 天仅 1058/2655**（2022-2024 中位仅 0-1 行业有效）、rv20 受 rolling20 轻度压低（2113 天）。mom60/mom250 点式回看不受内点 NaN 影响（2277/2091 天）。口径按预登记锁定未事后放宽；min_periods 放宽列为复活条件候选。
- **breadth**：行业-日有效成分数 <10 计数=0（有效行业-日 71493，最小观察成分数 12）；crowding 全市场成交额缺失日 0/2655。
- **口径差异**：行业收益=申万官方指数（市值/复权口径）vs breadth=成分股后复权等权占比——不同源，仅横截面排序可比；预登记 §数据与日历已锁。

### 一句话判定

**行业维度对现有因子池无过 BH 的横截面 alpha（主族 0/12）；唯一 train→holdout 同号结构是 crowding_share 拥挤反转（h=60 raw p=0.053、双 horizon 同号），记 backlog 候选待新 OOS 确认；状态轨 mom250|h60 底部共振态反转（raw p=0.005）为假设级发现。**

### 门禁

`python -m tests.research_cross_section` exit 0（33 项断言全过）；`python -m tests.research_golden`、`python -m tests.governance_gate` 见提交回复。测试覆盖：点时归属无前视（真实变更日抽查+双实现对账+生效日当日断言）、相对收益同日对齐（含错位日历标签对齐）、bootstrap 确定性、严格切分无重叠+边界/间隙日、恒定日 IC=NaN 不报错、expanding 分位截断不变性、breadth/crowding 手算对账。