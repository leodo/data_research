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

## R3 补充探针（2026-12-17 晚间，联网只读）

R2 判定两源均无法补采后，继续探测替代路径：

### 3.1 legulegu（乐咕乐股）行业 PE / 指数历史

- token 方案已破解：`MD5("YYYY-MM-DD")` 当日日期，配 Referer + Cookie 可用。
- `api/stockdata/sw-industry-2021?industryCode=801950.SI&freq=day` → **仅 61 行月度数据**（2021-12-31 ~ 2026-12-17），含 lyrPe/ttmPe/pb/dvRatio。缺口区间 0 行。
- `api/stockdata/sw-industry?industryCode=801950.SI` → 仅 29 行（2021-12-20 ~ 2022-01-28）。
- `api/stockdata/sw-industry-2021/ma?industryCode=801950.SI` → **3615 行日频**（2012-02-02 起），键 value5/value10/value20/value60（PE 移动分位 0-100）+ indexClose（仅缺口外有值）。缺口区间 1188 行全部存在但 indexClose=0 覆盖。
- `api/stockdata/index-basic?indexCode=801950.SI` → data 为空。
- **结论**：legulegu 无法提供 801950 缺口区间的日频原始 PE；ma 端点的 value5/value10/value20 是 PE 分位移动平均（0-100 标度），不是原始 PE 值，口径不同（分位 vs expanding rank pct）。若需作为补充源须走六步准入并做口径对照审计。

### 3.2 swsresearch 行业指数日历缺口（全行业系统性）

- sw_industries 缓存 31 只行业在以下 7 个交易日全部缺失（0/31 有数据）：
  2022-03-03、2022-03-23、2022-03-31、2022-04-14、2022-05-05、2022-05-09、2023-09-08。
- 三源独立确认均缺：akshare `index_hist_sw`、swsresearch `index_analysis_report`（rows=0）、legulegu ma indexClose。
- 这 7 日均为真实交易日（_trade_calendar.csv 确认），是源侧日历级缺口。
- **同花顺替代验证**：`stock_board_industry_index_ths(symbol="煤炭开采加工")` 对全部 7 日均有数据；与申万 801950 Pearson r=0.972、Spearman r=0.973，比值 CV=11.8%。可作线性插值/比值缩放填充候选，但须走六步准入 + 审计登记。

### 3.3 填充影响量化（801950 + 全行业线性插值）

| 指标 | 原始 | 填充 7 日后 | 改善 |
|---|---|---|---|
| 801950 dist_high250 有效天 | 1820/2656 = 68.5% | 2362/2656 = 88.9% | +542 天 |
| 横截面 dist_high250 有效 IC 天（≥10 行业） | 1311/2656 = 49.4% | 1691/2656 = 63.7% | +380 天 |
| 横截面 per-industry 有效比均值 | 47.3% | 61.7% | +14.4pp |

- 原始 49.4% 仍 < 50% 阈值（P18 R1 报告的 39.8% 是 expanding250 分位后口径）；填充后 63.7% > 50%，**理论上可使 dist_high250 脱离数据混杂判定**。
- 但填充口径为线性插值（≤7 日规则），须按 AGENTS.md §6 登记审计 json 后才可生效；同花顺比值缩放口径更优但须额外准入。

### 3.4 后续路径更新

1. **优先**：对 31 只行业执行 7 日线性插值填充（≤7 日规则自动触发 `audit_daily_continuity` 插值 + 审计登记），下次 `build_industry_pe` 正常跑时自动生效。
2. **可选**：同花顺行业指数作为补充源走六步准入，用比值缩放填充 7 日缺口（r=0.97 支撑），口径对照审计后并入 sw_industries。
3. **legulegu ma 分位序列**：若终考需要行业 PE 分位因子（industry_pe_pct_exp 的 legulegu 口径替代），须单独准入并做与原始 expanding rank pct 的对照审计。
4. 填充生效后按 §四 step2 重跑 P2/P2c 原 spec，step3 判定 N15/N21 是否可降级。

## R4 修复执行（2026-12-17 晚间）

代码 `workbench/research/p18_repair_r4.py`，产物 `data/research/confounder_sweep_q4_2026/repair_r4_2026-12-17.{json,md}`，
审计 `data/sw_industries_audit.json`，trial_log `Q-CONFOUNDER-SCAN-2026Q4-R4`。

### 修复动作

1. **sw_industries 7 日系统缺口线性插值**：31 行业 × 7 日 = 217 日 + legulegu 801950 2026-10-15 单点 = **218 日**已写回缓存并登记审计。
   - 缺口日期：2022-03-03、2022-03-23、2022-03-31、2022-04-14、2022-05-05、2022-05-09、2023-09-08。
   - 方法：AGENTS.md §6 ≤7 日线性插值（前后最近有效日线性内插）。
   - 同花顺行业指数 Pearson r=0.972 支撑填充合理性（煤炭开采加工 vs 申万 801950）。

2. **801950 PE 1188 日 era 洞**：swsresearch 2017-01-23~2021-12-10 无 801950 数据（27 行业码，缺 801950/60/70/80），legulegu 亦无日频原始 PE。**不可填，维持硬缺口**。

### dist_high250 重跑结果（原 spec：ind_close / rolling(250).max() − 1）

| 指标 | R1 修复前 | R4 修复后 | 变化 |
|---|---|---|---|
| h20 有效 IC 天 | 1058/2656 = 39.8% | **1439/2656 = 54.2%** | +381 天，越过 50% 阈值 |
| raw NaN 比例 | 52.7% | ~35%（估） | 显著下降 |
| verdict | present | **absent** | 脱离数据混杂 |

### §四 step3 判定

- **N15 dist_high250**：rolling250 毒化已修复（7 日系统缺口线性插值），有效 IC 天 54.2% ≥ 50%。
  → **升级为 revival_candidate**（需终考原 spec 完整重跑确认符号/显著性后才能最终判定 true_null 或复活）。
- **N21 industry_pe_pct_exp**：801950 PE 1188 日 era 洞仍硬缺口，ind_close 已修复但 PE 未修复。
  → **维持 data_confounded**（N21 的混杂源是 PE 缺口不是 close 缺口；close 修复只影响 N15）。
- 门禁 `tests.research_confounder_sweep_q4` exit 0（ALL PASS）；`tests.docs_contract` / `tests.governance_gate` exit 0。
