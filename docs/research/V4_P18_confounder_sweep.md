# V4 P18 — 季度混杂扫描 Q4-2026（修订版 R1 + 修复尝试 R2）

> 计划：[RESEARCH_PLAN_V4.md](RESEARCH_PLAN_V4.md) §3 · 门禁 `python -m tests.research_confounder_sweep_q4` exit 0
> 产物：`data/research/confounder_sweep_q4_2026/sweep.{json,md}` · 代码：`workbench/research/confounder_sweep_q4.py`
> trial_log：`Q-CONFOUNDER-SCAN-2026Q4-R1`（supersedes 初版 `Q-CONFOUNDER-SCAN-2026Q4`，初版条目保留不删）、`Q-CONFOUNDER-SCAN-2026Q4-R2`（修复尝试）
> 协议：[CONFOUNDER_AUDIT_CHECKLIST.md](CONFOUNDER_AUDIT_CHECKLIST.md) §四

## 协议步骤

§四季度循环：① 先修复 `data_confounded`/`method_artifact` 条目的混杂源（补采/换口径/换窗口/lag）；② 用修复后的数据重跑原 spec；③ 符号/显著性变化 → 升级复活候选；仍不变 → 降级 true_null。未完成①修复就不能执行②重跑，也不能按③降级。

## 复核结果（按原登记数据源）

| 混淆源 | 原登记位置 | 本轮实测 | verdict |
|---|---|---|---|
| swsresearch 行业 PE **801950** 硬缺口 | `data/industry_pe_sw_audit.json` → per_industry["801950"].hard_gaps | 硬缺口 2017-01-23 ~ 2021-12-10，**n=1188**；`mood_industry_pe_sw_801950.csv` 在整个生命周期 1915 行（审计 n_calendar=3119，覆盖 61.4%），**缺口区间内 CSV 实有 0 行** | **present** |
| P2 **dist_high250** rolling250 毒化 | `V3_P2_cross_section.md` 披露（1058/2655 有效 IC 天） | 按 P2 raw 定义 `ind_close / ind_close.rolling(250).max() − 1` 重建：raw NaN 比例 52.7%；expanding250 分位后 **h20 有效 IC 天 1058/2656 = 39.8% < 50% 阈值**；h60 1035 天；mean IC h20 **+0.0264**、h60 **+0.0293**，与 P2 文档一致 | **present** |

补充：点时归属矩阵以 int16 存储，`-1` 表示无归属（不是 NaN）；daily 宇宙逐日平均缺失率实测 **25.2%**（P2 披露 adj 宇宙 22.0%、daily 25.2%）。初版 `np.isnan` 检查误报 0%。

## 判定

- R1 复核时未做网络采集；随后 R2 修复尝试（见下节）确认官方/同源目前仍取不到缺失数据，repair 仍为 performed=False。
- 因此 §四 step2/step3 不成立：**两个混杂源真实存在且未修复 → N15 / N21 维持 `data_confounded`，不得降级 true_null**。
- **撤回初版 `Q-CONFOUNDER-SCAN-2026Q4` 的"混杂源 absent → N15 dist_high250 降级 true_null"结论**。初版误查数据源：把 `load_industry_closes()`（sw_industries 行业指数收盘价）当作 801950 行业 PE；把 crowding 横截面 std 的 expanding250 有效天当作 P2 dist_high250 rolling250 有效天。初版条目不删（append-only），R1 条目明确其撤回。
- 后续季度扫描：补采/修复两个源后用原 spec 重跑 P2（dist_high250）与 P2c（跨行业行业 PE 口径）再按 §四 step3 判定。

## R2 修复尝试（2026-12-17，联网只读探针，经 `core.throttle` 节流）

产物 `data/research/confounder_sweep_q4_2026/repair_attempt_2026-12-17.{json,md}`，代码 `workbench/research/p18_repair_attempt.py`，
trial_log `Q-CONFOUNDER-SCAN-2026Q4-R2`。

1. **行业 PE 801950 缺口**：直接按 `swindexcode=801950` 向 swsresearch `index_analysis_report` 查询全缺口 2017-01-23~2021-12-10，
   HTTP 200 但 `count=0, rows=0`；连查 801960/801970/801980 亦全部 count=0。→ 官方源缺口仍在，无法补采。
2. **sw_industries 缺失**：逐只调用 akshare `index_hist_sw(symbol=code, period='day')` 最新源重取 31/31 只（只读比较，不改缓存）。
   历史段（≤2026-11-30）缺失 cell 缓存 4911 vs 新源 4911，逐日缺失集合完全一致（每只 23 日左右）；差异仅在最近边界
   （缓存独有 2026-12-16、新源独有 2026-12-07 的单日差异，属数据更新边界不是修复）。→ 同源重取不能填历史缺口。
3. **判定**：两源均无法补 → `any_repaired=false`、repair performed=False。按 §四 step1 未完成，不重跑、不降级，
   **N15/N21 维持 `data_confounded`**。后续唯一路径：待官方源修订或引入已准入的替代行业 PE / 行业指数历史源后重试。

## 对终考口径的影响

- P17 spec 中 N15/N21 的 `data_confounded` 复活条件保持原样（修复 801950 缺口后原 spec 重跑 / 修复 rolling250 毒化后重跑）。
- P11 R1 的 `industry_ret_dispersion` 触发器与此处 P2 `dist_high250` 因子**不是同一变量**，不受本 P18 结果影响；触发器的终考复评照常进行。
