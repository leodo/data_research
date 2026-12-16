# V3/P5 分歧度元信号（估值簇 − 情绪簇 → 未来波动）

> 上位约束：[AGENTS.md](../../AGENTS.md)；计划规格：[RESEARCH_PLAN_V3.md](RESEARCH_PLAN_V3.md) §P5。
> 运行入口：`python -m workbench.research.divergence_run`；契约测试：`python -m tests.research_divergence`。
> 零网络：只读 `data/factor_matrix.csv`、`data/mood_cn_stress.csv`（可读时）。

## §预登记（跑数前锁定，跑完不改口径）

### 假设

N7 做过「同向共振计数」，没做过**跨簇分歧**：估值簇与情绪簇的分位差扩大 = 市场定价分裂，
预测**波动放大**而非方向。目标变量换成未来已实现波动（RV20 变化率），绕开方向信号的
样本外衰减问题（D0–D8/Tier2 已证方向线是近期现象且样本外 deflated≈0.5）。

### 簇定义（预登记，不扫描）

| 簇 | 成员（factor_matrix `__pct_exp` 轨） | 合成 |
|---|---|---|
| 估值簇 val | rp, erp_attrib, magic | skipna 均值；成员全缺 = NaN |
| 情绪簇 sen | qschsl, margin_participation | skipna 均值；成员全缺 = NaN |

- **div = val − sen**。符号预登记：div > 0 = 估值高分位高 / 情绪低分位低 = 定价分裂（正分歧）。
- 任一簇缺失日 → 该日 div 为 NaN → 不进事件计数（结构性满足，测试断言覆盖）。

### 检验轨道（族系 = 4 格，BH q<0.05）

1. **事件轨**（h∈{5,20}，2 格）：`|div|` 的 expanding 分位（`expanding(min_periods=250).rank(pct=True)`，
   与 states.py `rvpct` 口径对齐）**≥ 0.80** 为事件日；目标 = 未来 h 日 RV20 变化率
   `fwd_h = rv20.shift(-h)/rv20 − 1`，其中 `rv20 = hs300.pct_change().rolling(20).std()`
   （与 states.py 逐字一致；hs300 取 factor_matrix 末列，与 directional_run._load_matrix 同源）。
   统计量 = 事件日 fwd_h 均值 vs circular_shift 零分布均值（edge = observed − null_mean）。
2. **趋势轨**（h∈{5,20}，2 格）：div **原始值** → 同目标 fwd_h 的 Spearman（单一检验不挑阈值；
   秩相关天然无量纲，即 lead 要求的 expanding 分位标准化在事件轨侧承担量纲职责）。
   null = circular_shift（循环平移 div，保自相关结构），双侧 p。

- **null 纪律**：全部 4 格 circular_shift，n_boot=1200（≥400），seed = `stats.random_seed("v3_p5", 轨, h)`；
  符号分解子组 seed = `stats.random_seed("v3_p5", "sign", 符号, h)`。分辨率检查：
  1/1201 < 0.05/4 ✓（`stats.resolution_ok`）。
- **对照轨（不进主族 BH）**：事件日按 div 符号分解（估值高情绪低 vs 反向），分别报 n / 均值 fwd_h /
  circular_shift p；cn_stress 重叠率（见下）。

### 样本窗与起点披露

- 样本窗 **2016-01-11 → 最新**（矩阵实测 2026-12-15，2655 个交易日）。
- **rp/erp 起点实测**：5 个簇成员 `__pct_exp` 全部 2655/2655 覆盖、首日均为 2016-01-11，
  **无起点差异**；照用矩阵口径不扩展（lead 纪律）。hs300 同样全列覆盖。
- warmup 排除（显式计数进 div.json）：rv20 前 20 日 NaN；expanding 分位 min_periods=250 →
  事件窗实际从 div 第 250 日起；fwd_20 末尾 20 日、fwd_5 末尾 5 日无目标剔除。
- 污染披露：2019–2026 已被 D4/Tier2/严格切分看过（设计层污染）；本阶段无 holdout，全部样本内。

### cn_stress 重叠（描述层，不设显著性门槛）

`data/mood_cn_stress.csv`（可读时）：事件日中 `state ∈ {stress, capitulation}` 比例 = 重叠率；
同窗全日基线率对照；报 lift。覆盖起点实测 2016-07-21 → 重叠率只在 cn_stress 覆盖窗内计算并披露。
不可读则声明跳过。另报 div 与 cn_stress level 的 Spearman（描述性，不进族）。

### 判据（继承计划 §P5）

- 事件轨显著（BH q<0.05）+ 趋势轨同号 → 「分歧度是波动领先指标」候选卡（语义=避险/仓位压缩触发器，不是方向）。
- 全灭 → 负面结论，与 cn_stress 线合并观察。

## §结果（2026-12-16 divergence_run 回填）

样本窗 2016-01-11 → 2026-12-15（2655 日）。事件日 361（|div| expanding 分位 ≥0.80，
warmup 249 日无分位不计；簇成员零缺失；事件日目标零缺失）。

### 4 格结果表（族系 BH q<0.05，null=circular_shift n_boot=1200）

| 格 | 轨 | h | n | edge/rho | null CI | circular p | BH q |
|---|---|---|---|---|---|---|---|
| event_h5 | 事件 | 5 | 361 | +0.0209 | [−0.0132, 0.0566] | 0.2333 | 0.4667 |
| trend_h5 | 趋势 | 5 | 2630 | −0.0045 | [−0.0631, 0.0571] | 0.8483 | 0.9100 |
| event_h20 | 事件 | 20 | 361 | **+0.2245** | [−0.0354, 0.2568] | **0.0283** | 0.1133 |
| trend_h20 | 趋势 | 20 | 2615 | +0.0001 | [−0.0971, 0.0841] | 0.9100 | 0.9100 |

**0/4 格过 BH q<0.05。** event_h20 为 near-miss（raw p=0.0283 < 0.05，q=0.1133 ≥ 0.05，
判据以 q 为准不翻案）：分歧极端日的未来 20 日 RV20 变化率均值比 circular_shift 零分布均值高
+22.4pp（方向=波动放大，与假设同向），但过不了 4 格族系校正。趋势轨两格全平（|rho|≤0.005）。

### 符号分解（对照轨）

全部 361 个事件日 **div>0（估值高情绪低）单边主导**，div<0 侧事件数=0——|div| 极端值由估值侧
驱动，符号对照轨退化为单侧检验。div>0 子组：h20 mean_fwd=+0.3031、circular p=0.0383（raw）；
h5 mean_fwd=+0.0371、p=0.2483。

### cn_stress 重叠率（描述层，mood_cn_stress.csv 可读）

事件日中 state∈{stress, capitulation} 重叠率 = **6.37%**（23/361），同窗基线 3.80%，
**lift = 1.68**——轻度重叠，分歧度与 cn_stress 同属压力族语义。div vs cn_stress level
Spearman = +0.2248（中等正相关，描述性不进族）。cn_stress 覆盖起点 2016-07-21，事件窗
2017-06 起全覆盖（覆盖缺口 0 日）。

### 一句话判定

**分歧度不是经预登记确证的波动领先指标**：仅 event_h20 near-miss（q=0.113）、趋势轨全平、
事件单边（估值侧主导）；按预登记判据记负面结论进 backlog，复活条件 = 2026-12-16 后新数据
holdout 上 event_h20 同号复现；语义上与 cn_stress 压力族合并观察（lift 1.68、ρ=0.22）。

## §证据区（2026-12-16）

- `python -m tests.research_divergence` → **exit 0**（28 check 全 PASS：簇 NaN 处理/双簇缺失不进事件/
  circular_shift 同 seed 同 p/RV20 与 states.py 抽 3 日+全序列一致/expanding 追加未来行历史分位不变）。
- `python -m tests.research_golden` → **exit 0**（maxΔIC=0/maxΔp=0/maxΔq=0，n=60）。
- `python -m tests.governance_gate` → **exit 0**。
- `python -m workbench.research.divergence_run` → exit 0；两次运行 div.json sha256 一致：
  `E6B725F708063E915B63FDBBED54129CB2D0A11EED30CF5EF9E3E971079E9C0F`（seed 确定性复现）。
- 产物：`data/research/divergence/{div.json,div.md,events.csv,trial_entry.json}`；
  trial 条目 id=T_V3_P5（spec_sha1 指向本文档）。
- 污染披露：2019–2026 已被 D4/Tier2/严格切分看过；本阶段无 holdout，全部样本内。