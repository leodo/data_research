# data/ 目录说明

`data/` 是**派生产物**，已被 `.gitignore` 排除，不入库；删掉后可由构建链重新生成，
但部分逐股缓存重建很慢（全 A 成交额/收盘价各约 33 分钟起、成分股强度约 13 分钟、ETF 份额约 17 分钟，全局节流 0.35s/请求）。
因此日常不要清空 `data/`，只清理明确可再生成的坏缓存。
**补齐/修复操作（含 AI 辅助）遵循 [DATA_REPAIR_SPEC.md](DATA_REPAIR_SPEC.md)。**

现状（2026-11-30）：约 **1.61 GB / 2.98 万文件**；实时数字运行 `python tools/data_stats.py`（文档不再写死）。
其中 `option_chain` 已从 5.4GB 压到约 0.46GB；`stock_daily` 与两个 legacy 逐股目录并存是迁移期重复，
legacy 保留 30 天后删除，届时约 1.16GB。

## 目录结构

```
data/
├─ *.csv                     源端缓存（mood_*.csv / strength_*.csv / cb_history.csv 等）
├─ *.json / *.js             页面数据产物（mood_data、index_data、cb_data、confirm_data…）
├─ last_update.json          启动器最近一次更新的汇总标记（人读用，判据已不依赖它）
├─ step_state.json           启动器逐步骤当日尝试次数与结果（失败节流用）
├─ module_catalog.json       模块化首次引导清单（各模块依赖/边际数据量/是否需 consent；可重建）
├─ module_build_status.json  模块按需构建的进度状态（运行时产物，不入库）
├─ sw_industry_cons.json     申万一级行业成分映射（31 行业 / 约 4900 只；可重建）
├─ sw_industry_hist.json     申万点时行业历史（5944 只 / 12942 条变更，消除前视偏差；可重建）
├─ stock_daily_adj/          后复权收盘价缓存（腾讯 hfq，date+close；回测底座，独立 asset，不入共享层）
├─ stock_daily_adj_bad/      复权坏文件隔离区（bj 残留 / 负价 / >50% 跳空；禁删，可追溯）
├─ delisted/                 退市股历史池（list.json + 逐股 hfq 收盘 + quality.json 跳空标记；与看板隔离）
├─ delisted_bad/             退市股坏文件隔离区（腾讯 hfq 源返回负价；禁删，可追溯）
├─ sector_crowding.json/.js  板块韭菜浓度页面产物（纯派生，零网络；可重建）
├─ sector_crowding_full.json/.js  板块浓度全量回退产物（?full=1 才加载；纯派生）
├─ em_sector_flow.json  东财板块小单资金流源缓存（datacenter RPT_INDUSTRY_FUNDFLOW；只增不减合并；可重建约 129 请求）
├─ em_sector_flow_audit.json  板块资金流连续性审计（对照交易日历，只审计不插值）
├─ sector_emflow.json/.js  板块散户资金脉冲页面产物（申万一级聚合；纯派生自源缓存）
├─ storage_report.json/.js   数据体检报告（只读扫描 data/ 元数据 + manifest；可重建，零网络）
├─ _trade_calendar.csv       官方交易日历缓存（7 天有效，供无网络校验复用）
├─ _manifest.json            数据出处清单（源/采集函数/git commit/校验章）
├─ _verify_report.json       校验器最近一次报告（L1/L2/L3 + 逐股抽样）
├─ _repair_log.json          修复器最近一次日志（隔离件/重采计划/逐日 diff）
├─ odds_audit.json / .js     研究引擎赔率审计产物（五态判定；可重建）
├─ ic_audit.json / .js       IC 研究产物（runner_alt）
├─ event_audit.json / .js    事件研究产物（runner_alt）
├─ odds_audit_zz500/zz1000   多指数赔率产物（可重建）
├─ verifiability.json/.md    研究引擎可验证性地图（71 序列 n_eff/MDE/balance）
├─ pooling.json/.md          研究引擎组级 DL 合并
├─ research_cards.json/.js   研究校验卡片元数据（可检验性/赔率五态/IC；daily 构建时由 cards.publish 自动发布）
├─ research/coverage.json    研究覆盖矩阵（每条 testable 的 odds/IC/event 测过什么/缺什么；可重建）
├─ research/coverage_audits/ 覆盖扩展 exploratory 汇总与独立 audit（不覆盖主 audit；可重建）
├─ signal_panel.csv / positions.csv  研究信号导出（PIT 分位 + 70/30 示例位置；按需生成，不进 DAG）
├─ research/runs/<run_id>/   研究跑批 manifest / results.csv / report.md（派生；可删）
├─ research/refresh_state.json  研究周频刷新状态（last_week / 完成项 / 可删）
├─ research/snapshots/<sha256>/  研究输入快照（panel/benchmark/calendar；审计证据，B 类，默认保留）
├─ research/audits/<experiment>/  覆盖前旧 audit 归档（append-only，B 类，不删）
├─ research/family/<id>.json    全局试验族 FDR 报告（可重建）
├─ base_assets_status.json      回测底座状态（adj/delisted/sector_hist；可重建）
├─ stock_daily_adj/_index.json  后复权底座索引（n_files/last_date/coverage；可重建）
├─ delisted/index.json          退市池索引（n_codes/last_date；可重建）
├─ ops_status.json              运维状态快照（最近一轮/步骤/告警；可重建）
├─ alerts.jsonl                 告警历史（append-only；可删）
├─ _base_assets.lock            底座维护跨进程锁（运行时；可删）
├─ _runs/watchdog.log           守护进程日志（运行时；可删）
├─ _runs/watchdog_state.json    守护退避/熔断状态（运行时；可删）
├─ _runs/module_<id>.log        模块按需构建日志（运行时；可删）
├─ _quarantine/              修复隔离件（坏产物移入不删除，保留 30 天）
├─ stock_daily/              统一逐股日线缓存（date,close,amount,volume；2026-11-30 起默认）
├─ breadth_prices/           旧版逐股收盘价缓存（legacy，只读保留 30 天）
├─ crowding_amounts/         旧版逐股成交额缓存（legacy，只读保留 30 天）
├─ sw_industries/            31 个申万行业缓存（低估行业指标）
├─ cb_cache/                 可转债逐券估值与长历史缓存
├─ us_dark/                  暗盘行情快照（latest.json + snapshots/YYYYMMDD.jsonl.gz）
├─ daily_reports/            每日报告历史（YYYY-MM-DD.json + index.json），供页面日期切换
├─ own_iv/                   自建IV：own_iv.json/js、各标的 csv、cache/（SSE 日缓存 + CFFEX zip）
├─ futures_holdings/         期指持仓：cache/YYYYMMDD/（rank_IF..IM.csv + quote.csv 逐日源缓存）、
│                            index.csv（日期覆盖索引，verify L1/L2 用）
├─ futures_history/          期指持仓回看：YYYY-MM-DD.json（逐日截面/会员明细，页面按需 fetch）、
│                            index.csv（日期覆盖索引，verify L1/L2 用）
├─ futures_spot/             现货指数日K收盘缓存：hs300/szse50/zz500/zz1000.csv（date,close；
│                            东财 push2his 全历史一次请求，只增不减合并 + stamp_manifest）
├─ futures_premium/          期指升贴水：index.csv（逐日四品种合约行数覆盖索引，verify L1/L2 用）
├─ futures_premium.csv       升贴水日频宽表（date + 四品种 basis/basis_rate/annual/价格/期次，派生自 futures_holdings 缓存 + futures_spot）
├─ futures_premium_data.json/js  升贴水页面产物（window.FUTURES_PREMIUM_DATA：最新合约表+最划算标记+当月历史走势）
├─ futures_premium_audit.json    升贴水连续性审计（presence 口径，与 futures_audit 同窗口）
├─ option_chain/             波动率曲面：option_chain.json/js（最近两日全链）+ cache/eod/（逐日链，2026-11-30 起 gzip）、
│                            cache/sse/（SSE 原始风险指标）、cache/em/（盘中快照 jsonl，7 天清理）、live.json、
│                            cache/czce|shfe|gfex/（商品官方日档整文件按日缓存，gzip）、cache/dce/（sina 快照逐日积累，日增差分用）、
│                            cache/oi_stats/（官方每日汇总持仓信任锚）、cache/_compressed_index.json（压缩清单/回滚用）、
│                            index_eod.csv / index_src_*.csv（日期覆盖索引，REGISTRY L1/L2 门禁用）
├─ etf_share_wide.csv         36 只宽基 ETF 份额宽表（date + 36 代码，单位份；沪市交易所日频 + 深市 TDX F10 回填，只增不减）
├─ etf_share_index.csv        按 13 个指数分组的份额（亿份，REGISTRY 序列）
├─ etf_share_total.csv        36 只合计份额（亿份，REGISTRY 序列）
├─ etf_share_tdx_cnfebd.csv   通达信 F10 日频份额原表（code,date,shares,change_wan,change_pct；万份→份，需本机终端）
├─ etf_share_quarterly.csv    东财 F10 季末份额锚点（date,code,shares_yi；季末口径，不进日频图）
├─ etf_share_audit.json       份额宽表日期覆盖审计（深市起点/硬缺口，T+1 口径）
├─ etf_share_anchor.csv       人工录入的季报持有人锚点（可缺省；不是日频源）
├─ etf_price_daily.csv         36 只宽基 ETF 价格日频表（date,code,close；新浪收盘，只增不减，build_etf_day 收盘/涨跌基准）
├─ etf_day.js / .json          宽基 ETF 当日一览产物（window.ETF_DAY_DATA，36 只：成交额/涨跌/半小时分箱/较平时/份额变化；盘中档 complete=False 每小时重算）
├─ etf_day_index.js            逐日当日一览索引（20 个交易日倒序，日期命名的 .js 清单）
├─ etf_day/                    逐日当日一览归档（YYYYMMDD.js，只增不减；--date 按日重建）
├─ etf_structure.js / .json    宽基 ETF 份额结构产物（血缘/分组走势/近 21 日净买卖/留存比表；零网络派生自 etf_share，复盘第 8 节结构层）
├─ cache/etf_day/              tdx_bins_<code>_<date>.json：TDX 历史分笔半小时分箱源缓存（只增不减）
├─ cache/etf_tick/             逐笔弹框磁盘缓存（YYYYMMDD/<code>.json，last_seq 续采；服务进程内状态）
├─ refresh_obs.jsonl           定时/启动探针观察日志（每行 JSON：step/own/exp/src + build 结果；时窗学习的唯一输入，启动时截断到最近 5000 行）
├─ refresh_windows.js / .json  自适应刷新时窗产物（每步 p10/p90 到达时窗，零网络由 refresh_obs 重算；刷新收尾自动更新）
├─ mood_turnover_audit.json   换手率连续性审计（插值日/硬缺口/抓取失败）
├─ mood_below_net_audit.json  破净率连续性审计（乐咕乐股源内 16 个发布日缺失，插值日逐日登记）
├─ mood_breadth_audit.json    市场宽度日期覆盖审计（presence-only；按最小股票数丢日登记）
├─ mood_crowding_audit.json   交易拥挤度日期覆盖审计（presence-only）
├─ option_eod_audit.json     期权 eod 链连续性审计（硬缺口/插值登记，DAG 探针升级判脏用）
├─ cn_stress/                中债收益率曲线原始长表（cbond_yield.csv，按年抓取、只增不减）
├─ cn_stress_audit.json      A 股压力面板连续性审计（短缺口插值逐日登记）
├─ mood_industry_pe_sw_<801xxx>.csv  申万一级行业 PE 日频×31（swsresearch index_analysis_report，T+1 早晨发布口径 lag=1；只增不减合并）
├─ mood_market_pe_sw_a.csv    市场 PE 对照列（申万市场表征 801300 沪深300 PE，同源同口径）
├─ industry_pe_sw_audit.json  行业 PE 连续性审计（逐行业对照官方日历；短缺口≤7 日插值逐日登记；顶层 hard_gaps 收最近 120 日窗口）
├─ market_pe_sw_a_audit.json  市场 PE 连续性审计（平面结构含 hard_gaps）
├─ index_px/                指数价格缓存（sz399006/sh000852/sh000905 日线收盘；恐贪链 fetch_index 抓取盖章）
├─ _research/               研究层派生目录（cn_stress/global_stress/margin_detail_daily.csv 等；零网络纯派生，agent-7 2026-12-18 登记）
└─ _yahoo/                   跨市场对照用的少量外部数据
```

## 哪些能删、哪些别删

| 类别 | 例子 | 处理 |
|---|---|---|
| 页面数据产物 | `mood_data.json/js`、`index_data.*`、`confirm_data.*`、`factor_matrix.*`、`daily_report.json/js` | 可重生成；删前确认构建链能跑 |
| 每日报告历史 | `daily_reports/YYYY-MM-DD.json` + `index.json` | 可重生成；删掉会丢历史日期，页面只保留最新 |
| 自建IV | `own_iv.json/js`、`own_iv/*.csv`、`own_iv/cache/` | 可重生成；缓存删后首次约 16–20 分钟（逐日节流） |
| VIX 面板 | `vix_panel.json/js`（约 287KB） | 由 `own_iv.json` + `index_data.json` 生成，可删可重建 |
| A 股压力面板 | `mood_cn_stress.csv`、`cn_stress.json/js`、`cn_stress_audit.json`、`cn_stress/cbond_yield.csv`、`mood_shibor_3m.csv`、`mood_aaa_spread.csv`、`mood_term_spread.csv` | 全部可重生成；中债原始表删后重抓约 12 次请求（~10 秒），SHIBOR/AAA/期限利差由 `get_or_fetch` 重建；`mood_qvix` 等死源缓存不在此列 |
| 波动率曲面 | `option_chain.json/js`、`option_chain/cache/` | 可重生成；eod 链删后重跑约 1.5 分钟，CFFEX/商品三所**代表品种**历史用 `--backfill`（clone 首跑无窗口前历史时自动回填）；非代表品种仅最近 120 日窗口（分层历史，随窗口滚动清理）；cache/dce 删后日增从首日起重新积累 |
| 期指持仓 | `futures_data.json/js`、`futures_net.csv`、`futures_audit.json`、`futures_holdings/cache/`、`futures_history/` | 可重生成；缓存删后首次全量回填（2010-04-16 上市至今约 4000 交易日，每日 5 请求节流 0.35s）约 2 小时，回看快照零网络约 5–8 分钟（约 220MB），之后日增 1–2 日约 10 秒；`futures_holdings/index.csv`、`futures_history/index.csv` 可重建 |
| 期指升贴水 | `futures_premium_data.json/js`、`futures_premium.csv`、`futures_premium_audit.json`、`futures_premium/index.csv`、`futures_spot/*.csv` | 可重生成且几乎零成本：期货行情复用 `futures_holdings/cache/`（不重复抓中金所），现货仅东财 4 次全历史请求（缓存删后重抓约 10 秒）；`futures_spot/*.csv` 只增不减合并，删后从东财全历史重建无损失 |
| 期权覆盖索引/审计 | `option_chain/index_eod.csv`、`index_src_*.csv`、`option_eod_audit.json` | 可重生成（`build_option_chain` 每次运行重写）；是 REGISTRY L1/L2 与 DAG 硬缺口判脏的依据，不要手改 |
| 源端缓存（便宜） | `mood_*.csv` 里的日频汇总 | 可删，重抓几分钟 |
| 宽基 ETF 份额 | `etf_share_wide.csv`、`etf_share_index.csv`、`etf_share_total.csv`、`etf_share_tdx_cnfebd.csv`、`etf_share_quarterly.csv`、`etf_share_audit.json` | 可重生成但**慢**：沪市 10 只 2018 起逐日回填约 2168 次请求（≈17 分钟）；深市约一年日频来自本机通达信 F10，无终端时会降级为官网当日快照；更早深市无免费日频源，删掉宽表会永久丢失该段历史，尽量只补不删 |
| 宽基 ETF 当日/结构 | `etf_day.js/.json`、`etf_day_index.js`、`etf_day/YYYYMMDD.js`、`etf_structure.js/.json`、`cache/etf_day/`、`cache/etf_tick/` | 可重生成：当日一览 `build_etf_day --date <YYYYMMDD>`（盘中档 complete=False 每小时重算，收盘后以 TDX 分笔重算全天口径）；份额结构 `build_etf_structure` 零网络派生；`cache/etf_day/` 为 TDX 分笔源缓存、`cache/etf_tick/` 为逐笔弹框磁盘缓存，删后下次构建/打开自动重建 |
| 刷新观察/时窗 | `refresh_obs.jsonl`、`refresh_windows.js/.json` | `refresh_windows.*` 可零网络重算（`python -m workbench.pipeline.build_refresh_windows`，刷新收尾也会自动更新）；`refresh_obs.jsonl` 是时窗学习唯一输入，删后需重新积累数日样本，期间回退固定整点档 |
| 源端缓存（源站当前不可达） | `mood_qvix.csv`、`fear_greed_qvix_*.csv` | **不要删**：optbbs 2026-11-29 实测超时，2015 起历史仅存本地缓存；恐贪主链已优先自建IV，QVIX 仅作对照/降级 |
| 换手率审计 | `mood_turnover_audit.json` | 可重生成；登记插值日、硬缺口与当日抓取失败，连续性门禁的产物 |
| 破净率审计 | `mood_below_net_audit.json` | 可重生成；登记乐咕乐股源内缺失的 16 个交易日的插值日期，重跑 `build_below_net` 即重建 |
| 行业 PE 缓存 | `mood_industry_pe_sw_*.csv`、`mood_market_pe_sw_a.csv`、`industry_pe_sw_audit.json`、`market_pe_sw_a_audit.json` | 可重生成（swsresearch 源在线）；重跑 `python -m workbench.pipeline.build_industry_pe`；审计登记插值日与硬缺口窗口 |
| 治理元数据 | `_manifest.json`、`_verify_report.json`、`_repair_log.json`、`_trade_calendar.csv` | 可重生成；manifest 删后已有数据会被校验器标「出处未知」WARN，重采或校验后恢复 |
| 修复隔离件 | `_quarantine/<name>.<UTC时间戳>` | 保留 30 天自动清理；是修复前旧数据的唯一备份，评审期内**不要手动删** |
| 源端缓存（昂贵） | `breadth_prices/`、`crowding_amounts/`（各 5579 只） | **不要直接删**，重建约 20 分钟/类；迁移后只能由 `tools/legacy_cleanup.py --apply --yes` 移入 `_legacy_archive`（保留 30 天，可恢复），并要求 stock_daily 覆盖 ≥1000 只、dual=0、30 天未更新 |
| 基线对照快照 | `_snapshots/<名称>/`（如 `P2_BASE_FINAL`、`W0`、`R1_02_*`；每目录约 70 文件 5.8MB，mood_data 等 canonical 产物的历史副本） | **`legacy_cleanup.py` 不管这一段**（它只覆盖上面两个逐股缓存目录）。到期归档走 `tools/snapshot_cleanup.py`：按目录内**最新 mtime** 计龄，满 30 天才算到期，默认保护当前基线 `P2_BASE_FINAL`；`--apply` 还需 `--yes`，只 `shutil.move` 进 `_legacy_archive/snapshots-<时间戳>/`（可恢复，不删除）。2026-12-12 实测：9 个目录 649 文件 56.1MB，其中 8 个 46.0MB 于 12-31 前后到期 |
| 回测底座 | `stock_daily_adj/`、`delisted/` | 可重建但贵（首次约 30 分钟 / 逐股抓取），**不建议删**；`build_adj_close --repair` / `build_delisted` 断点续抓；看板不消费，删了只影响严谨回测 |
| 回测坏文件隔离 | `stock_daily_adj_bad/`、`delisted_bad/` | **禁删**（评审期）：源数据异常的保留证据，`--repair` 自动隔离而非删除；确认源端修复后再按策略清理 |
| 中间研究产物 | `_conditional_probe.json`、`rolling_origin.json`、`trial_log.json`、`odds_audit*.json/.js`、`ic_audit.*`、`event_audit.*`、`verifiability.json/.md`、`pooling.json/.md`、`research_cards.json/.js`、`signal_panel.csv`、`positions.csv`、`research/runs/`、`research/snapshots/`、`research/audits/`、`research/family/`、`base_assets_status.json`、`ops_status.json` | 可保留，供报告复现；研究产物可由对应 `workbench.research.*` 重建；快照/审计归档是复现证据，默认不删；`signal_panel.csv`/`positions.csv` 按需导出（不算 PnL、不进 DAG）；`research/runs/` 可删 |
| 暗盘快照 | `us_dark/snapshots/`（每日 jsonl.gz，gzip 压缩） | 保留 7 天，脚本会自动清理 |
| 坏缓存 | `mood_all_pe.csv`、`mood_total_mv.csv`、`pcr_recent_probe.csv` | 已知历史遗留，无消费者，可删 |

## 命名约定

- **源缓存**：`mood_<指标>.csv`、`strength_<指数>_cache.csv`、`<源>_cache.csv`；逐日多文件源用 `<栏目>/cache/YYYYMMDD/`（如期指、期权）；宽基 ETF 份额用 `etf_share_*.csv`，季末口径单独一张表，不与日频混名；
- **页面产物**：`<栏目>_data.json` + 同名 `.js`（`window.XXX_DATA=…`），两者内容必须一致；
- **压力面板**：`mood_cn_stress.csv` + `cn_stress.json/js`；中债原始长表 `cn_stress/cbond_yield.csv`（固定文件名，不按日分文件）；
- **逐股缓存**：`data/breadth_prices/<code>.csv`、`data/crowding_amounts/<code>.csv`，按代码分文件便于断点续抓；
- **快照/日志**：`data/us_dark/snapshots/YYYYMMDD.jsonl.gz`，一行一次 5 秒快照（gzip 压缩；2026-12-12 实测：单日 1.4–8.6MB、均值 5.3MB/日，7 天保留窗口含边界最多 8 个文件、合计约 41–45MB）；
- **临时探针输出**：以 `_` 开头（如 `_conditional_probe.json`），便于和正式产物区分；
- **研究产物**：`odds_audit.json` + 同名 `.js`（`window.ODDS_AUDIT`）；跑批明细落 `research/runs/<run_id>/`，不按日期命名，不带源缓存含义。

## 与代码的对应关系

- `workbench.paths.DATA` 指向本目录；构建脚本只通过它读写，不写死相对路径；
- 页面通过 `<script src="data/xxx.js">` 读取 `.js` 产物（`web/` 页面对应 `../data/xxx.js`）；
- `start_site.py` 的新鲜度判断按 `STEPS` 里每一步登记的 `probe` 读取自己的产物日期（`mood_data.json` 的 `data_date`、`cb_data.json` 的 `meta.date`、`futures_data.json` 的 `meta.data_date`、各 `mood_*.csv` 的末行日期等），与「最近已收盘交易日回退 lag 个交易日」比较后决定该步是否执行；`last_update.json` 与 `step_state.json` 只作汇总与失败节流，不参与「今天是否已更新」的判定；
- `data/` 不入库，因此目录说明放在 `docs/`，不要试图在 `data/` 里放需要版本控制的文件。

## 备份建议

- 只需要备份 **源缓存中昂贵的那几类**（`breadth_prices/`、`crowding_amounts/`、`cb_cache/history.csv`）与
  `last_update.json`；页面产物可由构建链重建。
- 结构重构（见 `REFACTOR_PLAN.md`）**不移动 `data/`**；若未来要分层，先做兼容读取再迁移。
