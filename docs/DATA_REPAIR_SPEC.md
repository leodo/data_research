# 数据补齐与修复规范

适用：本仓库一切数据补齐/修复操作，**包括 clone 用户与其 AI 助手**。
目标：任何人 clone 后按编排自动补齐完整数据；编排补不了的，按本规范人工/AI 补齐，
不野补、不伪造、不把源站打封。

## 0. 总则

1. **官方/权威源优先**，绝不伪造：禁止估算分母、长缺口插值、跨口径冒充。
2. **缺口必须显式**：要么补真值，要么登记降级来源与截止日；禁止静默 `dropna`/`interpolate` 藏缺口。
3. **缓存只增不减**：源站回部分窗口时保留历史段；同日冲突新值覆盖旧值（上游回填修正）。
4. **可复现**：每次修复记录源、口径、时间窗、前后逐日 diff，供独立评审。

## 1. 标准编排（clone 用户首选路径）

- clone 后运行 `python start_site.py`（或 `启动.cmd`）。DAG 38 步按探针自检、增量补齐
  （步数以 `workbench.entry.start_site.STEPS` 为准，`tests.governance_gate` 校验本节数字）；
  不要手动跳步、改探针或改 `step_state.json`。
- 单步手动：`python -m workbench.pipeline.<module>`；失败步骤当日节流，`--force` 手动重试。
- 中断直接重跑即续抓：DONE/RAW、逐股缓存、期权日缓存均断点续抓。
- 首次全量约 2–3 小时（各步耗时见 README「首次启动」）。**不要为了提速去掉节流。**

## 2. 采集纪律（防封禁）

- 逐日/逐券请求**节流 ≥0.35s**；禁止无节流并发连发。
  教训：深交所历史段连发约 574 日后被断连；optbbs 全站 502/超时。
- 失败指数退避 0.5/1/2s、单日 ≤4 次；连续失败 ≥30 次提前停止并保留已抓数据。
- 禁止为「让校验通过」修改口径系数（`K_SZ_TO_ALL` 等）或门禁阈值。
- 源不可达时走该指标**既有降级链**并登记来源与截止日（`QVIX_FALLBACK` 模式），
  页面 source 标注；不得用其他口径冒充官方值。

## 3. 连续性门禁

- 日频序列产出必须过 `workbench.core.audit_daily_continuity`（对照官方交易日历）。
- 长缺口（>7 个交易日）或边界缺口 → **报错停止**；内部短缺口 ≤7 日 → 插值并逐日登记审计 json。
- 禁止绕过：不得删除门禁调用、先 `dropna` 再审计、或把长缺口拆成短缺口分段插值。

## 4. AI 辅助修复协议（编排无法自动补齐时）

**工具优先**：校验与修复已工具化，与编排共用同一套采集核心（设计见 `docs/VERIFY_REPAIR_DESIGN.md`）：

- `python -m workbench.verify --sample --per-stock`：L1 结构 / L2 日历连续性 / L3 出处重抓比对 + 逐股抽样；退出码 0 = 无 FAIL。
- `python -m workbench.repair --dry-run`：只看隔离与重采计划，**零数据写入**（不清理隔离件、不跑 L3 重抓、不写校验报告/manifest）。
- `python -m workbench.repair`：隔离 FAIL 产物（移入 `_quarantine/`，不删除）→ 标脏归属步骤及下游闭包 → 走 `start_site.run_steps` 重采 → 再校验 + 逐日 diff。修复器一行数值都不自己写。死源缓存源不可达时保留不隔离；重采未产出自动回滚隔离件；缺失产物标脏直接重采。
- `python -m workbench.repair --deep`：怀疑大面积坏数据（老版本/AI 野补）时全量重采，2–3 小时，强保证。

以下人工协议仅用于工具覆盖不到的情形（新源接入、口径变更、工具自身报错）：

1. **先复现定位**：跑单步命令拿真实报错；禁止基于假设（如「源被封」）直接动手。
2. **探测源**：单日单接口探测确认可用性与返回格式；多日期/多端点交叉，避免 n=1 下结论。
3. **补前备份**旧产物：`data/_<name>_before_fix.*`。
4. 补齐**走仓库采集函数与编排**；确需新增采集代码的，必须带节流/退避/续抓，并登记进 DAG。
5. **补后验证**：门禁 + 专项测试 + `python -m tests.smoke`；出逐日 diff
   （新增/变更/不变行数），变更行必须仅限目标日期，其余逐值一致。
6. 源与口径写入代码注释/审计文件/页面来源标注。
7. 出**逐条修复结论**（代码锚点、可证伪证据、文件哈希）供评审；未核实项显式披露。

## 5. 已知源保留期与降级（2026-11-29 实测）

| 源 | 状态 | 处理 |
|---|---|---|
| 深交所 `stock_summary_szse` | 2015-01~2021-12 逐日可用 | 换手率深市段；历史不可变 |
| 上交所 `stock_deal_daily_sse` | 2022-01 起可用；2022-02-25 前「股票」汇总列 NaN | 分板（主板A+主板B+科创板）求和回退，与汇总列逐项相等 |
| 上交所 `option_daily_stats_sse`（PCR） | 历史日期可用（2021/2023 实测） | 全量可再生，逐日节流 |
| EM `interest_rate_interbank_em`（SHIBOR 3M） | 2006-10-08 起全历史，单次返回整表 | `get_or_fetch("shibor_3m")` 整抓合并，只增不减；L3 走同一 fetcher |
| 中债 `bond_china_yield`（AAA 5Y / 国债 1Y/5Y/10Y） | 2015-01-04 起；接口单次最多 1 年，按年抓 | 原始长表 `data/cn_stress/cbond_yield.csv` 只增不减；派生 `mood_aaa_spread` / `mood_term_spread`；每次刷新 12 次请求（2015 起逐年），节流 + 重试 |
| EM `fx_hist_em`（USDCNH，可选） | 2010-08 起；push2 会限流 | Phase 0 未纳入主面板；需要时单独重试，不阻塞 `cn_stress` |
| chinamoney `interest_rate_repo_query_cm`（FDR007，可选） | 近 1 年；更长按月分段 | Phase 0 仅上下文；Phase 1 再接 |
| optbbs QVIX（k.csv） | 本机 5 端点不可达（2 个 DNS 已解析失败 + 3 个连接超时，含首页）；存活时给上市日起全历史 | 恐贪主链优先自建IV（交易所官方）；QVIX 缓存只增不减；不可达时登记降级；`build_confirm` 主流程在缓存缺失/滞后且源可达时自动补抓全历史（`auto_qvix_history`） |
| 东财 `fund_new_found_em`（新基金发行） | 密集历史仅 2023-01 起；2023 前仅 1 个残留孤点（2013-08-20），`calc_fx_fe` 已剔除 | 更早历史不可补，页面口径已注明；L3 全重叠 814 日相符确认缓存与源一致 |
| 东财转债逐券历史（RPTA_WEB_KZZ_LS） | 2017 起才有足够样本（`build_cb.py` `LONG_START=2017-01-01`） | 2008–2016 老债不抓，属口径设计而非缺口 |
| 中证1000股指期权波指（`index_option_1000index_qvix`） | 数据源 2026-03-13 后停更（之后全是重复死值），2025-12 起稀疏失真 | 恐贪链已改用自建IV/代理，见 `build_fear_greed.py` 注释；不要试图「补」停更后的值 |
| 中金所 成交持仓排名（期指前20会员） | 2010-04-16 起；2020-03-16 后统一为新格式。`build_futures` 默认全窗口（DEFAULT_DAYS=4200，2010-04-16 上市至今）；旧格式（2020-03 前）排名表前多一段 9 列「会员类别」汇总，`parse_rank_csv` 按排名表头行定位跳过，会员名前缀兼容无「(代客)」后缀 | 补历史用 `--days` 逐日重抓；旧格式解析 2026-12-20 接入（tests.data_governance 双格式夹具 + 逐日结构校验：合约内 rank 降序、前20合计≤类别汇总上限），缺口以 futures_audit.json 为准 |
| 期权收盘链 eod 缓存（分层历史） | 全品种 70 标的；13 个代表品种（`option_core.DEEP_HIST`：cu/al/au/ag/SR/CF/TA/MA/si/lc/m/c/i）+ CFFEX 股指保留全历史；其余品种与 ETF 仅最近 `OPTION_EOD_RETAIN=120` 个交易日窗口层 | 窗口层随 `_prune` 滚动清理（只删窗口外非代表文件，代表/股指历史永不删）；clone 首跑无窗口前历史时 `build_option_chain` 自动回填代表品种全历史；非代表品种历史不回填属口径设计，页面已标注「回看限最近窗口」 |
| 期权三所官方日档源缓存（czce/shfe/gfex） | czce 2017-04-19 起、shfe 2023-01-03 起、gfex 2022-12-26 起逐日整文件 | 只增不减；按日 JSON 缓存断点续抓；日期覆盖索引 `option_chain/index_src_*.csv` 进 REGISTRY 受 L1/L2 门禁；REGISTRY 带 `day_cache` 模板，L3 逐值不符日由 repair 按日隔离重抓（未治愈则索引+源缓存整体回滚），不整目录削历史 |
| 期权 SSE 风险指标源缓存 | 仅最近窗口层（`retain_window=120`），历史不回填 | ETF 历史持仓源不给全量；索引 `index_src_sse.csv` 起点即窗口起点，L2 按窗口内连续性审计；`retain_window` 为机械断言：索引行数 > retain_window+max_gap → WARN（滚动清理可能失效） |
| 期权 DCE 快照缓存（sina） | 官方接口被拦（HTTP 412），无历史源；事件驱动（freq=E） | `cache/dce/YYYYMMDD.json` 逐日快照差分算 oi_chg，首日为 None；不做日历门禁，不做历史回填 |
| 期权东财盘中快照（em jsonl） | 盘中活口径，非权威历史 | `cache/em/YYYYMMDD.jsonl` 保留 7 天自动清理；收盘权威口径以 eod 链为准 |

### 已修复的韧性问题（2026-11-29，clone 自动补齐的前提）

- 换手率深市历史段采集缺失 → `rebuild_turnover.py` 重写：分段路由 + 节流/退避/续抓 + 连续性门禁 + 审计 json。
- 全局跨线程节流 `workbench.core.throttle`（≥0.35s）已接入：逐股宽度/拥挤度、行业、ETF 份额、恐贪个股、转债、期权、PCR、自建IV、QVIX 全历史。
- QVIX 缓存整表覆盖削历史 → 恐贪链与 confirm 均改为只增不减合并。
- 自建IV 失败日冻结空缓存 → 失败不落盘、历史空缓存视为未命中重抓。
- ETF 占比静默 `dropna` 藏缺口 → 先过连续性门禁（范围过滤在门禁之后，避免把真实异常值当缺口插值）+ 审计 json + 连败 30 次退出。
- PCR 逐日循环无节流 → 每日 0.35s + 连败 30 次提前停止。

## 6. 验收

- 连续性审计 0 硬缺口；`python -m workbench.verify --sample --per-stock` 退出码 0；
- 前后 diff 仅目标日期变更；专项测试与冒烟全绿；
- 逐条结论可被独立评审复核；未核实项已披露。

## 7. 新序列准入清单（未来开发强制，防漂移）

任何新增指标/栏目/数据源，落数据前六步缺一不可；`tests.governance_gate` 与 CI 机器强制：

1. **登记** `workbench.verify.REGISTRY`：key/file/value/freq/start(观测起点)/step/refetch/tol/range；
   日频定 max_gap，稀疏/死源显式豁免字段，不得静默放宽；
   逐日目录型源缓存加 `day_cache` 路径模板（repair 按日隔离用），窗口层源加 `retain_window`（超窗机械 WARN）。
2. **fetcher 走 core**：逐日接口逐日节流（throttle 或 sleep 0.35s），full 型一次全历史；
   优先 `core.get_or_fetch`（其键必须已登记，门禁断言）；多列整表走
   `core.guarded_write_frame`（覆盖度守卫 + 只增不减 + 原子写），不再自写守卫/直接 `to_csv`。
3. **写缓存盖章** `core.stamp_manifest`（source/collector/freq/start）；
   派生序列可不盖，由 `run_steps._stamp_step_outputs` 补章（前提：REGISTRY 有 step 归属）。
4. **DAG 步登记** probe（产物日期判据）；日频源加 audit 文件进连续性门禁；depends 写全下游闭包。
5. **补测试**：新 fetcher 的公式/节流/合并只增不减进 `tests.data_governance` 或专项测试；
   新序列进 verify 注册表即自动获得 L1/L2（日频）与 L3（接 refetch 后）。
6. **更新 docs**：DATA_LAYOUT（产物可删性）、本规范源保留期（若死源/稀疏）、README 栏目说明。

中间/raw 缓存（非序列）不进 REGISTRY，但必须在 `tests.governance_gate.RAW_INTERMEDIATES`
白名单登记理由；新增 `mood_*.csv` 未登记且未白名单 = 门禁红。

**缓存新鲜度：mtime 与数据币龄分开（2026-12-05 增）**
`core.get_or_fetch` 默认只看文件 mtime（`max_age_hours`），但「抓取时间新」不等于「数据已覆盖
应有日期」：源在发布前被抓一次，缓存就会被 TTL 冻住一整天（2026-12-04 `mood_hs300.csv` 17:12
抓到 12-03、当晚源已出 12-04，own_iv 拿它当日历，导致 fg / confirm / 日报整条链被 block）。
日频源可在调用点显式传 `expected=clock().expected(lag)` 与 `retry_hours`：缓存末日 < 应到日期时，
即使 mtime 还新也允许重抓，但两次重抓至少间隔 `retry_hours` 小时（抓取成功会 merge 写盘并刷新
mtime，天然形成冷却；失败不写盘，按调度频率重试）。默认 `expected=None`，行为与旧版一致。
这不是自动推断频率：月频/不连续源（如新基金成立日）不要传；T+1 / T+2 源用对应 lag。
首批标注：`hs300`、`fund_index`、`bond10`（lag=0）、`bond_idx`（lag=1，T+1）、`pcr`（0.5h 冷却）；全局开关
`WORKBENCH_NO_DATE_REFRESH=1`，测试见 `tests/core_check.py`。
规则入口见仓库根 [AGENTS.md](../AGENTS.md)（AI 协作者自动读取）；CI 见 `.github/workflows/ci.yml`。
