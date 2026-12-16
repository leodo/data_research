# V3 P7：IV 期限结构 → 次日/5 日收益（深度门槛制）

> 上位约束：[AGENTS.md](../../AGENTS.md)；规格来源：[RESEARCH_PLAN_V3.md](RESEARCH_PLAN_V3.md) §P7（门槛与族系已锁死）。
> 执行：agent-8，2026-12-16。零网络：只读 `data/option_chain/cache/eod/`（逐日 gz 本地解压）、`data/own_iv/hs300.csv`、`data/mood_data.json`。

## 预登记（2026-12-16T13:05+08:00 锁定，跑数前写死，跑完不改口径）

### 1. 覆盖审计与门槛判定

- 审计对象：`option_chain/cache/eod/` 全部逐日文件（`option_core.iter_day_files` 排序轴，stem=YYYY-MM-DD）。
- hs300 标的候选（以缓存实际值为准）：`000300`（CFFEX IO 股指期权）、`510300`（SSE 沪深300ETF 期权）、`159919`（SZSE 沪深300ETF 期权）。
- 每标的逐日统计 distinct `expiry` 数；门槛 = **最长连续 ≥3 档位天数 ≥ 500**（连续轴 = 缓存日档序列，缺档即断）。
- 主标的选择规则（写死）：最长连续窗优先 → 平局取首见更早 → 再平局取官方 IV 源（sse/cffex）行数多者。
- 门槛过 → 主检验；不过 → 降级 backlog（写清缺什么、何时重跑）。

### 2. 检验规格（过门槛时执行）

- **斜率** `slope_pp` = IV(最近到期档位) − IV(最接近 30 日的档位)，百分点。逐日逐标的计算：
  - 档位腿口径逐字复用 `option_core.aggregate_30d`：T∈[5/365, 1.2] 年、money=K/S∈[0.90, 1.10]、iv∈[0.01, 2.0]（小数）；每档位按 |money−1| 升序取前 12 档，虚值侧优先（C money≥1 / P money≤1，不足 3 档退全量），再取前 5 档，权重 1/(1+(dist/0.01)²) 加权平均 IV；
  - 「最近到期」= 有效档位中 T 最小；「最接近 30 日」= |T−30/365| 最小；两者同一档位时 slope=0（计数披露）；
  - S 取当日 eod 文件 `px[primary]`；缺失日记入披露计数。
- **ΔIV20** `div20` = `own_iv/hs300.csv` iv 列（30D IV，CFFEX IO 现货锚 BS 反推优先、SSE 510300 官方 IV 兜底）的 20 交易日变化率 `pct_change(20)`。
- **目标**：hs300 未来 h 日收益 `y_h = close.shift(-h)/close − 1`，h∈{1,5}；close = `mood_data.json` hs300_close（与 conditional_run/D2 同源）。
- **状态条件**：高波动态 = `states.py` 同公式掩码：rv20 = close.pct_change().rolling(20).std()，rvpct = rv20.expanding(250).rank(pct=True)×100，高波 = rvpct ≥ 70。
- **因子分位变换**：expanding(250) rank pct ×100（`runner.py` pct_exp 同口径）。
- **机器**：`workbench.research.tests.odds.odds_test` 70/30 尾部（effect = mean(y|pct≥70) − mean(y|pct≤30)，×100 为 pp），block boot block=h、n_boot=4000、seed=random_seed("iv_term_p7", factor, state, h, "odds")；循环平移 p = shift_null（诊断口径，保留收益自相关）；族系 = 8 格 BH（`odds.finalize`，alpha=0.05），q<0.05 为显著。
- **方向预登记**（sign=+1，两因子同语义）：「恐慌峰值 → 反弹」——期限结构倒挂（近月 IV > 30D IV，短期恐慌溢价）上尾看涨；ΔIV20 急升上尾看涨。跑完对账实际 effect 符号，无论对错记录。
- **分析窗**：slope、div20、close 三者同时非 NaN 的日子；expanding(250) warmup 消耗前 250 天，有效 n 如实披露；高波状态格在状态日内子集化（前瞻收益在完整 close 上算后再掩码，对齐 conditional 口径）。
- **口径冲突规则**：链数据（forward rebase 后）与 own_iv（现货锚）冲突时以链为准，差异在一致性对照中披露。

### 3. 产物

`data/research/iv_term/{audit.json, termslope.json, termslope.md}`、本文档、trial 条目 `data/research/iv_term/trial_entry.json`（id=T_V3_P7）；测试 `tests/research_iv_term.py`。

## 覆盖审计结果（audit.json）

| 标的 | 有行数天数 | ≥3档位数天 | 最长连续≥3档天数 | 连续窗 | 档位分布 | 源 |
|---|---|---|---|---|---|---|
| 000300 (CFFEX IO) | 1692 | 1692 | **1692** | 2019-12-23→2026-12-15 | 6档×1692天 | cffex 416,946 行 |
| 510300 (SSE ETF) | 124 | 124 | 120 | 2026-06-04→2026-11-27 | 6档 | sse 11,496 行 |
| 159919 (SZSE ETF) | 124 | 124 | 120 | 2026-06-04→2026-11-27 | 6档 | szse |

- 缓存日档总数 2347（2017-04-19→2026-12-15），parse_fail=0。
- 000300 在 IO 上市日（2019-12-23）起**每天恰好 6 个到期日档位**，无一日缺档；与 own_iv/hs300.csv 的 1692 天覆盖逐日吻合。
- 披露：510300/159919 仅 2026-06-04 起有链行（SSE/SZSE 风险指标源近期才覆盖这两标的），远不及门槛，主标的取 000300 无争议。

## 门槛判定

**通过**：主标的 000300 最长连续 ≥3 档位天数 1692 ≥ 500（且 ≥3 档位天数=1692，无断档日）。进主检验。

## 主检验结果（预登记口径跑数后回填，termslope.json）

分析窗：2020-01-21→2026-12-15，n=1672 天（slope/div20/close 三者同时有效；div20 需 20 日滞后故窗起点晚于 own_iv 的 2019-12-23）。格内 n<1672 系 expanding(250) 分位 warmup 消耗前 ~250 天与 h 日标签末段缺失，逐格如实报。

族系 8 格 BH（alpha=0.05）：**n_tested=4，n_gated=4，n_sig_fdr=0，q_min=0.068**。

| factor | state | h | n | n_hi/n_lo | balance | effect_pp | p (block boot) | q (BH) | p_shift (循环平移) | verdict |
|---|---|---|---|---|---|---|---|---|---|---|
| slope_pp | 无条件 | 1 | 1422 | 191/224 | 0.853 | −0.14 | 0.224 | 0.2725 | 0.204 | null（方向与预登记相反） |
| slope_pp | 无条件 | 5 | 1418 | 191/221 | 0.864 | −0.44 | 0.1315 | 0.263 | 0.266 | null（方向与预登记相反） |
| div20 | 无条件 | 1 | 1422 | 383/397 | 0.965 | +0.09 | 0.2725 | 0.2725 | 0.186 | null（CI 排除 min_effect） |
| div20 | 无条件 | 5 | 1418 | 382/395 | 0.967 | **+0.70** | **0.017** | 0.068 | **0.03** | **weak**（raw 显著、BH 未存活） |
| slope_pp | 高波动(RV20分位≥70) | 1 | 154 | 36/13 | 0.361 | −2.24 | — | — | — | insufficient（尾部平衡<0.5，不进族） |
| slope_pp | 高波动(RV20分位≥70) | 5 | 150 | 36/9 | 0.250 | −7.49 | — | — | — | insufficient |
| div20 | 高波动(RV20分位≥70) | 1 | 154 | 77/24 | 0.312 | +2.52 | — | — | — | insufficient |
| div20 | 高波动(RV20分位≥70) | 5 | 150 | 77/22 | 0.286 | +8.85 | — | — | — | insufficient |

高波状态披露：mood hs300_close 长历史 2002-01-04→2026-12-15（6052 天），rvpct≥70 全历史占比 23.8%，但 2020-01-21→2026-12-15 窗内仅 13.2%（220/1672）——2008/2015 崩盘把 expanding 阈值抬高，近期低波 regime 下高波态天然稀疏。叠加状态日子集化后 n≈150，尾部平衡门（odds 层 balance≥0.5）结构性拦截 4 个条件格，不进 BH 分母。这是诚实的小样本状态，不解读格内效应量级。

## own_iv 单点 IV vs 链算 30D IV 一致性对照

重叠 n=1672 天：**Pearson ρ=0.985，Spearman ρ=0.9765，均值差 +0.055pp**（own_iv − 链算）。
口径披露：own_iv = CFFEX IO 现货锚 BS 反推优先（SSE 510300 官方 IV 兜底，本窗内实际全部走 CFFEX）；链算 iv30_chain = 同链行经 aggregate_30d 口径（cffex 行已按 parity 远期 rebase）。现货锚 vs 远期锚在 30 天聚合层面差异可忽略（0.055pp），远低于设计门禁的 0.5pp 容忍带。冲突时以链为准的规则在本窗未被触发（两口径实质一致）。

## 假设对账与判定

预登记方向：slope 与 div20 均 sign=+1（恐慌峰值→反弹）。对账（8 格全报）：

- **div20 方向全部相符**（4/4 格 effect 为正）：IV 20 日急升上尾 → 次日/5 日偏涨，唯一 raw 显著格 div20|无条件|h5（p=0.017、p_shift=0.03）同号 +0.70pp，语义=「波动急升是短期反弹触发器」与预登记一致；但 BH q=0.068≥0.05，未存活。
- **slope 方向全部相反**（4/4 格 effect 为负，−0.14~−7.49pp）：期限结构倒挂（近月 IV>30D）上尾 → 后续偏**跌**而非反弹——倒挂是动量/延续语义，不是底部语义。无统计显著（q≥0.26 / 条件格 gated），只记方向不记效应。

**判定：过门槛（1692 天连续 ≥3 档位），主检验 8 格 BH 0 存活 → 负面结论登记。**
复活条件（写死进 trial 条目，不反复调参）：
1. div20|h5 无条件是唯一 weak 格：2026-12-16 后新数据积累 ≥120 交易日按同口径重跑，q<0.05 且 ≤2023 / 2024+ 严格切分 holdout 同号 → 升候选卡；
2. slope 倒挂动量语义：若高波状态日累计 ≥300（平衡门可通过）重测 slope|高波动；否则不解读；
3. 高波条件轨本窗结构性欠功效（13.2% 状态日占比 × warmup），N3 教训优先——状态日不足时一切格内数字仅登记不结论。

## 产物与门禁

- `data/research/iv_term/audit.json`（覆盖审计全数字 + 5 日抽样对照）、`termslope.json`（8 格 + 一致性 + 对账）、`termslope.md`、`trial_entry.json`（id=T_V3_P7）
- 本文档；测试 `tests/research_iv_term.py`
- 门禁退出码（2026-12-16 实跑）：`python -m tests.research_iv_term` = **0**（ALL PASS，30 检查）；`python -m tests.research_golden` = **0**（60 格全一致，maxΔIC=0）；`python -m tests.governance_gate` = **0**（ALL PASS，11 节）。
