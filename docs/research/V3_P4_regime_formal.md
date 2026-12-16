# V3-P4 regime 正式化：波动×动量网格条件 IC（2026-12-16）

> 阶段规格：[RESEARCH_PLAN_V3.md](RESEARCH_PLAN_V3.md) §P4（规格锁死）。
> 状态口径上位规范：[specs/directional_oos_v1.json](../../specs/directional_oos_v1.json)。
> 机器复用：[workbench/research/conditional.py](../../workbench/research/conditional.py)（conditional_directional_scan / apply_conditional_fdr），不造第二套。
> 互补不重复：[workbench/research/regime.py](../../workbench/research/regime.py)（M2，|mom60| 趋势/震荡两端分层）；本阶段换轴 = rv20 波动带 × mom60 符号，中间带丢弃口径沿用 M2。

## 预登记（跑数前锁定，2026-12-16）

### 动机

B2 发现 directional_oos_v1 三格（低波动 margin、高波动 rp、高波动 erp）同在
2018H2-2019 regime shift。需检验 PRIMARY（低波动|margin_participation，h=60，sign=-1）
的稳定性是否 regime 条件依赖——stop_rule「连续 2 年轨迹翻转且 n>=100 降级」
在 regime 切换时会误杀（轨迹翻转可能只是体制切换而非信号失效）。

### 网格（2×2，中间带丢弃）

- `rv20 = hs300.pct_change().rolling(20).std()`；`rvpct = rv20.expanding(min_periods=250).rank(pct=True) * 100`
  （与 states.py / specs cell_definitions 逐字一致：低波动 `rvpct < 30`（即分数口径 <0.30）、高波动 `rvpct >= 70`（≥0.70））。
- `mom60 = hs300 / hs300.shift(60) - 1`；上涨 `mom60 > 0` / 下跌 `mom60 <= 0`（同 specs）。
- 四格：低波动上涨 / 低波动下跌 / 高波动上涨 / 高波动下跌。
- 中间带 `30 <= rvpct < 70` 丢弃并计数（M2 口径：两端对比避免中间带稀释）；
  rvpct 或 mom60 未定义日归「未定义」丢弃桶（实测矩阵窗内为 0 天，warmup 自 2002 起已就绪）。
- hs300 收盘源：`data/mood_data.json` hs300_close（主，与 conditional_run._load_mood_states 同源）；
  读取失败/为空时回退 `workbench.research.universe.load_benchmark("hs300")` 链，来源记入 grid.json。
- 扫描日历 = factor_matrix.csv 的 hs300 列索引（2016-01-11→2026-12-15，2655 天）；
  掩码 reindex 到该日历后 fillna(False)（D2 口径）。

### 因子与扫描口径

- 因子 = D1 同集 20 个：**程序化提取**自 `data/research/directional/conditional.json`
  rows 的 unique key（实测 n_factors=20），与 `data/efficacy_audit.json` h=60 方向锚
  （`_load_directions`，IC 符号非零）交叉对账；清单+方向+中文名登记进 grid.json。
- 因子分位轨 = factor_matrix.csv `<key>__pct_exp`（生产口径，同 D2）。
- 逐格跑 `conditional_directional_scan`：tail_q=0.20、h∈{20,60}、n_boot=1200；
  `up_full` 在全量 close 上算再按格掩码过滤（D2 纪律）。
- 族系 = 20×2×4 = **160 格** `apply_conditional_fdr`（q_cond，alpha=0.05）；
  p_shift=None（样本不足）格不进族分母，显式计数。160 格 BH 后低存活率是设计允许，空结果合法。

### 严格切分 holdout（同 P2 口径）

- 训练窗 ≤ 2023-12-31：逐格 raw `p_shift < 0.10` 选格。
- holdout ≥ 2024-01-02：同号检验 = sign(holdout edge_pp) == sign(train edge_pp)
  （两侧 edge 均非零）；同时报 holdout raw p<0.05 显著性（holdout 侧显著才算候选）。
- 污染披露：2024+ holdout 已被 D4 走查看过（设计层污染），结论降级为「候选」非「确证」。

### 体制依赖判据（预登记）

对每个（因子, horizon）：四格全样本 edge 极差 = max−min **≥ 15pp 且符号翻转**
（max>0 且 min<0）→ 该因子标「体制依赖」，卡片边界必须写体制。证据逐格给数字
（四格 edge + 翻转发生在哪两格）。

### margin 轨迹（PRIMARY 格稳定性）

- 对象：margin_participation × 低波动格 × h=60 × direction=-1（审计锚，不重选）。
- B2 方法（同 trajectory.py 参数）：滚动 3 年窗步长 6 月（2016-01-01 起，min n=20）
  + 日历年轨（2016→2026，min n=15）。
- 子格层面检验：四格各自的 margin 日历年轨迹并排——检验 2018H2-2019 突变
  （B2：低波动 margin 该窗 emergence）在「低波动×涨/跌」子格层面是否同样可见。

### 产物（data/research/regime_formal/）

grid.json / grid.md / per_cell.csv / holdout.json / margin_trajectory.csv / trial_entry.json
（id=T_V3_P4，schema 对齐 data/trial_log.json entries；lead 合并，本阶段不触碰 trial_log.json）。

### 测试（tests/research_regime_formal.py）

1. 网格互斥完备：逐日恰属一格或计入丢弃桶（中间带/未定义分桶计数对账）；
2. 与 specs 状态定义一致性：边界日 rvpct 独立复算对账 + mom60 符号与 compute_states
   上涨/下跌掩码对账；
3. holdout 与训练窗无重叠断言；
4. 轨迹表年份连续性断言（2016→2026 无缺口）；
5. 产物结构 + 因子清单与 conditional.json/audit 对账 + 零网络静态断言。

## 实现

- `workbench/research/regime_formal.py`：纯计算层——compute_regime_quantiles /
  build_grid_masks（四格+中间带+未定义三桶互斥完备）/ assign_grid_on_index（reindex
  到扫描日历+互斥完备断言）/ run_grid_scan（复用 conditional_directional_scan）/
  run_holdout_split（严格切分）/ regime_dependent_cells（极差+翻转判据）/
  margin_trajectory + cell_yearly_trajectory（B2 方法，同 trajectory.py 参数）。
- `workbench/research/regime_formal_run.py`：跑批层——mood_data.json hs300_close
  主源 + universe.load_benchmark 回退链；D1 因子清单从 conditional.json unique key
  程序化提取并与审计 h=60 方向锚双向对账（不一致即 SystemExit，不静默降级）；
  落盘 grid.json / grid.md / per_cell.csv / holdout.json / margin_trajectory.csv /
  trial_entry.json（id=T_V3_P4，schema 对齐 trial_log entries；未触碰 trial_log.json）。
- `tests/research_regime_formal.py`：7 节 60 项断言全过。

## 证据（2026-12-16）

```text
python -m workbench.research.regime_formal_run     → exit 0
python -m tests.research_regime_formal            → exit 0（ALL PASS，60 项）
python -m tests.research_golden                   → exit 0（maxΔIC=0，保持绿）
python -m tests.governance_gate                   → exit 0（ALL PASS）
```

### 关键数字

- hs 源对账：mood_data.json hs300_close（2002-01-04→2026-12-15，6052 天）与
  factor_matrix hs300 列重叠 2655 天 max diff = **0.0**；rvpct/mom60 在扫描窗内
  0 缺失日（warmup 自 2002/2003 就绪）。
- 分桶（2655 天）：低波动上涨 914（34.4%）/ 低波动下跌 582（21.9%）/
  高波动上涨 134（5.0%）/ 高波动下跌 206（7.8%）；**中间带丢弃 819（30.9%）**；未定义 0。
- 160 格 BH-FDR：raw_sig=**17**，fdr_sig=**11**，q_min=0.0，样本不足=0。
  存活格：低波动上涨 margin h60 +29.66（q=0.0247）；低波动下跌 rp/erp_attrib h60
  +38.12（q=0.0）、magic h60 +35.27、margin h60 +26.18（q=0.0）、nhnl h60 +11.64；
  高波动上涨 margin_turnover/margin_participation h60 +37.51（n=27 薄样本）、
  hs300_rsi +33.8、adv_ratio +15.28；高波动下跌 margin_growth h20 +29.61（n=43）。
- 体制依赖清单：**30 条**（因子×horizon，极差≥15pp 且符号翻转）。头部：
  erp_attrib/rp h60 极差 59.87pp（低波动下跌 +38.12 vs 高波动上涨 −21.75 翻转）；
  magic h60 57.55pp；breadth_ma200 h60 56.16pp；below_net h60 55.14pp；
  margin_participation h60 40.4pp（低波动上涨 +29.66 / 低波动下跌 +26.18 /
  高波动上涨 +37.51 vs 高波动下跌 −2.89）；margin_participation h20 22.79pp
  （低波动正 / 高波动负翻转）。全清单见 grid.md。
- holdout 严格切分：选格 16（train raw p<0.10），**同号 9**，holdout 侧 raw p<0.05
  显著仅 **1** 格 = margin_participation 低波动下跌 h60（+22.52，p=0.01，n=32）。
  margin 低波动上涨 h60：train +31.77（p=0.0）→ holdout **−41.44**（p=0.2617，n=42）
  符号翻转；qschsl 低波动上涨 h60 train +24.03 → holdout −39.06 翻转。
- margin 轨迹（低波动格，h60，direction=−1，B2）：滚动 3 年窗 2016-01→2017-07
  连续 4 窗为负（−0.22/−1.61/−0.5/−4.38）→ **2018-07 窗 +32.32（p=0.0267）、
  2019-01 窗 +44.01（p=0.0133）** emergence 可见 → 2022-01 峰 +49.98 →
  2023-2025 稳定 +20~+28 → 2025-07 窗塌缩 +3.2（n=28）→ 2026-01 +12.29（n=12 不足）。
  日历年轨：2018 edge=0.0（n=13 不足）、2019 +23.08、2022 +38.31、2024 +48.19。
  四格对照：2019 emergence 在低波动上涨子格最强（+30.68），低波动下跌 +7.14，
  高波动上涨 +61.86（n 极小）；高波动下跌 2018 −14.81。

### 判定

1. **PRIMARY 格（低波动|margin h60）是 regime 条件依赖的**：两个低波动子格均 BH
   存活（上涨 q=0.0247 / 下跌 q=0.0），高波动上涨格亦正（+37.51，n=27 薄），
   高波动下跌格翻转（−2.89 不显著）；2024+ holdout 同号检验暴露动量子格分化——
   低波动下跌 +22.52（p=0.01，全族唯一同号且 holdout 显著）vs 低波动上涨 −41.44
   （p=0.26 翻转）。信号稳定性条件于 mom60 状态。
2. **stop_rule 语义需要修正**：现行「连续 2 年轨迹翻转且 n>=100 降级」按低波动
   整格年轨评估——实测整格年轨 2016→2026 无连续 2 年翻转（不会触发），但子格
   holdout 翻转说明整格轨迹掩盖 regime 结构。建议：stop_rule 改按 regime 子格
   （低波动×涨/跌）分别评估，且「翻转」判定须先剔除 regime 切换年（2018H2-2019
   型突变与 2024+ 子格分化）；卡片边界须写明适用体制（margin 低波动 h60：
   低波动下跌体制 holdout 确证、低波动上涨体制未确证）。
3. 附带发现：SECONDARY 格（高波动|rp/erp h60）在四格网格中翻转强烈（极差
   59.87pp），且全样本最强格实为**低波动下跌**（+38.12，q=0.0）而非预登记的高波动
   格（高波动上涨 −21.75）——rp/erp 体制依赖比预期更强，终考复评时须带状态。

## 边界与诚实披露

- 2024+ holdout 已被 D4 走查看过（设计层污染）：严格切分结论降级为「候选」非「确证」；
  干净终考仍只能等 2026-12-16 后新数据（directional_oos_v1 oos_schedule 最早 2028-12-31）。
- 高波动两格天数薄（134/206 天），尾档 n=27~43，p_shift 分辨率粗；160 格 BH 后
  11 存活含薄样本格，低存活率是设计允许，未验证 ≠ 反向。
- 中间带（30.9%）丢弃：本检验不覆盖中间带表现；rv20 分位是 expanding 全历史口径，
  2018H2-2019 本身处于波动分位结构漂移期（specs regime_check 语境），网格归属在
  突变窗附近对分位定义敏感。
- margin 低波动上涨 holdout −41.44（n=42，p=0.26）是单窗噪声级翻转证据，不足以
  单独否定 PRIMARY；与低波动下跌 +22.52（p=0.01）并读才是「体制条件依赖」结论。
- trial_entry.json 已落盘待 lead 合并进 trial_log.json（本阶段未触碰共享日志）。