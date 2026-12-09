# 每日复盘信息架构收敛方案（IA v3）

> 状态：**已实施 P0 / P1 / P2-1（2026-12-09，schema v3）**；P2-2 待产品确认。
> 实测结果与验证命令见第 8 节「实施记录」。本方案已并入 [REVIEW_DESIGN.md](REVIEW_DESIGN.md) §3.1 / §15。
> 关联：[REVIEW_DESIGN.md](REVIEW_DESIGN.md)、[AGENTS.md](../AGENTS.md)、[FEATURES.md](FEATURES.md)。

## 0. 结论

现在的 15 个章节不是 15 个独立栏目，而是**同一份 63 条序列的账本在页首摘要、今日异常、
两轴证据、数据血缘里各出现一遍**（后两处是全量 63 行），外加**两套序列级分类 + 一套章节导航**。
重复本身不全是缺陷：摘要→正文的分层是合理的阅读动线；真正的缺陷是三处：

1. **同一份身份数据序列化两次**：`payload.sources` 与 `sections.lineage.sources` 逐字节相同，
   占 payload 9.9%，前端只读章节里那份；
2. **同一段散文抄两三遍**：证据表的 `note/evidence` 在异常表、血缘表里原样再出，
   **33 条跨章重复全部来自这两个字段**；
3. **同一个问题问两遍**：`group`（10 组）的 `lean` 与 `CONSENSUS_GROUPS`（5 故事）的 `verdict`
   对同一批序列各判一次"组内是否一致"，同日已给出互相矛盾的两个结论；第三套 `RV_META`（5 页面板块）
   本是章节导航，却复用了同样的词名，加重混淆。

方案按性价比分三档：**P0 去重（零口径风险）→ P1 统一分类 → P2 重排章节**。
本方案不改任何数值口径、不删列、不合并日报与复盘（沿用 REVIEW_DESIGN §12 的边界）。

## 1. 现状测量

以下为 **v2 基线**（2026-12-09 21:59 产物，schema 2）；v3 实施后的实测见第 8 节。
所有数字由附录 A 脚本从 `data/review_data.json` 直接量出，可复现。

### 1.1 体量

| 项 | 实测（2026-12-09，schema v2，15 章） |
|---|---|
| payload | 163,002 字符 / 197,654 B（磁盘） |
| 序列 | 63 条（`sources` 63 条，全部有对应证据表行） |
| 最大的三层 | `etf_share` 31.1%、`evidence` 17.6%、`lineage` 10.7% |
| 最小的六章 | `hygiene` 1.1%、`breadth` 1.0%、`volatility` 0.9%、`regimes` 0.9%、`options` 0.8%、`capital` 0.7% |
| 顶层 `sources` | 16,139 字符 = **9.9%**，与 `sections.lineage.sources` **完全相同** |

### 1.2 重复的四种形态

| 形态 | 证据 | 判定 |
|---|---|---|
| **A 同一份数据序列化两次** | 顶层 `sources` ≡ `lineage.sources`（16,139 字符）；`lineage` 章 92% 的体积就是它 | 缺陷 |
| **B 章间复用同一段散文** | 正文文本（≥12 字、排除名称/日期/字段名）唯一 237 条，**33 条跨章逐字重复（13.9%）**；其中 `evidence ↔ lineage` 33 条、`anomalies ↔ evidence` 9 条 | 缺陷（B 是 A 的文案投影） |
| **C 同一指标渲染多次** | 67 个指标（63 条 catalog 序列 + 4 条叙事派生）共 **209 个渲染槽位**；63 个出现 ≥2 次；`below_net_ratio` **9 次**、`pcr` 8 次、`erp`/`bottom_score` 各 7 次 | 部分合理（维度章要列自己的指标） |
| **D 章内自我重复** | 叙事章 `table`（10 行指标/现在/分位）+ 10 张卡（同一批指标、同一 `now`/`pct`）；结构章 `lines` 是页首摘要的原文；两个"历史同分位坐标"表（异常 6 行 + 结构 8 行，3 个键重叠） | 缺陷 |

补充三处"算了没人看"（前端 JS 里零引用）：

- `evidence.rows[].reading`：63 条（2,441 字符）；
- `anomalies.rows[].note/evidence`：6 条，异常表的 10 列里没有这两列；
- `structure.quadrants[].items[].evidence` 与 `structure.coordinates[].evidence`：
  四象限与坐标表只渲染 `name/pct/band/analogues`。

另有一处重算：`structure.coordinates[].analogues` 与 `anomalies.rows[].analogues`
在 4 个同名键上逐字节相等。

### 1.3 三套分类法

| 分类法 | 位置 | 组数 | "宽度"含义 | "杠杆"含义 | "波动"含义 |
|---|---|---|---|---|---|
| `SeriesSpec.group` | [catalog.py:30](../workbench/review/catalog.py#L30) | 10（互斥、和=63） | 14 条 | 8 条 | 10 条（波动率） |
| `CONSENSUS_GROUPS` | [catalog.py:223](../workbench/review/catalog.py#L223) | 5（可重叠） | 5 条（参与/宽度） | 4 条（杠杆/资金） | 4 条（波动/压力） |
| `RV_META.group` | [review.js:697](../web/review.js#L697) | 5 个页面板块 | 板块"结构与宽度" | 板块"钱与定价" | 同左 |

前两套都是**序列级**分类，词名高度重叠但成员不同；第三套是**章节级**导航。读者看到
"宽度偏冷"和"参与/宽度 组内一致偏冷"会当成互相印证，实际是 14 条 vs 5 条两个集合。

### 1.4 今天的自相矛盾实例

同日同一屏（2026-12-09）：

- 证据表分组汇总：**波动率 10 项，倾向偏冷**；
- 结构章共识矩阵：**波动/压力 4 项，组内分散 / 中性**；
- 杠杆：证据表 8 项偏冷，共识矩阵 4 项"明显分岔（冷热分位差 62.7）"。

两处判定都"没错"，但**同一个问题给了两个答案**，且没有一处说明它们不是同一组序列。
这是本方案要优先消灭的观感问题——比文案重复更伤可读性。

### 1.5 页面现在的渲染链（重复从哪里来）

```
页首：6 个 KPI + 10 条摘要（其中 4 条 = 结构章 lines 原文，233/664 字符 = 35%）
└─ 叙事复盘：10 行汇总表 + 10 张指标卡（同一批指标第二次）
└─ 今日异常：6 行表（证据表子集）+ 历史同分位坐标表 A
└─ 两轴证据表：63 行（唯一全量）+ 分组汇总（10 组，含"倾向"）
└─ 研究审计 / 结构解读：结构主线（= 页首 4 条原文）+ 共识矩阵（5 故事）+ 历史坐标表 B
└─ 宽度 / 波动 / 资金 / 期权：各自再列 4–10 行（证据表子集）
└─ 数据血缘：63 行（证据表身份字段 + 文件信息）
```

## 2. 设计原则

1. **单一身份**：一条序列的身份字段（`name/unit/group/stance/odds/note/evidence`）只在
   `catalog.SPECS` 定义一次、在 payload 落一次（`evidence.rows`）。其他章节按 `key` 引用。
2. **单一分类**：互斥分类只有一个（`group`，10 组，和恰为 63）；跨组视图单独命名（`story`，5 个，
   成员可重叠、**不可求和**），并在文档与页面上写明二者关系。
3. **单一判定**：同一个问题只在一个章节回答。"组内是否一致"只在 story 层回答；
   "历史同分位在哪几天"只在一张表回答；"今天最值得看什么"只在页首摘要回答。
4. **反原则（不做什么）**：不删列、不改分位口径、不合并日报/复盘、不引入 LLM、
   不把 `daily_reports/` 的观察清单搬进复盘。

## 3. 目标结构（schema v3）

### 3.1 payload 变更

| 项 | v2（现在） | v3 | 消费者影响 |
|---|---|---|---|
| 顶层 `sources` | 63 条完整记录（16,139 B） | 删除，改 `source_keys: ["adv_share", ...]`（顺序 = catalog） | 前端不读；仅 [review_contract.py:365](../tests/review_contract.py#L365) 与 [products.py](../workbench/products.py) 的 `required` 元组在用 |
| `lineage.sources[]` | 15 字段 | 保留 `key/name/group/file/field/as_of/n/lag_days/lag_obs/fresh/missing`；删 `unit/stance/odds/evidence/note` | 血缘表按 `key` 从 `evidence.rows` 取备注；`name/group` 保留以防序列为空时证据表没有该行（今天 0 条，但空序列日会发生） |
| `evidence.rows[].reading` | 63 条 | **删除**（零消费者） | 无 |
| `anomalies.rows[].note/evidence` | 6×2 字段 | **删除**（异常表只渲染 10 列，不含这两列） | 无 |
| `structure.quadrants[].items[].evidence`、`structure.coordinates[].evidence` | 各 4 / 8 条 | **删除**（只渲染 `name/pct/band/analogues`） | 无 |
| `anomalies.rows[].analogues` | 6 条 | **删除**，历史坐标统一放 `structure.coordinates`（扩到 top-6 ∪ 7 个锚点） | `rvAnomalies` 删掉第二张坐标表 |
| `structure.coordinates` | 8 条 | 保留为**唯一**历史坐标表（约 10 行） | `rvStructure` 保留，`rvAnomalies` 不再渲染坐标表 |
| `narrative.table` | 10 行汇总表 | **删除**（与 10 张卡重复），保留"跳到"锚点链接 | `rvNarrative` 删表渲染 |
| `structure.lines` | 4 条 | 保留（编排层 `_narrative` 消费，页首渲染一次）；前端**不再**重复渲染 | 删 `rvStructure` 的"今日结构主线"块 |
| `evidence.groups[].lean` | 有 | **删除**；只留 `hot/cold/neutral` 计数 + `extreme` 极值条目 | "组内是否一致"只由 story 层回答 |
| `meta.compat.min_reader` | 2 | 3（v2 reader 对缺失字段可降级，见 §5） | — |

### 3.2 分类法收敛

`SeriesSpec.group` 升为**唯一互斥分类**，并加三道机械约束（写进 `review_contract`）：

- `sum(组内条数) == len(SPECS)`（互斥且穷尽，今天 63）；
- 组名集合固定为 10 个，新增序列必须落进已有组或显式新增组并说明；
- 组内"倾向"不再由证据表给，只在 story 层给。

`CONSENSUS_GROUPS` 改名为 `STORY_GROUPS`，每条**显式声明取自哪些互斥分组**：

| story | 要回答的问题 | 取自的 group | 成员（可重叠，不可求和） |
|---|---|---|---|
| 估值/赔率 | 便宜是不是真的便宜 | 宏观 / 顶底 / 期权 | `below_net_ratio` `erp` `bottom_score` `pcr` |
| 参与/宽度 | 多数票有没有参与 | 宽度 | `adv_share` `up_vol_share` `net_pct` `breadth_score` `pct_above_ma200` |
| 波动/压力 | 风险定价是否同步 | 波动率 / 压力 | `rv20` `qvix` `iv_hs300` `stress_level` |
| 杠杆/资金 | 增量资金是否跟随 | 杠杆 / 资金 | `margin_bal` `mnt_chg20` `part_rate` `etf_ratio` |
| 期权结构 | 三标的 PCR 是否同向 | 期权 | `pcr` `pcr_hs300` `pcr_zz1000` |

`pcr` 同时属于两个 story 是**刻意的**（估值组合里它是第四条，期权结构里它是三标的一极），
文档与前端副标题都写明"story 成员可重叠、不可加总"，避免读者把 5 个 story 的条数加起来当 63。

`RV_META` 是章节导航，与序列分类正交，改名为不撞词：② `结构与宽度` → **`账本与结构`**。

### 3.3 章节顺序（四段）

现在 `SECTIONS` 把元信息夹在内容中间（audit=32、hygiene=40），读完账本要跳过两个"但我得提醒你"
才能到结构解读。改为四段（只改 `order`，不动任何 build）：

| 段 | 章节（order） |
|---|---|
| ① 今天发生了什么 | `narrative` 5、`anomalies` 10 |
| ② 账本 | `evidence` 30 |
| ③ 派生 | `structure` 40、`breadth` 50、`volatility` 60、`capital` 70、`etf_share` 75、`basis` 80、`options` 90、`regimes` 100、`scorecard` 110 |
| ④ 口径与边界 | `audit` 120、`hygiene` 125、`lineage` 130 |

`RV_ORDER` / `RV_META` 同步；`tests.review_contract` 已有"order 单调"断言，改完自然通过。

### 3.4 前端渲染变更（`web/review.js`）

| 函数 | 变更 |
|---|---|
| `rvHeader` | 不变（KPI + 10 条摘要；摘要中 4 条仍来自 `structure.lines`，但结构章不再重复渲染） |
| `rvNarrative` | 删 `sec.table` 渲染（[:797](../web/review.js#L797)），保留"跳到"锚点与 10 张卡 |
| `rvAnomalies` | 删"历史同分位坐标"块（[:121](../web/review.js#L121)），异常表本身不动 |
| `rvStructure` | 删"今日结构主线"块（[:320](../web/review.js#L320)）；保留四象限/共识/归因/坐标 |
| `rvEvidence` | 分组汇总删"组内倾向"列（[:233](../web/review.js#L233)） |
| `rvLineage` | 备注列改为 `rvIdentity()[key].note`，缺失时显示"—"（空序列日） |
| 新增 | `rvIdentity()`：从 `sections.evidence.rows` 建 `key → {name, group, unit, note}` 映射，供血缘表复用 |

## 4. 实施清单

### P0-0 先修"发布与归档不同源"（前置，独立于本方案）

现状：`python -m workbench.review.build --no-archive` 仍会发布 `review_data.json`
（[build.py:273](../workbench/review/build.py#L273) 无条件执行），于是可以用旧口径覆盖页面产物而不写归档。
实测已发生：`data/review/2026-12-09.json` 是 **14 章**（19:17），`data/review_data.json` 是 **15 章**（21:59），
违反 REVIEW_DESIGN §10"页面产物与归档快照逐字节同源"。

修法：`--no-archive` 同时不发布产物（或要求显式 `--out DIR`）；契约测试补一条"`--no-archive` 不改动产物"。
随后重跑一次正常构建，让 2026-12-09 归档追平。

### P0 去重（零口径风险，约 0.5 天）

| # | 改动 | 文件 | 预计收益 | 风险 |
|---|---|---|---|---|
| P0-1 | 删顶层 `sources`，改 `source_keys`；同步 `REQUIRED_KEYS`、`products.py` 的 `required`、文档 §3.1 | [contract.py:25](../workbench/review/contract.py#L25)、[products.py](../workbench/products.py)、[build.py:256](../workbench/review/build.py#L256) | −16,139 字符（−9.9%） | 中（契约三处同改，漏一处 `products_check` 红） |
| P0-2 | 删 4 类未被渲染的散文副本：`lineage.sources[]` 的 `unit/stance/odds/evidence/note`、`anomalies.rows[]` 的 `note/evidence`、`structure.quadrants[].items[].evidence`、`structure.coordinates[].evidence` | [lineage.py:49](../workbench/review/sections/lineage.py#L49)、[anomalies.py:12](../workbench/review/sections/anomalies.py#L12)、[structure.py:39](../workbench/review/sections/structure.py#L39) | −6,009 字符（血缘 4,636 + 其余 1,373）；跨章散文重复 33 → 0 | 低（前端改 join；已确认这 4 类无读者） |
| P0-3 | 删 `evidence.rows[].reading` | [evidence.py:111](../workbench/review/sections/evidence.py#L111) | −3,070 字符 | 无 |
| P0-4 | 历史坐标表合并：`structure.coordinates` 扩到 top-6 ∪ 7 锚点，`anomalies.rows` 删 `analogues` | [structure.py:146](../workbench/review/sections/structure.py#L146)、[anomalies.py:12](../workbench/review/sections/anomalies.py#L12) | −1,142 字符；页面少 1 张表 | 低（两处渲染器同改） |
| P0-5 | 删叙事章 `table`（10 行） | [narrative.py:30](../workbench/review/sections/narrative.py#L30)、[review.js:797](../web/review.js#L797) | −740 字符；页面少 1 张表 | 低 |
| P0-6 | 结构章不再渲染 `lines` | [review.js:320](../web/review.js#L320) | 页面少 1 块重复文字 | 无 |

P0 合计（已用脚本模拟删除后重算）：payload 163,002 → **135,891 字符（−16.6%）**；
跨章散文重复 **33 → 0 条**；页面少 3 张表、1 个文字块。口径与数值**一个都不变**。

### P1 统一分类（约 1–2 天，需改一处呈现口径）

| # | 改动 | 说明 |
|---|---|---|
| P1-1 | `CONSENSUS_GROUPS` → `STORY_GROUPS`，每条加 `groups` 字段 | 明确"跨组视图、可重叠、不可求和"；`catalog` 加断言：成员都在 SPECS、每个 story ≥2 成员、`groups ⊆ group 值集合` |
| P1-2 | 删 `evidence.groups[].lean` 与前端"组内倾向"列 | 消灭"波动率偏冷 vs 波动/压力 分散"的并列表述；一致性问题只在 story 层回答一次 |
| P1-3 | 页首摘要的 4 条结构主线改为**引用式**（保留 1–2 条要点 + "其余见结构解读"），不再逐字复制 | 消除 `_narrative` 的 `out.append(line)`（[build.py:124](../workbench/review/build.py#L124)） |
| P1-4 | `RV_META` ② 改名"账本与结构" | 避免与序列级"宽度/波动"撞词 |

### P2 重排与减法（约 1 天，需产品确认）

| # | 改动 | 说明 |
|---|---|---|
| P2-1 | 章节重排四段（§3.3） | 改 `SECTIONS.order` + `RV_ORDER` + `RV_META` 三处 |
| P2-2 | 维度章（宽度/波动/资金/期权）表格只保留"该章独有口径"的 2–4 行，其余改为"完整读数见两轴证据表（按分组筛选）"锚点 | 页面再少约 4 张长表的一半行；**这条会减少细读信息，需确认后再做** |
| P2-3 | `etf_share`（31%）单独评估 | 归 [ETF_SHARE_DESIGN.md](ETF_SHARE_DESIGN.md)，不在本方案内 |

## 5. 兼容与迁移

- `SCHEMA_VERSION` 2 → 3；`products.Product("review", ..., schema=3)`；`review_contract` 同步断言。
- **旧归档只读**：`data/review/` 现有 3 天（12-07、12-08、12-09）为 v2 快照。`?d=` 回看按当日快照原样渲染，
  新 reader 对 v2 缺失字段降级：无 `coordinates` 时结构章不渲染该表；`lineage` 有内联 `note` 时直接用。
  **不重写历史归档**（REVIEW_DESIGN §3.2）。
- `meta.compat.min_reader = 3`；v2 reader 读 v3 payload 时，`rvLineage` 仍能拿到 `sec.sources`
  （字段更少但渲染不缺表），`structure.lines` 仍在，所以是"少显示"而非"报错"。
- 文档同步：REVIEW_DESIGN §3.1（payload 表）、§4（章节口径表加"渲染点唯一"列）、§11.3（变更记录）、
  INDEX 增一行指向本文；README/FEATURES 不涉及。

## 6. 验收（可证伪）

| 指标 | 现值 | P0 目标 | P1/P2 目标 | 量法 |
|---|---|---|---|---|
| payload 字符数 | 163,002 | ≤ 136,000（模拟 135,891） | ≤ 125,000 | 附录 A |
| 顶层 `sources` | 16,139 字符 | 0（改 `source_keys`） | — | 附录 A |
| 跨章散文重复（≥12 字，排除标识字段） | 33 条 / 13.9% | 0 条（模拟 0） | 0 条 | 附录 A |
| 单指标最多渲染槽位 | 9（`below_net_ratio`） | 9（P0 只合并坐标表，不动渲染点） | ≤ 6（P2 维度表降级后） | 附录 A |
| "历史同分位坐标"表数量 | 2 | 1 | 1 | 目测 + `review_contract` |
| 组内一致性判定点 | 2（证据表 lean + story verdict） | 2 | 1 | `review_contract` 断言 `lean` 不存在 |

P0 实测 137,216 字符（比 136,000 目标多 1.2K）：合并后的坐标表由 8 行扩到 10 行，模拟时未计入；
`顶层 sources` 与 `跨章散文重复` 两项均达标。

`tests/review_contract` 新增断言（已随 v3 落地）：

1. `sum(g["n"] for g in evidence.groups) == len(evidence.rows)`（互斥且穷尽），分组名与 catalog 一致；
2. `STORY_GROUPS` 每个成员在 catalog、每个 story ≥2 成员、`groups` 取自已有分组（导入即校验）；
3. payload 顶层无 `sources`，`source_keys` 与 `lineage.sources` 的 key 序列逐项相等；
4. 血缘行只含出处与新鲜度字段；证据表无 `reading`；异常表无 `analogues/note/evidence`；
5. `structure.coordinates` 覆盖 `ANCHOR_KEYS ∪ 异常 top-6` 且按键去重；
6. `--no-archive` 不写产物/归档，CLI 正确透传 `do_archive/publish`；
7. 结构主线只渲染一次（`今日结构主线` 不存在）、坐标表标题唯一、叙事摘要表不再渲染。

提交前按 AGENTS.md 零网络套件全跑（含新增的 `tests.research_runner_alt` / `tests.research_export` /
`tests.us_dark_cleanup`），另跑一次 `python -m workbench.review.build` 并比对
`data/review/{as_of}.json` 与 `data/review_data.json` 的 `sections` 键集合一致。

## 7. 边界与待决策

**不做**：不合并日报/复盘（REVIEW_DESIGN §12）；不删任何列；不改分位/口径/数值；
不动 `narrative` 引擎自带的 4 条派生指标（`margin_g60`、`trin_vol`、`adv_minus_vol`、`dec_volx`，
它们不在 catalog，来源是 [narrative.py](../workbench/review/narrative.py)，本方案只在文档标注，不迁入 catalog）。

**已决策（2026-12-09 实施时定，见 §8.1）**：

1. `evidence.groups[].lean`：**删除**，"组内是否一致"只在 story 层回答一次；
2. 页首结构主线：**保留 4 条**，结构章不再重复渲染（信息不丢，改动最小）。

**仍待决策**：

1. P2-2：维度章表格降级为"只列差异行"是否接受？这条会减少细读信息，建议二期再定。

## 8. 实施记录（2026-12-09）

### 8.1 决策（按本文建议的默认值执行，未再逐条确认）

- `evidence.groups[].lean`：**删除**，"组内是否一致"只在 story 层回答一次；
- 页首结构主线：保留 4 条在页首，**结构章不再渲染**（不压缩成 2 条，改动最小、信息不丢）；
- P2-2（维度章表格降级为"只列差异行"）：**未做**，等产品确认，其余 P2 只做章节顺序。

### 8.2 改动清单

| 批次 | 改动 | 文件 |
|---|---|---|
| P0-0 | `--no-archive` 同时不发布产物（新增 `publish` 参数与 `--publish` 逃生阀）；重跑后归档与产物同源 | [build.py:204](../workbench/review/build.py#L204)、[:285](../workbench/review/build.py#L285) |
| P0-1 | 顶层 `sources` → `source_keys`；`REQUIRED_KEYS`、`products.py`（schema=3）同步 | [contract.py:24](../workbench/review/contract.py#L24)、[products.py](../workbench/products.py)、[build.py:256](../workbench/review/build.py#L256) |
| P0-2 | 删 4 类未渲染散文：血缘 5 字段、异常表 `note/evidence`、四象限与坐标表 `evidence` | [lineage.py](../workbench/review/sections/lineage.py)、[anomalies.py](../workbench/review/sections/anomalies.py)、[structure.py](../workbench/review/sections/structure.py) |
| P0-3 | 删 `evidence.rows[].reading`（含 `_reading()`） | [evidence.py](../workbench/review/sections/evidence.py) |
| P0-4 | 历史坐标表合一：`structure.coordinates` 扩到「异常 top-6 ∪ 7 锚点」（10 行），`anomalies.rows` 去 `analogues` | [structure.py](../workbench/review/sections/structure.py)、[anomalies.py](../workbench/review/sections/anomalies.py) |
| P0-5 | 删叙事章 10 行摘要表（payload + 渲染） | [narrative.py](../workbench/review/sections/narrative.py)、[review.js](../web/review.js) |
| P0-6 | 结构章不再渲染 `lines`（页首唯一渲染点） | [review.js](../web/review.js) |
| P1-1 | `CONSENSUS_GROUPS` → `STORY_GROUPS`（显式 `groups` + `keys`），导入即校验 | [catalog.py:222](../workbench/review/catalog.py#L222) |
| P1-2 | 删 `evidence.groups[].lean` 与前端"组内倾向"列；顺带删零消费者的 `divergent_groups` | [evidence.py](../workbench/review/sections/evidence.py)、[review.js](../web/review.js) |
| P1-4 | 页面板块 ② 改名"账本"、③ 派生、④ 口径与边界 | [review.js](../web/review.js) |
| P2-1 | 15 章重排四段（元信息移末尾） | [sections/__init__.py](../workbench/review/sections/__init__.py)、[review.js](../web/review.js) |
| 附加 | 页首"赔率已验证 5 条"改为"catalog 有依据 5 条"，不再与研究审计的 `verified 0` 打架 | [review.js](../web/review.js) |
| 测试 | 新增 P0/P1 断言 12 条（source_keys、血缘字段、坐标表唯一、分组穷尽、story 对齐、`--no-archive` 不写盘、CLI 透传、结构主线只渲染一次等） | [review_contract.py](../tests/review_contract.py) |

### 8.3 实测（对照第 6 节）

| 指标 | v2 基线 | 目标 | v3 实测 | 结论 |
|---|---|---|---|---|
| payload 字符数 | 163,002 | ≤136,000 | **137,216（−15.8%）** | 差 1.2K，原因见 §6 脚注 |
| 顶层 `sources` | 16,139 字符 | 0 | **0**（`source_keys` 63 键） | 达标 |
| 跨章散文重复 | 33 条 / 13.9% | 0 | **0 条 / 0%** | 达标 |
| "历史同分位坐标"表 | 2 | 1 | **1（10 行）** | 达标 |
| 组内一致性判定点 | 2 | 1 | **1**（story verdict） | 达标 |
| 单指标最多渲染槽位 | 9 | 9（P0）/ ≤6（P2） | **9**（P2-2 未做） | 符合预期 |
| 章节数 | 15 | 15 | **15** | 不变 |
| 归档与产物 | 14 章 vs 15 章（不同源） | 同源 | **逐字节同源，均 v3 / 15 章** | 达标 |

章节体积变化：`lineage` 17,498 → 12,862、`evidence` 28,643 → 25,411、`narrative` 11,008 → 10,268；
`etf_share` 仍占 36.7%（P2-3 明确不在本方案内）。

### 8.4 验证（命令 + 退出码）

```
python -m workbench.review.build                     exit 0  （137,216 字符 / 15 章 / 降级 0）
python -m workbench.verify --no-network              exit 0  （59 序列，FAIL 0）
python -m tests.review_contract                      exit 0
python -m tests.products_check                       exit 0
python -m tests.products_check --fixtures            exit 0
node --check web/review.js                           exit 0
python -m tools.check_web                            exit 0
python -m tests.browser_smoke                        exit 0  （11 页 × 390/1440，含 review，控制台无错误）
```

AGENTS.md 的零网络套件全量 74 项用系统 Python 3.12.7（`D:\ProgramData\anaconda3\python.exe`）跑完，
**74/74 exit 0**（含 `governance_gate` / `dag_contract` / `verify_repair` / research 全套）。
注意：本机 DSH 自带的运行时 Python 缺 `idna`，`requests` 无法 import，凡依赖网络栈的测试会
`ModuleNotFoundError`；这是解释器环境问题，不是本轮改动——换回项目 Python 即全绿。

页面结构复核（Playwright，`http://127.0.0.1:8040/review.html`）：
目录只剩四段（今天 2 / 账本 1 / 派生 9 / 口径 3）；`历史同分位坐标` 标题 1 处、`今日结构主线` 0 处、
叙事摘要表 0 处、`组内倾向` 列 0 处；共识表首列显示"估值/赔率取自 宏观 / 顶底 / 期权"；
血缘表"备注"列由证据表 join 得到（如"每票一票，不看涨幅"）。
`?d=2026-12-08`（v2 归档，14 章）加载后无控制台错误，坐标表仍 1 张，v2 降级路径可用。

### 8.5 未做 / 遗留

- **P2-2**：维度章表格降级为"只列差异行"——会减少细读信息，等产品确认。
- **CHANGELOG.md 未改**：工作区已有他人未提交改动，按协作纪律不混写；需要时单独补一条 v3 记录。
- **REVIEW_DESIGN.md 只动了 §3.1 与新增 §15**，未触碰他人未提交的那一行。
- v2 归档两天（2026-12-07 / 12-08）原样保留，新 reader 对缺失字段降级；`data/review/` 仍为 3 天。

## 附录 A：测量脚本（可复现）

```python
# 直接 python 运行（仓库根目录）；只读 data/review_data.json，零网络。
import json, re
from collections import Counter, defaultdict
from itertools import combinations

d = json.load(open("data/review_data.json", encoding="utf-8"))
S = d["sections"]
size = lambda o: len(json.dumps(o, ensure_ascii=False, separators=(",", ":")))

print("payload 字符数:", size(d), "| schema:", d.get("schema_version"), "| 顶层键:", list(d))
if "sources" in d:
    print("顶层 sources:", size(d["sources"]), "字符")           # v2
else:
    print("顶层只留 source_keys:", len(d.get("source_keys") or []), "键")  # v3
for k, v in sorted(S.items(), key=lambda x: -size(x[1])):
    print(f"  {k:11s} {size(v):7d} 字符 {size(v)/size(d):6.1%}")

ID = re.compile(r"\.(key|name|file|field|group|unit|date|as_of|generated_at|disclaimer|method|"
                r"title|lag|band|verdict|short|label|condition|action|reason)(\[\d+\])?$")

def flat(o, out, p=""):
    if isinstance(o, str): out.append((p, o))
    elif isinstance(o, dict):
        for k, v in o.items(): flat(v, out, p + "." + k)
    elif isinstance(o, list):
        for i, v in enumerate(o): flat(v, out, f"{p}[{i}]")

own = defaultdict(set)
for k, v in S.items():
    buf = []; flat(v, buf)
    for p, s in buf:
        s = s.strip()
        if len(s) >= 12 and re.search(r"[\u4e00-\u9fff]", s) and not ID.search(p):
            own[s].add(k)
dup = {t: ks for t, ks in own.items() if len(ks) > 1}
pair = Counter()
for t, ks in dup.items():
    for a, b in combinations(sorted(ks), 2): pair[(a, b)] += 1
print(f"正文唯一文本 {len(own)} 条，跨章逐字重复 {len(dup)} 条 ({len(dup)/max(1,len(own)):.1%})")
for (a, b), n in pair.most_common(8): print(f"  {a} <-> {b}: {n}")

from workbench.review.catalog import SPECS
NAME2KEY = {s.name: s.key for s in SPECS}

slots = defaultdict(int)
def add(k):
    if k: slots[k] += 1
def add_name(n):
    if n: slots[NAME2KEY.get(n, n)] += 1
for c in S["narrative"]["cards"]: add(c.get("key"))                 # 叙事卡
for r in S["anomalies"]["rows"]: add(r.get("key"))                  # 今日异常表
for r in S["evidence"]["rows"]: add(r.get("key"))                   # 两轴证据表
for r in S["evidence"]["verified"]: add(r.get("key"))               # 历史赔率依据表
for q in S["structure"]["quadrants"]:                               # 四象限（记录的是名称）
    for i in q.get("items") or []: add_name(i.get("name"))
for c in S["structure"]["consensus"]:                               # 共识矩阵
    for i in c.get("items") or []: add(i.get("key"))
for c in S["structure"]["coordinates"]: add(c.get("key"))           # 历史坐标表
for c in S["structure"]["valuation"].get("rows") or []:             # 估值归因（记录的是名称）
    add_name(c.get("name"))
for sec in ("breadth", "volatility", "options"):                    # 维度章
    for r in S[sec].get("rows") or []: add(r.get("key"))
for r in S["capital"].get("flows") or []: add(r.get("key"))
for r in S["lineage"]["sources"]: add(r.get("key"))                 # 血缘表
print("渲染槽位:", sum(slots.values()), "指标数:", len(slots),
      "≥2 次:", sum(1 for v in slots.values() if v > 1),
      "最多:", Counter(slots).most_common(5))
```

## 附录 B：字段消费者清单（改字段前必查；状态列为 v3 实施后）

| 字段 | 前端读者 | 测试/产品读者 | v3 状态 |
|---|---|---|---|
| 顶层 `sources` | **无** | `tests/review_contract.py:365`、`workbench/products.py` `required` | **已删**，改 `source_keys` |
| `lineage.sources[].name/group` | `rvLineage` | `review_contract` 计数 | 保留 |
| `lineage.sources[].unit/stance/odds/evidence/note` | 仅 `note` 用于备注列 | — | **已删**；备注改按 key join |
| `anomalies.rows[].note/evidence` | **无**（异常表 10 列不含） | — | **已删** |
| `structure.quadrants[].items[].evidence` | **无** | — | **已删** |
| `structure.coordinates[].evidence` | **无** | — | **已删** |
| `evidence.rows[].reading` | **无** | **无** | **已删** |
| `evidence.groups[].lean` | `rvEvidence` 组内倾向列 | — | **已删**（P1） |
| `anomalies.rows[].analogues` | `rvAnomalies` 坐标表 | `review_contract` 间接 | **已删**（P0-4） |
| `structure.coordinates[]` | `rvStructure` 坐标表 | `review_contract` | 保留为**唯一**坐标表 |
| `structure.lines` | 仅 `build._narrative`（页首渲染） | `review_contract` | 保留，结构章不再渲染 |
| `narrative.table` | — | — | **已删** |
| `meta.compat.min_reader` | `rvHeader` 旧口径提示 | — | 已升 3 |
