# V4 P12 — 顶底标签 lead-lag 验证（修订版 R1）

> 计划：[RESEARCH_PLAN_V4.md](RESEARCH_PLAN_V4.md) §1 · 门禁 `python -m tests.research_leadlag_labels` exit 0
> 产物：`data/research/leadlag_trigger_labels/leadlag_labels.{json,md}` · trial_log `T_V4_P12-2026-12-R1`（初版保留）
> 代码：`workbench/research/trigger_leadlag_labels.py` · 标签审计：[顶底状态标签审计-20261129.md](../../reports/顶底状态标签审计-20261129.md)

## 方法

- 面板 2016-01-11 → 2026-12-16（2656 交易日）；5 触发器（P11 R1）× 4 标签 = 20 组合。
- 标签从 `mood_hs300.csv` 收盘价按审计定义重算：botD/topD = ±20 交易日窗口极值（窗口 41）；botC/topC = ±60 日窗口最低/最高 10% 分位带（窗口 121）。事件数：botD 40、topD 41、botC 182、topC 190（与审计基准率约 1.55% / 7.3% 对账）。
- 距离统计量：d_t = t − 最近一次触发器发射日（含当日，t−fire 的天数）；hit@k = P(d≤k | 标签日) 对比全样本 P(d≤k | 覆盖日)，lift = 两者之比。k∈{1,3,5,10,20}。
- 显著性：两比例差 z 检验（标签日 vs 覆盖全样本，双侧正态 p）+ 标签侧块 bootstrap CI（block=20，n=1200，seed 由 `random_seed("V4_P12", k, n)` 确定）+ 命中率 Wilson 区间。bootstrap 仅用于区间披露，判定用 z 检验 p。注意 botD 类去缺失后 n_label=39 < 2×block=40，`block_boot` 的 lo/hi 返回 None（md 中不显示）；命中率的 Wilson CI 不受此限，R1 起写入 `hit_wilson_lo/hi`。
- 严格切分：train ≤ 2023-12-31 / holdout ≥ 2024-01-02，分别重算 k=5 lift 并比较符号。
- **候选判据**：k=5 处 lift>1 且 双比例 p<0.10 且 标签日命中率>55% 且 **train/holdout lift 同号**（R1 起把计划方法段要求的同号作为硬条件）。不满足但 lift>1 的归弱线索。

## 核心结果（k=5）

| 触发器 | 标签 | n | lift | 命中率 | p | train lift | holdout lift | 同号 | 判定 |
|---|---|---:|---:|---:|---:|---:|---:|---|---|
| cn_stress | botD | 40 | 2.206 | 0.7179 | <0.001 | 2.225 | 2.151 | 是 | **择时触发器候选** |
| cn_stress | botC | 182 | 2.132 | 0.6936 | <0.001 | 2.113 | 2.166 | 是 | **择时触发器候选** |
| cn_stress | topD | 41 | 0.158 | 0.0513 | 0.0003 | 0.228 | — | 否 | 无结构（反向：顶部日极少刚触发压力） |
| cn_stress | topC | 190 | 0.166 | 0.0541 | <0.001 | 0.233 | — | 否 | 无结构 |
| divergence_h20 | botC | 182 | 1.561 | 0.3312 | 0.0006 | 1.520 | 1.623 | 是 | 弱线索（命中率<55%） |
| lefttail_hv_margin | botC | 182 | 1.827 | 0.2869 | 0.0002 | 2.506 | 1.149 | 是 | 弱线索 |
| lefttail_hv_margin | botD | 40 | 1.939 | 0.3043 | 0.055 | 2.940 | 0.637 | 否 | 弱线索 |
| industry_ret_dispersion | botD | 40 | 1.349 | 0.5556 | 0.082 | 1.494 | 0.971 | 否 | 弱线索（train/holdout 不同号，未确认） |
| industry_ret_dispersion | topC | 190 | 1.284 | 0.5291 | 0.0026 | 1.265 | 1.328 | 是 | 弱线索（命中率<55%） |
| iv_inversion | topC | 190 | 1.154 | 0.3308 | 0.286 | 0.951 | 1.448 | 否 | 弱线索 |
| iv_inversion | topD | 41 | 1.017 | 0.2917 | 0.957 | 0.872 | 1.163 | 否 | 弱线索 |

其余 9 组合无结构或弱线索，完整 20 行见 `leadlag_labels.md`。汇总：**候选 2/20（均为 cn_stress 底部类），弱线索 10，无结构 8**。
（初版汇总为候选 3：industry_ret_dispersion×botD 被判候选；R1 加同号硬条件后降为弱线索，候选=2。）

## 判定

- **极值族顶底前提部分证实**：`cn_stress`（压力态触发）领先审计底部标签 —— 底部日 71.8% 落在最近一次压力触发后 5 天内（全样本基线约 32.5%，lift 2.21），botC 口径同向（69.4%，lift 2.13），train/holdout 同号且量级稳定。
- **顶部无结构**：顶部日几乎不在 cn_stress 刚触发之后（命中率 5.1%，lift 0.16，显著低于基线）。这与审计报告"顶部易由朴素趋势基线识别、底部难"的不对称发现一致：压力态触发器补的是底部识别，不是顶部。
- 其余 4 个触发器均未达 55% 命中率；divergence_h20/lefttail_hv_margin/industry_ret_dispersion/iv_inversion 的若干 k=5 lift>1 显著组合只算弱线索，待终考 state-conditional 复评。

## 口径与局限

- 比较基线 P(d≤5 | 覆盖日) 已吸收 cn_stress 高持续性和基础率；但命中率是"归因到最近一次触发"，压力态持续性意味着
  "近期曾恐慌"与"处于底部区域"本身相关，不能单独解释为因果领先。
- 标签定义使用未来 ±20/±60 日窗口（标签自身含前视），仅用于 ground-truth 归类，不用于交易回测。
- p 值使用正态近似，底部类 n=40/182 偏小；bootstrap CI 已给出可供复核。k=5 之外的多 k 网格未做多重校正，判定只看预登记 k=5。
- R1 修订：初版 `_days_to_last_fire` 调试期已修复（未改历史条目）；本次 R1 只改触发器名称与候选判据同号硬条件，核心 lift/命中率数值不变。
