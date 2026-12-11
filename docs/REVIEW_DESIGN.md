# 每日复盘面板（review）顶层设计

> 状态：v0 已实现。本文是**契约与边界的唯一事实源**，改口径先改本文。
> 关联：[AGENTS.md](../AGENTS.md)、[DATA_REPAIR_SPEC.md](DATA_REPAIR_SPEC.md)、[FEATURES.md](FEATURES.md)。

## 1. 目标与非目标

软件（通达信 / 东财）已经给出「今天涨了多少、PCR 多少、贴水多少」。复盘面板只回答三类软件给不了的问题：

1. **读数在历史上的位置**（PIT 分位、状态转移、异常程度）；
2. **几个独立市场今天讲的是不是同一个故事**（多空证据表、共振/背离、相关性破裂）；
3. **昨天的判断今天对没对**（概率化台账 + Brier 校准）。

非目标，明确不做：

- 不做次日方向预测、抄底/择时信号。`research/negative_results_backlog.md` 的 N1/N3/N4/N7 已把「会员净持仓→次日」「尾盘贴水+隐波→次日」「顶底时点」「极值共振」回测全灭；`cn_stress` Phase0 也明写「压力状态，不是抄底信号」。
- 不复制软件视图：涨停梯队、涨跌幅/成交额榜、行业涨跌排行、龙虎榜、分时图复刻、逐股异动。
- 不搬美股阈值：`TRIN>2=超卖`、`McClellan ±50`、`Zweig 0.615`。项目实测 TRIN>2 共 96 日、其中 67 日为普涨日、仅 1 日恐慌；Zweig 阈值 A 股历史只触发 14 次。所有阈值一律用本地 expanding 分位。
- 不用 LLM 生成复盘文字。全项目无 LLM SDK / 无 prompt，且自然语言结论不可证伪；叙事由规则模板生成。
- 不做「打开页面现抓」。

## 2. 顶层分层

```
web/review.html + review.js            渲染层：只读归档，?d= PIT 回看
        ↑
data/review_data.json/.js             当前日完整 payload（window.REVIEW_DATA）
data/review/YYYY-MM-DD.json           每日归档快照，只增不减
data/review/index.json                归档索引
        ↑
workbench/review/build.py             编排层：加载 → 截断 → 章节插件 → 组装 → 归档 → 发布
        ↑
workbench/review/sections/*            章节插件层：每个章节 build(ctx) -> dict，注册表有序
        ↑
workbench/review/analytics.py         纯函数原语：分位 / z / 转移矩阵 / Brier / 校准 / 异常 / 背离
workbench/review/forecasts.py        事件注册表：观察清单 → 可判定二元事件
        ↑
workbench/review/catalog.py           声明式序列目录（唯一「哪个文件哪一列」的事实源）
workbench/review/sources.py           统一加载 + PIT 截断 + 截止日/降级登记
        ↑
workbench/core.py                     复用 pct_rank / write_json_js / atomic_write_text / read_series
```

**为什么独立成包而不是塞进 `pipeline/`**：`pipeline/` 是 30 个「一个脚本一个产物」的扁平构建器，彼此不共享分析原语。review 有 10+ 个章节共用同一套序列、分位、PIT 口径，若按 pipeline 惯例写成单文件会变成千行脚本并复制口径。独立包 + 插件注册表让「加一个章节」= 加一个文件 + 注册一行，不动编排、不动数据层。

**为什么零新序列**：所有原料都已落盘（`mood_*.csv`、`daily_reports/`、`futures_holdings/cache/*/quote.csv`、`own_iv.json` 等）。review 只做**派生**并把结果收进一份 payload，不写任何 `data/mood_*.csv`、不建源缓存、不发网络请求，因此不触发 AGENTS.md「新序列准入六步」。治理门禁 R11（每个 STEPS 步至少一个序列/产品覆盖）由 `products.py` 登记 `review_data.json` 满足。

## 3. 契约

### 3.1 payload（`review_data.json`，`schema_version=3`）

| 顶层键 | 内容 |
|---|---|
| `meta` | `generated_at` / `as_of` / `data_date` / `method` / `disclaimer` / `pit` / `axes` / `compat` / `archive` |
| `source_keys` | 序列键数组（顺序 = `catalog.SPECS`）。**v3 起不再复制整份血缘**：序列身份只落 `sections.evidence.rows`，出处与新鲜度只在 `sections.lineage.sources` |
| `sections` | 章节字典，键为章节 `key`，值含 `title` + 章节自己的字段（17 个） |
| `narrative` | 规则生成的一句话数组（不调 LLM），含 `structure.lines` 的结构主线；卡片结论附「研究背景」行（`cards[].research` + 章级 `research_note`，读 research_cards 只读体检状态，判定逻辑不变，缺失降级） |
| `history_index` | 最近 60 个归档日的精简索引（v2 记录 `hot/cold/n_verified/n_conflicts`） |

`products.py` 登记 `Product(..., schema=3)`，`review_contract` 断言它与 `contract.SCHEMA_VERSION` 同步。
`meta.compat` 声明最低 reader 版本：`?d=` 回看遇到 v1 归档（只有单轴 `direction`）或 v2 归档
（无 `source_keys`、坐标表分两处、血缘内联 `note`）时，按当日快照降级渲染，不用今天规则重算。
`lag_days` 单位是**交易观测点**（以序列日期并集近似），不是自然日，见 `sources.load_frame` 文档。
章节顺序为四段：① 今天发生了什么（`narrative`/`anomalies`）→ ② 账本（`evidence`）→
③ 派生（`structure`…`scorecard`）→ ④ 口径与边界（`verifiability`/`audit`/`hygiene`/`lineage`），见 §15。

### 3.2 PIT（point-in-time）硬规则

- 所有序列在 `as_of` 处 `truncate(after=as_of)`，分位统一走 `core.pct_rank`（`expanding(min_periods=20)`，天然无前视）。
- 归档时按当日 `as_of` 保存**完整 payload**；`?d=` 回看直接读 `data/review/{date}.json`，**不用今天的规则重算历史**。这是与 `daily.html` 历史回放（用现行规则套当日数据）的本质区别，两者互补。
- 前瞻/结算只收「样本日 + horizon ≤ as_of」的已完结窗口；未完结样本标 `pending` 而非静默丢弃。
- **发布时条件已成立的平凡事件记 `trivial` 并剔除**：例如「守住 3898」而当日收盘 3994，
  未来窗口内几乎必然成立，p≈1 / y=1 / Brier≈0，会把校准分数虚低。
  `prior()` 同步只统计「当时条件尚未成立」的非重叠窗口，p 的含义是条件首次成立的条件概率。
- 「全历史基率基线」是用同一批已完结样本**事后**估的 in-sample 上界，含事后信息，
  不是可实现的实时基准；恒 0.5 才是无信息基线。
- 每个数字带自己的 `as_of`；T+1 / 周频 / 月频源不得当作当日读数。

### 3.3 章节插件接口

```python
@dataclass(frozen=True)
class Section:
    key: str
    title: str
    build: Callable[[SectionContext], dict]
    order: int = 100
```

`SectionContext` 持有 `frame`（截断后的 DataFrame）、`catalog`、`as_of`、`raw`（JSON 产物）、`analytics` 快捷方法。章节之间**不互相调用**，只通过 `ctx` 取数；新增章节不动 `build.py`。

## 4. 分析口径（逐项）

| 章节 | 核心口径 | 主要原料 |
|---|---|---|
| `anomalies` | 全序列 expanding 分位 + **当日变化**的 250 日 robust z（水平 z 会被长期趋势污染）；相关性破裂取 60 日 Δ 相关 ≥0.35、且**两条序列共同最后一日** Δ 反向的配对；每行附历史同分位日期 | 全 catalog |
| `verifiability` | 71 序列的 20 日赔率检验可检验性（n_eff / MDE / 尾部平衡）+ 赔率五态与 20 日 IC；只读 `research_cards`，不重算、不给方向 | `research_cards` |
| `scorecard` | 观察清单 → 二元事件 → PIT 条件基率 p → 已完结 & 可证伪 outcome → Brier；平凡事件剔除；对照「恒 0.5」「in-sample 全历史基率」两条基线；单档 <5 条不解读、总条数 <20 只报总分 | `daily_reports/*.json` |
| `evidence` | **状态轴 + 赔率轴**两列分开：状态对所有序列给同期冷热，赔率只对带 `evidence` 的 5 条给结论，其余显式标「未验证」；**不给综合分**（加权会抹平分歧） | catalog |
| `structure` | 状态×赔率四象限、跨市场共识/分歧（先按 `stance` 归一成「状态偏热程度分位」再比）、便宜度股债归因、历史同分位坐标、机械结构主线 | catalog + analytics |
| `hygiene` | 机械失真日规则表：TRIN 普涨/普跌双向屏蔽、McClellan 动能 vs 当日净广度背离、T+1 截止日、死源缓存、跨标的绝对值不可比；`n_hit` 只数**动态命中**（`hit && !always`，info 级也算），常驻边界一律排除并单列 `n_always` | arms / breadth_advance / sources |
| `breadth` | 票的广度（`adv_share` / `net_pct`）vs 钱的广度（`up_vol_share` / `adv_amt_ratio`）、`ad_line` 与指数分岔、快慢宽度、`effective_n`/`top5_ratio` 集中度 | arms / breadth_extra / crowding |
| `volatility` | `vrp`（已有）、自建 IV 分位、spot-vol 滚动相关（ΔIV vs 指数收益）；本卡 z 是**水平** z，与 anomalies 的 Δ z 口径不同；IV 曲面历史不足标 v1 | confirm / own_iv / option_chain |
| `capital` | 价–量–杠杆三方归因（20 日方向一致性，量纲不同只看符号）、「谁在加杠杆」判别、安全垫距离、四方增量资金截止日对照 | margin / etf_ratio / fund_position / holder_change |
| `basis` | 逐合约 `basis_bp = (期货收盘/现货收盘 − 1)×10000`，`merge_asof(tolerance=5D)` 对齐；超期/无现货的合约 `basis_bp` 留空，改用同日跨期年化价差（=(远月/近月−1)×10000 按到期差年化），`basis_kind` 标口径；区分「本日滞后」与「全期无映射」；IC/IM 跨品种结论由 `cross_style_text()` 按 spot / calendar 口径分流文案，不混用 | `futures_holdings/cache/*/quote.csv` + `index_px/` |
| `options` | 三标的 PCR **分位差**（绝对值不可跨标的比）；A 股持仓 PCR 顺周期方向按项目事实卡；成交/持仓 PCR 从逐合约 EOD 聚合，起始日动态读取；流量 vs 存量只描述结构不给方向 | mood_pcr* / option_chain |
| `regimes` | `cn_stress.state` 转移计数矩阵、平均停留天数、当前状态已持续天数；宽度综合分按 30/70 **绝对阈值**分档（非 PIT 分位）；明确「体制变化是过程不是事件」 | mood_cn_stress |
| `trajectory` | 条件格轨迹：directional_oos_v1 锁定三格（低波动 margin_participation h60 / 上涨 qschsl h60 / 高波动 rp h20）滚动 3 年窗（6 月步长，n_boot=400 近似零分布，单窗 n<20 记样本不足）条件 edge；A2 层级/首考/降级规则读 `research_cards` 条件格块；生产口径、as_of 截断；**轨迹是语境不是复考** | mood_data + research_cards |
| `lineage` | 逐序列血缘、上游产物截止日、读取错误、已知边界；`missing` 与 `stale` 互斥计数 | sources / raw |

### 4.1 概率化台账（最关键的抽象）

原始 `daily_reports/*.json` 的 `observations` 是 9 条 `label / current / condition / status / note`。**不改原报告契约**，由 `forecasts.py` 的 `ForecastSpec` 注册表把它翻译成可证伪事件：

```
parse_condition(text) -> [(op, threshold)]   # 识别 跌破/升破/守住/突破/回到/≥ + 数字
already_true(spec, series, pos) -> bool      # 发布时条件已成立 → 平凡事件，剔除
resolve(spec, series, pos) -> 0 | 1 | None   # 只收已完结的 horizon 窗口
prior(spec, series, pos) -> (p, n, basis)     # 只用 pos 之前「条件未成立」的非重叠窗口
brier(p, y) -> (p - y)^2
```

- p 是**机械生成的 PIT 条件基率**，不来自人写的主观概率，也不需要人在页面输入；样本不足时 p=0.5 并标注。
- outcome 只收已完结窗口，未完结记 `pending`、平凡事件记 `trivial`，两者都不参与评分。
- `status_class` 先判否定再判肯定，避免「已突破上方」因含「上方」被误判为未触发。
- 校准曲线按 p 分 5 档；单档 <5 条只列不解读，总条数 <20 不下「准不准」结论（参考 Good Judgment Project 的校准实践）。
- 信息截止日 = `daily_reports/{date}.json` 的归档日，天然防前视泄漏；归档只增不减，禁止事后改概率。

## 5. 时点：15:30 与 16:10 的冲突（必须在设计上解决）

用户要求归档与 W14 的 **15:30** 统一。但本仓库是**盘后派生链**：

- 期指持仓（`futures`）要收盘后傍晚才披露；两融 / ETF 占比是 T+1（`mood_margin.csv` 实际末日总比最新交易日早）；`scheduler.py` 的槽位本来就是 **16:10 起每小时** 到 23:10，正是为这些数据发布窗口设计的。
- 15:30 时上游不齐，此刻生成的复盘必然缺项，且会在 16:10 被重算覆盖，产生「同一天两份结论」。

因此拆成两层：

| 层 | 时点 | 内容 |
|---|---|---|
| **当日窗口归档**（v1，与 W14 同点） | 15:30 | 仅归档「隔日会被覆盖」的竞价曲线 / 逐笔 / W14 等窗口源，接口预留为 `python -m workbench.review.archive` |
| **完整复盘生成**（v0，本次实现） | 随现有 16:10–23:10 槽由 DAG 探针驱动 | 读全部上游产物，生成 `review_data.json` 与当日归档 |

v0 **不改 scheduler**，避免制造半成品结论；`review` 步登记在 DAG 末端，`depends` 覆盖所有它读的汇总层。所有数字标自己的截止日，页面不出现「全部数据均为当日」的误导。

## 6. 数据治理与门禁影响面

| 影响面 | 处理 |
|---|---|
| 新增 DAG 步 | `start_site.py` 的 `STEPS_RAW` 末尾加 `review`，`probe` 读 `review_data.json` 的 `meta.as_of`，`lag=0`，`depends` 覆盖 `mood/fg/cn_stress/daily_report/futures/option_chain/own_iv` 等 |
| 产品契约 | `products.py` 加 `review` 产品（满足治理门禁 R11） |
| 逐日归档 AST 扫描 | `governance_gate.scan_perday_cache_writer` 的派生产物目录白名单加 `review`，理由：与 `daily_reports` 同类的日期命名派生归档 |
| 静态服务 | `server.py` 的 `PAGE_MAP` 加 `/review.html`；`DATA_SUBDIRS` 加 `review/`（只允许 `.json`，沿用 `_data_allowed` 的既有约束） |
| 页面清单 | `nav.js` / `web/index.html` 兜底侧栏 / `tests.nav_contract` / `tests.a11y_check` / `tests.smoke_static` / `tests.browser_smoke` / `README.md` 页面表 / `doc_stats_check` 的页面·步数·产物数 / `app.css` 注释 |
| CI | `.github/workflows/ci.yml` 加 `python -m tests.review_contract`；`AGENTS.md` 提交前清单同步 |
| 不新增 | REGISTRY 序列（零新采集）、`data/mood_*.csv`、任何网络请求、任何手写数值 |

## 7. 测试

`tests/review_contract.py` 零网络、纯契约与算法断言：

- payload 结构 / schema / PIT 截断（构造未来数据不得影响历史日分位）；
- `parse_condition` 各方向、`prior` 只用已完结样本、`brier` 与两条基线；
- 异常扫描确定性、失真规则命中、状态转移矩阵行和为 1；
- 归档只增不减（重跑同日不删历史日）、`index.json` 与磁盘一致；
- 章节插件全部可导入且返回带 `title` 的字典；
- 血缘里每个 `as_of` 不晚于 payload `as_of`。

## 8. v1 边界（本次不实现，避免误读）

- **隔夜 / 日内收益分解**：`data/index_px/*.csv` 与逐股缓存只有 `close`，无 `open`；`research/_bars/idx_daily_*.json` 是探索目录，不能当生产源。要做必须新增 open 序列，按 AGENTS.md 走完**六步准入**（REGISTRY → fetcher 走 core → 盖章 → DAG probe + 日频 audit → 测试 → docs），故独立成 v1。
- **IV 期限结构 / 25Δ skew / moneyness 分档**：`option_chain/cache/eod/` 只有 2026-11-30 → 12-07 共 6 个文件，只能逐日累积，不可回填多年。注意「CFFEX 持仓 PCR 可回填 2019-12 起」说的是 PCR 序列，不是曲面。
- 竞价曲线 / 逐笔 / W14 当日窗口源、303.9GB L2 聚合（止于 2026-11-06，只能标定规则）。

## 9. 参考的外部环境结论（均已按本地数据重标定，未直接搬阈值）

- 华泰《A 股市场低开现象研究》(2019)、朱红兵/张兵《T+1 交易制度如何影响股市投资者利益》(CJE 2022)：隔夜/日内分解的制度依据 → v1。
- FlashAlpha（VRP 四种定义、spread ≠ 预测 ≠ 策略收益）、TradingRiot（term structure / 25Δ skew / spot-vol）：波动率结构。
- Mellers et al. 2014（Good Judgment Project）、Brier / 校准曲线 / 基率对照线：概率化台账。
- Fidelity《Market Breadth》、breadthdaily（成交量广度）、Quantillions / Hamilton 1989 / Ang-Bekaert 2002（状态转移）：广度与体制。

## 10. v0 落地记录（2026-12-08）

**已实现文件**

| 层 | 文件 |
|---|---|
| 契约 | `workbench/review/contract.py`（`SCHEMA_VERSION=2` / `Section` / `SectionContext` / 两轴 `SeriesSpec`） |
| 序列目录 | `workbench/review/catalog.py`（61 条 `SeriesSpec` + 共识分组 + 已验证赔率键，章节不硬编码文件名） |
| 取数 | `workbench/review/sources.py`（只读已落盘产物 + `as_of` 截断 + `merge_asof(tolerance=5D)` 现货对齐） |
| 原语 | `workbench/review/analytics.py`（纯函数：PIT 分位 / 稳健 z / 异常扫描 / 两轴标签 / 历史同分位 / 状态转移 / Brier / 基差工具） |
| 概率台账 | `workbench/review/forecasts.py`（观察清单机械翻译 + PIT 条件基率 + 平凡事件剔除 + 只结算已完结窗口） |
| 章节插件 | `workbench/review/sections/*.py`（12 个，注册表 `sections/__init__.py`） |
| 编排 | `workbench/review/build.py`（逐章节降级、只增不减归档、`write_json_js` 双写）、`__main__.py` |
| 前端 | `web/review.html` + `web/review.js`（`RV_RENDER` 注册表与后端插件一一对应；`?d=` 读归档快照；3 张 ECharts 图由 `newChartRegistry()` 管生命周期） |
| 接入 | `products.py` / `start_site.py` / `web/server.py` / `nav.js` / `app.js` / `app.css` / 10 页兜底侧栏 |
| 门禁 | `tests/review_contract.py`（8 组约 70 项）+ CI / AGENTS / README / FEATURES / INDEX |

**实测产物**（`python -m workbench.review.build`，零网络约 2.7s）：`data/review_data.json` ≈ 85KB / `.js` 约多 20 字节的 `window.REVIEW_DATA=` 包装、`data/review/2026-12-07.json`、`data/review/index.json`；12 章节、61 序列、生产数据下降级 0。页面产物与归档快照逐字节同源。

**门禁证据**：`python -m tests.review_contract` 退出码 0（8 组约 90 项）；AGENTS.md 零网络套件 53 项中 49 项通过，本轮新代码相关项全绿（含 `governance_gate` / `doc_stats_check` / `nav_contract` / `css_contract` / `smoke_static` / `page_publish_gate` / `error_budget` / `ruff check` 对本轮所改文件）。`error_budget` 已把本轮新引入的 5 处静默异常清零（改为显式诊断 / 前置校验），总数从 83 回落到 HEAD 基线 75 并通过。

**既有漂移的处理结果**（均与复盘改动无关；前四项已于 2026-12-08 按 CHANGELOG 逐项修复）：
- `composite_contract`：旧基线（12-01 冻结）共享日期漂移 `max_drift=5.49, n_shift=1193/1194`，根因是 `bd7f89c` 有意修复 `dgz`（无分位行业不再伪记为「不低估」）导致历史分位重算；已按当前产物刷新基线并留旧快照备份，**容差未放宽**。
- `manifest_contract`：`option_trade_cal` 是交易日历缓存的出处章，已加入 `MANIFEST_EXEMPT`（同 `_trade_calendar`），不误作 REGISTRY 序列。
- `frontend_budget`：`mood_summary.js` 降采样上限 1200→1000，3.08MB→2.91MB，尾 21 日点保留。
- `hygiene_check`：37 个旧运维日志移到 `reports/ops_logs/`；暗盘快照改 gzip 落盘，218MB→22.3MB（7 天保留策略不变）。
- CI 的 `ruff check` 在 HEAD 的 `tests/core_check.py` 有 3 处 F811（重复局部导入），属既有问题、未在本次授权范围内；本轮所改文件 `All checks passed`。

## 11. v2 口径修订与全量代码审查（2026-12-08）

### 11.1 触发问题与根因

用户问「破净率为什么是偏空，是不是搞反了」。核查结论：**不是符号写反，是单轴 `direction` 把两种语义压成了一个词**。

- `catalog.py` 给 `below_net_ratio` 写 `direction=-1`，照抄 `cn_stress` 压力面板的「破净上升＝压力上升」，于是 96.1 分位被 `direction_of` 判「偏空」。
- 项目自己的正式口径相反：`web/mood.js` 破净率卡写「高位＝系统性悲观、与 998/1664/2440/2635 等大底重合、长期赔率较好」；`research/顶底状态标签审计-20261129.md` 量化为「高分位偏底｜有效，高端 93.6 命中区间底 56.2% vs 基准 30.5%，1.84×」。
- 硬证据是**同表自相矛盾**：`ERP`(+1)、`底部共振度`(+1) 用估值/赔率口径，`破净率`(-1)、`压力水平`(-1) 用压力/状态口径。同一个「股票便宜」事实一个判偏多一个判偏空，「偏多 14 / 偏空 23」本身是被口径污染的数。
- `PCR` 同类污染：`direction=1` 但备注写「低 PCR 对应底部」；项目 `mood.js` 明确 A 股持仓 PCR **顺周期**（低＝底部区域且其后收益更好，高＝位置偏热、其后偏弱），与美股反向解读相反。

### 11.2 v2 设计（红线写进类型，而不是写进注释）

`SeriesSpec` 移除 `direction`，改为两轴：

| 轴 | 含义 | 允许范围 |
|---|---|---|
| `stance` | 高 PIT 分位对应的**当下状态**（偏热/偏冷/中性/无方向） | 所有序列 |
| `odds` | 高 PIT 分位对应的**中期赔率**（偏有利/偏差/未验证） | 仅 5 条带 `evidence` 的序列 |

`SeriesSpec.__post_init__` 强制：`odds != 0` 必须有项目内审计依据 `evidence`；`odds == 0` 不得附依据。
这样 `research/negative_results_backlog.md` 的 N1/N3/N4/N7 不会被复盘面板偷偷复活成新预测器，
且「未验证」是显式标签，不因分位居中而退化成「中性」。

修订后实测：破净率 96.1 分位 → **状态偏冷 + 赔率偏有利**；ETF 持仓 PCR 20.5 分位 → **状态偏冷 + 赔率偏有利**；61 条中 56 条赔率轴显式「未验证」。

### 11.3 全量审查发现并修复的问题

**方向 / 口径**
- 单轴 `direction` → 两轴 `stance/odds`；`direction_of` → `stance_of` / `odds_of`，前端 pill 同步。
- 新增 `structure.py` 章节：状态×赔率四象限、跨市场共识/分歧（先按 `stance` 归一成「状态偏热程度分位」再比，避免反向与顺周期指标直接混比）、便宜度股债归因、历史同分位坐标、机械结构主线。

**数值 / 统计正确性**
- `pair_divergence` 原用两条序列**各自** `iloc[-1]`，会把日频序列的今天与月频序列的上次观测凑成「今日分道」；改为取 `aligned` 共同最后一日并输出该日期。已加截止日错配回归测试。
- `calibration` 会把「发布时条件已成立」的平凡事件（如「守住 3898」而收盘 3994）算进 Brier，p≈1/y=1/Brier≈0 把分数虚低；新增 `already_true()`，`prior()` 同步只统计条件未成立的非重叠窗口。实测 n 从 18 → 13，剔除 5 条平凡事件。
- `lineage.n_stale` 原本把 `missing`（`fresh=False`）一起算成「截止日落后」；改为 `stale/missing/fresh` 三者互斥。
- `hygiene.n_hit` 原本把常驻边界灌进「今日命中」；改为 `n_hit` 只数动态命中（`hit && !always`），`n_always` 单列长期边界。提交前复核又发现 warn 级常驻边界（曲面历史不足）仍被计入、info 级动态命中（QVIX 落后）被漏掉，已按 `always` 而非 `level` 判定。
- `volatility.iv_pct_spread` 在 IV 全缺时 `or [0]` 会误报「0 分位差」；改为样本 <2 返回 `None`。
- `score_brier.baseline_rate` 是同批已完结样本的 in-sample 事后估计；补 `baseline_note` 明确它不是可实现的实时基准。
- `status_class` 原顺序会把「已突破上方」因含「上方」判成 off；改为先判否定、再判肯定。

**说明 / 文案（与实现不符或硬编码）**
- `volatility` 把「科创50 IV」误写成「创业板 IV」；并补明本卡 z 是**水平** z、与 anomalies 的 Δ z 不同。
- `options` 硬编码「从 2026-11-30 起累积」改为读 EOD 首日；`quadrant.note` 原称「每次重算 D.facts」但后端从未读 D.facts，改为如实说明；成交 vs 持仓 PCR 去掉「悲观/乐观」的未验证方向判断。
- `basis` disclaimer 硬编码「现货止于 2026-11-27」「只给原始 bp 占位」（与实现矛盾）；改为动态区分 `lagged_spot_products`（IC/IM 本日超 5 天容忍度）与 `no_spot_products`（IH 全期无映射）。跨期 note 原写「更负＝近月相对远月折价更深」符号反了，改为「更负＝远月相对近月更便宜」。
- `regimes` 原称宽度状态是「本地分位口径」，实际是 0–100 综合分的 30/70 **绝对阈值**；已改。
- `contract.SeriesSpec` 注释把 `lag_days` 写成自然日，实际是交易观测点；已改，`meta.pit.lag_unit` 同步。
- `sources.load_basis_quotes` docstring 把 IF（有映射）写成缺映射、并称「保留原始 bp」，与实现的 NaN 降级不符；已改。
- `lineage` 补 `home_summary` / `fear_greed_qvix_market` 截止日、`index_data` 日期路径修正、读取错误 `raw_errors` 展示、已知边界天数动态化。

**前端 / 契约**
- `schema_version` 1 → 2，`products.Product(schema=2)` 同步并加断言；`meta.axes` / `meta.compat` 声明两轴与最低 reader。
- `?d=` 回看遇 v1 归档时标「旧口径」并按当日快照原样展示，不用今天规则重算。
- 新增 `rvStructure` 渲染器、`rvStancePill`/`rvOddsPill`、平凡事件明细表、历史坐标表、两轴图表；`RV_ORDER`/`RV_META`/`RV_RENDER` 与后端 12 个插件一一对应。
- `RV_ORDER` 日期下拉对 v1 索引（`bull/bear`）做兼容显示。

**未改动（他人 WIP，按仓库协作纪律）**：`tests/frontend_check.py`、`web/mood.js` 中「arms 默认最近两年」的成对改动与本轮无关，保留不动。

### 11.4 v1 边界（有意为之，不是遗漏）

隔夜/日内收益分解（缺 `open`）、IV 期限结构 / 25Δ skew（逐合约 EOD 只能逐日累积）、竞价曲线 / 逐笔 / W14 的 15:30 当日窗口归档、L2 全档聚合（止于 2026-11-06），均需走新序列准入或新增采集，未在零网络 v0 里实现。

上述 5 项都是数据侧/存量代码漂移，修法分别涉及重建情绪链、REGISTRY 准入、摘要瘦身、数据目录清理与无关测试文件改动，均超出「零新序列的派生复盘」授权范围。

## 12. 与每日报告的关系：不合并，只收敛入口（2026-12-08）

用户提出「每日报告和每日复盘是否可以合并，感觉作用类似」。核查结论：**两者是单向上下游，不是同一职责的两份视图**，数据层不合并；但「看起来像两个孤立入口」是真实的体验问题，用共享组件与职责标注收敛。本节的边界约定是契约，改前先改本文。

### 12.1 为什么不合并（四条硬约束）

| 约束 | 事实 |
|---|---|
| **依赖方向** | `start_site.py` 的 `review` 步 `depends` 含 `daily_report`；`sources.load_reports()` 读 `data/daily_reports/*.json` 全历史，`forecasts.calibration()` 把 `observations` 翻译成可证伪事件算 Brier、`settle_observations()` 做跨日状态迁移。日报是复盘的**账本**，复盘是日报的**审计层**。 |
| **PIT 红线** | 合并后同一 payload 既发布判断又结算判断，改一次结算规则就可能重写历史归档；「当时可知的 p」与「事后算出的 y」混在一处，读者无法区分。违反第 3.2 节「归档只增不减、禁止事后改概率」。 |
| **回看语义** | `daily.html?d=` 取归档事实、由当前渲染规则解释；`review.html?d=` 取完整 payload（含分位 / 叙事 / 结算结论）按当日快照原样展示，不用今天规则重算。见第 3.2 节，两者互补。 |
| **故障域** | 日报只读 4 个产物、约 0.1s；复盘依赖 11 个上游（期指持仓傍晚披露、两融 T+1、期权 EOD、IV）与 12 个章节。合并后任一章节降级会连累当日快照发布，反之日报轻量链要等齐所有上游。 |

另外 `daily_reports/` 台账**永远不能删**（Brier 结算依赖）。「完全合并」实际会得到「少一个页面 + 一份不能删的隐形产物 + 一个巨型 payload」，并连带改 `products.py`（schema 1 与 2 合并）、DAG 步、11→10 页清单、nav、10 个 fallback 侧栏、`doc_stats`、CI、README、`server.PAGE_MAP`，维护成本不降反升。

### 12.2 做的是什么（A：入口收敛，零数据层改动）

1. **共享视角切换条**：`web/app.js` 的 `dailyViewSwitch(view, date)` 是唯一事实源，两页共用同一份「每日工作流」定义；当前视角高亮，另一视角是可点击链接并透传 `?d=YYYY-MM-DD`。样式在 `web/app.css`。**新增视角 = 改一处数组**，不在两个页面各写一份。
2. **侧栏语义标注**：`web/nav.js` 给两个入口加「发布 / 结算」角标，让「一个工作流、两个视角」在导航上可读；该次入口收敛未改 `NAV` 的条目、顺序与数量，`tests.nav_contract` 的单一来源断言不变（2026-12-09 应易用性反馈单独调整了分组顺序：市场数据上移至工具指标之前，并限高侧栏二级目录）。
3. **表级分工互链**：`daily.js` 的「全指标总览」标注「PIT 分位 / 赔率依据见复盘」；`review.js` 的「逐序列证据」标注「现值 / 情绪分 / 角色见日报总览」。两表**分位口径不同**（日报 `pct_all` 全历史，复盘 `pct_rank` expanding PIT）、集合也不同（28 张卡 vs 61 条序列），因此**不删列**——删列会损失「多少分位对应什么读数」的可解释性，也会造成口径误读。去重靠显式分工与跳转，不靠隐藏数据。
4. **历史日期降级**：日报归档自 2026-11-27、复盘自 2026-12-07，日数不齐。从日报历史日跳复盘可能无归档，目标页在加载失败时明确提示「该日尚无复盘归档，已显示最新复盘」并回到最新 URL，不静默 404。

**明确不改**：页面数 11、DAG 步数 30（该次入口收敛未改；2026-12-08 ETF 份额接入后为 31）、产物数 18、两份 payload 的 `schema_version`、章节插件注册表、`daily_reports/` 归档契约、任何采集与网络请求。

## 13. 提交前复核（2026-12-08，第二次代码 review）

提交前对 v0 → v2 全部新增/修改代码逐文件复核，除已验证的 12 章节 / 61 序列 / 零网络 / PIT 之外，另修 4 处「实现与声明不符」：

| 位置 | 问题 | 修法 |
|---|---|---|
| `sections/hygiene.py` | `n_hit = hit && level=="warn"` 把常驻边界「曲面历史不足」（`always=True`）算进今日命中，又漏掉 info 级动态命中「QVIX 落后」 | 改为 `hit && !always`；契约测试构造 QVIX 落后场景回归 |
| `sections/basis.py` | `cross_style.text/note` 固定用「远月相对近月」措辞，IC/IM 都有现货走 spot 口径时会把「近月对现货」误写成跨期 | 抽纯函数 `cross_style_text(kind, ic, im)`（`kind=spot/calendar`，不靠中文 metric 猜）按口径分流，两种口径各加断言 |
| `forecasts.FORECASTS` | 两条 `threshold=None` 的 note 写「守住＝未来窗口内不跌破」，实际是按 condition 方向机械翻译、且平凡事件被 `already_true()` 剔除 | 改为如实说明「机械翻译 + 平凡事件剔除」，与第 3.2 节一致 |
| `build._archive_index()` | 索引 `items` 里出现字符串 / 缺 `date` 的畸形记录时 `.get()` 抛 `AttributeError`、`items[0]["date"]` 抛 `KeyError`，损坏恢复反而失败 | 先按 `isinstance(dict) + 日期正则` 过滤，再从归档文件名补回；契约测试覆盖畸形项 |

以上均不改变数据口径与 payload 字段，只修计数构成、文案与异常路径；`data/` 不入库，重跑构建后页面产物与当日归档仍逐字节同源。

## 14. ETF 份额章节：为什么它没有违反「复盘零新序列」

2026-12-08 新增第 13 个章节「宽基ETF份额」（`sections/etf_share.py`，order=75，位于资金与升贴水之间）。它与原有章节的取数路径一致：`sources.load_etf_share()` 只读 `data/etf_share_*.csv` 并全部在 `as_of` 截断，章节本身零网络、零新采集。

区别在于**序列来源**：ETF 份额是本次明确要回答的新问题（用户问「国家队是否回补仓位」），公开数据只有份额，没有申赎主体。因此按 `AGENTS.md` 规则 2 走完整六步准入，新增 `etf_share_total` / `etf_share_index` 两条 REGISTRY 序列和 DAG 步 `etf_share`（lag=1，与 `etf_ratio` 同口径）。这不是「复盘章节顺手加一个源」，而是**数据层先合规入库，复盘再只读消费**；两套规则的边界不变。

口径红线写进章节与前端：份额≠资金额（各 ETF 净值不同，横向相加只表示份额结构）；公开数据不能识别申赎主体，季报汇金持仓只作人工锚点且只给「当前总份额低于该持仓 ⇒ 至少已减持」的下界推断，高于时**不能**反推「已回补」；沪市日频峰值与深市东财季末峰值分表、分口径，绝不跨源相除。详见 [ETF_SHARE_DESIGN.md](ETF_SHARE_DESIGN.md)。

## 15. v3 信息架构收敛（2026-12-09）

触发：用户反馈「不同分类内容里有很多重复，组织不够合理」。全量测量、方案与实施记录见
[REVIEW_IA_PLAN.md](REVIEW_IA_PLAN.md)；本节只记契约级变更与边界。

### 15.1 改了什么

| 项 | v2 | v3 |
|---|---|---|
| 序列身份 | 顶层 `sources` 与 `lineage.sources` 各一份（逐字节相同，占 payload 9.9%） | 顶层只留 `source_keys`；身份落 `evidence.rows`，血缘只留 `key/name/group/file/field/as_of/n/lag_days/lag_obs/fresh/missing` |
| 历史同分位坐标 | 异常章与结构章各一张表（`analogues` 重算重发） | 只有 `structure.coordinates` 一张（异常 top-6 ∪ 7 个锚点） |
| 组内一致性 | `evidence.groups[].lean` 与 story `verdict` 各判一次，同日可给出矛盾结论 | 只由 story 层判；证据表只给互斥分组的计数与极值 |
| 分类 | `CONSENSUS_GROUPS`（5 组，与 `SeriesSpec.group` 词名冲突） | `STORY_GROUPS`（5 个跨组视图，显式 `groups` + `keys`，导入即校验） |
| 渲染重复 | 叙事摘要表 + 10 张卡；结构主线与页首摘要逐字重复；坐标表两张 | 各只渲染一次；`structure.lines` 仅由编排层生成页首摘要 |
| 章节顺序 | 元信息（audit/hygiene）夹在账本与结构之间 | 四段：今天 → 账本 → 派生 → 口径与边界 |
| 发布 | `--no-archive` 仍写产物，会与归档不同源 | `--no-archive` 只算不写；需要时用 `--publish` 显式逃生 |

### 15.2 量化结果（2026-12-09 实测）

payload 163,002 → 137,216 字符（−15.8%）；跨章逐字重复的散文 33 → 0 条；历史坐标表 2 → 1；
归档与页面产物从「14 章 vs 15 章」恢复为逐字节同源（均 v3 / 15 章）。
页面 27 张表、目录四段；`tests.review_contract` 与浏览器冒烟（11 页 × 390/1440）均通过。

### 15.3 边界

- 不改任何数值口径与分位算法；不删任何列；不合并日报/复盘（§12 不变）。
- `group` 仍是唯一**互斥**分类（10 组，和 = 63）；`story` 是**跨组视图**，成员可重叠、**不可求和**。
- v2 归档（2026-12-07 / 12-08）只读保留，新 reader 对缺失字段降级渲染，不重写历史。
