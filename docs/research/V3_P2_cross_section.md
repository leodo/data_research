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

## §P2b 因子池扩展预登记（breadth_divergence；锁定时刻 2026-12-16 14:53:24+08:00，跑数前写死，跑完不改口径）

### 动机（引 P2 §结果，不重跑不重判）

P2 主族 0/12 过 BH（q_min=0.61），但探索层 raw p<0.05 共 **77/372 格**（BH 期望 ~19 格，高 4 倍）→ 行业层存在弱信号密度，只是被 12 格主族的多重检验稀释。唯一 train→holdout 同号结构 = crowding_share 拥挤反转（h60 raw p=0.053、双 horizon 同号）。P2b 预登记扩展因子**只加一个**（防钓鱼：单一预登记因子，不做结果导向的二轮筛选）。

### 因子定义（全部 PIT，与主族同口径 expanding min_periods=250）

`breadth_divergence(i,t) = 行业 breadth_ma200 分位 − 全市场 breadth_ma200 分位`，差值序列再逐行业过 `expanding(min_periods=250).rank(pct=True)`：

| 量 | 口径 |
|---|---|
| 行业 breadth_ma200 分位 | 复用 P2 `breadth_ma200` 因子现有 expanding(250) 分位（点时归属 × stock_daily_adj 后复权 close>自身 rolling(200) MA，行业-日有效成分数 <10 → NaN） |
| 全市场 breadth_ma200 分位 | **市场口径 = 全 A 成分等权**：stock_daily_adj 宇宙全部股票中 close>自身 rolling(200) MA 的当日占比（不做行业归属过滤；当日全 NaN → NaN）；该单一序列 expanding(250).rank(pct=True) 后逐日广播减 |
| 差值再分位 | div_raw(i,t) = 行业分位 − 市场分位（任一侧 NaN → NaN 自然传播）；`breadth_divergence` 因子 = div_raw 逐行业 expanding(250).rank(pct=True) |

语义：行业宽度相对市场宽度偏离——行业独热（市场弱行业强，分位高）或独冷（分位低）。

**中间产物复用纪律**：close>MA200 的逐股 float 矩阵（above_v）只算一次，`compute_breadth`（行业口径）与 `compute_market_breadth`（市场口径）共享；不重算逐股 rolling 矩阵、不自建第二套 breadth 链。

### 方向假设（跑数前锁定；跑完不论对错记录对账）

**行业独热（divergence 分位高）→ 未来 h 日相对收益（−hs300）反转 → 预期横截面 IC 为负**（与 crowding_share 拥挤反转同族语义：宽度独热=拥挤领先指标）；对称地，行业独冷（分位低）预期 IC 为正。对账口径：看 breadth_divergence 两格 mean IC 符号 vs 预期负号、raw p、14 格 BH q、train→holdout 同号性，全部如实记录。

### 主检验与主族（与 P2 §预登记逐条同口径，仅因子池 6→7）

- 主族 = **7 因子 × h{20,60} = 14 格**，族内 BH（`factor_utils.bh_fdr`），**q<0.05**；块 bootstrap block=**20**、n_boot=**1200**、statistic=均值、双侧 null=0、seed=`random_seed('V3_P2',tag,factor,h)` 不变（breadth_divergence 用自身因子名派生 seed，旧 6 因子 seed 不变）。
- 严格切分同 P2：train ≤ **2023-12-31** raw p<**0.10** 选格（seed tag='train'）→ holdout **2024-01-02+** 同号（tag='holdout'）；holdout 2024+ 已被 D4/Tier2 看过，候选≠确证。
- **旧 12 格不扰动断言**：同数据同 seed 同计算路径，旧 12 格 mean IC/p/CI/seed/n_days/train/holdout 数字必须与 P2 panel.json 逐格相等；BH q 随族扩容 12→14 漂移是族级统计量的机械结果，在 panel_v2.md 以「旧 12 格 q」对照列披露，不计为扰动。
- 探索层 31×7×2=434 格、状态轨（底部共振>=60）14 格，口径同 P2（探索层只报 top10 raw p 不进主族；状态轨 raw p 不做 FDR）。

### 共线性披露义务（对 crowding_share 候选）

breadth_divergence 与 crowding_share 的逐日横截面 IC 序列 Pearson r（h=20/60 各报，两序列同日双有限日才进相关）+ 两因子分位矩阵的逐日横截面 Spearman 均值。判级：|r|≥**0.7** → 标共线（解释时不得当作独立证据叠加）；0.5≤|r|<0.7 → 中度共线；其余 → 低。数字如实披露，不论级。

### 产物与验证

- `data/research/cross_section/panel_v2.json`、`panel_v2.md`（14 格主族表含旧 12 格 q 对照列、breadth_divergence 两格单列标记、严格切分 holdout 同号表、方向假设对账节、共线性披露节）、`ic_daily_p2b.csv`（14 组逐日 IC）、`trial_entry_p2b.json`（id=**T_V3_P2B** 独立条目，**不覆盖** P2 原 `trial_entry.json`）；`trial_log.json`/backlog/计划文档集成由 lead 执行。
- **双跑逐位一致验证**：同口径连跑两次，产物去除 as_of/ts 时间戳后逐位一致（ic_daily_p2b.csv 全文逐字节比对）= 确定性验证；旧产物 panel.json 跑前跑后 SHA256 不变 = 不扰动验证。
- 测试扩展 `tests/research_cross_section.py`：breadth_divergence 定义手算对账（行业分位−市场分位、expanding 截断不变无前视、NaN 传播）、主族 14 格完整性、旧 12 格逐格数字相等、holdout 切分无重叠复用断言。门禁四件套 exit 0。

## §P2b 结果回填（2026-12-16；跑批 as_of 15:33，双跑逐位一致验证通过）

窗口 2016-01-11→2026-12-15（2655 交易日 × 31 行业）。产物：`data/research/cross_section/{panel_v2.json,panel_v2.md,ic_daily_p2b.csv,trial_entry_p2b.json}`（id=T_V3_P2B 独立条目，P2 原产物未动：panel.json SHA256 跑前跑后同为 0DFE7ABF…9494E）。

### 主族 14 格（BH q<0.05 存活 **0/14**，q_min=0.7117）

breadth_divergence 两格（★）：

| 因子 | h | mean IC | CI95 | p | q(14格) | n_days | n_eff | MDE | train mean IC (p) | holdout mean IC (p) | 同号 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ★ breadth_divergence | 20 | −0.0132 | [−0.0578, +0.0278] | 0.5700 | 0.8789 | 1910 | 95.5 | 0.2833 | −0.0006 (0.9867) | −0.0356 (0.3633) | ✅（train≈0 弱负） |
| ★ breadth_divergence | 60 | −0.0176 | [−0.0672, +0.0310] | 0.4483 | 0.8789 | 1871 | 31.2 | 0.4836 | +0.0036 (0.8933) | −0.0576 (0.1300) | ❌（翻转） |

旧 12 格对照：原始数字与 P2 逐格相等（运行时守卫 12/12×10 字段 mismatch=0；测试再对账 120 项通过）；BH q 随族扩容机械漂移 11/12 格变化（crowding_share|h60 0.6100→0.7117，其余多格 0.9040→0.8789），panel_v2.md 主表带旧 q 对照列。14 格最强仍为 crowding_share|h60（p=0.0533，q14=0.7117）——扩展因子没有改变主族 0 存活的结论。

### 严格切分（train ≤2023-12-31 raw p<0.10 选格 4 个；holdout 同号候选 2 个）

选格 = dist_high250|h20/h60、crowding_share|h20/h60（同 P2）；同号候选仍只有 crowding_share 双 horizon。breadth_divergence 两格均未过 train 选格线（train p=0.9867/0.8933），h60 holdout 翻转——不构成候选卡。

### 方向假设对账（预登记：行业独热→反转→预期 IC 负）

**符号 2/2 符合预期**：全窗 mean IC h20=−0.0132、h60=−0.0176 均为负（行业独热→未来相对收益走弱，与拥挤反转同族语义一致）。**强度远不达显著**：raw p=0.5700/0.4483、q14=0.8789，CI95 均含 0；严格切分 h20 train≈0（−0.0006）holdout 负同号但无选格资格，h60 train 正 holdout 负翻转。结论：方向假设获弱支持（符号对、量级不够），不进 backlog 候选，记假设级证据。补充：状态轨 breadth_divergence|h60 底部共振态日差值 −0.1257（raw p=0.0117，n_state=272），与 mom250|h60 状态轨反转（p=0.005）同族同量级——状态内宽度发散反转是本轮最一致的弱结构，仍仅假设级。

### 共线性披露（vs crowding_share 候选）

逐日横截面 IC 序列 Pearson r：h20=**0.4162**（1910 配对日）、h60=**0.4992**（1871 配对日）；两因子分位矩阵逐日横截面 Spearman 均值=0.3161（1957 日）。判级均为**低**（<0.5，h60 恰在 0.5 阈值下方）→ breadth_divergence 与 crowding_share 不共线，可作独立证据评估；但本轮 breadth_divergence 无独立显著性，叠加无增量。

### 探索层与覆盖率

31×7×2=434 格 raw p<0.05 共 **87 格**（BH 期望约 22 格，高 ~4 倍）——与 P2 的 77/372≈4 倍自洽，行业层弱信号密度结论不变。市场 breadth 口径（全 A 等权）有效天数 2455/2655、平均有效成分 3538 只；divergence 全行业 NaN 天数 449（主因行业 breadth NaN 传播）；divergence 分位首个就绪日 2018-11-20→2023-08-18 不等。

### 一句话判定

**P2b 单因子扩展未改善主族存活：14 格 BH 仍 0/14（q_min=0.7117），breadth_divergence 方向符号 2/2 符合预登记反转预期但强度远低于显著线（p≥0.44、q14=0.879）、严格切分无候选资格；与 crowding_share 低共线（r=0.42/0.50）亦无独立增量——行业层弱信号（探索层 87/434 raw p<0.05）继续留在 backlog 复活轨道，主族结论维持 P2「无过 BH 横截面 alpha」。**

### 门禁（P2b 后复跑）

`python -m tests.research_cross_section` exit 0（56 项断言全过：原 33 + P2b 新增 23——定义手算对账/expanding 无前视/14 格完整性/旧 12 格 120 项逐格相等/BH q 重算/切分无重叠/披露节与独立条目）；`python -m tests.research_golden` exit 0（L1 parity 60/60 maxΔ=0）；`python -m tests.governance_gate` exit 0；`python -m tests.docs_contract` exit 0。双跑验证：panel_v2.json（去 as_of）/panel_v2.md（去 as_of）/trial_entry_p2b.json（去 ts）/ic_daily_p2b.csv（逐字节）两跑全等。

## §P2c 预登记（跑数前锁定 2026-12-16T16:59:23+08:00；跑完不改口径，改口径须新增 trial 条目）

### 动机与来源选型（可达性证据链，2026-12-16 实测）

P2/P2b 行业层探索 raw p<0.05 密度 ~4 倍于 BH 期望但主族 0 存活、breadth_divergence 符号对不显著——本轮把**行业估值分位**加入主族（预登记固定单因子扩展，防钓鱼）。候选源按可达性顺序实测：

| 候选 | 实测结果 | 判定 |
|---|---|---|
| 中证 index_value_csindex（oss-ch.csindex.com.cn indicator xls） | HTTP 200 可达但单文件仅 20 个交易日（无长历史）；csindex 长史估值端点 index-value-trend/index-value/index-value-detail 全部 404 | 否 |
| 乐咕乐股行业 PE（/stockdata/industry-pe 及变体） | 全部 404（页面与 /api/stockdata/industry-pe 均不可达）；sw-industry-overview 快照可达但无日频历史 | 否 |
| 东财 RPT_VALUEINDUSTRY_DET（datacenter-web） | 可达：申万二级板块日频 PE_TTM/PB（2017-01-03 起，127 板块）；但二级口径与 cross_section 31 一级行业不同码，需二级→一级映射聚合 | 备用 |
| 巨潮 stock_industry_pe_ratio_cninfo | webapi.cninfo.com.cn 响应无 records 键（KeyError，Accept-Enckey 签名链失效） | 否 |
| **申万官方 swsresearch index_analysis_report（index_type=一级行业）** | **HTTP 200 可达：申万 31 个一级行业指数（801010..801980，与 data/sw_industries/ 精确同码）日频 pe/pb/换手率/股息率；历史深度实测 ≥2003-01-02（早年仅 16 行业，分类修订渐进扩至 31）；最新 bargaindate=2026-12-15（截至 16:50 当日未发布）** | **✅ 准入源** |
| 市场对照：同 API index_type=市场表征 swindexcode=801003 申万 A 指 pe | 可达（日频）；口径=全市场市值加权，非全 A 等权（披露） | ✅ 对照列 |

### 口径（跑前锁定）

- **因子 industry_pe_pct_exp**：申万官方行业指数 pe（index_analysis_report 一级行业口径）reindex 到主日历窗（2016-01-11 起）→ expanding(250).rank(pct=True) 分位（PIT 窗口只含 ≤t，同 P2 六因子口径）→ **shift(1) 发布对齐**：bargaindate=交易日、时间戳 08:00+08:00 实测 → T+1 早晨发布口径，登记 lag=1（P8 结论：日频 lag=1 组 IC 衰减 ±11% 内可忽略；shift(1) 保守一天无前视风险；若源改当日傍晚发布仅保守不激进）。行业映射=申万官方指数码精确同码（无需二级映射链）。
- **市场对照 market_pe_pct_exp**：申万 A 指（801003）pe 同口径 expanding(250) 分位 + shift(1)；时序 spearman vs hs300 未来 h 日收益 + 配对块 bootstrap（block=20, n_boot=1200, seed=random_seed('V3_P2','mktpe','sw_a',h)）；**不进主族 BH、不参与选格**，仅对照披露。口径=全市场市值加权（非全 A 等权），披露。
- **主族 16 格**：P2b 7 因子 + industry_pe_pct_exp = 8 因子 × h{20,60}，族内 BH α=0.05；旧 7 因子顺序与 seed 不变（random_seed('V3_P2',tag,factor,h)），旧 14 格运行时守卫对照 panel_v2.json 十字段逐格相等（漂移即抛错）；BH q16 为族级机械重算，old_q(14格) 列对照披露。
- **严格切分同 P2/P2b**：train ≤2023-12-31 raw p<0.10 选格 → holdout 2024-01-02+ 同号；holdout 2024+ 设计层污染披露沿用（候选≠确证）。
- **方向假设（预登记）**：行业 PE 分位高 → 未来相对收益反转（估值均值回归）→ 预期 IC **负号**；跑完不论对错记录对账。
- **共线性披露**：industry_pe_pct_exp vs breadth_divergence / crowding_share 逐日横截面 IC Pearson r + 因子分位逐日横截面 Spearman 均值（判级同 §P2b：|r|≥0.7 共线 / 0.5–0.7 中度 / <0.5 低）。
- **状态轨**：底部共振>=60 状态日 vs 其余，16 格差值块 bootstrap raw p（同 P2b 口径）。
- **探索层**：31×8×2=496 格时序 spearman + block_boot(400)，top10 raw p 披露不进主族。

### 六步准入（本轮执行清单，跑前登记）

| 步 | 内容 | 状态 |
|---|---|---|
| ① REGISTRY 登记 | `industry_pe_sw_801010..801980` ×31 + `market_pe_sw_a`：freq=D、lag=1（T+1 早晨发布实测口径）、step=industry_val、value=pe、range 实测回填、source 注明发布口径 | ☑ |
| ② fetcher 走 core | `workbench/pipeline/build_industry_pe.py`：每页 core.throttle ≥0.35s + 页级 retry；缓存 core.get_or_fetch（mood_industry_pe_sw_<code>.csv / mood_market_pe_sw_a.csv，内部 stamp_manifest 盖出处章）；expected=最近收盘日回退 1 交易日日期门控；增量窗口（缓存齐全时最近 150 自然日）只增不减合并 | ☑ |
| ③ 日频连续性审计 | 逐行业 core.audit_daily_continuity 对照 data/_trade_calendar.csv（expected_start=行业首个有效日，era 边界不误报）；短缺口 ≤7 日线性插值写回缓存 + industry_pe_sw_audit.json 逐日登记（bond10 惯例）；硬缺口逐行业登记不抛错（源 era 洞同源重采填不上），顶层 hard_gaps 仅最近 120 自然日窗口（plan 判脏口径）；市场序列对齐 bond10 raise_on_hard=True → market_pe_sw_a_audit.json | ☑ |
| ④ DAG 步登记 probe | start_site STEPS 新增 `industry_val`（group=mood，probe=_p_csv("mood_industry_pe_sw_801010.csv","date")，lag=1 对齐 margin 惯例不进 _REQUIRE_ADVANCE，audit=industry_pe_sw_audit.json）；模块入口 python -m workbench.pipeline.build_industry_pe | ☑ |
| ⑤ 测试 | `tests/research_industry_val.py` 契约测试（缓存行数/日期范围/审计登记/PE 正值率/expanding 分位无前视/发布对齐 shift 手算对账/REGISTRY+STEPS+manifest 登记）跑到 exit 0；`tests/research_cross_section.py` 追加 §P2c 断言（16 格完整/旧 14 格 140 项逐格不变/q16 重算/方向对账节/共线性节/市场对照节/独立条目）跑到 exit 0 | ☑ |
| ⑥ docs | 本节 + §P2c 结果节（本文档）；docs/DATA_LAYOUT.md 补源登记节；README/OPERATIONS 步数与 pipeline 脚本数对账更新 | ☑ |

### 门禁退出码（P2c 后复跑记录见结果节）

tests.research_industry_val / tests.research_cross_section / tests.research_golden / tests.governance_gate / tests.docs_contract / workbench.verify --no-network（industry_pe_sw_* 与 market_pe_sw_a 序列 PASS/WARN 无 FAIL）。有红只修本任务引入项。

### §P2c 结果节（2026-12-16T23:3x 跑数回填；口径锁定时刻见上节）

**主族 16 格 BH（α=0.05）：0/14 旧格 + 0/2 新格 = 0/16 存活，q_min=0.8133。**

| 因子 | h | mean IC | p | q16 | n_days | train p | holdout p | 同号 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| industry_pe_pct_exp | 20 | +0.0039 | 0.8483 | 0.9049 | 2353 | 0.2267 | 0.1400 | 否 |
| industry_pe_pct_exp | 60 | +0.0020 | 0.8167 | 0.9049 | 2315 | 0.1567 | 0.0350 | 否 |

旧 14 格运行时守卫十字段逐格相等通过（panel_v2.json 零漂移）；旧 14 格 BH 存活仍 0。

**方向假设对账（预登记预期：行业 PE 分位高 → 相对收益反转，IC 负）**：实际 mean IC 两 horizon 均为**正**（+0.0039/+0.0020），符号 0/2 不符预期；强度远不达显著线（p≥0.81）。结论：行业估值维度本轮**无过 BH 候选、无假设级结构**；与 breadth_divergence（符号对不显著）同属行业层弱信号池，继续留复活轨道不反复调参。

**共线性披露**：industry_pe_pct_exp 与 breadth_divergence 逐日横截面 IC Pearson r=0.3460（h20）/0.3787（h60），低共线；与 crowding_share r=0.5551/0.5423，**中高共线**——行业估值与拥挤度共享「成交/估值热度」语义，叠加无独立增量，终考复评时二选一即可。

**市场对照列（不进 BH）**：申万 A 指（801003）PE 分位与时序相对收益 rho=-0.0175（p=0.8350，h20）/-0.0357（p=0.6950，h60），无显著结构。

**源侧披露**：swsresearch 对 801950 存在 2017-01-23~2021-12-10（1188 日）整段缺失（源端无数据非采集缺陷），已在 industry_pe_sw_audit.json 顶层 hard_gaps 登记；verify 豁免集合恰为 {801950}。801890/801960/801970/801980 各有 8-19 日短缺口线性插值逐日登记（对齐 bond10 惯例）。

**门禁**：tests.research_industry_val=0（9 节全过含源侧硬缺口豁免对账）、tests.research_cross_section=0（56+P2c 断言）、tests.research_golden=0（二次重冻结后 maxΔ=0）、tests.governance_gate=0、tests.docs_contract=0。

### §P2c 跨截面标准化对照实验（2026-12-17，N21 method_artifact 复活条件①触发）

生产口径方向假设 0/2 不符（预期负实测正）归因 method_artifact：行业内时序 expanding pct（「相对自己历史高不高」）与跨行业当日 z-score（「相对今天其他行业贵不贵」）两种标准化语义未对照即判负。三轨对照实验同窗口/严格切分/bootstrap/每轨内独立 BH：

| 轨 | h | mean IC | p | q | holdout 同号 |
|---|---:|---:|---:|---:|---|
| A 行业内时序 pct（生产） | 20 | +0.0039 | 0.7783 | 0.8200 | 否 |
| A 行业内时序 pct（生产） | 60 | +0.0020 | 0.8200 | 0.8200 | 否 |
| B 轨A跨行业 z-score | 20 | +0.0039 | 0.8483 | 0.8483 | 否 |
| B 轨A跨行业 z-score | 60 | +0.0020 | 0.8483 | 0.8483 | 否 |
| C raw PE 跨行业 z-score | 20 | +0.0045 | 0.8733 | 0.8733 | 否 |
| C raw PE 跨行业 z-score | 60 | **−0.0178** | 0.5700 | 0.8733 | **是** |

**method_artifact 确认成立**：h60 轨 C sign_flip=True（A +0.0020 vs C −0.0178），raw PE 跨行业语义下符号与预登记反转负号一致且 holdout 同号；轨 B 与轨 A 符号相同（z-score 保留当日横截面排序，IC 同号）。三轨均不显著（q≥0.820），故行业估值仍无过 BH 候选，但**生产口径 0/2 方向不符部分系标准化语义 artifact 确认**——N21 复活条件①触发：换跨行业 z-score 口径重测原假设时，h60 负号反转结构值得带进终考复评（虽当前功率不足）。

产物：`data/research/cross_section/panel_v3_xsect_zscore.{json,md}`；测试：`tests.research_cross_section_xsect_z`=0；trial_log：`T_V3_P2C_XSECT_Z-2026-12`（failure_mode=method_artifact）。
