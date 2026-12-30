# 宽基 ETF 份额监测：顶层设计（待实施）

状态：**已实施**（2026-12-08）。本文是把「16 只国家队常买宽基 ETF 的份额」接入本仓库的设计与实施记录；所有数据能力均已在本环境实测，未实测项显式标注。实施差异见 §9。

## 1. 目标与用户问题

用户要回答：**国家队是否把宽基 ETF 仓位回补到了足够水平？**

可公开观测的是**份额**（一级市场净申赎的结果），不可公开观测的是**谁在申赎**（持有人明细只到季度）。因此本功能只做两件事：

1. 展示宽基 ETF 的**份额走势**（按指数分组、各组独立折线不堆叠），看各类份额的长期变化（2026-12-20 起由堆积面积图改为独立折线：堆积顶边会把图例里保留的其他组累加进最上层组的读数）；
2. 展示**当前份额 / 历史峰值份额**的「留存比」，作为「离满仓还差多少」的可证伪刻度。

**明确不做**：不推断「国家队今天买了多少」、不把份额变化归因到汇金、不给买卖建议。季报汇金持仓只作季度锚点对照，且必须标注为推断下界（见 §6）。

## 2. 数据能力实测结论（2026-12-08）

标的清单（来自用户图）：

| 指数 | ETF（代码） |
|---|---|
| 沪深300 | 华泰柏瑞 510300、易方达 510310、华夏 510330、嘉实 159919 |
| 上证50 | 华夏 510050 |
| 中证500 | 南方 510500、嘉实 159922 |
| 中证1000 | 南方 512100、华夏 159845 |
| 科创50 | 华夏 588000、易方达 588080 |
| 创业板 | 易方达 159915 |
| A500 | 华夏 512050、华泰柏瑞 563360、国泰 159338、南方 159352 |

实测结果：

| 交易所 | 接口 | 历史回填 | 当前覆盖 | 结论 |
|---|---|---|---|---|
| 上交所（10 只） | `query.sse.com.cn/commonQuery.do` `sqlId=COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L` | **可**，带 `STAT_DATE=YYYYMMDD` 逐日取；一次返回 763 只，字段 `SEC_CODE` / `TOT_VOL`（单位**万份**） | 10/10 命中 | 全历史可回填，与现有 `build_etf_ratio.py` 同源（它用 `ak.fund_etf_scale_sse(date)`，内部就是此接口） |
| 上交所直连修复（2026-12-18） | 同上端点自调 `requests`（补 timeout/重试，弃 akshare 无超时裸调） | `TOT_VOL` 万份 ×10000 → 份；**此前 akshare 路径把万份原样写进宽表当份用（1e4 倍错）**，2026-12-18 全历史重抓覆盖沪市列修复；对方 Worker `shares_10k`×10000 同口径佐证 | 21/21 命中 | 单位门禁进契约测试；近 21 日 flow 与对方页面 54.1/54.2 亿对齐不受影响（近段本由 TDX 正确单位填充） |
| 深交所官方 xlsx 当日直连（2026-12-18） | `www.szse.cn/api/report/ShowReport` `CATALOGID=scsj_fund_jjgm` `TABKEY=tab1` `jjlb=ETF` `SHOWTYPE=xlsx`（xlsx 可用、JSON 返回 500） | **可（日频、当日发布）**：`基金规模(份)` 单位已是份不得再乘；近 12 交易日窗口逐次覆盖合并，当日发布当槽即得 | 14/14 命中 | 与对方 refresh.py `_szse_scale` 同参数同单位；TDX 仍作历史回填与降级 |
| 深交所快照降级 | `ak.fund_etf_scale_szse()` → `fund.szse.cn/api/report/ShowReport` `CATALOGID=1000_lf` | **官方接口不可**：无日期参数，只返回当日快照；历史由 TDX 回填 | 6/6 命中 | 仅在 TDX 与 xlsx 均不可用时降级使用 |
| 通达信 F10（深市日频回填） | `CWServ.skef10_jj_fxsy` 子表 `cnfebd`（本机 7615 F10 通道） | **可（日频）**：`JYRQ` 截止日、`JZRFE` 截止日份额（万份）、`FEBD` 份额变动（万）、`FEBHL` 变化率；242 个交易日（约一年） | 16/16 命中 | 2026-12-10 三轮找源新发现。沪市 240/240 日与官方表**逐份完全一致**；深市按真实截止日回填，解决官网快照晚标一天的问题。依赖本机通达信终端，失败自动降级 |
| 东财 F10（季末交叉锚点） | `fundf10.eastmoney.com/FundArchivesDatas.aspx?type=gmbd&code=<6位代码>` | **可（季频）**：返回「日期 / 期间申购 / 期间赎回 / 期末总份额（亿份）」，最早到 2011 年；**不是日频** | 6/6 命中 | 只作季末历史峰值交叉锚点，不冒充日频序列；与日频表分列、绝不互除 |
| 季报锚点 | 基金定期报告前十大持有人（汇金投资 / 汇金资产） | 季度，滞后 1–3 个月 | — | 人工录入一小张锚点表，不自动抓 |

**当日更新链路（2026-12-18 对齐对方页面时效）**：上交所官方表当晚 ~19:30-22:30 发布、深交所 xlsx 当晚发布；
调度小时档 16:10-23:10 的待抓窗口从 `expected(LAG=1)` 扩到 `expected(0)`（最近收盘交易日当日），
发布后首槽即补当日，早槽空表不写行、下槽自动重试；对方同源 Worker 代理上交所作为可选主通道
（需 `A_ETF_WORKER_KEY` 环境变量鉴权，无 key 时 401 自动落 akshare/直连备通道）。
对方页面 cron 为工作日 23:00 一次；本链路小时档时效不晚于对方。

**二轮找源已排除的免费渠道**（2026-12-08 实测，均不可用或不含份额）：东财 `push2*` 全域名（含 HTTP、备用节点）连接被断开，其 `f84` 份额字段虽被第三方工具采用但本环境拿不到；集思录 `etf_list` 固定返回 20 条且不含这 6 只；同花顺 `fund_etf_spot_ths` 只有净值、无份额；新浪基金份额接口返回 `Service not valid`；问财 403；4 家基金公司官网页面 404 或无份额数据；Hugging Face 的 ETF 数据集只有 OHLCV。付费源（Tushare `etf_share_size` 8000 积分、FTShare 需授权）按用户决定不引入。易方达「指数直通车」AI 技能包免费但需小程序扫码领 Key，官方 CDN 安装包链接实测 404，且文档未承诺历史份额，暂不采用。

**回填能力实测样例**：上交所同接口取 `20180102/20200102/20240102/20250102/20251204/20261204` 全部返回成功；510300 份额依次 49.5 / 100.4 / 374.6 / 901.1 / 899.1 / 579.3 亿份。A500（512050）2024 年上市，2025-01 起有数。

**指标区分度实测**（用已有 `mood_etf_shares_raw.csv`）：510300 / 510310 / 510330 当前份额分别为历史峰值的 **57.3% / 27.6% / 47.8%**，峰值日 2024-10-11 / 2024-09-19 / 2025-04-18。说明「留存比」确实能区分标的，不是常数。

## 3. 数据层设计（六步准入，AGENTS 硬规则 2）

新增**一条复合日频序列组**，而不是 16 条独立 REGISTRY 条目——理由是这 16 只份额来自同一批接口、同一张表、同一采集步，拆成 16 条会让 REGISTRY 和 DAG 膨胀且无法整体审计。

落盘 `data/etf_share_wide.csv`（宽表）与 `data/etf_share_index.csv`（按指数聚合）：

```
etf_share_wide.csv: date,510300,510310,...,159352   # 单位：份（统一为份，不用万份）
etf_share_index.csv: date,hs300,sz50,zz500,zz1000,kcb,cyb,a500   # 单位：亿份
```

六步对应动作：

1. **REGISTRY**：登记 2 条派生序列 `etf_share_total`（宽表合计，freq=D，lag=1）、`etf_share_index`（指数分组，freq=D，lag=1）；`refetch` 指向新采集步的 `l3_fetch_day`。原始宽表是采集缓存（盖章），不作为独立 REGISTRY 条目——沿用现有 `mood_etf_shares_raw.csv` 的先例。
2. **fetcher 走 core**：新 `workbench/pipeline/build_etf_share.py`，沪市经 `core.throttle()` + `core.retry()` 调 `ak.fund_etf_scale_sse(date)`，TDX 经同一 throttle 调 vendored `eltdx.f10.F10Client.params("CWServ.skef10_jj_fxsy","cnfebd",code,"")`，深市官网快照只在 TDX 不可用时降级调用；**禁止自建第二套采集/节流代码**。
3. **写缓存盖章**：`core.stamp_collected("etf_share", source="sse ETFGM + tdx F10 cnfebd + szse 快照(降级)", collector=..., start=...)`；TDX 原始表另落 `etf_share_tdx_cnfebd.csv` 并单独盖章。
4. **DAG 步**：`start_site.py` 加 `dict(key="etf_share", group="etf", probe=_p_csv("etf_share_wide.csv","date"), lag=1, audit=...)`；`review` 步的 `depends` 追加 `etf_share`。`lag=1` 与 `etf_ratio` 一致（清算后 T+1）。
5. **测试**：`tests/etf_share_contract.py`——单位换算（万份→份）、16 只齐全性、指数分组无重漏、TDX cnfebd 门控/单位/日期纠正（合成响应，零网络）、深市快照日期标记（降级源）、峰值/留存比算法、audit 硬缺口、与 `mood_etf_shares_raw.csv` 三只重叠值一致。
6. **文档**：`docs/DATA_LAYOUT.md`、`docs/FEATURES.md`、`AGENTS.md` 计数、`CHANGELOG.md`。

**深市历史的处理**：TDX cnfebd 覆盖段（约一年）按真实截止日回填并与沪市官方表逐份对账；更早无免费日频源，宽表置 NaN、不伪造，前端标注「2025-12 起」。上交所 10 只可回填到 2018（A500 到 2024）。

**T+1 时点**：份额清算后披露，15:30 与 W14 时点当日不可得。DAG 走 `lag=1`，与现有 `etf_ratio` 同口径；页面明确写「份额截至上一交易日清算」。

## 4. 指标层设计

在 `workbench/review/analytics.py` 复用现有纯函数（`pct_rank` / `robust_z` / `pct_band`），新增：

- `share_retention(share_series)` → 当前 / 历史峰值（%），峰值取全历史最大；同时输出峰值日期；
- `share_change_z(share_series)` → 当日份额变化的 250 日 robust z（异常申赎，不作方向预测）；
- `index_stack(frame)` → 按指数聚合的亿份序列，供堆积图。

`catalog.py` 新增 `SeriesSpec`（组「资金」，`stance=0 / odds=0`，`evidence` 留空——份额是状态量，赔率轴未验证），复用现有 `etf_ratio` 的 T+1 标注。

## 5. 复盘章节与前端

后端新增 `workbench/review/sections/etf_share.py`，`Section("etf_share", "宽基ETF份额", ..., order=75)` 插在 `capital`(70) 与 `basis`(80) 之间；`sections/__init__.py` 注册一行。section 产出：

```
{
  "as_of": ..., "n_funds": 16, "n_history_full": 10, "n_snapshot_only": 6,
  "index_total": {index: {"cur_yi":..., "peak_yi":..., "retention_pct":..., "peak_date":...}},
  "fund_retention": [{code, name, index, cur_yi, peak_yi, retention_pct, peak_date, change_z}],
  "stack": [{date, hs300, sz50, ...}],   # 亿份，各组原值（前端独立折线、不堆叠）；字段名沿用 stack
  "lineage": {...}
}
```

前端 `web/review.js` 在 `RV_ORDER` / `RV_META` / `RV_RENDER` 各加一行；`rvEtfShare()` 渲染：

1. **份额走势折线图**：按指数分组独立折线、**不堆叠**（复用图表 registry 的 Canvas 渲染），X 轴日期、Y 轴亿份；tooltip 显示该组自身份额，图例开关只影响显隐、不改变数值；
2. **留存比条形表**：每只 ETF 当前/峰值%，按指数分组，附峰值日期；
3. **文字解读**：只用状态语言——「沪深300 组当前份额为历史峰值的 X%，距峰值 Y 亿份」「A500 组上市时间短，峰值参考意义有限」「深市 6 只仅接入日起有数据」；不给「国家队已回补/未回补」的结论性判断。

前端契约：`tests/review_contract.py` 增「ETF 份额章节」断言；`tests/nav_contract` / `doc_stats` 计数同步（页面数不变，章节 12→13）。

## 6. 季报锚点（明确边界）

`data/etf_share_anchor.csv` 人工录入少量锚点行（报告期、代码、汇金两主体合计份数、出处）。用法：

- 只在复盘文字里给「当前总份额 vs 某报告期汇金持仓」的**下界判断**：当前总份额若低于该持仓，可断言「汇金至少已减持 X 份」；若高于，**不能**反推「汇金已回补」——因为差额里可能有其他资金。
- 每个锚点标注报告期与滞后天数；不把季报数当每日序列，不插值。

这是媒体（第一财经 / 《财经》2026-01）推断国家队减持的同一方法，必须原样标注为推断，不能升级成观测。

## 7. 分阶段实施与验收

| 阶段 | 内容 | 验收 |
|---|---|---|
| P1 数据层 | 六步准入落地、上交所历史回填、深市快照累积、盖章与 audit | `python -m tests.etf_share_contract` 全绿；`workbench.verify --no-network` 含新键；连续 5 日自动累积无缺口 |
| P2 指标层 | analytics 三函数 + catalog 注册 | 契约测试峰值/留存比/单位正确；与已有 3 只份额重叠值逐日一致 |
| P3 复盘与前端 | section + RV_RENDER + 堆积图 | `tests.review_contract` 全绿；真实 payload 无头 DOM 渲染出堆积图与留存表，`?d=` 回看正常 |
| P4 治理收尾 | docs / AGENTS 计数 / CI / CHANGELOG | AGENTS 零网络全套件通过（既有 1 项 `global_throttle_check` 环境偶发除外）；doc_stats 同步 |

**总改动预估**：新增 3 个 Python 文件（采集、section、测试）+ 1 个前端函数；改 9 个文件（registry / core 调用点 / start_site / catalog / analytics / sections 注册 / review.js / docs / CHANGELOG）。不新增页面、不改 schema、不动现有序列。

## 8. 风险与已定方案

1. **深交所官网日频历史不可回填**——官网接口无日期参数，但三轮找源发现本机通达信 F10 `cnfebd` 可取约一年日频份额，已回填。更早仍无免费日频源，留空不伪造；不引入 Tushare / FTShare 等付费源。官网快照只在 TDX 不可用时降级使用。东财 F10 季末份额（可到 2011 年）保留为**交叉锚点**，口径不同，分表存放、绝不互除。
2. **份额折算会让跨期留存比失真**——不同平台对同一 ETF 同一时期的份额读数出现过数量级差异（159915 在 2026 年的公开报道中同时出现 103 亿 / 206 亿 / 499 亿 / 586 亿份），疑似份额折算或口径差异。留存比峰值必须来自**同一接口、同一口径**的序列：沪市交易所日频、深市 TDX cnfebd 日频（两者逐份对账一致）；东财季末仅作单独锚点，禁止与日频互除。对检出份额折算的标的，峰值按折算后口径重算或标「不可比」。
3. **国家队归因的不可证伪性**——本设计用「留存比」替代「国家队仓位」，是可观测代理量，不是等价量；页面措辞必须守住这条。
4. **A500 上市短**（2024 起），峰值参考意义有限，单独标注。
5. **份额单位不可跨指数直接比**——不同 ETF 净值不同，份额相加不等于资金量；走势图各组独立不堆叠，Y 轴标「亿份」并注明「非资金额」；留存比按**同只基金**自身历史算，不跨标的比。

## 9. 实施记录（2026-12-08）

| 计划项 | 落地锚点 | 与计划的差异 / 说明 |
|---|---|---|
| P1 采集 | `workbench/pipeline/build_etf_share.py` | 2026-12-08 首版三源实测可用；东财 F10 需带 `Referer: https://fundf10.eastmoney.com/`，否则 404。深市快照日期按 `Clock.last_closed()` 标记（盘前/盘中取上一交易日），但收盘后官网快照仍停留在上一交易日，会被晚标一天——12-10 由 TDX 覆盖段纠正。 |
| P1 清单 | `workbench/etf_universe.py`（新增轻量模块） | 计划未预估此文件；抽出来是为了让采集、复盘章节、契约测试共用唯一清单，避免两边各硬编码 16 只代码。 |
| P1 准入 | `registry.py` / `entry/start_site.py` / `verify.py` / `tests/governance_gate.py` / `tests/manifest_contract.py` | 两条派生序列登记；宽表盖章键 `etf_share`、TDX 原始表键 `etf_share_tdx` 进显式豁免（沿用 `mood_etf_shares_raw.csv` 先例）；新 DAG 步 probe=宽表末日、audit=审计 json、lag=1；`review.depends` 追加。L3 优先走 TDX 同一 fetcher 重抓覆盖段（含深市），更早的沪市历史仍走上交所官方表；TDX 不可用时回退沪市口径，不把降级伪装成已验证。 |
| P2 指标 | `review/analytics.py` / `review/catalog.py` | `share_retention(scale=1e8)` 支持份额与已聚合亿份两种入口；`index_stack()` 周频抽样（最多 1200 点、保留首尾）控制 payload 体积。两条序列 `stance=0/odds=0`，份额是状态量，不编赔率。 |
| P3 章节/前端 | `review/sections/etf_share.py` / `web/review.js` | 章节只读 `sources.load_etf_share()` 注入的 PIT 截断产物，不自己读文件、不联网；前端新增 `rvEtfShare()` 与堆积面积图 `chart-rv-etf-share`。深市逐只留存比取 F10 季末自身峰值（`basis=东财F10季末`），日频当前值另列、不参与跨源相除。 |
| P4 治理 | `README.md` / `doc_stats_check.py` / `AGENTS.md` / `ci.yml` / `CHANGELOG.md` / `FEATURES.md` / `DATA_LAYOUT.md` / `REVIEW_DESIGN.md` | DAG 30→31 步、REGISTRY 57→59 条；CI/AGENTS 必跑加 `tests.etf_share_contract`。页面数、产物数、payload schema 均不变。 |

**验收结果**：沪市 2165 个交易日回填完成（2018-01-02~2026-12-04，源异常日 2024-12-11 已补抓），深市 6 只自 2026-12-07 接入，季末锚点 233 行，审计硬缺口 0；`workbench.verify --no-network` 59 序列 FAIL=0，两条新序列 L1/L2 PASS，`tests.warn_budget` 全绿。真实复盘 payload 13 章节 / 63 序列 / 降级 0，堆积图 457 个周频点，沪深300组留存比 46.3%；Node 无头 DOM 校验 5 项全过（堆积图 option 7 组 series、留存表、逐只代码、双口径标注），归档快照与页面产物逐字节同源。局部门禁全绿，`node --check web/review.js` 通过。详见 CHANGELOG。

**已知边界**：手动季报锚点表 `data/etf_share_anchor.csv` 未预置（不给未知数值），章节在该文件存在时才输出下界判断；首版深市峰值来自季末口径，12-10 起改为 TDX 日频自身峰值（见 §10）。

## 10. 增补（2026-12-10）：通达信 F10 回填深市日频

用户指出通达信 F10 里能看到份额变化。三轮排查确认**取得到**：本机通达信终端（7615 F10 通道）页面脚本 `skef10_jj_gmfe.js` 中，「规模份额 → 份额变动」表 `cnfebd` 对应 Entry `CWServ.skef10_jj_fxsy`，列为 `JYRQ`（截止日）/`JZRFE`（截止日份额，万份）/`FEBD`（变动，万）/`FEBHL`（变化率 %），16 只目标 ETF 全部命中，每只 242 个交易日（2025-12-09 ~ 2026-12-09）。

**对账证据**：沪市 510300 / 510050 / 588000 与已落盘交易所官方表逐日比对，240/240、241/241、240/240 日**逐份完全一致**；深市 159915 的 TDX 12-07 份额 5,998,945.49 万份 = 本地快照 59,989,454,936 份（差 36 份为万份两位小数的取整）。同时发现官网快照按发布日记日，比真实截止日晚一天（本地 12-09 行的值实际是 TDX 12-08），TDX 覆盖段按真实截止日整段替换。

**落地改动**：
- `build_etf_share.py` 新增 `fetch_tdx_cnfebd()` / `fetch_tdx_all()` / `apply_tdx()`，全部经 `core.throttle/retry/stamp_manifest`；TDX 成功时不再合并晚标一天的官网快照，失败则原样降级；`l3_fetch_day` 覆盖段改走 TDX 同一 fetcher。
- 原始表落 `data/etf_share_tdx_cnfebd.csv`（code/date/shares/change_wan/change_pct）并单独盖章；审计 json 增 `tdx_ok/tdx_codes/tdx_rows/tdx_span`。
- 复盘的逐只留存比改为**统一日频口径**（沪市交易所、深市 TDX），东财季末列降为交叉锚点 `quarter_retention`，仍不互除、不入堆积图；前端表格与文案同步。
- `tests.etf_share_contract` 新增合成响应测试（门控、万份→份、错标日纠正、沪市官方值不被覆盖），零网络、不依赖本机终端。

**边界**：TDX 依赖本机终端常驻，CI/无终端环境必须走降级路径；TDX 只覆盖约一年，更早深市仍无免费日频源，留 NaN 不伪造。

**review 补修**：各标的 TDX 末日可能相差一天，且**同一只的末日会在连续两次请求间前后移动**（实测 159915 首轮到 12-09、次轮只到 12-08）。原先只清空 TDX 段内的深市值，段后残留的官网快照仍是错位值（12-09 行的值实为 12-08）；而直接覆盖原始表会让已入库日消失。现改为：① TDX 可用时深市整列只用 TDX 值重填；② 原始表按 `(code,date)` 与旧表合并、只增不减，同键以新值为准；③ 残缺源守卫（单只行数不足同批中位数一半时跳过，不用一行数据抹掉整列历史）。契约测试覆盖段外错位快照清除、残缺源跳过、原表合并三项。

## 11. 增补（2026-12-17）：每日净买卖合计柱状图（对齐 wj624.github.io/national-team-etf-flow 口径）

- **换算口径**：净买卖额(亿元) = Σ_i (当日份额_i − 最近可得份额_i) × 当日收盘价_i，近 21 个交易日逐日合计。份额来自本仓库日频宽表（沪市官方 + 深市 TDX），收盘价来自新浪 `fund_etf_hist_sina` 日收盘全历史（东财 push2 限流时的平行源，仓库已有 sina 基建），落 `data/etf_price_daily.csv`（date,code,close，只增不减、同日覆盖），登记 `workbench.registry.REGISTRY`（key=etf_price_daily，step=etf_share，panel=True），由 `build_etf_share.update_price_cache` 采集并盖章 manifest。
- **份额不齐日处理**：某基金当日无份额或前值间隔 >5 交易日或当日无收盘时跳过该基金并计入 `n_funds`，不插值、不伪造；净买卖额≠国家队仓位（公开数据不揭示申赎主体），前端文案显式声明。2026-12-30 起：历史日仍要求 36 只全齐进窗，**最新一日**只要有份额+收盘就先按已发布只数进窗并标 `partial`，tooltip 注明 `n/36` 与“份额未全齐，待补采完整”；补齐后下次重建自动变完整日。
- **派生位置**：纯复盘派生层（`workbench/review/sections/etf_share.py` 计算 `flow` payload），零网络、零新 DAG 步；前端 `web/lib/review/charts.js` 加柱状图（红=净申购 / 绿=净赎回，A 股口径），`sections.js` rvEtfShare 加标题与口径说明。图表日期止于份额宽表末日（T+1），收盘价当日已有——图表整体滞后份额一天，次晨调度档补齐份额后自动前进（2026-12-26 探针修复后深市 xlsx 凌晨发布即被小时档合并，当日傍晚可补齐，详见 §13）。
- **验收**：`tests.review_contract` / `tests.narrative_contract` / `tests.frontend_unit` / `tests.frontend_check` / `tests.frontend_budget` / `tests.a11y_check` / `tests.css_contract` / `tests.manifest_check` / `tests.page_publish_gate` 全过；`workbench.verify --no-network` 92 序列仅 2 个既有 FAIL（SSE 期权风险指标源 8 日硬缺口、申万行业 PE 2017-2021 历史缺口），与本次无关；playwright 实测 review.html 章节内 canvas 正常渲染、无 pageerror。

## 12. 增补（2026-12-18）：样本扩至 35 只对齐对方页面口径

- **起因**：用户核对发现对方页面 12-16 净买入 +141.19 亿 vs 我方 +102.4 亿。逐只对账（对方 `_etf_data.json`/`latest.json`）证明差额 38.9 亿**全部来自样本范围**：对方 35 只 / 13 类别，我方当时仅 16 只 / 6 组；我方 16 只在对方口径下合计 102.4 亿与自算逐只吻合（单只差 ≤0.1 亿，系对方用当日净值、我方用当日收盘价的舍入级差异）。最大单项为 560010 广发中证1000ETF +39.5 亿（中证1000 类别对方 5 只、我方仅 2 只）。
- **扩样本**：`workbench/etf_universe.py` FUNDS 扩至 35 只 / 13 组（与对方 scope 逐只对齐）；`build_etf_share.py` 新增 `backfill_sse_columns`——宽表新增沪市代码无历史时逐日重抓全市场官方表只补该列（约 2173 请求一次性后台跑）；深市新增代码走 TDX cnfebd（约一年历史，与现有深市同边界）；季末锚点与新浪收盘缓存自动循环新代码。前端 `sections.js` gkeys 扩至 13 组；`tests/etf_share_contract.py` 计数同步（35/21/14）。
- **校验**：扩样后 12-16 净买卖额应 ≈ 对方 141.2 亿（收盘价 vs 净值舍入级差异允许 ±1 亿）；若偏离超此说明采集链有新错位，按 §11 对账脚本复查。

## 13. 增补（2026-12-26）：宽表探针「全成分齐」判据修复深市当日断链

- **根因**：`start_site` etf_share 步探针旧为 `_p_csv("etf_share_wide.csv")`（只取宽表末行日期）。深交所官方 xlsx 凌晨才发布、TDX 恒滞后一天，周五晚宽表末行恒为「沪市满、深市空」；末行日期==应到日（周六 expected=12-25）→ 探针判新鲜跳过 `run_backfill` → 唯一能补深市当日的 SZSE 官方 xlsx 合并步骤锁死，深市当日值拖到次交易日 expected 前进才被动补进，净买卖柱状图恒滞后一天。周六 10:10 轮 review 已重跑（上游触发）但 etf_share 整步缺席——探针缝隙使采集链跳过。与 12-25 批修的 apply_tdx 整列抹值是两个环节：那次修「当晚 xlsx 有值却被抹掉」，这次修「探针跳过导致 xlsx 合并根本不执行」。
- **修复**：探针改 `_p_etf_share_complete`——取「当日全成分齐（35/35）」最大日期；末行深市残缺时退回上一完整日 → own<exp 判 stale → 每小时重跑补深市 xlsx 自愈；无完整日（深市接入前 2025-12-09）回退旧 `_csv_last` 避免恒 None 空转。复盘 35/35 门槛（2eb4409）不动——它正确排除残缺日，锅在上游探针把唯一能补数的一环跳过。
- **验证**：实跑采集链宽表 12-25 补全 35/35（审计硬缺口 0），复盘重建柱状图末根=12-25 +122.9 亿（35 只口径，逐只与同花顺 12-25 快讯吻合：510330 +75.9/76.13、159915 +32.4/32.71、510300 +13.7/13.74、560010 +10.7/10.80）；122.9 亿≠同花顺宽基 200.94 亿——35 只清单缺当日第一名 588060 广发科创50（+80.33 亿），属清单覆盖缺口非数据 bug（§14 补入）。`tests.etf_share_contract` 新增 9/9 探针判据段 ALL PASS；governance_gate/plan_shadow/runner_check/dag_contract 复跑全绿。详见 CHANGELOG 2026-12-26。

## 14. 增补（2026-12-26）：清单补 588060 广发科创50，对齐同花顺宽基口径

- **起因**：§13 修复后 12-25 净买卖柱状图末根=122.9 亿（35 只口径），仍低于同花顺宽基 200.94 亿。逐只对账定位差额主因为清单缺当日净流入第一名 **588060 广发科创50ETF**（同花顺 12-25 +80.33 亿，对方清单亦含；我方 kcb 组原有 588000/588080/588050 三只，独缺此只）。
- **改动**：`workbench/etf_universe.py` FUNDS 增 `("588060","广发科创50ETF","kcb","SSE","科创50")`（36 只 / 13 组，kcb 组已存在无需新增组）；全仓「35只」计数标签同步改 36只（registry.py source×2、start_site.py label+探针注释、build_etf_share.py docstring/注释/stamp/argparse 共 6 处、review/catalog.py note、review/sources.py 注释、review/sections/etf_share.py 注释、governance_gate.py 注释、tests/etf_share_contract.py 计数断言 36/22/14、DATA_LAYOUT.md×2）。
- **回填**：588060 为上交所代码，`build_etf_share.backfill_sse_columns` 检测到历史为空自动全日历重抓官方表补该列（约 2180 请求一次性后台跑）；新浪日收盘缓存自动循环新代码；复盘 flow 门槛随之变 36/36。
- **验证**：回填后复盘重建（宽表 36 列、12-24/12-25 均 36/36 齐、588060 历史 2021-07-29 起 1312 行、审计硬缺口 0），12-25 净买卖末根由 122.9 亿（35只）升至 **202.8 亿（36只）**，与同花顺宽基 200.94 亿仅差 1.86 亿（0.9%，收盘价 vs 净值舍入级）——收敛达成；588060 当日 Δ份额 +102 亿份（114.07→216.07）× 收盘 ≈ +80 亿，与同花顺单只 +80.33 亿吻合。12-24 由 89.0→88.8（588060 当日微负贡献）。`tests.etf_share_contract`（36/22/14 计数）+ governance_gate + docs_contract + review_contract 复跑全绿。详见 CHANGELOG 2026-12-26。

## 15. 增补（2026-12-28）：12-28 柱状图未更新诊断——非代码 bug，深市 xlsx 在 23:10 后至午夜才发布，加 00:10 档

- **诊断**：12-28 当晚八轮（16:10–23:10）`etf_share` 全部跑过（ok=True、rc=0、33–39s），§13 探针 `_p_etf_share_complete` 每轮正确判 stale（probe_before/after 均 2026-12-25、advanced=False），但跑完宽表 12-28 仍只有沪市 22/36、深市 14 只全空——深交所官方 xlsx 当晚未发布 12-28；复盘 36/36 门槛正确地把残缺日挡在窗口外，末根柱子停在 12-25=202.8 亿。`build_etf_share.run_backfill` 末段 xlsx 合并代码无误（最近 12 个交易日窗口、apply_tdx 之后合并），23:10 那轮若深交所还没发布 12-28 就只合并到 12-27。12-25 同样现象（同花顺 12-26 00:51 发 12-25 快讯佐证深市 xlsx 晚至午夜）。
- **补齐**：手动实跑 `python -m workbench.pipeline.build_etf_share`——SZSE 官方 xlsx 直连合并 12 日（20261211~20261228），宽表 12-28 补齐 36/36、审计硬缺口 0；`python -m workbench.review.build` 重建复盘，flow 末根 12-28 = **196.7 亿（36 只）**，窗口 total_yi=1858.0、n_pos=19。逐只核对 kanpanba.com/etf 16 只口径：我方 16 只与对方全部吻合（最大差 0.04 亿，如 510300 9.51/9.5、159922 68.87/68.9、159915 55.42/55.4），我方 16 只合计 181.1 = kanpanba 181.1；36 只合计 196.7（多 20 只贡献 15.6 亿）——口径/数值无偏差。
- **防复发**：`HOURLY_SLOTS` 加 `(0, 10)` 首档（共 9 档），深市 xlsx 在 23:10 后至午夜发布时次日 00:10 自动补齐。同步 `workbench/entry/scheduler.py`（docstring + `is_hourly_slot`）、`workbench/entry/start_site.py`（4 处注释/打印）、`workbench/pipeline/build_etf_share.py`（run_backfill 注释）、`tests/scheduler_check.py`（9 档断言、23:10→次日 00:10、新增 00:10→16:10）、AGENTS.md 定时归属、README.md line 68。
- **验证**：`tests.scheduler_check` / `tests.plan_shadow` / `tests.runner_check` / `tests.etf_share_contract` / `tests.review_contract` 全绿（exit=0）；`ruff check` 改动 4 文件 All checks passed。全量 `ruff check workbench tests tools` 仍 93 错，全部出自 6 个未跟踪 WIP 探针脚本（`docs/review/findings/F-11.toml` 已登记，非本次引入）。未做：00:10 档需重启 start_site 才生效；CI 双 OS 未验。详见 CHANGELOG 2026-12-28。
