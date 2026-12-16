# V3 P6 左尾不对称：P(fwd20≤−5%) vs P(fwd20≥+5%) 条件对比（2026-12-16）

> 上位约束：[AGENTS.md](../../AGENTS.md)。计划规格：[RESEARCH_PLAN_V3.md](RESEARCH_PLAN_V3.md) §P6（已锁死）。
> 状态口径逐字对照：[specs/directional_oos_v1.json](../../specs/directional_oos_v1.json) `extra.cell_definitions`；
> 机器复用：[workbench/research/states.py](../../workbench/research/states.py)（compute_states）、
> [workbench/research/directional.py](../../workbench/research/directional.py)（circular_shift_p 经 stats）、
> [workbench/research/stats.py](../../workbench/research/stats.py)（wilson_ci / bh_fdr / random_seed）。
> 动机锚：N4 审计（[negative_results_backlog.md](../../research/negative_results_backlog.md)）topC AUC 0.73 vs botC 0.28——
> 顶部易识别、底部难；对称 P(up) 检验可能系统性低估崩盘预测类信号。

## §预登记（跑数前锁定，2026-12-16；跑完不改口径）

### 1. 状态（4 个，与 directional_oos_v1/D2 同定义，不重造）

| 状态 | 定义（逐字对照 specs/directional_oos_v1.json cell_definitions） |
|---|---|
| 高波动 | rv20 分位 ≥ 70；rv20 = hs300 日收益 rolling20 std，expanding(min_periods=250) rank pct |
| 底部共振≥60 | turning_panel.bottom ≥ 60（现有 turning_panel 机器，不重造） |
| 低波动 | rv20 分位 < 30 |
| 上涨 | mom60 = hs300 60 日收益 > 0 |

实现：`states.compute_states(hs_long, turning_panel_history)` 在 mood_data.json 的 hs300_close 长历史
（2002 起，warmup 就绪）上计算，再 reindex 到 factor_matrix 日历（2016-01-11→最新）——与 conditional_run
`_load_mood_states` 同一口径。状态间不互斥（高波动与上涨可重叠），按各自掩码独立条件化。

### 2. 因子（5 个，尾部端点因子集，预登记全清单不挑选）

rp、erp_attrib、dgz、margin_participation、qschsl——factor_matrix `__pct_exp` 轨（生产口径）。
方向锚 = efficacy_audit.json h=60 IC 符号（与 D1/D2 同源）：rp +1（ic=+0.0845）、erp_attrib +1（+0.0845）、
dgz −1（−0.0277）、margin_participation −1（−0.18）、qschsl −1（−0.1452）。

### 3. 目标（双尾事件，边界闭区间统一）

- fwd20 = hs300 未来 20 日收盘收益 = `close.shift(-20)/close − 1`（factor_matrix hs300 列）。
- **左尾事件**：fwd20 ≤ −5%（含等号）；**右尾事件**：fwd20 ≥ +5%（含等号）。
- 两尾边界归属统一为闭区间（≤ / ≥），互斥（−5% < +5% 无重叠带）；fwd20 缺失日（矩阵尾部 20 日）不进任何事件计数。

### 4. 每格构造（状态 × 因子 × 尾 = 40 格）

- 信号尾档 = D2 favorable_tail 逻辑按事件方向对齐，tail_q = 0.20，分位在「状态日 ∩ 因子有效 ∩ fwd20 有效」子集内计算：
  - 左尾格（崩盘侧）：direction=−1 → 上尾（pct ≥ q80，过热侧）；direction=+1 → 下尾（pct ≤ q20）。
  - 右尾格（上涨侧）：direction=+1 → 上尾（pct ≥ q80）；direction=−1 → 下尾（pct ≤ q20）。
- 每格报：
  - `rate_tail` = P(事件 | 状态, 信号尾档)；Wilson CI（stats.wilson_ci）；
  - `base_state` = P(事件 | 状态)；`base_full` = P(事件 | 全样本有效日)（对照基准）；
  - `edge_state` = (rate_tail − base_state)×100（D2 口径，状态内增量，**不对称比主口径**）；
  - `edge_full` = (rate_tail − base_full)×100（全样本基础率对照口径）；
  - `p_shift` = circular_shift_p（事件指示序列，statistic=mean，n_boot=1200 ≥ 400，
    seed = random_seed("V3_P6", key, state, tail, "shift") 确定性派生）；
    门槛 n_signal ≥ 20 且 n_valid ≥ 60，否则 None（不进 BH 族分母，标样本不足）；
  - `q` = 40 格族 BH（q<0.05）；n_signal < 30 标 insufficient（D2 pass 规则同精神）。
- **不对称比** asym = edge_state_left / edge_state_right，按（状态×因子）对计算；edge_right = 0 → 标 n/a 不除零。

### 5. 族系与判据

- 族系 = 4 状态 × 5 因子 × 2 尾 = **40 格**，BH q<0.05（仅 p_shift 非 None 格入族）。
  40 格族系 BH 后低存活率是设计允许；报 raw 显著数与 q_min，不过度解读单格。
- 判据（计划 §P6 预登记）：左尾格显著（q<0.05）且 asym ≥ 2 → 「避险触发器」语义卡候选
  （与 P5 分歧度同语义族合并观察）；右尾格显著且 asym ≤ 0.5 → 「顶部确认」语义（呼应 N4 topC）。

### 6. 预登记假设方向（跑完对账，无论对错记录）

- **情绪类**（qschsl、margin_participation）：左尾强于右尾（过热→崩盘）——预期 edge_state_left > edge_state_right，即 asym > 1。
- **估值类**（rp、erp_attrib）：反之（右尾强于左尾）——预期 asym < 1。
- dgz：情绪/换手簇成员但预登记假设未点名——无预登记方向，仅描述性报告，不做强行对账。
- 对账方法：逐因子报 4 状态的 asym 与 edge_left/edge_right 比较；因子级 verdict = 多数状态（asym 有定义者）方向一致即「成立」，全反即「不成立」，无定义状态即「不可判定」。

### 7. 污染披露与边界

- 2019–2026 已被 D4 走查/Tier2 体检/严格切分看过（设计层污染）；本阶段为全样本样本内扫描，无 holdout。
- 任何显著格均为「候选」非「确证」；干净终考仍待 2026-12-16 后新数据。
- Wilson CI 假设独立，fwd20=20 日重叠收益自相关下偏乐观；p_shift 循环平移才是抗自相关口径（与 D1/D2 同一纪律）。

## §结果（跑数后回填，2026-12-16，`python -m workbench.research.lefttail_run`，as_of 2026-12-15）

### 关键数字

- 样本 2016-01-11 → 2026-12-15（factor_matrix 日历）；全样本双尾基础率：**左 11.92% / 右 13.36%**。
- 40 格族 BH：**raw 显著 7 / fdr 显著 2 / q_min = 0.0**（样本不足 0 格）。
- **FDR 存活 2 格（均为右尾）**：底部共振≥60 × rp / erp_attrib——P(fwd20≥+5% | 共振态, rp/erp 上尾) = 44.6% vs 状态基率 20.5%，edge **+24.0pp**，p_shift=0.0000，q=0.0。
  注意：rp==erp_attrib 共线（D0/D7 已知），实为同一信号；且与 directional_oos_v1 家族重叠
  （底部共振 rp/erp 是 D2 存活格 + Tier2 holdout q=0.03/0.047 + D8 跨指数复现格）——P6 右尾是
  **尾事件口径的再确认，不是独立新信号**。
- **左尾 raw 显著 2 格（均未过 BH，q=0.2189）**：
  1. 高波动 × margin_participation 下尾（过热侧）：P(fwd20≤−5%)=27.9% vs 状态基率 12.1%，edge **+15.9pp**，p=0.0233，**asym=4.90 ≥ 2**；
  2. 高波动 × dgz 上尾（过热侧）：P(fwd20≤−5%)=**0.0%**（n=69，零崩盘事件）vs 基率 12.1%，edge −12.1pp，p=0.0383，asym=10.22（右尾 edge −1.2pp）——dgz 过热态在未来 20 日**从未**跌出 −5%，是「过热≠崩盘」的反向痕迹。
- 右尾 raw 显著其余 3 格：高波动 × rp/erp（edge +19.7pp，p=0.022/0.028）、低波动 × margin（edge +10.9pp，p=0.033）——与 directional_oos_v1 SECONDARY（高波动 rp/erp h20）及 PRIMARY（低波动 margin h60）同族痕迹。

### 预登记假设对账（无论对错记录）

| 因子 | 预登记预期 | 左强/右强状态数 | verdict |
|---|---|---|---|
| qschsl（情绪类） | 左尾强（asym>1） | 3 / 1 | **成立** |
| margin_participation（情绪类） | 左尾强（asym>1） | 3 / 1 | **成立** |
| rp（估值类） | 右尾强（asym<1） | 0 / 4 | **成立** |
| erp_attrib（估值类） | 右尾强（asym<1） | 0 / 4 | **成立** |
| dgz | 无预登记方向 | 1 / 3 | 描述性 |

**情绪类左尾强于右尾：成立**（qschsl/margin 各 3/4 状态左尾 edge 更强；margin 最强痕迹在高波动态
asym=4.90）。估值类右尾强：成立（rp/erp 4/4 状态右尾 edge 更强、左尾 edge 全为负）。
逐状态明细见 [data/research/lefttail/asym.md](../../data/research/lefttail/asym.md) §逐状态明细。

### 与 N4 topC/botC 的关系

N4：topC AUC 0.73 vs botC 0.28（顶部易识别、底部难）。P6 数字与之一致：**FDR 存活全在右尾**
（上涨确认侧），左尾只有 raw 级痕迹（2/40）；平均 |edge_state| 右 7.37pp > 左 3.55pp。
对称 P(up) 检验没有系统性漏掉左尾信号——左尾确实比右尾弱，与 botC 难识别同构。
唯一的左尾强候选（高波动 margin 过热尾，asym=4.90）停在 raw p=0.0233 / q=0.2189，
按判据（左尾显著且 asym≥2 → 避险触发器候选）**q<0.05 未过，不构成候选卡**；登记为
未来 OOS 优先复测项（与 directional_oos_v1 PRIMARY 低波动 margin 同因子不同状态/尾别，独立观察）。

### 一句话判定

**不存在已过 BH 的避险触发器语义候选**；左尾最强痕迹 = 高波动态两融参与率过热尾的崩盘率
27.9% vs 基率 12.1%（asym=4.90，raw p=0.0233，q=0.2189），40 格族 BH 后无左尾存活，
预登记假设（情绪类左尾强/估值类右尾强）4/4 成立——崩盘预测类信号的真实存在性仍待未来 OOS 检验。

### 产物与复现

- `data/research/lefttail/{asym.json, asym.md, cells.csv}`（本阶段跑批落盘）；
- `data/research/lefttail/trial_entry.json`（id=T_V3_P6，lead 合并进 trial_log）；
- 复现：`python -m workbench.research.lefttail_run`（零网络；seed=random_seed("V3_P6", key, state, tail, "shift") 确定性）；
- 测试：`python -m tests.research_lefttail`（exit 0，44 检查项全过）。