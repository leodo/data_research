# 投研指标工作台

基于公开数据自算的本地指标站点：恐贪指数（7 个指数）、市场情绪面板、期指持仓与可转债栏目。纯静态页面 + Python 数据脚本，无后端、无数据库、无第三方付费接口。

| 页面 | 地址 | 内容 |
|---|---|---|
| 首页 | `http://localhost:8040/index.html` | 导航与概览 |
| 恐贪指数 | `http://localhost:8040/indicators.html` | 7 指数恐贪值、区间切换、因子拆解 |
| 情绪面板 | `http://localhost:8040/mood.html` | 8 项综合情绪指标 + 交易拥挤度 + 10 张结构观察卡片 + 顶底共振信号板与 7 张顶底信号卡 |
| 每日报告 | `http://localhost:8040/daily.html` | 当日快照、自动报告、1/5/20/60 日历史条件分布、全指标总览、观察清单 |
| 期指持仓 | `http://localhost:8040/futures.html` | 中金所前20会员的净多空：净持仓/净变化分离、历史回看（PIT）、多空拆解、席位明细、价仓四象限、中信/国君单列 |
| VIX 面板 | `http://localhost:8040/vix.html` | 8 个指数的 30 日年化波动率历史、分位/变化、来源与 QVIX 对照 |
| 可转债 | `http://localhost:8040/cb.html` | 2017 起长周期横截面/等权指数、近250日集思录口径、溢价率/双低/温度、双低 Top 20、全市场筛选、强赎与新债日历 |
| 暗盘行情 | `http://localhost:8040/us.html` | Hyperliquid 的美股 + 黄金/白银/布伦特油/WTI 油 + 比特币/以太坊 24 小时报价、迷你走势、选中标的 K 线与盘口 |

情绪面板的 10 张结构观察卡片（均**不计入综合情绪分**）：头部 300ETF 占比、两融余额 60 日增速、**两融担保比例·安全垫缺口（2026-11-26 新增）**、全 A 站上 200 日均线占比、全 A 市净率中位数（月频）、**ERP 股债归因**、公募基金股票仓位（周频）、M1-M2 剪刀差（月频）、A 股回购规模（月频）、**重要股东增减持（月频，紧邻回购）**。其中 ERP 归因是 2026-11-20 的重点项：把 rp 变动拆成股票端(1/PE)与债券端(10 年国债)贡献，专门识别「低利率造成的便宜错觉」，并在「A股风险溢价」主卡上联动显示结论。两融卡 2026-11-26 新增：主图双轴叠加平均维持担保比例与上证综指，对维保低于 240% 的时段把指数线段标红并画 240% 虚线警戒线；副图为**安全垫缺口 = 担保比例 750 日滚动中枢 − 当前值**（正=安全垫偏薄、强平压力上升），主副图缩放与竖向准星联动。副图口径已从初版「20 日变化的滚动回归残差」改为水平口径：实测残差在 8 个历史大底的平均分位 85、在 5 个顶部平均 98（顶部反而更极端，区分度 −12），无法作顶底参照；水平缺口底部 94、顶部 49，区分度 +45。残差列仍保留在 `mood_margin.csv` 供对照。回购与增减持同属产业资本行为、在「估值·杠杆·市场结构」栏目末尾连排：回购是**公司自己**买回股份，增减持是**大股东/董监高**买卖，主体不同、可互相印证。

**顶底信号与转折点**栏目同样不计入综合分：一个「顶底共振信号板」+ 7 张明细卡（破净率、新高新低差、上涨家数占比与动能广度、沪深300 RSI14、**阿姆氏指标 TRIN**、**市场宽广度综合指标**、**麦克莱伦摆动指标**）。信号板把 13 个维度统一成 fear 分位后输出底部/顶部共振度，用「趋势确认」（顺势：指数 20 日动量 / 200 日宽度 / NH-NL）和「底部反转确认」（回撤≥8% + 昨日 20 日新低今收涨 + 缩量）两套独立条件判断转向，并用沪深300 未来 20/60 日收益做历史胜率回测。**它回答赔率、不回答时点**，详见「口径与已知局限」。

**页面阅读顺序（2026-11-20 调整）**：总览（综合情绪分 + 历史走势）→ **顶底信号与转折点（结论前置）** → 8 张分项指标 → 交易拥挤度 → 估值·杠杆·市场结构 → 说明（含「解读有效性后视回测」全指标表）/ 注意事项。此前顶底栏目是按开发顺序追加在结构观察之后、夹在卡片中间；因顶底判断是本项目的核心诉求，现上移为「先给结论、再看支撑证据」。目录分组由 `mountToc()` 按 DOM 顺序自动扫描生成，无需手工调整分组顺序。共振板含 3 张 6–7 列的表格，必须全宽承载，因此单独用一张 `.card` 而非两列 `.panel-grid`。

**可转债栏目（2026-11-21 新增）**：独立数据链，全部使用免登录公开接口——中证指数 000832 日线、东方财富全市场转债快照与逐券纯债估值、集思录等权指数与强赎状态、同花顺新债日历。页面包含 8 个市场 KPI、中证转债/等权指数走势、**2017-11 起的长周期横截面（2017-11-17~2026-11-20，2186 个交易日，含退市券，近250日与集思录相关 0.997/0.996/0.979）**、近 250 日集思录口径、双低 Top 20 与价格-溢价率散点、309 只全市场可筛选列表、价格/溢价率分布、强赎与不强赎日历、新债申购。双低口径与集思录交叉验证：中位溢价率 67.32% 与集思录完全一致，平均双低自算 211.84 vs 集思录 212.31（样本 309 vs 311）。


## 快速开始

- 功能细节（每日报告/IV/VIX/期指/拐点/因子/可转债/暗盘）：[docs/FEATURES.md](docs/FEATURES.md)
- 运维（首次启动/定时增量/校验修复/更新策略/口径局限）：[docs/OPERATIONS.md](docs/OPERATIONS.md)

```bat
启动.cmd
```

两个批处理入口内容相同：`启动.cmd`（首选）与 `启动.bat`。都用 Windows CRLF 换行，双击任一个即可更新数据并打开站点。若双击 `.bat` 弹出「选择应用程序」，说明系统里 `.bat` 关联被用户级设置覆盖，双击同目录的 `修复双击关联.reg` 并确认导入即可恢复 Windows 默认关联；不导入也能用 `启动.cmd` 或下面的命令行方式启动。批处理内部统一带 `chcp 65001`，中文提示不会乱码。

或命令行：

```bash
python -m pip install -r requirements.txt
python start_site.py            # 逐步骤检查，只增量更新落后的部分，然后启动
python start_site.py --dry-run  # 只打印每个步骤的数据日期与执行计划，不动数据、不起服务
python start_site.py --force    # 忽略新鲜度，28 步全部按增量口径重跑
python start_site.py --deep     # 与 --force 同用：向子脚本透传 --force 做全历史重算（很慢，慎用）
python start_site.py --only=cb,mood  # 只允许指定分组/步骤参与更新
python start_site.py --no-browser    # 同上，但不自动打开浏览器（后台/测试）；定时仍启用
python start_site.py --no-schedule   # 关闭 16:10/18:10/21:10 + 周六 10:10 的定时增量
python serve.py                 # 只起静态服务，不更新数据（调试页面时用）
```

按 `Ctrl+C` 或关闭窗口停止服务。端口固定 `8040`（`config.py` 中定义），若被占用会提示已有实例在运行。

依赖环境：Python 3.13 + akshare 1.20.65（见 `requirements.txt`）。ECharts 5.6.1 已放在 `vendor/`，页面完全离线可用。

## 目录结构

根目录只保留入口、包目录与静态资源；代码、页面、文档、报告、研究脚本、备份已分层：

```
根目录
├─ 启动.cmd / 启动.bat / 修复双击关联.reg   入口
├─ start_site.py / serve.py                薄包装（实际逻辑在 workbench/entry/）
├─ workbench/                              Python 包
│  ├─ paths.py                             ROOT / DATA / WEB / REPORTS 唯一来源
│  ├─ config.py / core.py / factor_utils.py
│  ├─ pipeline/                            28 个脚本（27 个 DAG 节点 + build_turning）
│  ├─ services/us_dark.py                  暗盘行情服务
│  ├─ entry/start_site.py / serve.py       编排、静态服务、302 页面映射
│  ├─ web/server.py                        SiteHandler（旧 URL 302 → /web/）
│  └─ audit/transform.py                   原 audit_transform.py
├─ web/                                    6 个页面 + app.css/app.js + 渲染器
├─ data/                                   派生数据（gitignore，不入库）
├─ vendor/                                 ECharts（页面与报告共用）
├─ reports/                                9 份评估/方案报告（HTML）+ 1 份研究备忘（Markdown）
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
         app.css                          六页共用主题变量（浅/暗双主题）+ 目录样式
数据层   data/                            CSV 缓存 + JSON/JS 输出（派生产物，不入库）
展示层   index.html / indicators.html / mood.html / daily.html / cb.html / us.html / vendor/
         daily.js                         每日报告渲染器（读 data/daily_report.js）
         cb.js                            可转债栏目渲染器（读 data/cb_data.js）
         us.js                            暗盘行情渲染器（5 秒轮询 + 可见性门控 + 迷你走势/盘口/K 线）
         confirm_cards.js                 拐点确认层独立渲染器（读 data/confirm_data.js）
         factor_audit_cards.js           因子研究层独立渲染器（读 factor_matrix.js + efficacy_audit.js）
文档层   reports/                       评估/方案报告（9 份 HTML）+ 研究备忘（Markdown）
         docs/                          结构说明（PROJECT_STRUCTURE.md）+ previews/ 预览截图
         research/                      一次性探针与报告生成器（BASE 指向项目根，输出到 reports/）
archive/                                治理前旧版脚本与备份（backups/ 内为 HTML/JS 改动前快照）
```

`build_mood.py` 内部按「取数 `load_sources()` → ERP 股债归因 `build_erp_attrib(src)` → 指标注册表 `METRIC_BUILDERS` / `MACRO_BUILDERS` / `SIGNAL_BUILDERS` → 共振板 `build_turning.build()` → 组装 `build_composite()` → 输出 `write_output()`」组织，每个指标一个 `calc_*` 函数。**新增指标只需写一个 `calc_*` 并在注册表登记一行**，不用动 `main()`；卡片带 `data-toc` / `data-toc-group` 后会自动进入二级目录。ERP 归因复用 `load_sources()` 已加载的 PE / 国债序列，落盘 `mood_erp_attrib.csv` 供归因卡片与 rp 主卡警示读取，故由 `main()` 同进程调用、不单独占 DAG 节点。

`start_site.py` 的 `STEPS` 定义了显式依赖顺序与每一步的产物探针，情绪链必须按
`rebuild_turnover → build_crowding → build_etf_ratio → build_margin → build_pb → build_breadth → build_below_net → build_breadth_extra → build_arms → build_fund_position → build_money_supply → build_repurchase → build_holder_change → build_mood → build_confirm → build_factor_matrix → audit_efficacy → build_horizon_profile → build_daily_confidence → build_rsi_breadth → build_own_iv → build_fear_greed → build_vix_panel → build_daily_report`
执行，否则汇总脚本读到的是旧的上游数据。`build_arms.py` 必须排在宽度/成交额缓存之后（它读的是那些 CSV 与逐股缓存）；`build_confirm.py` 必须排在 `build_mood.py` **之后**（要读当天生成的 `mood_data.json` 综合分历史）；`build_factor_matrix.py → audit_efficacy.py` 顺序不可颠倒（L1 的因子值唯一来源是 L0 的 `data/factor_matrix.csv`）。这四个后置脚本都只读现有产物、只写自己的文件，不回写 `mood_data.json`。可转债链 `build_cb.py` 与前两条链无依赖，单独登记为 `group="cb"`。新增构建脚本时要同步登记到 `STEPS`，并写明 `probe`（产物日期探针）、`lag`（允许落后的交易日数）与 `depends`（读了哪些上游的产物）。

`build_turning.py` 不单独列入 DAG：它由 `build_mood.main()` 在 `load_sources()` 之后同进程调用（此时各源缓存已落盘），并生成信号卡要读的 `mood_tech.csv`。也可 `python -m workbench.pipeline.build_turning` 单独重算。

## 页面内二级目录

`mood.html`（29 个锚点，分 6 组）与 `indicators.html`（4 个锚点）在页面顶部有吸顶目录条，侧边栏同步生成二级树。一级目录是页面分组，二级是该组卡片。**默认全部展开**：目录条一次列出所有卡片（按分组标签分隔），侧栏所有分组也默认展开；点某分组 = 只看该组，点「全部展开」恢复。

- 点击卡片平滑滚动定位，卡片边框闪烁提示，地址栏 hash 同步更新，**链接可直接分享到某张卡片**（如 `mood.html#toc_pcr`）。
- 只有 1 张卡片的分组（如「交易拥挤度」）点一下直接跳转；顶底信号分组包含共振板与 7 张明细卡。
- 按 `/` 聚焦搜索框，输入名称即时过滤，`↑` `↓` 选择、`Enter` 跳转、`Esc` 关闭。
- 页面滚动时自动高亮当前卡片，但**不会**把「全部展开」视图收成单组；"收起"状态按页面记忆在 `localStorage`。

目录由 `app.js` 的 `mountToc()` 扫描 DOM 自动生成：**卡片只要加 `data-toc="名称" data-toc-group="分组"` 就会自动进目录**，新增指标不需要改目录代码。页面在 `render()` 完成后调用一次 `mountToc({app:"#app", bar:"#tocBar", side:"#tocSide"})` 即可。首页只有 4 张入口卡、一屏可见，未启用目录。


## 常见问题

- **启动时大量 `AttributeError: module 'akshare' has no attribute ...`**：环境里的 akshare 与 `requirements.txt` 锁定的 1.20.65 不一致（如 1.17.8 没有 `calendar_trade_date_hist_sina` / `index_zh_daily_sina` / `stock_zh_a_spot_sina`）。运行 `python -m pip install -r requirements.txt` 即可；`start_site.py` 现在会在更新前检查这三个接口，缺失时直接跳过数据更新并用现有数据启动，不再刷 20 多段 traceback。
- **恐贪指数提示「隐波源不可用」**：QVIX 的唯一上游 `optbbs.com` 会整站 502。`build_fear_greed.py` 会先 5 秒探测快速失败，再依次降级到截止日最新的本地缓存、`data/mood_qvix.csv`、上一版 `index_data.json` 的 QVIX 序列；仍无 QVIX 的指数用 **RV20 已实现波动率代理**，保证 7 个指数都能更新，并在卡片 `source_note`、`qvix_fallback` 与页面顶部标注降级来源。RV 与 QVIX 口径不同，不能直接比较历史分位；源恢复后重跑即切回。
- **双击 `启动.bat` 弹出「选择应用程序」**：改用 `启动.cmd`（关联与 `.bat` 独立），或双击 `修复双击关联.reg` 导入后重启资源管理器；也可右键 → 打开方式 → 选择「Windows 命令处理器 / 命令提示符」并勾选「始终使用此应用」。
- **一直显示"数据加载中"**：确认是通过 `http://localhost:8040/...` 访问而非直接双击 HTML（`file://` 下 fetch 会被拦截）。
- **数据日期不齐**：正常现象，卡片上的"数据至 YYYY-MM-DD"才是真实截止日。
- **想强制刷新**：`python start_site.py --force`（全部步骤按增量口径重跑，不向子脚本透传 `--force`）；确实要全历史重算再加 `--deep`。只想看哪些步骤落后而不跑数据，用 `--dry-run`。
- **改错了想回滚**：`git log` / `git diff` 可用；`archive/` 保存了治理前的旧版脚本快照。
- **改配色**：只改 `app.css` 的 `:root` / `[data-theme="dark"]` 即可，四页共用。
- **新增卡片没进目录**：确认元素上有 `data-toc` / `data-toc-group`，且 `mountToc()` 在 `innerHTML` 赋值之后调用。
- **目录挡住卡片标题**：目录条吸顶偏移是动态计算的；若调整了 `.topbar` 高度，检查 `app.js` 的 `offset()`。

## 已完成

- 7 指数恐贪 + 8 项综合情绪指标 + 交易拥挤度 + 9 张结构观察卡片 + 7 张顶底信号卡
- 顶底信号：rp 口径修复、破净率、NH-NL / 涨跌家数 / 动能广度、RSI14、13 维共振板与胜率回测
- 2026-11-20 二批：ERP 股债归因（含 rp 主卡联动警示）、基金股票仓位、M1-M2 剪刀差、A股回购规模、阿姆氏指标 TRIN（双口径）、市场宽广度综合分 / 麦克莱伦摆动 / Zweig 宽度推力
- 页面内二级目录：默认全部展开、分组筛选、搜索、滚动高亮、侧栏树、hash 直达（mood 页 29 个卡片锚点 / 6 组）
- 2026-11-20 全量数据复核：独立重算 23 张面板 + 13 维共振板 + 7 指数恐贪，修复解读方向说反、新基金发行 9 年空洞、综合分历史截断、ERP 双分位、SSE 对比图不更新、TRIN 普跌日误判等 6 类问题
- 2026-11-20 页面顺序：顶底信号与转折点栏目由「夹在结构观察之后」上移到综合分走势之后，改为结论前置；目录分组随 DOM 自动重排
- 2026-11-20 TRIN 解读复核：数值计算无误，但网页「高位=恐慌超卖/底部」的解读在 A 股不成立（全历史 TRIN>2 的 96 日中 67 日为普涨日、仅 1 日为恐慌日）；补齐普涨日镜像屏蔽、改双向文案与阈值线标签、卡片加极端单边日诊断
- 2026-11-20 分项详细解读：25 个解读区（24 张分项卡 + 综合分），每卡 8 个板块，含跨周期口径辨析、近期变化、历史区间位置、同分位区间的沪深300前瞻收益统计与全历史基准；`build_mood.py` 注入 `hs300_close` 序列，浅/暗双主题无溢出验证
- 2026-11-20 动态事实 / 历史回放 / 后视回测：`build_facts()` 消除源码中写死且已失真的历史数字；`{@key}` 占位符统一替换；基于 PIT expanding 分位实现任意历史日解读回放（含无数据保护、PIT 前瞻样本、局部刷新）；25 项「悲观−亢奋价差」方向一致性回测表；Python 独立复算逐项与页面一致
- 2026-11-20 三批：数据更新至 11-20；全部 27 张走势图的滚动条默认窗口改为最近两年；新增第 9 张结构观察卡「重要股东增减持」，紧邻「A股回购规模」连排，附带口径估算、MARKET 二级市场占比与 PIT 公告日归档
- 2026-11-21 拐点确认层：情绪-价格底背离、涨跌停家数/缩量止跌、VRP，独立 `build_confirm.py` + `confirm_cards.js`，不进综合分、不改共振板；严格 PIT 回测 + 阈值稳健性 + 方向自证伪，浅/暗主题与 TOC 均已验证
- 2026-11-21 因子研究层：L0 双轨 PIT 因子矩阵（25 因子 × 12 变换 + 元数据 + PIT 回放自检）+ L1 常驻效力审计（统一输入、条件 IC 纳入 FDR、联合校正、试验日志、多轨道稳健性），独立 `factor_utils.py` / `build_factor_matrix.py` / `audit_efficacy.py` / `factor_audit_cards.js`，接入 DAG 末尾，浅/暗主题与 TOC 已验证
- 2026-11-21 可转债栏目：中证 000832 指数、集思录等权指数/温度、309 只全市场双低与溢价率、纯债价值、强赎/不强赎日历、新债申购；独立 `build_cb.py` + `cb.html` + `cb.js`，浅/暗主题与 TOC 已验证
- 2026-11-30 期指持仓栏目：CFFEX 前20会员逐日排名 + 日行情，净持仓/净变化/多空拆解/席位明细/价仓四象限；独立 `build_futures.py` + `futures.html` + `futures.js`，默认 500 日窗口，接入 REGISTRY/DAG/审计/测试
- 2026-11-21 可转债长周期补全：东财逐券历史（含退市券）复算 2017-11 至 2026-11 的横截面/等权指数/温度代理，2186 个交易日；近 250 日与集思录相关 0.997/0.996/0.979；首次全量约 5–10 分钟，日常增量约数秒到几十秒
- 2026-11-22 暗盘行情栏目：Hyperliquid 65 → 66 个标的（61 美股 + 黄金/白银/布伦特油/WTI 油 + 主交易所 BTC；2026-11-24 再加主交易所 ETH，合计 68 个），标准库 WebSocket 采集 trades/bbo/l2Book，表格 9 列（含「收盘以来」「前一日」）+ 中文名主显示 + 24h 迷你走势，2026-11-23 把原「24h 涨跌」改为「收盘以来」，右侧选中标的 24h K 线与买卖盘（窄屏自动上下排列）；每 5 秒落快照；按可见性门控采集（CDP 实测隐藏期间 0 请求，20 秒无心跳断开），无新成交时只显示真实成交/报价时间
- 2026-11-22 依赖与隐波容错：环境 akshare 由 1.17.8 升到 requirements 锁定的 1.20.65，修复 `calendar_trade_date_hist_sina` / `index_zh_daily_sina` / `stock_zh_a_spot_sina` 缺失导致的启动报错；`start_site.py` 启动前检查这三个接口，缺失时跳过更新而不是刷 22 段 traceback；`build_fear_greed.py` 对 optbbs 502 做「重试 → 本地缓存 → mood_qvix.csv → 上一版隐波序列」多级降级，无数据时只跳过受影响指数、不写空文件，页面顶部明示暂缺
- 2026-11-24 启动器改为逐步骤增量：`start_site.py` 从「全跳过 / 全跑 22 步 + 按天去重」改为「逐步骤产物探针 + 依赖传播」——每步登记产物日期读取函数、允许落后交易日数与上游依赖，只跑落后的步骤，上游一跑下游就跟着跑；全部最新时约 1 秒完成检查、不联网。同时新增 `--dry-run`（只看计划）、`--only`（限定分组）、`--deep`（才向子脚本透传 `--force`），`--force` 不再透传（旧版透传导致 `build_cb` 全历史重算卡死 20 分钟以上）。恐贪链加隐波源前置守卫，源不可达直接跳过而不是等多次重试超时
- 2026-11-24 拥挤度/宽度快照快路径：新增 `workbench/snapshot.py`，用一次 `stock_zh_a_spot_sina` 全市场快照（收盘价与成交额与历史接口逐值一致，抽样 400 只 100% 相等）替代「只差最新一个交易日」时的 5580 次逐只请求，两步合计从约 56 分钟降到约 2–3 分钟；条件不满足自动回落原逐只增量，停牌股不落行
- 2026-11-29 顶底状态标签审计（研究备忘 + 生产回填）：换目标变量（D 精确顶底 / C 区间顶底 / A 路径 / B 严格四种标签）重审 18 个日频因子 + 综合分 + 共振板 + 确认层，新增 `research/_target_audit.py`、`research/_gen_target_report.py` 与 `reports/顶底状态标签审计-20261129.md`；结论：顶部多与价格位置共线（朴素基准 topC AUC 0.73），非价格增量集中在底部（安全垫缺口 0.683、破净率 0.635、两融增速分层 0.681）；确认层 `confirm` 实为趋势/顶部确认而非底部确认（botD 均值 0.24 vs topD 2.44）。据此回填 `build_turning.py`：`confirm` 保留原义、界面改称「趋势确认」，新增 `bottom_confirm`（0–3：回撤≥8% + 昨日20日新低今收涨 + 缩量）与「底部反转确认」回测（24 次、60 日 59.1%/+4.16%），页面共振板改为 4 KPI；路径 A/B 无因子过 FDR。P1 walk-forward 初版：安全垫缺口/破净率/底部共振在 2022+ 仍成立（测试 C 0.76/0.72/0.82、D 0.72/0.66/0.83），两融增速未通过（测试 D 0.502、事件 D 0/3）。P2 长历史/多指数：破净率跨 2005/2008/2015/2022 与沪深300/中证500/1000 同向（C 0.60~0.72、D 0.55~0.66），综合分 C 0.66/D 0.69 但创业板 D 0.48，RSI 强而价格类，rp 极端高分位反而低于基准（便宜错觉），神奇指标极端尾失效。
- 2026-11-29 P3 收尾（阈值/成本/滞后/交互）：`research/_bottom_final.py` 输出 `data/bottom_final.json`。底部共振 q80~q95 的 60 日毛收益全为正（1.13%~3.58%），阈值最稳；安全垫缺口 q85 以上为正、q80 为负；破净率/综合分阈值敏感，组合2/3/4 不优于单变量。20 日滞后把 D AUC 压到 0.45~0.48（5 日也降 0.05~0.14），**数据时效是第一阶风险**。慢变量极值 + 底部反转核心提高胜率（安全垫 80.0% vs 20.0%、共振 73.3% vs 61.1%、破净 83.3% vs 66.7%），但入场等 core、更晚；组合交互混合，不推荐把分数合成一个。报告第十五节。
- 2026-11-29 页面回填（仅展示层）：卡片加 `research_role` 徽章（底部锚/底部候选/状态依赖/观察项/不作触发器），共振板加「数据至 + 滞后 N 个交易日」与「最近底部反转触发」，说明栏加 4 条研究结论与报告链接，恐贪页加「2022-10 起 / 7 指数 / 缓存或 RV20 代理」提示。**不改综合分、共振板、确认层公式**。
- 2026-11-29 每日报告 V1.1：`build_daily_report.py` 写 `data/daily_reports/YYYY-MM-DD.json` + `index.json`，latest 带 `history_index`；页面顶部日期切换（`?d=` 可分享）、相似历史日 top 5（按 20 交易日去重，含此后 20/60 日收益与单一行情集中提示）；README/DATA_LAYOUT/smoke 同步。
- 2026-11-29 主题统一与恐贪降级：六个页面统一用 `fg_theme`，每页 `<head>` 内联脚本先设 `data-theme`（消除暗色闪白），daily 跟随全局；`build_fear_greed.py` 改为 5 秒探测快速失败、选截止日最新的缓存，QVIX 缺失的 4 个指数用 RV20 代理，7 个指数全部可更新，页面顶部与 `source_note` 标注「RV20 代理 / 缓存 QVIX」。
- 2026-11-29 k-chart 隐波调研与 RV 修正：确认 k-chart 用通达信 7727 + Black-76 自算 CFFEX IO/MO/HO 近似 VIX，覆盖/历史有限（IF/IH 146 天、IM 27 天，无 ETF 期权），仅作交叉验证；中证2000 RV 改用指数 932000（512220 份额折算曾导致 RV 397%），RV 日收益裁剪 ±10%。
- 2026-11-29 自建IV：`build_own_iv.py` 用 CFFEX 月度官方 zip（IO/MO，HO 后备）、上交所官方期权风险指标（直接 IV）生成长历史 30 日 IV；上证50 回溯到 2015-02、沪深300 到 2019-12，500/1000/科创50 受期权上市日限制；6 条序列，验证 QVIX 相关 0.915/0.916、k-chart 0.764/0.716；恐贪指数优先 `iv_source=own`，创业板/中证2000 仍用 RV20；DAG 插 `build_own_iv` 并更新页面标签。
- 2026-11-29 VIX 面板：新增 `vix.html` + `vix.js` + `build_vix_panel.py`，8 条指数 30 日波动率历史（6 条自建IV + 2 条 RV20）、1/3/全部区间、**独立小多图 + 右侧浮动快速导航（滚动高亮/平滑跳转）**、分位/变化、QVIX/k-chart 对照；首页与五个页面导航加入口，`/vix.html` 302；DAG 插 `build_vix_panel`。
- 2026-11-29 30日均线宽度并入 MA200 卡：`build_breadth.py` 在同一批“上市满200日”股票上增加 `pct_above_ma30`（与 MA60 同源、同分母），`breadth_ma200` 卡以 MA30/MA60 为辅助虚线，不新建卡片、不计综合分；参考阈值 10%，实测 2025-01-13 8.07%、2025-04-07 6.66%、2026-03-23 9.66% 三处触及，页面注明“阶段性底部观察，非单独买卖建议”。
- 结构治理：`config.py` / `core.py` / `factor_utils.py` / `app.js` / `app.css`、`build_mood` 指标注册表、显式 DAG
- 工程配套：git 版本控制、`.gitignore`、`.gitattributes`、`requirements.txt`、本文档
- 数据更新：PCR 真增量、申万缓存与回退保护、成分股滞后容忍、启动器今日去重


