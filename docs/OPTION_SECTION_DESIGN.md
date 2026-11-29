# 期权专栏 · 顶层设计

状态：设计基线 v1（2026-11-29）。后续开发以本文件为准；偏离须先修订本文件再动代码。
关联：[PROJECT_STRUCTURE.md](PROJECT_STRUCTURE.md)（落点约定）、[DATA_LAYOUT.md](DATA_LAYOUT.md)（数据约定）、
参考竞品：OpenVlab 波动率总览（行权价轴 IV 微笑 + 昨收虚线 + 认购/认沽日增仓红绿柱 + 标的价竖线 + 到期月切换）。

## 0. 一句话定位

用自有数据复刻并沉淀「每标的 × 每到期月」的期权微笑曲线与持仓增减可视化：
收盘口径走官方源（权威、可回填），盘中口径走东财实时快照（活数据），
两者共用一套合约链 schema、一套 BS 数学、一个页面。

## 1. 现有架构评估（为什么能融入）

已验证的架构优点（期权板块直接复用，不另起炉灶）：

| 层 | 现状 | 期权板块的融入方式 |
|---|---|---|
| 编排 | `entry/start_site.py` 显式 DAG：逐步骤探针 + lag + depends + 失败节流 + guard | 新增 `group="option"` 步骤，登记探针即可 |
| 构建 | `pipeline/build_*.py`，`python -m` 运行，路径统一 `workbench.paths` | 新增 `build_option_chain.py` |
| 实时 | `services/us_dark.py`：页面心跳按需采集 + 同源 API + 每日 jsonl 快照自动清理 | 新增 `services/option_feed.py`，同模式 |
| 数据 | `data/` 全派生、json/js 双写逐字节一致（`factor_utils.write_json_js`） | 页面产物 `option_chain.json/js`；链缓存按日 json |
| 前端 | 纯静态 `web/`，共享 app.css/app.js（主题/TOC/cssVar），vendor echarts | 新增 `option.html` + `option.js` |
| 路由 | `web/server.py` PAGE_MAP 302 | 加 `/option.html` 映射 |
| 门禁 | `tests/smoke.py` 无网络冒烟 | 增加期权链一致性断言 |

需要正视的三个缺口（本设计的核心动机）：

1. **合约链被丢弃**：`build_own_iv.py` 逐合约算 IV 后只落地 ATM 30 日汇总
   （`own_iv/cache/days/*.json` 仅 5 个字段）。微笑曲线需要逐行权价数据，必须新建链层。
2. **BS 数学与源解析散落在 build_own_iv 内**：新链若复制一份必然漂移。
   抽取共享层 `workbench/option_core.py`（纯函数 + 源解析），链先用；
   `build_own_iv` 的迁移放到 P2，以「series 逐值一致」为验收，避免 P0 动恐贪上游。
3. **无盘中调度**：DAG 定时器只有收盘后 slot。盘中不进 DAG，走 us_dark 式服务线程，
   职责分离：**DAG = 收盘权威口径；service = 盘中活口径**。

## 2. 标的与源矩阵

标的（与 own_iv 对齐，代码 → 展示名）：

- ETF：510050 上证50、510300 沪深300、510500 中证500、588000/588080 科创50、
  159915 创业板、159919 沪深300(深)、159922 中证500(深)
- 股指：000300(IO)、000852(MO)、000016(HO)

源矩阵（已实测字段，2026-11-29）：

| 源 | 口径 | 逐合约 IV | 逐合约持仓/日增 | 历史 | 用途 |
|---|---|---|---|---|---|
| SSE 风险指标 `ak.option_risk_indicator_sse` | 收盘 | ✅ 官方隐含波动率 | ❌ | ✅ 2015 起 | ETF 沪市 IV 权威 |
| SZSE `option_hyfxzb` xlsx | 收盘 | ⚠️ 仅 Greeks，Delta 反推 | ❌ | ✅ | ETF 深市 IV |
| CFFEX 月度 zip（已缓存） | 收盘 | ⚠️ 收盘价 BS 反推（远期锚） | ✅ 持仓量+持仓变化 | ✅ 2019-12 起 | 股指全要素 |
| 东财 `push2 clist`（fs=m:10,m:12 等） | **盘中实时** | ⚠️ 最新价 BS 反推 | ✅ f108 持仓量 / f163 日增 | ❌ 仅快照 | 盘中活口径 + ETF 收盘持仓补充 |

实测结论：东财全市场 1270 个 ETF 合约 13 页约 3 秒（单页限 100，需分页 + 节点fallback：
push2 / 82.push2 / 23.push2）；akshare 封装慢在其分页 sleep，直接调 API 即可。
IV 优先级：官方 IV > 收盘价 BS > 盘中最新价 BS。r=2%、q=0，与 own_iv 完全一致。

## 3. 数据层设计

### 3.1 统一合约链 schema（唯一口径，所有源解析后归一到这里）

```json
{"date":"2026-11-27","underlying":"510300","expiry":"2026-12-23",
 "cp":"C","strike":4.0,"iv":21.4,"close":0.082,"oi":3322,"oi_chg":357,
 "volume":12000,"src":"sse|szse|cffex|em","mode":"eod|live","oi_src":"em(可选)"}
```

iv 单位百分数；strike 已按合约单位归一（ETF 元、股指点）；缺失为 null，不填 0。

### 3.2 存储布局（data/option_chain/，全派生、不入库）

```
data/option_chain/
├─ cache/eod/YYYY-MM-DD.json     收盘全链（按日一文件，页面按需 fetch）
├─ cache/sse/YYYYMMDD.json       SSE 原始风险指标缓存（避免重复抓）
├─ cache/em/YYYYMMDD.jsonl       盘中快照滚动日志（保留 7 天，自动清理，同 us_dark）
├─ live.json                     最新盘中快照（服务内存态的落盘镜像，重启可恢复）
data/option_chain.json/js        页面产物：meta + 标的注册表 + 最近 2 个收盘日全链
```

容量控制：eod 链缓存保留最近 **120 个交易日**（约 10MB 量级），更早日期只保留
own_iv 的 ATM 汇总（已有）。CFFEX 不额外存链（zip 已在 `own_iv/cache/cffex/`，按需解析）。
页面历史日期切换 = 直接 fetch 静态 `cache/eod/*.json`，**不需要 API**；
产物 js 只装最近两日，保持 < 1MB。

### 3.3 口径规则（写进 option_core，前端不重复实现）

- 到期日：ETF 第四个周三、CFFEX 第三个周五（沿用现有规则）。
- 两日对比锁定**同一到期月**；换月日页面标注「昨日为上一到期月」或只比共有行权价。
- 盘中陈旧报价过滤：volume=0 或最新价=昨结且无成交的合约不画 IV（避免价差假微笑）；
  持仓柱不受此限（持仓量与成交无关）。
- ETF 收盘持仓补充：SSE/SZSE 官方收盘源无逐合约持仓。`_supplement_oi` 仅在
  「最新收盘日 == 东财会话日」时尝试用东财 push2 快照回灌 ETF 的 oi/oi_chg/volume
  （标记 `oi_src=em`），IV 仍为官方口径不受影响。
  **信任锚门禁（逐标的）**：回灌前按标的将 push2 逐合约持仓求和，与官方每日汇总
  未平仓（`ak.option_daily_stats_sse/szse`，缓存 `cache/oi_stats/`）比对，
  差 ≤ max(2, 0.5%) 才信任该标的；不信任则拒绝回灌并清除该标的旧注入（`oi_src=em` 置 null）。
  实测周末 push2 对沪市 5 只 ETF 与官方汇总完全一致（可信），深市 3 只偏大（陈旧，拒绝）；
  故周末沪市 ETF 有持仓柱、深市明示「该日无逐合约持仓」，交易日收盘后按同门禁自动补。
  历史日期不回填持仓柱。注意：早期用「中金所逐合约 ≥90% 匹配」做全局锚是错的
  （futsseapi 周末陈旧会误杀全部 ETF），已废弃，锚必须是官方每日汇总且逐标的判定。
- 东财数值 coerce：f2/f5/f108/f163 停牌或异常时可能返回字符串（如 "-"），
  统一经 `_num`/isinstance 归一为数值或 null，禁止 str 与 int 比较。
- **定价锚=每到期月 parity 合成远期**（`option_core.parity_forwards`）：近 ATM（|K/S−1|≤5%）
  双侧有收盘价的行权价档，F=(C−P)·e^{rT}+K 取中位数；缺档退最近 ATM 单档，再缺退现货。
  股指期权定价锚是远期而非现货：用现货反推会在 ATM 两侧产生认沽/认购 IV 断崖
  （实测 2612：现货锚 C 51.9 / P 30.2，远期锚 C 39.1 / P 40.4，后者与 OpenVlab 水平一致）。
  BS 反推源（cffex/em）IV 一律按远期（`rebase_forward_iv`）；官方 IV 源（sse/szse）不动。
  远期落盘于 eod `fwd:{code:{expiry:F}}`，`iv_basis` 标记口径；旧缓存由管线离线 rebase（不重抓源）。
  微笑虚值侧判定、标的竖线、ATM 均用远期。OpenVlab 页中价格/涨跌幅即 parity 远期及其日变化
  （实测其昨日隐含值 5457.8 与我们昨日远期 5458.31 吻合）；其快照为盘中，与收盘数值不必逐位相等。
- 微笑展示剔除孤立反推异常点：某档 IV > 邻域（左右各至多 2 个有效点）中位数 2.5 倍
  视为反推失稳（多见于 SZSE Delta 反推的低权利金档），不画该点；平滑翼部保留。
  前端 `trimSpikes` 实现，页面口径注明示，不做静默裁剪。
- 微笑只取虚值侧 IV，虚值缺失留空（不借实值侧，避免实值反推噪声造成折线拐折）；
  曲线 `smooth:true` 平滑绘制。今日=冷色（`--neu`）深色实线、昨日=同色浅色（opacity .3）
  虚线，与红/绿增仓柱色相分离；标的价竖线今=同冷色实线、昨=灰虚线。
- 增仓柱（照 OpenVlab 四层）：昨日持仓浅色柱（oi−oi_chg，opacity .3）+ 当日日增深色柱
  （oi_chg，opacity .9）同档叠加（barGap −100%），认购红/认沽绿两组并列（组间 20%）；
  固定 8px；右轴 min=min(0, 日增最小值)、max=max(昨仓最大值, |日增|最大值)（非对称，昨仓主导）；
  只画在曲线展示的行权价窗口内；无持仓数据时隐藏柱图例并标注「该日无逐合约持仓」。
  实测对齐：MO 2612 @6000 认购今仓 14434 / 日增 −2349 → 昨仓浅柱 16783，与对方浅柱量级一致。
- 平值隐波 header：远期 F ±2% 带内双侧 IV 中位数（抗单档 parity 噪声；实测 MO 2612 得 41.0
  vs OpenVlab 41.14）；带内空时退微笑跨 F 线性插值、再退最近档。
  同时展示现有 own_iv 30 日 IV 作对照。
- 展示顺序：`meta.target_order` 显式数组（股指 000852 → 000300 → 000016，其后 ETF）。
  JS 对象纯数字键按数值升序枚举，`Object.keys(targets)` 无法保序，前端必须读 target_order。
- `write_eod` 的 px 入参兼容序列与标量：回写场景（如持仓补充）传已归一标量，
  若只认序列会把 px 全部过滤为空，导致标的价/ATM/虚值侧微笑失效。
- 合成标的（put-call parity，ATM 档 C−P+K·e^{−rT}）：P1 可选，数据已具备。

## 4. 收盘管线 build_option_chain.py

- 注册：`STEPS` 新增 `dict(key="option_chain", group="option", probe=_p_json("option_chain.json","meta.data_date"), lag=0)`。
  独立于 fg 链（不 depends own_iv），16:10 slot 自然覆盖。
- 流程：交易日增量（读 cache/eod 已有日期跳过）→ 三源解析归一 → 写 eod 缓存 →
  组装最近两日产物 → `write_json_js("option_chain", …, "OPTION_CHAIN")`。
- **一致性门禁**：用当日链按 own_iv 同口径（ATM±5%、虚值 5 档、方差插值）重算 30 日 IV，
  与 `own_iv.json` 当日值差 > 0.5pp 则在 meta.warnings 记录并在页面角标提示。
  这是「链」与「既有 IV」互验的长期门禁，不是临时探针。
  **同口径比同口径**：own_iv 上游仍为现货反推，故门禁对 BS 反推源先用链收盘价按现货重算 IV
  再聚合；展示口径（远期）不参与门禁。own_iv 上游是否纠正为远期锚属 P2 决策（见 §7），
  未决策前不得擅改 fg/mood 上游。
- CFFEX 历史回填：zip 已缓存，`--backfill` 一次性生成 2019-12 起 eod 链（含持仓柱）。
  ETF 历史 IV 链可按需回填（SSE 原始缓存），历史持仓柱不回填（源不给）。

## 5. 盘中服务 services/option_feed.py（照 us_dark 模式）

- 挂载：`start_site.main` 里 `FEED_OPTION = option_feed.get_feed()`，Handler.do_GET 先问 `handle_api`。
- API：
  - `GET /api/option/state` → 最新盘中链 + 快照时间戳；**同时续约观察者心跳**（页面可见才采集）。
  - `GET /api/option/health` → 连接/观察者/最近快照（不续约）。
- 采集线程：有观察者且处于交易时段（9:15–15:05，含集合竞价末尾）才轮询东财，
  间隔 `config.OPTION_POLL_SEC = 60`；无观察者 5 分钟后休眠停采（同 us_dark 按需哲学）。
- 盘中 IV：最新价 BS 反推（option_core.bs_iv），标的现价用东财标的快照或 sina 实时；
  持仓/日增直接取 f108/f163。
- 收盘后 / 源故障 / 非交易日：state 返回 `mode:"eod"` + 收盘链，页面自动降级，不报错。
- 快照落 `cache/em/YYYYMMDD.jsonl`，7 天自动清理；**不写历史 eod**（权威口径只认官方源）。

## 6. 前端 option.html / option.js

沿用 vix.html 外壳（侧栏/主题/topbar）与 app.js 工具；echarts 双 Y 轴单图：

- 左轴 IV%：当日实线（品牌色空心点）+ 昨日灰点虚线；认购认沽同轴（行权价轴，照参考图）。
- 右轴张数：认购日增红柱 / 认沽日增绿柱（零轴上下）。
- markLine：今日标的价竖实线、昨日竖虚线。
- tooltip：行权价、C/P、今 IV/昨 IV、今持仓/昨持仓/日增仓（照参考图卡片）。
- 卡片头：标的名称代码、到期月 tab（主月高亮）、剩余天数、平值隐波+日变化、合成标的（P1）。
- 模式角标：`收盘 2026-11-27` / `盘中快照 14:35`（盘中每 60s 轮询 state，时间戳前进即活）；
  日期切换（最近 120 日）fetch eod 缓存；快速导航 + TOC 沿用现有组件。
- 导航：侧栏新增「期权」组 → 期权专栏；PAGE_MAP 加 `/option.html`。
- 子导航预留 tab：微笑总览（P0）/ SKEW 摘要（P2）/ 期限结构（P2），本期只做第一个。

## 7. 分期与验收（ falsifiable ）

**P0 收盘版（先交付）**
1. `option_core.py`：BS 数学 + 三源解析 + schema 归一（纯函数，可单测）。
2. `build_option_chain.py` + STEPS 登记 + CFFEX 全历史回填。
3. `option.html/js` 微笑总览 + 导航/路由。
验收：① 页面每标的卡渲染当日/昨日曲线与红绿柱（浏览器实测截图）；
② 一致性门禁：链重算 30 日 IV 与 own_iv 差 ≤0.5pp（逐标的报告）；
③ `tests/smoke.py` 增加 option 路由与产物结构断言，全绿；
④ `--dry-run` 显示 option_chain 探针判定正确。

**P1 盘中版**
4. `option_feed.py` + API + 页面轮询与模式角标。
验收：① 周一开盘后 state 时间戳每 60s 前进、持仓柱数值变化（实测，周末不可验）；
② 收盘后自动降级 eod；③ 无观察者时停采（health 可证）；④ 源故障降级不白屏。

**P2 沉淀与扩展**
5. `build_own_iv` 迁移到 option_core（验收：迁移前后 own_iv series 逐值一致）。
   **待决策**：own_iv 的 CFFEX IV 现为现货锚，存在与链旧口径相同的 ATM 断崖偏差
   （实测 MO 2612 现货锚 ATM ~52 vs 远期锚 ~41）。是否将上游纠正为远期锚会改变
   fg/mood 输入序列，须用户明确决策后执行；决策前门禁按现货同口径互验（§4）。
6. SKEW 摘要指标（25ΔP−25ΔC 或固定 moneyness 斜率）入每日报告；期限结构 tab。
7. ETF 历史 IV 链按需回填工具。

## 8. 风险与边界（明示，不假装解决）

- 东财接口限流/节点不稳：分页 + 三节点 fallback + 60s 间隔已实测可行；仍可能被限 → 降级 eod。
- ETF 历史逐合约持仓官方源不提供：历史日期只有 IV 对比、无增仓柱，页面明示。
- SZSE IV 为 Delta 反推，与官方 IV 口径略有差异：meta 标注 src，门禁容忍 0.5pp。
- 盘中 IV 用最新价，集合竞价/午休价格陈旧： stale 过滤 + 时段门控。
- 周末/节假日无盘中：服务返回 eod，角标显示收盘日期。
- 本设计不改动 fg/mood 任何上游口径；own_iv 迁移前其代码保持原样。

### 8.1 预期 verify WARN（数据级口径，非缺陷，每轮复跑常驻）

以下 WARN 是口径/源结构的必然结果，已登记，不应被当作新缺陷重复上报；FAIL 才需处置：

- **option_eod / option_src_* 尾部 1 日未覆盖**：数据至最新收盘日，SSE 日历含未来月份 →
  尾 1 日 lag 属正常（`tail_exempt` 语义），非采集遗漏。
- **option_src_czce 2023-09-01 短缺口 1 日**：官方归档真实缺日，已按 `audit_daily_continuity`
  登记插值审计（`option_eod_audit.json` / verify 报告短缺口插值条），非静默填值。
- **option_src_shfe 起 2023-01-03 / option_src_gfex 起 2022-12-26**：官方日档归档起点
  （更早归档空 / 上市起），起点前无数据属源结构，非硬缺口。
- **option_src_dce 样本过短（1 行）+ L3 跳过**：freq=E 事件驱动快照，无历史源、无官方汇总信任锚，
  日历门禁与逐值 L3 按设计跳过（WARN），来源明示新浪。
- **期权 daily 型 L3 真重抓**：czce/shfe/gfex/sse 经 `force=True` 活源重抓逐值相符（PASS）；
  网络不可达时退缓存优先 WARN，属降级而非失败。

## 10. P3 商品期权扩展（2026-11-29 批准四所代表品种；2026-11-30 修订：全品种＋分层历史）

展示名「波动率曲面」（原「期权专栏」，全站导航/标题已改）。商品与金融期权共用 schema/管线/页面。

源矩阵（实测 2026-11-29）：

| 源 | 逐合约 IV | 持仓/日增 | 历史实测 | 用途 |
|---|---|---|---|---|
| 郑商所官方日档（`option_hist_czce` 同端点） | ✅ 官方隐含波动率 | ✅ 持仓量+增减量 | 2017-04-19 起 | 全部 21 个上市品种 |
| 上期所官方日档（`option_hist_shfe` 同端点） | ❌ BS 反推 | ✅ | 2023-01 起（更早归档空） | 全部 23 个上市品种 |
| 广期所官方日档（`option_hist_gfex` 同端点） | ❌ BS 反推 | ✅ | 2022-12-26 上市起 | 全部 6 个上市品种 |
| `option_hist_dce` | ❌ **反爬 412** | ❌ | — | 弃用 |
| sina 商品链（contract/table/hist） | ❌ BS 反推 | ⚠️ 仅当日快照持仓 | 逐合约 OHLCV 有、持仓无 | DCE 9 品种：当日快照＋逐日积累 |

覆盖与分层历史（2026-11-30 用户批准）：
- 四所全部上市品种共 59 个商品：上期所 23（含铸造铝合金 ad、胶版印刷纸 op、国际铜 bc、20号胶 nr 等）、
  郑商所 21（含丙烯 PL、葵花籽油 SO、瓶片 PR、烧碱 SH 等）、广期所 6（含氢氧化锂 li、铂 pd、钯 pt）、
  大商所 9（豆粕/玉米/铁矿/豆油/黄大豆1号/黄大豆2号/液化石油气/乙二醇/苯乙烯）。
  三所官方日档整文件天然含全部品种 → 扩品种**零新增网络请求**；解析按 COMMODITY 登记门禁，未登记新品种自动忽略。
- DCE 棕榈油/塑料/PVC/PP/生猪/鸡蛋/焦炭/焦煤/原木/纯苯等：sina 无报价（名称 KeyError）、官方 412 → 暂不覆盖，页面明示。
- **分层历史**：`DEEP_HIST` 13 代表品种保留全历史回填；其余品种仅最近 `OPTION_EOD_RETAIN` 个交易日。
  全品种全历史逐日链约 5GB，否决；窗口层增量约 +150MB。`_prune` 保留条件=含 cffex 行或 DEEP_HIST 商品行，
  窗口层文件随窗口滚动清理。窗口层品种回看限窗口：卡脚「回看限最近窗口」，窗口外日期该卡显示「该日无此品种链」。
- 新品种登记实证：PL 丙烯 2025-07-22 挂牌（[郑商所公告](https://www.czce.com.cn/cn/gyjys/jysdt/ggytz/webinfo/2025/07/1750860251945899.htm)）、
  SO 葵花籽油 2026-11-12（〔2026〕172/173 号，[挂牌基准价公告](https://www.zjncf.com.cn/customer/info/6432.html)）、
  op 胶版印刷纸 2025-09-10（[上期所](https://www.shfe.com.cn/publicnotice/medium/202609/t20260918_833489.html)）、
  li 氢氧化锂期权 2026-11-27（[广期所](http://www.gfex.com.cn/gfex/bsyw/202611/804af6bda552447380876e6fe5dae8e4.shtml)）。
  PL 首见早于 2026-11-06 修订 → 旧到期规则；SO 首见晚于修订 → 新规则（首见登记自动判别）。

抓取粒度（2026-11-29 实现期修订）：ak 的 `option_hist_*` 按品种过滤但**每次调用都重抓整份日档**
（czce 4 品种=4 次同文件请求），回填期请求量×品种数不可接受。改为**直抓官方日档整文件、按日缓存**
（`cache/czce|shfe|gfex/YYYYMMDD.json`），一次请求解析全部目标品种；端点与 ak 封装完全相同：
czce `DFSStaticFiles/Option/{年}/{日}/OptionDataDaily.txt`（`|` 分隔、skiprows=1、末行合计剔除；
utf-8 解码失败退 gbk——2017 等早期归档为 gbk；列按位置归一，早年表头名不同不影响）、
shfe `data/tradedata/option/dailydata/kx{日}.dat`（JSON `o_curinstrument`）、
gfex `interfacesWebTiDayQuotes/loadList` POST（`trade_type=1`）。sina DCE 仍走 ak。

到期规则（边界探针实证，过期合约最后出现日=最后交易日）：
- ZCE 双规则：旧合约=交割月前一月 **≤15 日（含）窗口内倒数第 3 个交易日**（SR609→2026-08-12、SR607→2026-06-11 双验证）；
  **2026-11-06 公告修订**（适用新挂牌期货合约及其对应期权）：常规期权=交割月前一月**第 13 个交易日**。
  判别用合约首见日登记（`cache/czce_first_seen.json`，键含解析年份——3 位码 10 年一轮；自日档缓存升序播种、逐日取更早者）：首见 ≥2026-11-06 用新规则。
  修订后挂牌合约不可能出现在修订日前日档，故窗口乱序/回填升序下分类稳健。实测 2026-11-27 在册新规则合约含 MA709。
  旧缓存到期日由管线离线 remap（含 fwd 键）。来源：[中证网 2026-11-06](https://jnzstatic.cs.com.cn/zzb/htmlInfo/137557.html)、
  [同花顺 2026-09-28 征求意见稿](http://stock.10jqka.com.cn/20260928/c680309133.shtml)。
- SHFE：交割月前一月**倒数第 5 个交易日**（al2609→2026-08-25 验证）。
- GFEX：交割月前一月**第 5 个交易日**（si2609→2026-08-07 验证）。
- DCE：规格为交割月前一月第 5 个交易日（**未边界实证**，官方源被反爬；页面明示）。
- 交易日历用完整 SSE 日历（`calendar_trade_date_hist_sina`，含未来至年末；缓存 `cache/trade_cal.csv`，
  覆盖不足 30 天自动刷新；抓取失败退 mood_hs300.csv）代理商品日历（全国假日一致）；超出日历覆盖的远月退工作日近似。
  注意「第 N 个交易日」类规则（gfex/dce）对月首假日敏感，工作日近似会错 1 天，故日历必须含未来月份。

口径与边界：
- 商品 BS 反推锚=parity 合成远期（与股指同 machinery）；无现货时用**自举中位数**：当日双侧有成交档
  （深档陈旧收盘会污染中位数，cu 实证偏差 ~0.9%）parity F 中位数 ±5% 带内再取中位数；无成交档退全双侧有价档。
  商品期权为**美式**，BS 欧式反推存在早期溢价偏差，近月虚值档小；页面口径明示。czce 用官方 IV 不受影响。
- DCE 仅最新日快照入链（src=dce），oi_chg 由**前一日积累快照**差分（cache/dce/YYYYMMDD.json），首日为 null；
  历史不回填（源不给）；无官方汇总可作信任锚 → 明示来源新浪、不假装互验。
- 保留策略：含 cffex 行或 DEEP_HIST 商品行的 eod 文件不清理（官方/代表品种历史）；窗口层商品与纯 ETF 文件按 120 日滚动清理。
- 回填：`--backfill` 增商品三所（czce 2017-04-19 / shfe 2023-01-03 / gfex 2022-12-26 起），**行级过滤只写 DEEP_HIST**；
  逐日推进、日内三所并发抓整文件、每日单次合并写盘（避免跨所读改写竞态）。窗口层全品种由增量/`--force` 解析已缓存日档生成。
- 门禁：商品无 own_iv 对照，跳过（px 无商品 → aggregate 自然返回 None）；shfe 系列级官方 IV
  （`option_vol_shfe`）互验锚留 P3b。
- 页面：卡片按组分隔（股指 / ETF / 商品·所），顺序 TARGETS 追加商品；meta 无现货时只显示合成远期。
  盘中模式商品无实时源：商品卡回退最近收盘对（今=最新收盘、昨=其前一日），卡脚注「（收盘）」明示，不混入盘中口径。
  全品种后卡片约 70 张：echarts 用 IntersectionObserver 进入视口（含 240px 预渲染）才 init；侧栏快速导航限高滚动。

## 11. 数据治理落地（2026-11-30 整改，清单见 OPTION_GOVERNANCE_RECTIFICATION.md）

- **R1 节流**：`option_core` 全部原始请求点（日历/收盘价/SSE 风险指标/SZSE xlsx/CFFEX zip/
  czce/shfe/gfex 日档/DCE 月份清单与快照/合约清单/官方汇总持仓）逐请求 `core.throttle()`；
  6-worker 收盘池与 3-worker 回填池的每个 worker 请求前过同一把全局锁。盘中 `_em_get` 原已合规。
- **R3 出处**：`option_core.stamp_once`（进程内每键一次、带锁）封装 `core.stamp_manifest`，
  13 个源缓存写点 + 盘中 `option_live` 全部盖章；逐日高频写点不重写 manifest、无并发读改写竞态。
- **R2 注册**：verify 为 CSV 单序列校验器，不能读 JSON 目录 → 登记**日期覆盖索引**：
  `build_option_chain` 每次运行写 `option_chain/index_eod.csv` 与 `index_src_{czce,shfe,gfex,sse,dce}.csv`
  （date,n_rows/n_records），6 键进 `verify.REGISTRY` 获 L1/L2；refetch 指向写该源缓存的原始采集函数
  （_czce_daily/_shfe_daily/_gfex_daily/sse_raw/dce_rows，daily 型带 force）。`option_src_sse` 带 `retain_window=120`
  （窗口层，start=None 按窗口内审计）；`option_src_dce` freq=E（事件驱动快照，无历史源，不做日历门禁）——
  与清单 prescribed D 的偏差已显式披露。
- **R4 审计**：`_audit_eod()` 对 eod 日期覆盖跑 `core.audit_daily_continuity`（raise_on_hard=False，
  缺口登记不炸管线），写 `data/option_eod_audit.json`；STEPS option_chain 登记 `audit=` 复用
  turnover 的硬缺口判脏探针升级。clone 首跑无窗口前历史 → **自动回填代表品种全历史**（选 A 案，强保证）。
  **repair 闭环自愈**（治理侧中期复审提出）：`_pre_window_hard_gaps(window0)` 检测窗口前历史中段硬缺口，
  老用户窗口前历史存在但有 >7 交易日断段时，重跑 option_chain（repair 标脏重采）也触发回填——
  触发条件 `backfill or auto_hist or hist_gap`，缺口不会因 auto_hist=False 永久留存。
- **R5 测试**：`tests/option_governance.py` 零网络六段：节流覆盖（mock ak/requests/urllib，
  throttle 次数==请求次数）/并发间隔/合并只增不减/窗口清理边界/rebase 哈希确定性/审计判脏+REGISTRY。
  **计时容差披露**：名义节流 0.35s，Windows `time.sleep` 计时粒度（~15.6ms）实测早醒 ~7ms
  （相邻间隔可低至 0.343s），间隔断言容差 0.33s 吸收 OS 抖动；生产节流参数未放宽。
- **接口协商进展**（verify/repair 逻辑归治理侧，不自行改）：
  ① **已闭环**：治理侧 `_l3_daily` 通用 daily 分派已接入（czce/shfe/gfex 用原始日档函数
  `_czce_daily/_shfe_daily/_gfex_daily` 比对索引 n_records，sse 走 sse_raw，dce WARN 跳过）；
  作者侧已给这 4 函数加 `force=False`（force=True 跳缓存真活源重抓，仍写缓存+盖章、节流不变），
  分派签名自适应升级 L3 为真重抓 PASS；REGISTRY refetch 同步改为原始日档函数使契约自洽。
  ② **已闭环**（2026-11-30 治理侧）：REGISTRY 期权源键增 `day_cache` 模板
  （`option_chain/cache/{ex}/{ymd}.json`）；L3 FAIL 详情附 `bad_days`，repair 据此**只隔离逐值不符日**
  的源缓存文件（别名含交易所路径防跨所同名碰撞），重跑缓存缺失走网络重抓；
  重采未治愈/未产出则索引+逐日源缓存全部回滚（RESTORED），不整目录削历史。
  `--deep` 仍只隔离索引层（逐日源缓存由缓存优先采集函数按需重抓），显式披露。
  ③ **已闭环**（2026-11-30 治理侧）：`retain_window` 从登记语义升级为机械断言——
  L2 检查索引行数 > retain_window + max_gap → WARN「滚动清理可能失效」；
  窗口内连续性审计仍由 start=None（按序列自身起点）承担，两层互补。

## 9. 落点清单（按 PROJECT_STRUCTURE 约定）

| 新增 | 路径 |
|---|---|
| 共享层 | `workbench/option_core.py` |
| 收盘管线 | `workbench/pipeline/build_option_chain.py` |
| 盘中服务 | `workbench/services/option_feed.py` |
| 页面 | `web/option.html` + `web/option.js` |
| 配置 | `workbench/config.py` 增 `OPTION_POLL_SEC` / `OPTION_EOD_RETAIN` / `OPTION_STALE_*` |
| 登记 | `entry/start_site.py` STEPS + Handler；`web/server.py` PAGE_MAP；侧栏导航；`verify.REGISTRY` 6 期权键 |
| 治理 | `tests/option_governance.py`（零网络专项）；`data/option_eod_audit.json` + `option_chain/index_*.csv`（管线产出） |
| 数据 | `data/option_chain/…`（不入库）；`docs/DATA_LAYOUT.md` 增补说明 |