# 投研指标工作台

基于公开数据自算的本地指标站点：恐贪指数（7 个指数）、市场情绪面板、VIX/A 股压力面板、期指持仓与升贴水、可转债栏目。纯静态页面 + 本地 Python 服务（无远程后端、无数据库、无第三方付费接口）。

| 页面 | 地址 | 内容 |
|---|---|---|
| 首页 | `http://localhost:8040/index.html` | 导航与概览 |
| 更新说明 | `http://localhost:8040/refresh.html` | 启动时各类数据的自动补充时点、lag/依赖/失败重试规则与机制边界 |
| 恐贪指数 | `http://localhost:8040/indicators.html` | 7 指数恐贪值、区间切换、因子拆解 |
| 情绪面板 | `http://localhost:8040/mood.html` | 8 项综合情绪指标（PCR 卡可切综合/沪深300/中证1000）+ 交易拥挤度 + 12 张结构观察卡片 + 顶底共振信号板与 7 张顶底信号卡 |
| 每日报告 | `http://localhost:8040/daily.html` | **事实层 / 发布**：当日快照、自动报告、1/5/20/60 日历史条件分布、全指标总览、观察清单 |
| 每日复盘 | `http://localhost:8040/review.html` | **审计层 / 结算**：今日异常、昨日判断结算、两轴证据表、宽广度/波动率/资金杠杆归因、升贴水期限结构、期权 PCR、状态转移、失真标注与数据血缘；`?d=` 回看当日归档 |

> 两页是「一个工作流、两个视角」，共用顶部视角切换并透传 `?d=`；**不合并成一份产物**——日报归档是复盘 Brier 结算依赖的事实台账。边界见 `docs/REVIEW_DESIGN.md` §12。
| 期指持仓 | `http://localhost:8040/futures.html` | 中金所前20会员的净多空：净持仓/净变化分离、历史回看（PIT）、多空拆解、席位明细、价仓四象限、中信/国君单列 |
| 期指升贴水 | `http://localhost:8040/futures_premium.html` | 换月到哪个合约最划算：四品种当月/下月/当季/下季基差与年化、月度 P80/P20 分位、换月日历跨期价差（结算口径 + T−1 对照）、换月日当月−下月每日曲线弹框、盘中实时价 |
| 宽基 ETF | `http://localhost:8040/etf.html` | 宽基 ETF 当日一览与份额结构：按指数筛选、逐笔净买入弹框、全天固定横轴 |
| VIX 面板 | `http://localhost:8040/vix.html` | 8 个指数的 30 日年化波动率历史、分位/变化、来源与 QVIX 对照；页首新增 **A 股压力面板**（11 项压力分项、快/慢广度、calm/watch/stress 状态） |
| 波动率曲面 | `http://localhost:8040/option.html` | 期权链微笑/持仓、历史回看、盘中快照；SSE 5 标的日频链（单日约 566 合约）+ 商品期权官方缓存（CZCE/DCE/GFEX/SHFE） |
| 可转债 | `http://localhost:8040/cb.html` | 2017 起长周期横截面/等权指数、近250日集思录口径、溢价率/双低/温度、双低 Top 20、全市场筛选、强赎与新债日历 |
| 暗盘行情 | `http://localhost:8040/us.html` | Hyperliquid 的美股 + 黄金/白银/布伦特油/WTI 油 + 比特币/以太坊 24 小时报价、迷你走势、选中标的 K 线与盘口 |
| 板块韭菜浓度 | `http://localhost:8040/sector.html` | 申万一级行业的交易拥挤/追涨代理分（行为代理，非真实散户比例）+ 成交额占比自身两年分位 + 涨停连板 + 东财小单资金流脉冲；按模块首次引导建立，共享逐股缓存；另有最新日解读报告生成器（`reports/leek_concentration_YYYYMMDD.html`，2026-12-19 v2 浅色版） |
| 数据体检 | `http://localhost:8040/storage.html` | 各功能数据大小/位置/可清理性分级（A自由/B昂贵/C禁删/D共享），只读体检+命令提示，不删文件 |

情绪面板的 12 张结构观察卡片（均**不计入综合情绪分**）：头部 300ETF 占比、融资余额 60 日增速、**两融担保比例·安全垫缺口（2026-11-26 新增）**、两融交易额占成交额、两融账户参与率、全 A 站上 200 日均线占比、全 A 市净率中位数（月频）、**ERP 股债归因**、公募基金股票仓位（周频）、M1-M2 剪刀差（月频）、A 股回购规模（月频）、**重要股东增减持（月频，紧邻回购）**。其中 ERP 归因是 2026-11-20 的重点项：把 rp 变动拆成股票端(1/PE)与债券端(10 年国债)贡献，专门识别「低利率造成的便宜错觉」，并在「A股风险溢价」主卡上联动显示结论。两融卡 2026-11-26 新增：主图双轴叠加平均维持担保比例与上证综指，对维保低于 240% 的时段把指数线段标红并画 240% 虚线警戒线；副图为**安全垫缺口 = 担保比例 750 日滚动中枢 − 当前值**（正=安全垫偏薄、强平压力上升），主副图缩放与竖向准星联动。副图口径已从初版「20 日变化的滚动回归残差」改为水平口径：实测残差在 8 个历史大底的平均分位 85、在 5 个顶部平均 98（顶部反而更极端，区分度 −12），无法作顶底参照；水平缺口底部 94、顶部 49，区分度 +45。残差列仍保留在 `mood_margin.csv` 供对照。回购与增减持同属产业资本行为、在「估值·杠杆·市场结构」栏目末尾连排：回购是**公司自己**买回股份，增减持是**大股东/董监高**买卖，主体不同、可互相印证。

**顶底信号与转折点**栏目同样不计入综合分：一个「顶底共振信号板」+ 7 张明细卡（破净率、新高新低差、上涨家数占比与动能广度、沪深300 RSI14、**阿姆氏指标 TRIN**、**市场宽广度综合指标**、**麦克莱伦摆动指标**）。信号板把 13 个维度统一成 fear 分位后输出底部/顶部共振度，用「趋势确认」（顺势：指数 20 日动量 / 200 日宽度 / NH-NL）和「底部反转确认」（回撤≥8% + 昨日 20 日新低今收涨 + 缩量）两套独立条件判断转向，并用沪深300 未来 20/60 日收益做历史胜率回测。**它回答赔率、不回答时点**，详见「口径与已知局限」。

**页面阅读顺序（2026-11-20 调整）**：总览（综合情绪分 + 历史走势）→ **顶底信号与转折点（结论前置）** → 8 张分项指标 → 交易拥挤度 → 估值·杠杆·市场结构 → 说明（含「解读有效性后视回测」全指标表）/ 注意事项。此前顶底栏目是按开发顺序追加在结构观察之后、夹在卡片中间；因顶底判断是本项目的核心诉求，现上移为「先给结论、再看支撑证据」。目录分组由 `mountToc()` 按 DOM 顺序自动扫描生成，无需手工调整分组顺序。共振板含 3 张 6–7 列的表格，必须全宽承载，因此单独用一张 `.card` 而非两列 `.panel-grid`。

**每日复盘（2026-12-08 新增）**：与「每日报告」互补，回答软件给不了的三类问题——今天这个读数在历史上什么位置、几个独立市场讲的是不是同一个故事、昨天的判断今天对没对。实现为独立包 `workbench/review/`（契约层 / 声明式序列目录 / 只读取数层 / 纯函数分析原语 / 章节插件 / 编排 / 前端渲染注册表），**零网络、零新序列、不改任何 REGISTRY 序列**：只读已落盘产物，全序列在 `as_of` 截断，分位统一复用 `core.pct_rank`。刻意不做个股榜单、涨停梯队、分时图复刻，也不做新的次日预测器（`research/negative_results_backlog.md` 的 N1/N3/N4/N7 已把相关回测打灭）。首页给「今日异常 / 判断结算 / 失真与降级」三块，结构分析折叠展开；`?d=2026-12-07` 读 `data/review/` 当日归档快照，**绝不用今天的规则重算历史**。设计与 v1 边界见 [docs/REVIEW_DESIGN.md](docs/REVIEW_DESIGN.md)。

**可转债栏目（2026-11-21 新增）**：独立数据链，全部使用免登录公开接口——中证指数 000832 日线、东方财富全市场转债快照与逐券纯债估值、集思录等权指数与强赎状态、同花顺新债日历。页面包含 8 个市场 KPI、中证转债/等权指数走势、**2017-11 起的长周期横截面（2017-11-17~2026-11-20，2186 个交易日，含退市券，近250日与集思录相关 0.997/0.996/0.979）**、近 250 日集思录口径、双低 Top 20 与价格-溢价率散点、309 只全市场可筛选列表、价格/溢价率分布、强赎与不强赎日历、新债申购。双低口径与集思录交叉验证：中位溢价率 67.32% 与集思录完全一致，平均双低自算 211.84 vs 集思录 212.31（样本 309 vs 311）。


## 项目规模（脚本实测）

| 项 | 值 |
|---|---|
| Python | 3.12+ |
| 页面 | 15 个（含首页） |
| DAG | 38 步 |
| REGISTRY | 115 条序列（含三条 PCR：综合 / 沪深300 / 中证1000；含申万一级行业 PE×31 + 市场 PE 对照 1，2026-12-16 V3-P2c 准入；含 etf_price_daily 2026-12-17 准入；含期指升贴水 17 条，2026-12-21 整合准入；含强度缓存 6 条，2026-12-27 已对齐） |
| 页面产物 | 24 个 |

数字由 `python tools/doc_stats.py` 从代码/目录实测生成；改代码后请先跑该脚本再改文档。

## 快速开始

- 功能细节（每日报告/每日复盘/IV/VIX/期指/拐点/因子/可转债/暗盘/A股压力）：[docs/FEATURES.md](docs/FEATURES.md)
- 运维（首次启动/定时增量/校验修复/更新策略/口径局限）：[docs/OPERATIONS.md](docs/OPERATIONS.md)

```bat
启动.cmd
```

两个批处理入口内容相同：`启动.cmd`（首选）与 `启动.bat`。都用 Windows CRLF 换行，双击任一个即可启动站点：脚本先起站点（8040），等待端口就绪后即完成；已监听 8040 时会提示"已在运行"并跳过，不会重复启动。**守护进程默认不启用**——关闭「恐贪指数-Site」窗口就是真正停止，不会再被拉起；需要"站点意外退出自动重启"时，取消脚本里 `rem start "" "%PYW%" tools\watchdog.py -- --no-browser` 这一行的注释即可（watchdog 用 `pythonw.exe` 无窗口运行，日志在 `data/_runs/watchdog.log`，重复双击时多出来的 watchdog 会因单实例锁自行退出）。桌面上只常驻「恐贪指数-Site」一个窗口。脚本优先使用 `D:\ProgramData\anaconda3\python.exe`（采集依赖齐全），路径不存在时回退到 PATH 里的 `python`；启动前会清空继承的 `http(s)_proxy` 变量，同时暗盘行情（Hyperliquid）在请求层固定直连、不读系统/环境代理，避免坏代理导致 SSL 握手失败。若双击 `.bat` 弹出「选择应用程序」，说明系统里 `.bat` 关联被用户级设置覆盖，双击同目录的 `修复双击关联.reg` 并确认导入即可恢复 Windows 默认关联；不导入也能用 `启动.cmd` 或下面的命令行方式启动。批处理内部统一带 `chcp 65001`，中文提示不会乱码。

或命令行：

```bash
python -m pip install -r requirements.txt
python start_site.py            # 逐步骤检查，只增量更新落后的部分，然后启动
python start_site.py --dry-run  # 只打印每个步骤的数据日期与执行计划，不动数据、不起服务
python start_site.py --force    # 忽略新鲜度，38 步全部按增量口径重跑
python start_site.py --deep     # 与 --force 同用：向子脚本透传 --force 做全历史重算（很慢，慎用）
python start_site.py --only=cb,mood  # 只允许指定分组/步骤参与更新
python start_site.py --no-browser    # 同上，但不自动打开浏览器（后台/测试）；定时仍启用
python start_site.py --no-schedule   # 关闭 16:10–23:10 每小时 + 00:10 + 周六 10:10 的定时增量
python serve.py                 # 只起静态服务，不更新数据（调试页面时用）
```

按 `Ctrl+C` 或关闭窗口停止服务。默认端口 `8040`、绑定 `127.0.0.1`（`config.py` 定义），若被占用会提示已有实例在运行。远程部署可经环境变量覆盖（2026-12-25 新增）：`SITE_PORT` 改端口、`SITE_BIND` 改绑定地址（对外服务设 `0.0.0.0`）、`SITE_ALLOWED_HOSTS` 逗号分隔放行公网 Host 防 DNS rebinding（默认空=仅本机）；详见 [docs/OPERATIONS.md](docs/OPERATIONS.md)「远程部署与环境变量」。

依赖环境：Python 3.12+ + akshare 1.20.65（见 `requirements.txt`）。ECharts 5.6.1 已放在 `vendor/`，页面完全离线可用。

## 目录结构

根目录只保留入口、包目录与静态资源；代码、页面、文档、报告、研究脚本、备份已分层：

```
根目录
├─ 启动.cmd / 启动.bat / 修复双击关联.reg   入口
├─ start_site.py / serve.py                薄包装（实际逻辑在 workbench/entry/）
├─ workbench/                              Python 包
│  ├─ paths.py                             ROOT / DATA / WEB / REPORTS 唯一来源
│  ├─ config.py / core.py / factor_utils.py
│  ├─ pipeline/                            40 个 pipeline 脚本；DAG 38 步
│  ├─ review/                              每日复盘子系统（契约/目录/取数/原语/章节插件/编排）
│  ├─ services/us_dark.py                  暗盘行情服务
│  ├─ entry/start_site.py / serve.py       编排、静态服务、302 页面映射
│  ├─ web/server.py                        SiteHandler（旧 URL 302 → /web/）
│  └─ audit/transform.py                   原 audit_transform.py
├─ web/                                    15 个页面 + app.css/app.js/nav.js + 渲染器
├─ data/                                   派生数据（gitignore，不入库）
├─ vendor/                                 ECharts（页面与报告共用）
├─ reports/                                11 份评估/方案报告（HTML）+ 7 份研究/回测报告（Markdown）+ 4 份回测 JSON
├─ docs/                                   结构说明、重构计划、数据说明 + previews/
├─ research/                               一次性探针与报告生成器
├─ tests/smoke.py                          无网络冒烟测试
├─ archive/                                旧版脚本与备份（backups/）
└─ .git / .gitignore / requirements.txt / README.md
```

- 页面访问：`/index.html` 等旧 URL 会 **302** 到 `/web/index.html`，浏览器地址变化但书签仍可用；
- `reports/*.html` 引用 `../vendor/echarts.min.js`，双击或从站点打开都可正常出图；
- `research/*.py` 需**从根目录运行**（如 `python research/_composite_probe.py`），`_gen_*.py` 输出到 `reports/`；
- 审计脚本：`python -m workbench.audit.transform`（输出 `data/transform_audit.json`）；
- 冒烟测试：`python -m tests.smoke`；
- 结构规则见 [docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md)，完整重构记录见 [docs/REFACTOR_PLAN.md](docs/REFACTOR_PLAN.md)，`data/` 用途见 [docs/DATA_LAYOUT.md](docs/DATA_LAYOUT.md)。

## 代码结构

> 下列 Python 文件均位于 `workbench/` 下（`pipeline/`、`services/`、`entry/`、`audit/`），
> 页面与前端资源位于 `web/`；为可读性省略目录前缀。命令行入口仍是根目录的 `start_site.py` / `serve.py`。

```
编排层   启动.bat → start_site.py          新鲜度判定 + 显式 DAG 编排 + 静态服务
        启动.bat → tools/watchdog.py      站点守护：意外退出自动拉起
计算层   build_fear_greed.py              7 指数恐贪（独立链）
         rebuild_turnover.py             全市场换手率（交易所口径）      ┐
         build_crowding.py               交易拥挤度                      │
         build_etf_ratio.py              头部 300ETF 占比                │ 情绪链上游
         build_margin.py                 两融增速 + 担保比例/安全垫缺口   │
         build_pb.py                     全A PB（月频）                  │
         build_breadth.py                全A 市场宽度（收盘价缓存）      │
         build_below_net.py              破净率（2005 起日频）           │
         build_breadth_extra.py          NH-NL/腾落线/动能广度(零请求)   │
         build_arms.py                   阿姆氏TRIN/宽度综合分/麦氏摆动(零请求)│ 情绪链上游
         build_fund_position.py          基金股票仓位(周频)              │
         build_money_supply.py           M1-M2 剪刀差(月频)             │
         build_repurchase.py             A股回购规模(月频)               │
         build_holder_change.py          重要股东增减持(月频)            ┘
         build_turning.py                顶底共振信号板 + 回测（由 build_mood 调用）
         build_mood.py                   情绪面板汇总 + ERP 股债归因 + 输出
         build_confirm.py                拐点确认层：背离/涨跌停/VRP（独立输出，排在 build_mood 之后）
         build_cb.py                     可转债栏目：指数/全市场/长周期/双低/强赎/新债（独立链）
         us_dark.py                      暗盘行情：Hyperliquid 行情服务（WS 采集 + 5 秒快照 + /api/usdark/*，按需启停）
         build_factor_matrix.py          L0 因子变换层：25 因子 × 12 种 PIT 变换 → 统一因子矩阵
         audit_efficacy.py               L1 常驻效力审计：IC/IR/分层/FDR/条件IC/多轨道稳健性
公共层   config.py                        全局口径系数、抓取参数、端口
         core.py                          路径/日期/日志/缓存/分位/交易日历
         factor_utils.py                  L0/L1 研究公共层：PIT 变换、统计检验、json/js 双写
         app.js                           前端公共层：十字准星 helper + 二级目录组件 mountToc()
         app.css                          14 页共用主题变量（浅/暗双主题）+ 目录样式
数据层   data/                            CSV 缓存 + JSON/JS 输出（派生产物，不入库）
展示层   index.html / refresh.html / indicators.html / mood.html / daily.html / review.html / sector.html / vix.html / option.html / futures.html / futures_premium.html / us.html / cb.html / vendor/
         review.js                        每日复盘渲染器（读 data/review_data.js + data/review/YYYY-MM-DD.json）
         daily.js                         每日报告渲染器（读 data/daily_report.js）
         cb.js                            可转债栏目渲染器（读 data/cb_data.js）
         us.js                            暗盘行情渲染器（5 秒轮询 · 后台也刷新 + 迷你走势/盘口/K 线）
         confirm_cards.js                 拐点确认层独立渲染器（读 data/confirm_data.js）
         factor_audit_cards.js           因子研究层独立渲染器（读 factor_matrix.js + efficacy_audit.js）
文档层   reports/                       评估/方案报告（11 份 HTML）+ 研究/回测报告（7 份 Markdown）+ 回测 JSON（4 份）
         docs/                          结构说明（PROJECT_STRUCTURE.md）+ previews/ 预览截图
         research/                      一次性探针与报告生成器（BASE 指向项目根，输出到 reports/）
archive/                                治理前旧版脚本与备份（backups/ 内为 HTML/JS 改动前快照）
```

`build_mood.py` 内部按「取数 `load_sources()` → ERP 股债归因 `build_erp_attrib(src)` → 指标注册表 `METRIC_BUILDERS` / `MACRO_BUILDERS` / `SIGNAL_BUILDERS` → 共振板 `build_turning.build()` → 组装 `build_composite()` → 输出 `write_output()`」组织，每个指标一个 `calc_*` 函数。**新增指标只需写一个 `calc_*` 并在注册表登记一行**，不用动 `main()`；卡片带 `data-toc` / `data-toc-group` 后会自动进入二级目录。ERP 归因复用 `load_sources()` 已加载的 PE / 国债序列，落盘 `mood_erp_attrib.csv` 供归因卡片与 rp 主卡警示读取，故由 `main()` 同进程调用、不单独占 DAG 节点。

`start_site.py` 的 `STEPS` 定义了显式依赖顺序与每一步的产物探针，情绪链必须按
`rebuild_turnover → build_crowding → build_etf_ratio → build_margin → build_pb → build_breadth → build_below_net → build_breadth_extra → build_arms → build_fund_position → build_money_supply → build_repurchase → build_holder_change → build_mood → build_confirm → build_cn_stress → build_factor_matrix → audit_efficacy → build_horizon_profile → build_daily_confidence → build_rsi_breadth → build_own_iv → build_fear_greed → build_vix_panel → build_daily_report`
执行，否则汇总脚本读到的是旧的上游数据。`build_arms.py` 必须排在宽度/成交额缓存之后（它读的是那些 CSV 与逐股缓存）；`build_confirm.py` 必须排在 `build_mood.py` **之后**（要读当天生成的 `mood_data.json` 综合分历史）；`build_factor_matrix.py → audit_efficacy.py` 顺序不可颠倒（L1 的因子值唯一来源是 L0 的 `data/factor_matrix.csv`）。这四个后置脚本都只读现有产物、只写自己的文件，不回写 `mood_data.json`。可转债链 `build_cb.py` 与前两条链无依赖，单独登记为 `group="cb"`。新增构建脚本时要同步登记到 `STEPS`，并写明 `probe`（产物日期探针）、`lag`（允许落后的交易日数）与 `depends`（读了哪些上游的产物）。

`build_turning.py` 不单独列入 DAG：它由 `build_mood.main()` 在 `load_sources()` 之后同进程调用（此时各源缓存已落盘），并生成信号卡要读的 `mood_tech.csv`。也可 `python -m workbench.pipeline.build_turning` 单独重算。

## 页面内二级目录

`mood.html`（29 个锚点，分 6 组）与 `indicators.html`（4 个锚点）在页面顶部有吸顶目录条，侧边栏同步生成二级树。一级目录是页面分组，二级是该组卡片。**默认全部展开**：目录条一次列出所有卡片（按分组标签分隔），侧栏所有分组也默认展开；点某分组 = 只看该组，点「全部展开」恢复。

- 点击卡片平滑滚动定位，卡片边框闪烁提示，地址栏 hash 同步更新，**链接可直接分享到某张卡片**（如 `mood.html#toc_pcr`）。
- 只有 1 张卡片的分组（如「交易拥挤度」）点一下直接跳转；顶底信号分组包含共振板与 7 张明细卡。
- 按 `/` 聚焦搜索框，输入名称即时过滤，`↑` `↓` 选择、`Enter` 跳转、`Esc` 关闭。
- 页面滚动时自动高亮当前卡片，但**不会**把「全部展开」视图收成单组；"收起"状态按页面记忆在 `localStorage`。

目录由 `app.js` 的 `mountToc()` 扫描 DOM 自动生成：**卡片只要加 `data-toc="名称" data-toc-group="分组"` 就会自动进目录**，新增指标不需要改目录代码。页面在 `render()` 完成后调用一次 `mountToc({app:"#app", bar:"#tocBar", side:"#tocSide"})` 即可。首页入口卡 10 张（核心栏目优先：恐贪/情绪/日报/复盘/期指持仓/升贴水/VIX/因子画像/可转债/暗盘），未启用目录。


## 常见问题

- **启动时大量 `AttributeError: module 'akshare' has no attribute ...`**：环境里的 akshare 与 `requirements.txt` 锁定的 1.20.65 不一致（如 1.17.8 没有 `calendar_trade_date_hist_sina` / `index_zh_daily_sina` / `stock_zh_a_spot_sina`）。运行 `python -m pip install -r requirements.txt` 即可；`start_site.py` 现在会在更新前检查这三个接口，缺失时直接跳过数据更新并用现有数据启动，不再刷 20 多段 traceback。
- **恐贪指数提示「隐波源不可用」**：QVIX 的唯一上游 `optbbs.com` 会整站 502。`build_fear_greed.py` 会先 5 秒探测快速失败，再依次降级到截止日最新的本地缓存、`data/mood_qvix.csv`、上一版 `index_data.json` 的 QVIX 序列；仍无 QVIX 的指数用 **RV20 已实现波动率代理**，保证 7 个指数都能更新，并在卡片 `source_note`、`qvix_fallback` 与页面顶部标注降级来源。RV 与 QVIX 口径不同，不能直接比较历史分位；源恢复后重跑即切回。
- **双击 `启动.bat` 弹出「选择应用程序」**：改用 `启动.cmd`（关联与 `.bat` 独立），或双击 `修复双击关联.reg` 导入后重启资源管理器；也可右键 → 打开方式 → 选择「Windows 命令处理器 / 命令提示符」并勾选「始终使用此应用」。
- **一直显示"数据加载中"**：确认是通过 `http://localhost:8040/...` 访问而非直接双击 HTML（`file://` 下 fetch 会被拦截）。
- **数据日期不齐**：正常现象，卡片上的"数据至 YYYY-MM-DD"才是真实截止日。
- **想强制刷新**：`python start_site.py --force`（全部步骤按增量口径重跑，不向子脚本透传 `--force`）；确实要全历史重算再加 `--deep`。只想看哪些步骤落后而不跑数据，用 `--dry-run`。
- **改错了想回滚**：`git log` / `git diff` 可用；`archive/` 保存了治理前的旧版脚本快照。
- **改配色**：只改 `app.css` 的 `:root` / `[data-theme="dark"]` 即可，14 页共用。
- **新增卡片没进目录**：确认元素上有 `data-toc` / `data-toc-group`，且 `mountToc()` 在 `innerHTML` 赋值之后调用。
- **目录挡住卡片标题**：目录条吸顶偏移是动态计算的；若调整了 `.topbar` 高度，检查 `app.js` 的 `offset()`。

## 已完成 / 变更记录

- 页面、DAG、REGISTRY、产物数量以 `python tools/doc_stats.py` 实测为准。
- 详细发布记录与逐项验证见 [CHANGELOG.md](CHANGELOG.md)；文档索引见 [docs/INDEX.md](docs/INDEX.md)。
