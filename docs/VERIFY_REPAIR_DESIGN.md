# 数据校验与修复工具链设计（verify / repair）

状态：2026-11-29 P1–P3 实现完成并通过生产验收（29 序列 0 FAIL；专项测试 29 项全绿）。
上位约束：[DATA_REPAIR_SPEC.md](DATA_REPAIR_SPEC.md)。本工具链把规范 §4 的 3–5 步（备份、走仓库函数重采、门禁+diff 验收）自动化。

## 0. 要解决的三个场景

1. **新 clone**：DAG 27 步从零全量补齐（已实现，见 README「首次启动」）。
2. **日常增量**：探针判脏 + depends 传播（已实现）。
3. **老版本/AI 采过的坏数据**（本设计新增）：探针只看末日日期，坏中段数据只要末日新鲜就永不重采；
   `get_or_fetch` 对 <20h 缓存零内容校验；逐股缓存只追加不校验。需要「校验 → 隔离 → 复用同一套采集函数重采 → 再校验 + diff」。

**核心原则：修复工具一行数值都不自己写。** 校验只读（L3 经官方 fetcher 重抓除外）；
修复 = 隔离坏产物 + 把对应 DAG 步骤标脏重跑。两套采集代码 = 两套口径，禁止。

## 1. 序列注册表（workbench/verify.py REGISTRY）

每条源缓存/派生日频序列登记：

| 字段 | 含义 |
|---|---|
| key / file | 产物名与 data/ 下路径 |
| date_col / value_col | 长表（date 列）或宽表（日期索引）；value 取主列 |
| freq | D 日频 / W 周频 / M 月频 / E 事件频 |
| start | 产出起点（观测值，非配置起点：如 breadth 因 MA200 预热实际 2015-10-30 起） |
| max_gap | 日频连续性容忍交易日数（默认 7） |
| sparse / tail_exempt | 稀疏源豁免（bond_idx）；死源尾部豁免（qvix 2026-11-18 起） |
| step | 归属 DAG 步骤（修复时标脏用） |
| refetch | (模块, 函数, full/daily)：L3 用同一个采集函数重抓 |
| day_cache | 逐日目录型源缓存路径模板（`{ymd}` 占位）：L3 逐值不符日由 repair 按日隔离 |
| retain_window | 窗口层源保留交易日数：索引行数 > retain_window+max_gap → WARN（滚动清理可能失效） |
| tol / range | L3 比对容差（默认相对 1e-6）；L1 值域 |

覆盖：hs300、bond10、bond_idx、fund_index、pcr、margin、below_net、breadth、crowding、
breadth_advance、breadth_extra、arms、etf_ratio、turnover_rate、qvix、fear_greed_qvix_*、
turning、tech、confirm、confirm_limits（日频）；a_pb、all_pe_lg、m1m2、fund_position、
repurchase、holder_change、fund_issue（非日频，只做 L1+覆盖检查，不做日历门禁）。
逐股目录 breadth_prices / crowding_amounts 按文件抽样校验。cb_cache/history.csv 做 L1（逐券停牌缺口属正常，不做 L2）。
期权 6 键（eod 链 + 四所日档索引 + dce 快照）与自建IV 6 派生日序列（own_iv_*，refetch=None，
L3 由底层期权源索引承担）已登记；门禁 SOURCE_CACHE_EXEMPT 豁免表已清空。

## 2. 校验器 `python -m workbench.verify`

三级，逐级可独立开关；产出 `data/_verify_report.json`（逐序列 verdict + reasons + 证据）。

- **L1 结构**（零网络）：日期可解析、无重复、单调递增、主列非全空、值域合法。
- **L2 连续性**（零网络，需交易日历缓存）：日频序列对照官方日历跑 `core.audit_daily_continuity`
  （新增 `raise_on_hard=False` 参数，门禁行为不变）。审计对象是**日期覆盖**而非值 NaN——
  派生序列预热段值空但日期齐全属正常，值级空值归 L1。audit 窗口止于序列末日，
  尾部截断由校验器单独补查：尾部缺失 >max_gap → FAIL，≤max_gap → WARN（待发布/短缺口），
  死源 `tail_exempt` 之后 → WARN 豁免。T+1 序列用 `lag` 裁日历尾。
  硬缺口 → FAIL；短缺口 → WARN（登记）；豁免内的稀疏源缺口 → WARN。
  `retain_window` 窗口层源另做机械断言：索引行数 > retain_window+max_gap → WARN（滚动清理可能失效）。
  日历由 `core.trade_dates` 落缓存 `data/_trade_calendar.csv`（7 天有效），
  无缓存且 `--no-network` 时 L2 跳过并 WARN。
- **L3 出处抽样**（`--sample [N]`，默认 N=10，联网、走全局节流）：
  - full 型 fetcher（一次返回全历史）：抓一次，比对**全部重叠日**（成本=1 请求，强度>抽样）；
  - daily 型 fetcher（逐日接口）：只抓分层样本日（首/四分位/末 + 固定种子随机）；
  - 容差外不一致 → FAIL（附逐日 diff；daily 型详情附 `bad_days` 供 repair 按日隔离源缓存）；
    死源（qvix）先探测，不可达则跳过 L3 记 WARN。
  - 期权源索引 daily 分派：refetch 指向写缓存的原始日档函数，签名带 `force` 则 force=True 真活源重抓，
    否则缓存优先一致性比对记 WARN 披露；dce（sina 快照）无历史源 WARN 跳过。
  - L3 经官方 fetcher 重抓可能顺带刷新源缓存——这与采集同路径，属预期副作用，文档明示。

**verdict**：PASS / WARN（短缺口、豁免、无 manifest、死源不可复核）/ FAIL（结构坏、超豁免硬缺口、L3 值不符）。
无 manifest 不单独判 FAIL（老数据兼容），记 WARN「出处未知」。

## 3. 出处清单 `data/_manifest.json`

采集函数写缓存时登记：`{source, collector(模块.函数), freq, start, collected_at, collected_commit, verified_at, verdict, schema}`。
写入点：`core.get_or_fetch`（成功抓取后）、rebuild_turnover、build_etf_ratio、build_own_iv、build_cb（history）、
build_below_net、build_margin、build_confirm（qvix 合并写）；另有 `start_site.run_steps._stamp_step_outputs` 在步骤成功后为**未登记或 collector 未知**的
该步产物补章（派生序列 breadth/turning/tech 等由此获得出处），不覆盖已有精确登记。

**v2 双章（2026-11-30 起）**：
- `core.stamp_collected()` 只写 `collected_at/collected_commit`，由采集/写入方调用；
- `core.stamp_verified()` 只写 `verified_at/verdict/verified_commit`，由 verify 调用，条目不存在时不新建；
- 旧版平铺格式可读，写入保留 `written_at`/`commit` 别名；写文件加锁 + `os.replace`，避免并发读改写；
- 历史缺失条目由 `tools/backfill_manifest.py --apply` 回填，`collected_at` 取文件 mtime、`commit=unknown`、`backfilled=true`，
  明确表示“非原始采集时间”。

校验通过后由 verify 盖校验章，**只给已有登记的数据盖章，不新建条目**——否则「出处未知」WARN 会被校验自己掩盖。
老版本/AI 数据无清单 → 持续「出处未知」直到回采/回填登记。

## 4. 修复器 `python -m workbench.repair`

```
verify（每次重跑，含 L3 抽样与逐股）→ 隔离 FAIL 产物 → 标脏归属步骤+下游闭包 → run_steps 重采 → 再校验 → 逐日 diff → _repair_log.json
```

- **隔离不删除**：`data/_quarantine/<name>.<UTC时间戳>`；保留 30 天，repair 启动时清理过期。
- **逐日源缓存按日隔离**：REGISTRY 带 `day_cache` 模板的键，L3 `bad_days` 只隔离对应日文件
  （别名含相对路径防跨所同名碰撞），重跑缓存缺失走网络重抓；重采未治愈/未产出 → 索引+逐日源缓存
  全部回滚（RESTORED），不整目录削历史。`--deep` 仍只隔离索引层，逐日源缓存由采集函数按需重抓（显式披露）。
- **死源保护**：`dead_source` 缓存（optbbs QVIX）源不可达时**绝不隔离**——隔离后无法重采，
  历史孤本会丢；探测结果本次运行内缓存。
- **回滚安全网**：重采后产物缺失（源中途死亡等）→ 隔离件移回原位，记 `RESTORED`，退出码 1。
- **缺失补齐**：文件缺失的 FAIL 序列标脏归属步骤直接重采（无需隔离），新 clone 误删缓存也能修。
- **下游闭包**：沿 STEPS.depends 反向传递（turnover 坏 → arms/mood/confirm/L0–L4/daily_report 全重算）。
- **逐股缓存**：抽样校验（默认 20 只/目录），坏文件单独隔离，breadth/crowding 续抓只补被隔离的。
- `--dry-run`：只打印计划，**零数据写入**——不清理隔离件、不跑 L3 重抓/逐股抽样、不写 `_verify_report.json`、不改 manifest；
  计划只基于 L1/L2 的 FAIL。`--deep`：隔离全部注册源缓存 + 全量重采（2–3 小时，强保证）。
- 复用 `start_site.run_steps`（子进程、step_state 节流、探针回读全部沿用）。
- 修复后 diff：隔离件 vs 新件逐日「新增/变更/不变」行数，变更行必须可解释（上游回填修正等），写入日志。

## 5. DAG 探针升级（start_site.py）

turnover / etf_ratio 步登记 `audit` 文件；`build_plan` 在日期判据之外：
审计 json 存在且 `hard_gaps` 非空 → 判脏（理由「审计硬缺口」）。
其余序列的 FAIL 由 repair 处理，不进日常探针（避免陈旧校验报告导致永久重跑）。

## 6. 保证边界（不过度承诺）

- L1+L2+抽样 L3：分钟级，抓老版本 bug 与粗糙伪造；**抓不全高仿伪造**（日历对齐+值域合法+数值合理）。
- `repair --deep`：隔离全部源缓存全量重采，数据可证明出自官方源+入库代码——「彻底恢复」的强保证。
- QVIX 死源历史无法对活源复核：manifest + 与自建 IV 重叠期交叉对照，显式披露。
- 上游回填修正与伪造在 L3 上不可区分，一律 FAIL→重采（重采采纳官方最新值，行为正确）。

## 7. 测试与验收

`tests/verify_repair.py`（无网络，mock fetcher/日历）56 项全绿（2026-11-30 治理侧收尾波次后）：
L1 重复/乱序/越界 FAIL、内部空值 WARN；L2 长缺口 FAIL、短缺口 WARN、稀疏与死源豁免、
尾部截断 FAIL/短尾 WARN、lag 裁尾、预热 NaN 不误报、重复日期不崩溃；L3 full 相符 PASS/不符 FAIL、
daily 换手率分段公式相符/不符；manifest 成功登记/失败不登记/出处未知不被掩盖；
repair dry-run 零数据写入、隔离非删除、下游闭包、diff 计数、复检 PASS、
死源不可达不隔离、缺失产物标脏重采、重采未产出回滚隔离件；探针硬缺口判脏；
pcr_day 公式/无效 None、below_net full 相符/不符、步骤补章派生序列且不覆盖精确登记；
期权源索引 daily L3 分派（缓存命中 WARN 披露/计数不符 FAIL/force 签名自适应/单日失败跳过/sse 口径/dce 跳过）；
retain_window 超窗 WARN/窗口内不误报、L3 bad_days 定位、repair 逐日源缓存
dry-run 计划/按日隔离/别名防撞/治愈 PASS/未治愈与未产出双路回滚。
生产验收（2026-11-29）：`verify --sample 10 --per-stock 20` 29 序列 0 FAIL 退出码 0——
7 个 full 型源全重叠逐值相符（hs300 6040 / bond10 4224 / bond_idx 6228 / fund_index 6444 /
all_pe_lg 348 / fund_issue 814 / margin 3437 日），turnover/etf 各抽 10 日相符，
逐股 2×20 只 0 坏；WARN 均为设计内（稀疏 bond_idx、死源 qvix 尾部、below_net 16 日短缺口、出处未知）。
`repair --dry-run` 健康数据 0 隔离目标；turnover_gate / data_governance / smoke 三套回归全绿。
复审补验（2026-11-30）：below_net 接入 full 型 L3（全重叠 5302 日逐值相符）、pcr 接入 daily 型 L3
（抽 10 日相符）；修复后离线 verify 29 序列 0 FAIL、dry-run 0 隔离目标、上述回归与提交版 smoke 复跑全绿。

## 8. 分期

- P1（完成）：注册表 + L1/L2 + 日历缓存 + audit raise_on_hard 参数 + 报告 + 测试。
- P2（完成）：manifest + L3（full 型先行，daily 型 turnover/etf 接入）。
- P3（完成）：repair（隔离/闭包/逐股/diff/--deep）+ 探针升级 + 规范/README/DATA_LAYOUT 更新。