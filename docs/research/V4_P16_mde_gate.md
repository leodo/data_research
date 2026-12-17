# V4 P16 — MDE 准入门禁与连续族扫描池冻结

> 计划：[RESEARCH_PLAN_V4.md](RESEARCH_PLAN_V4.md) §2 · 门禁 `python -m tests.research_mde_gate` exit 0
> 产物：`data/research/mde_gate/admission_log.{json,md}` + `workbench/research/mde_gate.py` · trial_log `T_V4_P16-2026-12-R1`（初版保留）

## 门禁定义

```
ne = n_eff(n_days, horizon)             # workbench.research.stats
mde_ic = mde_ic(ne)                      # 最小可检测 IC（IC 单位）
mde_pp = mde_ic × 100                    # 百分点口径
threshold_pp = ratio × mde_pp            # ratio = 0.5（显式登记）
pass = expected_effect_pp > threshold_pp
pass  → route = continuous_family_admit
fail  → route = extreme_family_or_deferred_pool
```

零网络只读 data/。`n_days` 由 `mood_hs300.csv` 自 2016-01-11 起计 2656 日。

## D1 候选队列（n_days=2656，ratio=0.5）

| 因子 | h | 预期效应 pp | n_eff | MDE pp | 阈值 pp | 预期/阈值 | pass | 路由 |
|---|---:|---:|---:|---:|---:|---:|---|---|
| crowding_share\|h60 | 60 | 5.35 | 44.3 | 41.042 | 20.521 | 0.26 | ✗ | extreme_family_or_deferred_pool |
| crowding_share\|h1 | 1 | 1.58 | 2656.0 | 5.434 | 2.717 | 0.58 | ✗ | extreme_family_or_deferred_pool |
| div20\|h5 | 5 | 3.99 | 531.2 | 12.130 | 6.065 | 0.66 | ✗ | extreme_family_or_deferred_pool |
| margin_participation\|lefttail | 20 | 4.90 | 132.8 | 24.106 | 12.053 | 0.41 | ✗ | extreme_family_or_deferred_pool |
| qschsl\|market_ts | 5 | 1.71 | 531.2 | 12.130 | 6.065 | 0.28 | ✗ | extreme_family_or_deferred_pool |

## 判定

- **D1 队列 0/5 过 MDE 门禁**，连续族扫描池冻结永久化；5 条全部路由极值族/延迟池，不消耗新 BH 族系名额。
- 最近 miss：div20|h5（预期 3.99pp vs 阈值 6.07pp，ratio 0.66）；最宽门禁也是 h1（预期 1.58 vs 2.72）。
- h60 因 60 日重叠使 n_eff 仅 44.3，MDE 高达 41pp（最严门槛）；h1 几乎无重叠 n_eff=2656，MDE 5.43pp（最宽松）仍全灭。
- 与 P15 R1 交叉一致：crowding_share h1 BH q=0.03 统计显著，但 |IC|=0.0158 < 0.5×MDE=0.0288，实用阈值未过。
- 单元测试：`admit(50.0, 2656, 1)` pass=True → continuous_family_admit；`admit(0.1, 2656, 60)` pass=False → extreme/deferred。

## 局限与披露

- `expected_effect_pp` 取自已落盘先验证据（P3/P15 的 IC×100；P13 左尾 asym 仅占位非标准 IC），不是重新估计；门禁对这些先验值高度敏感，属准入初筛而非效应检验。
- 门禁按每个候选逐条评估，不做跨候选/BH 多重校正；其定位是节省未来 BH 功率的基础设施。
- P16 修订 R1 仅更新 prior_evidence 文案以反映 P14 R1 修正（h60 power_insufficient 而非 method_artifact）并换新 trial id；通过/失败结果全部不变（0/5）。
