# V4 P15 — 短视界定向扫描 h1/h3/h5（修订版 R1）

> 计划：[RESEARCH_PLAN_V4.md](RESEARCH_PLAN_V4.md) §2 · 门禁 `python -m tests.research_shorthorizon` exit 0
> 产物：`data/research/shorthorizon/panel_v4_h1h3h5.{json,md}` · trial_log `T_V4_P15-2026-12-R1`（初版保留）
> 代码：`workbench/research/shorthorizon_scan.py`

## 口径

- 窗口 2016-01-11 → 2026-12-16（2656 日）；h∈{1,3,5}；块 bootstrap block=5，n_boot=1200；严格切分 train ≤2023-12-31 / holdout ≥2024-01-02；每因子 3-horizon 独立 BH；MDE 门禁比例 0.5（仅横截面 Track A 计算 n_eff 与 MDE）。
- **Track A（横截面行业级）**：crowding_share（P2 行业拥挤度）的 expanding250 rank pct × 行业相对 hs300 前瞻收益 h 日；`daily_ic` 逐日横截面 Spearman，块 bootstrap IC 均值。
- **Track B（市场时序）**：div20、margin_participation、qschsl、dgz（均为市场级日频序列）× hs300 前瞻 h 日收益；因子统一 lag=1（发布滞后），配对移动块 bootstrap Spearman IC（向量化秩相关实现，统计量不变）。div20 按 iv_term 口径由 own_iv/hs300.csv iv 列 pct_change(20) 构建；margin_participation/qschsl/dgz 取自 factor_matrix.csv 的 `*__pct_exp` 列 lag=1。
- 预登记扫描清单：2 边缘候选（crowding_share、div20）+ 左尾因子（margin_participation、qschsl）(+ dgz 对照) = 15 格。

## 结果（完整 15 行见产物 md）

### Track A — 横截面 crowding_share（3 格）

| h | mean IC | p | BH q | MDE | MDE-pass | train IC | holdout IC | 同号 |
|---:|---:|---:|---:|---:|---|---:|---:|---|
| 1 | −0.0158 | 0.0100 | **0.0300** | 0.0575 | ✗ | −0.0191 | −0.0080 | 是 |
| 3 | −0.0161 | 0.1150 | 0.1150 | 0.0996 | ✗ | −0.0179 | −0.0118 | 是 |
| 5 | −0.0198 | 0.0933 | 0.1150 | 0.1285 | ✗ | −0.0200 | −0.0194 | 是 |

crowding_share h=1 是全扫描唯一 BH 显著格（q=0.03），方向为负（行业拥挤→相对收益反转），train/holdout 同号；但 |IC|=0.0158 低于 0.5×MDE=0.0288，实用显著性门禁未过。h3/h5 不显著但同号。

### Track B — 市场时序（12 格，全部 BH q≥0.05，无显著格）

| 因子 | h1 IC (p) | h3 IC (p) | h5 IC (p) | 同号(h1/h3/h5) |
|---|---|---|---|---|
| div20 | +0.0238 (0.378) | +0.0428 (0.205) | +0.0600 (0.130) | 是/是/否（h5 train −0.0036 翻转） |
| margin_participation | −0.0005 (0.987) | −0.0217 (0.408) | −0.0311 (0.373) | 否/否/否（train 负、holdout 正） |
| qschsl | +0.0012 (0.957) | −0.0095 (0.717) | −0.0171 (0.585) | 否/否/否 |
| dgz | −0.0139 (0.452) | −0.0068 (0.758) | +0.0060 (0.915) | 否/否/否 |

div20 h5 的时序 IC +0.060（p=0.13，q=0.31）为正，与 P14 R1 own_iv div20 h5 IC +0.057 一致，但未过 BH；且 train/holdout 不同号。左尾因子 margin_participation/qschsl/dgz 在短视界对 hs300 前瞻收益全部无显著预测力（p≥0.37），且 train/holdout 符号多数相反。

## 判定

- 15 格中 BH q<0.05 仅 1 格（crowding_share h1），MDE 门禁 0/3 passing，holdout 同号 5/15。
- **边缘候选轨道**：crowding_share h1 统计真实（q=0.03）但效应 0.016 低于实用阈值 0.029；**连续族抢救成功条件「P15 任一格过 BH + holdout 同号 → 升短视界择时触发器卡」仅在统计口径满足（h1），但 MDE 实用门禁未过、且 P14 审计未判 method_artifact/数据问题，连续族整体不具备升卡价值**。
- 左尾因子短视界全灭（Track B 0/12）与 P14 div20 true_null_candidate 共同佐证左尾族短视界无择时价值；但 P13 终考仍待 2028-12-31 的状态条件检验。

## Review 修订（R1）

- 初版只扫了 crowding_share（Track A）+ dgz/qschsl（Track B）=9 格，**遗漏预登记清单中的 div20 与 margin_participation**。R1 补齐 2 因子 × 3 horizon = +6 格，共 15 格；两者数据在盘上可用（factor_matrix.csv 的 margin_participation__pct_exp；own_iv/hs300.csv 的 iv）。
- Track B bootstrap 由逐次 pandas Spearman 循环改为向量化秩相关 + 移动块重采样，统计量定义不变；dgz/qschsl 的 IC/p 与初版在 Monte Carlo 误差内一致（如 qschsl h1 p 0.935→0.957；dgz h5 p 0.898→0.915）。
- 初版 summary verdict 写"短视界存在 BH-significant 信号，连续族短视界未耗尽"；R1 措辞改为"统计显著但未过实用 MDE 阈值 → 仅边缘候选轨道，连续族抢救不成立"，与正文"边缘候选"结论一致。
