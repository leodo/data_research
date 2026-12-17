# V4 P11 — 触发器登记册与冗余矩阵（修订版 R1）

> 计划：[RESEARCH_PLAN_V4.md](RESEARCH_PLAN_V4.md) §1 · 门禁 `python -m tests.research_trigger_registry` exit 0
> 产物：`data/research/trigger_registry/registry.{json,md}` · trial_log `T_V4_P11-2026-12-R1`（初版 `T_V4_P11-2026-12` 保留）
> 代码：`workbench/research/trigger_registry.py`

## 口径

面板 2016-01-11 → 2026-12-16（2656 交易日）。5 个日频二值极值触发器，各带覆盖窗：

| 触发器 | 定义 | 覆盖起点 | 覆盖天数 | 触发天数 | 基础率 |
|---|---|---|---:|---:|---:|
| cn_stress | `mood_cn_stress.csv` state != calm | 2016-07-21 | 2527 | 522 | 0.2066 |
| divergence_h20 | `divergence/events.csv` 事件日 | 2017-06-02 | 2319 | 361 | 0.1557 |
| lefttail_hv_margin | RV20 expanding pct≥0.70 且 margin balance_ratio expanding pct≥0.90 | 2017-02-20 | 2388 | 198 | 0.0829 |
| industry_ret_dispersion | 31 个申万行业指数日收益横截面 std 的 expanding(250) pct≥0.90 | 2017-01-25 | 2401 | 396 | 0.1649 |
| iv_inversion | eod 期权链 000300 期限结构 slope_pp<0（≥3 档） | 2019-12-23 | 1680 | 249 | 0.1482 |

最强触发器（基础率最高）= **cn_stress**。

## 冗余矩阵与残余 lift

lift = P(A∩B)/(P(A)P(B))（对二元事件等价于 P(A|B)/P(A) = P(B|A)/P(B)，数值对称）。
重叠不足 30 日的组合（divergence_h20 × lefttail_hv_margin）记空。

条件于最强触发器 cn_stress 的残余 lift（= 重叠窗内 P(N|S)/P(N)）：

| 触发器 | 残余 lift | 判据（<1.2 降级复合 / ≥1.5 保留独立 / 中间披露） |
|---|---:|---|
| divergence_h20 | 1.677 | 保留独立验收 |
| lefttail_hv_margin | 1.471 | 中间地带，披露不结论 |
| industry_ret_dispersion | 1.443 | 中间地带，披露不结论 |
| iv_inversion | 0.639 | 降级单一复合触发器候选 |

全 10 对 lift 见 `registry.md`（对称）。部分要点：cn_stress×divergence_h20 1.677、cn_stress×lefttail 1.471、
cn_stress×dispersion 1.443、cn_stress×iv 0.639、divergence×iv 0.597、lefttail×dispersion 2.223、lefttail×iv 0.647、
dispersion×iv 0.876。

## 判定

- **原假设"5 触发器是同一压力信号的冗余投影"部分证伪**：条件结构各异；divergence_h20 在压力日显著更易触发（1.68×）；
  iv_inversion 与 cn_stress 反相关（0.64×，平静日布局语义）降级为 cn_stress 复合组件候选；lefttail/dispersion 中间地带。
- 保留独立验收：divergence_h20；降级：iv_inversion；中间：lefttail_hv_margin、industry_ret_dispersion；cn_stress 为最强锚。

## Review 修订（R1，见 [V4_REVIEW_2026-12-17.md](V4_REVIEW_2026-12-17.md)）

1. **第 4 触发器正名**：初版把 `rets.std(axis=1)` 的行业日收益横截面散布命名为 `dist_high250` 并声称是
   P2 dist_high250 轨。P2 的 `dist_high250` 是 `ind_close / ind_close.rolling(250).max() − 1` 的行业"距 250 日高点距离"
   因子，二者不是同一变量。R1 正名为 `industry_ret_dispersion`，不再与 N15/P2 因子混用；数值不变
   （396 触发、基础率 0.1649、残余 lift 1.443）。
2. **两两 lift 公式修正**：初版 `lift_a_given_b = p_ab / p_a` 实为 P(B|A) 概率而非 lift，两侧不等。R1 改为
   `p_ab / (p_a * p_b)`，两侧同值并通过手算对账断言（容差 0.011，含 4 位舍入误差）。
3. 残余 lift 定义初版已正确（P(N|S)/P(N)），未变。
