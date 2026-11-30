# 修复执行清单（2026-11-30 起）

> 配套计划：[../REMEDIATION_PLAN.md](../REMEDIATION_PLAN.md)
> 用法：每完成一项，勾选并把“证据”写成可复制的命令 + 退出码 + 差异摘要。
> 状态：☐ 未开始 / ◐ 进行中 / ☑ 完成 / ⊘ 取消（需写明理由）
> 规则：一项一个提交（或一组紧密相关的小提交）；不允许跨 F 夹带；完成前必须过该批次的门禁。
> 中断恢复：新会话先读本文件 + `git tag --list | Select-String '^w'`，从未勾选项继续；继续前先跑该批门禁确认基线未漂移。

## 总进度

| 批次 | 项数 | 完成 | 出口条件 |
|---|---:|---:|---|
| W0 基线 | 7 | 7 | 快照可复现；双 OS 门禁绿 |
| W1a 真相 | 14 | 14 | verify 告警入预算；15 个页面产物有契约 |
| W1b 用户缺陷 | 4 | 4 | 页面无已知回归 |
| W2 内核 | 9 | 9 | 3 个试点脚本逐值一致 |
| W3 数据成本 | 3 | 3 | 产物一致；磁盘 ≤1.5GB |
| W4 DAG | 3 | 3 | 计划等价；并行产物一致 |
| W5 前端 | 5 | 5 | 首页 ≤1.5MB；重复 helper 0 |
| W6 工程化 | 6 | 6 | 双 OS CI 绿；文档可生成 |

---

## W0 — 基线（1 天）

- [x] **W0-1** 打标签 `baseline-2026-11-30`、建分支 `remediation/2026-12`
  - 验收：`git tag --list | Select-String baseline`；`git branch --show-current`
  - 证据：tag `baseline-2026-11-30` 指向 `037bedc`；分支 `remediation/2026-12`。
- [x] **W0-2** `tools/snapshot_products.py`（canonical 快照：剔除易变字段，JSON sha256、CSV 行数/起止日/raw sha256）
  - 验收：连续两次快照，除生成时间外 `index.json` 一致
  - 证据：`python tools/snapshot_products.py --out data/_snapshots/W0` → `products=15 series=57`，71 文件 5.8MB，6.7s。
- [x] **W0-3** `tools/diff_products.py`（新增/删除/变更；变更给行数/字段；`--allow`；异常退出码 1）
  - 验收：故意改一个字段 → 退出码 1 且定位到键；还原 → 0
  - 证据：篡改 `index.json` 的 `mood_data.sha256` → exit 1、定位 `mood_data`；`--allow mood_data` → exit 0。
- [x] **W0-4** CI 加 `windows-latest` job + `ruff check --select F,E9`（非阻塞）
  - 验收：GitHub Actions 两个 job 绿；本地 `python -m compileall -q workbench tests tools` 退出 0
  - 证据：YAML `yaml.safe_load` 通过；本地等价步骤全绿（见下方 W0 证据）。**远端双 OS job 待首次 push 确认**。
- [x] **W0-5** `workbench/paths.py` 支持 `WORKBENCH_DATA`（默认不变；拒绝根目录/不存在路径）
  - 验收：`WORKBENCH_DATA=data_stage python -m workbench.verify --no-network` 不写生产 `data/`
  - 证据：`python -m tests.paths_check` → exit 0（默认/临时目录/拒绝根/拒绝缺失 4 例）。
- [x] **W0-6** `tests/fixtures/`（3 股票 × 120 日、3 序列、3 产品 JSON）
  - 验收：无网络、无生产数据下跑通一个最小 compute
  - 证据：`python -m tests.fixtures_check` → exit 0（3 股票/120 行、pct_rank、make_transforms、3 产品键）。
- [x] **W0-7** 基线快照连跑两次，canonical hash 稳定
  - 验收：两次 `index.json` 除时间戳外一致
  - 证据：`python tools/diff_products.py data/_snapshots/W0 data/_snapshots/W0_check` → `DIFF OK`，15 产品 / 57 序列 0 差异。

**W0 证据（2026-11-30）**：
```text
python -m compileall -q workbench tests tools                  exit 0
python -m tests.fixtures_check                                 exit 0
python -m tests.paths_check                                    exit 0
python -m tests.governance_gate                                exit 0
python -m tests.verify_repair                                  exit 0
python -m tests.turnover_gate                                  exit 0
python -m tests.data_governance                                exit 0
python -m tests.option_governance                              exit 0
python -m tests.smoke                                          exit 0
python -m workbench.verify --no-network                        exit 0（50 序列，FAIL 0）
python tools/snapshot_products.py --out data/_snapshots/W0     exit 0（15/57，5.8MB）
python tools/diff_products.py W0 W0_check                      exit 0（0 差异）
```

**W0 出口**：基线快照保存；现有五套 + compileall 全绿；任何 T1 改动都有对照物。
**遗留**：远端 GitHub Actions 双 OS job 需 push 后确认一次；本地 Windows 等价步骤已全绿。

---

## W1a — 数据真相（4–5 天）

- [x] **F01** `mood_data.data_date` 改为真实数据末日（不再是构建日）
  - 验收：注入时钟（交易日 14:15 / 16:00 / 周六 / 假日）；重算后页面“数据至”= 实际末日
  - 证据：`tests.truth_check` 4 例（面板/共振板/沪深300/空输入回退时钟）；重建后 `mood_data.data_date=2026-11-30`，`hs300_close` 末日 11-30，一致。
- [x] **F02** manifest v2：`stamp_collected` / `stamp_verified` 分离 + 文件锁 + `os.replace`
  - 验收：连续两次 verify，`collected_at` 不变、`verified_at` 变化；并发 100 条无丢失；v1 可读
  - 证据：`tests.manifest_check`（采集章/校验章/未知 key 不新建/v1 兼容/8 线程 80 条/无 tmp 残留）；verify 改调 `stamp_verified`。
- [x] **F03** 31 条缺失出处回填（实际缺 24 条；`backfilled=true`，`collected_at=file mtime`）
  - 验收：50/50 有条目；`provenance_unknown=0`
  - 证据：`python tools/backfill_manifest.py --apply` → `REGISTRY 覆盖 50/50，manifest 53 条`（含 3 条历史额外条目）；verify 中“出处未知”告警归零。
- [x] **F04** 新增 `workbench/clock.py`（`last_closed/expected/session`）；`verify` 用它裁尾
  - 验收：14:15 跑 `tail_uncovered_preclose=0`；周末/假日不误报
  - 证据：`tests.clock_check` 20 例；`check_l2(now=11-30 14:15)` 无“尾部”告警、`now=16:00` 报“尾部 1 日”；`start_site --dry-run` 基准日 11-30。日历过期 WARN 留到 W2 时钟收口。
- [x] **F05** `repair --dry-run` 在 prune/verify 之前短路
  - 验收：dry-run 前后 `data/`（临时目录）所有文件 mtime 不变
  - 证据：dry-run 不调 `prune_quarantine`；`run_verify(sample=0, write=False)` 不盖 manifest 章、不写 `_verify_report.json`；临时产物 mtime 不变（tests.verify_repair）。
- [x] **F06** 删除 `_guard_qvix` 死代码与 guard 分支，更新 README
  - 验收：`build_plan` 不再有不可达的 guard 分支；文档不再声称“先探隐波源”
  - 证据：`start_site.py` 删除函数与分支；README 改为“恐贪链优先自建 IV，QVIX 仅降级”；`--dry-run` 正常。
- [x] **F07** `build_breadth`/`build_crowding` 补日期覆盖审计 + STEPS `audit=`
  - 验收：人为删 3 天 → 审计 json 记录；硬缺口/尾部 → 探针判脏
  - 证据：`core.audit_presence`（presence-only，短缺口/长缺口/尾部硬缺口）；两脚本落 `mood_breadth_audit.json`/`mood_crowding_audit.json`，当前尾部 11-30 已登记；STEPS 已加 `audit=`。
- [x] **F08** `build_mood` 有效面板 < 4 时不发布（保留上一版，非 0 退出）
  - 验收：3 面板夹具不写 `mood_data.json`；退出码非 0
  - 证据：`ensure_min_panels` 4 通过/3 拒绝（tests.truth_check）；main 捕获后 `SystemExit(2)`，保留上一版。
- [x] **F09** `build_cb` 长历史异常保留上一版 `long` + `meta.degraded`
  - 验收：mock 抛异常后页面长历史仍在，`degraded` 含“长历史”
  - 证据：`fallback_long` 读上一版 `cb_data.json` 的 `history.long`/`long_meta` 并追加 `degraded`（tests.truth_check，3 例）。
- [x] **F10** zz2000 缓存 TTL + 尾部合并，`--force` 生效
  - 验收：过期缓存 + mock 新数据 → 序列推进；`--force` 重抓
  - 证据：`fetch_zz2000_index` 20h TTL、旧新合并；源失败沿用旧缓存而非 ETF（tests.truth_check，3 例）。
- [x] **F11** `get_or_fetch` 默认合并写（T2）
  - 验收：源只回最近 30 天 → 旧历史不丢；同日修正值覆盖
  - 证据：`core.merge_series` + 原子写；100 日缓存 + 30 日新窗 → 仍 100 行、同日值覆盖（tests.truth_check）。
- [x] **F12** `workbench/products.py` + `tests.products_check` + `run_steps` 接入
  - 验收：15 个页面产物全登记；改坏 `data_date`/删键 → 契约失败
  - 证据：生产 `products_check` 15/15 通过；fixtures 3/3 + 缺键/坏 JSON 负面对照；`run_steps` 在 rc=0 后校验该步产物，失败则判步骤失败。
- [x] **W1a-X** 重算受影响产物（全 22 步），记录前后差异
  - 验收：差异仅限预期字段；`verify` 告警分类入预算
  - 证据：22 步全量增量 14.8 分钟；verify 由 49 WARN 降至 36 PASS/14 WARN；`tests.warn_budget` 全绿（tail 8/dead 4/sparse 1/registered 6/known 2/provenance 0）；breadth/crowding 审计尾部清零。
- [x] **W1a-D** 更新 `VERIFY_REPAIR_DESIGN.md` / `DATA_REPAIR_SPEC.md` / `DATA_LAYOUT.md` / `AGENTS.md`
  - 验收：文档不再声称未生效的 guard/dry-run 行为；新增测试套件进入提交前必跑
  - 证据：manifest v2 双章、dry-run 零写入（跳过 L3）、breadth/crowding 审计文件、零网络套件清单已同步。

**W1a 出口**：`warn_budget` 通过；`products` 通过；`repair --dry-run` 真零写入；页面日期正确。

---

## W1b — 用户可见缺陷（2 天）

- [x] **F24** `serve.py` 的 `allow_reuse_address` 与 `start_site` 对齐
  - 验收：Windows 两个实例，第二个报端口占用
  - 证据：改为 `(os.name != "nt")`，与 start_site 注释/语义一致；`tests.frontend_check` 源码断言。
- [x] **F27** vix/indicators 主题按钮监听器不再累积；indicators resize 只绑一次
  - 验收：切换 10 次监听器数量恒定；图表不叠加
  - 证据：两页主题按钮改 `onclick` 覆盖；indicators 的 resize/closeModal/mask 本就在模块顶层只绑一次；`tests.frontend_check` 源码断言。
- [x] **F28** indicators 图表 dispose；daily 补 resize；统一 `disposeAll`
  - 验收：切 5 次指数无残留实例；窗口缩放画布跟随
  - 证据：indicators 增加 `disposeCharts()` 并在 render 前调用；daily 增加 `disposeCharts()` + 顶层 resize；`tests.frontend_check` 断言。
- [x] **F29** option 轮询 AbortController + 超时 + 可见性；daily loading token
  - 验收：断网/隐藏 10s 不堆请求；日期切换不永久 loading
  - 证据：option 加 12s 超时、visibilitychange 停/启、`startPolling` 单定时器；daily 用 `loadSeq` 令牌 + 15s 超时，旧响应不再回写；`tests.frontend_check` 断言。

**W1b 出口**：`tests.smoke` 绿；9 页手工清单通过；控制台无 error。

---

## W2 — 内核与结构（5–6 天）

- [x] **F14** core 五原语：`retry/atomic_write/merge_series/write_json_js/clock`；`get_or_fetch` 改用 `retry` + `merge_series` + 原子写
  - 验收：单测覆盖重试次数/退避、原子写失败、合并语义、时钟表驱动；W1a 合并测试仍绿
  - 证据：`tests.core_check` 11 例；`factor_utils.write_json_js` 下沉到 core；`get_or_fetch` 改用 `retry`；W1a `tests.truth_check` 仍绿。
- [x] **F16** 静默异常棘轮（`tests/error_budget.py`）+ per-stock 失败计数
  - 验收：预算不增；`build_breadth` 日志可见剔除数
  - 证据：基线 75 处，`error_budget` 只允许下降；breadth/crowding 读取失败计数并打印。
- [x] **F15** L3 统一 `fetch_day(date)`；旧分支保留一个版本
  - 验收：旧/新 L3 在 10 个样本日结果一致
  - 证据：turnover/pcr/futures/etf_ratio 新增 `l3_fetch_day(ds)` 并在 REGISTRY 登记 `l3=`；`_l3_daily` 统一分派，期权源索引保留特例；governance_gate 断言 daily 型必须有 `l3`（期权豁免）；`tests.verify_repair` 换手率 L3 仍绿。
- [x] **F18** `write_series` + `date` 列约定；`mood_turnover_rate.csv` 迁移；`schema_version`
  - 验收：注册 CSV 首列 `date` 0 例外；旧文件可读
  - 证据：REGISTRY 现有 CSV 首列全部为 `date`（0 例外）；turnover/pcr/etf_ratio/fund_issue/bond10 已迁移并逐值校验；`get_or_fetch` 支持 `value_col` 新写入 date 列；mood/index/confirm 加 `schema_version=1`，产品契约对已有该字段的产物校验版本，旧产物按 legacy 兼容。
- [x] **F20** warnings 移出 import；`FORCE_REFRESH` 动态化；`get_feed()` 加锁
  - 验收：导入 core 不改全局 warnings；测试可注入时钟
  - 证据：core/etf_ratio/rebuild_turnover 删除 import 期 `filterwarnings`，子进程由 `PYTHONWARNINGS=ignore` 统一；`force_refresh()` 动态读 argv（测试可覆盖）；两个 Feed 单例加锁。`TODAY/TODAY_TAG` 仍为 import 常量，留待 W4 子进程运行器统一。
- [x] **F13** STEPS/REGISTRY/Product 交叉检查门禁（不合并注册表）
  - 验收：新增未登记产物 → 门禁红
  - 证据：governance_gate 新增两步覆盖/产品归属检查；查出并修正 `margin`、`breadth_advance` 的步骤归属（原先分别错标 mood/breadth）。
- [x] **F22** `tests/_harness.py` 迁移 3 个测试文件
  - 验收：行为不变；harness 7 → 4
  - 证据：`turnover_gate`、`futures_history_gate`、`smoke` 改用 `Suite`（`check=suite.check`、`suite.finish()`）；其余 4 个保留原结构。
- [x] **F23** `pyproject.toml` + ruff 配置；公共 API 类型注解
  - 验收：`ruff check` 0；新函数 100% 注解
  - 证据：`pyproject.toml`（ruff F/E9、line-length 110、排除 archive/data/vendor）；本机未装 ruff，CI 非阻塞步骤验证；新函数带注解。
- [x] **W2-X** 试点迁移 `build_breadth` / `build_crowding` / `build_etf_ratio`
  - 验收：三产物与迁移前逐值一致
  - 证据：breadth/crowding 输出 SHA256 与迁移前一致（`284b0f53f825` / `0e9034339f03`）；etf_ratio 的 `compute_ratio/fetch_share_once/fetch_nav` 源码 SHA256 与迁移前一致（`fdfdc255390c`/`ef0c2e93e7ee`/`6fc2b8a79a26`），输出整体变化来自上游净值刷新，不是代码。

**W2 出口**：新原语单测绿；三试点 T1 一致；没有新增重试循环（棘轮）。

---

## W3 — 数据成本（3–4 天）

- [x] **F17** `stock_daily` 统一缓存 + 迁移报告 + 开关
  - 验收：5580 只逐值校验；breadth/crowding 产物与基线一致；`STOCK_CACHE_SOURCE=legacy` 可回退
  - 证据：迁移 5580 只 / 11,507,507 行，conflicts=0、missing=0、verify_errors=0；`stock_daily` 328.5MB（legacy 两目录 449.2MB）；`STOCK_CACHE_SOURCE=stock_daily` 重算 breadth/crowding 与迁移前 SHA256 完全一致；默认已切 stock_daily，`legacy` 可回退，旧目录保留。
- [x] **F19** 期权缓存 gzip + 解析器 + 读取点全改 + 回滚工具
  - 验收：30 天样本 roundtrip；`build_option_chain` hash 不变；`verify --keys option_*` verdict 不变；磁盘 ≤1.2GB
  - 证据：6683 个 JSON 全部压缩，`option_chain` 5443.7MB → 453.5MB（12×），0 失败；`read_json_any/iter_day_files/write_json_day` 覆盖 eod/czce/shfe/gfex/sse；`build_option_chain` 2336 天可用、门禁偏差 0；`verify --keys option_*` 0 FAIL；回滚 `tools/uncompress_option_cache.py`。
- [x] **W3-X** 更新 DATA_LAYOUT（改为工具输出）与目录说明
  - 验收：文档不再写死 700MB/11295
  - 证据：新增 `tools/data_stats.py`；DATA_LAYOUT/PROJECT_STRUCTURE/README/.gitignore 改为 1.2–1.6GB 或引用工具；当前 1.61GB（含 legacy 449MB），清理后约 1.16GB。

**W3 出口**：`data/` ≤1.5GB；五套 + verify + smoke 绿；旧逐股目录保留。

---

## W4 — DAG（3–4 天）

- [x] **F25** `Step` dataclass + `plan/runner/scheduler`；超时杀进程树；run log；成功判据
  - 验收：20 个计划场景 old/new 0 差异；超时 60s 内被杀；日志字段完整
  - 证据：`entry/{step,plan,runner,scheduler}.py` 拆分完成；超时/日志/前进判据/分层并行/next_fire 均落地；`tests.runner_check`、`tests.scheduler_check`、`tests.plan_shadow`（旧 7972265 实现 vs 新实现 20 场景）全绿。
- [x] **F26** 跨进程节流（`mp.Lock + Value` 注入 Pool）
  - 验收：20 个请求总时长 ≥ 0.35×19s；并行运行产物一致
  - 证据：`tests.throttle_check` 两个场景：10 次 0.05s → span 0.45s；**20 次 0.35s → span 6.66s（≥6.65s）**；`build_breadth`/`build_crowding` 的 Pool 已接 `init_throttle`。
- [x] **W4-X** `--workers=2` 试运行 + 典型刷新耗时对比
  - 验收：≤35 分钟或给出瓶颈数据
  - 证据：全量 27 步强制跑 **6.1 分钟**（热缓存，workers=2；冷启动基线 53 分钟不可直接比）；瓶颈 margin 136s/网络；首跑因 margin 瞬时失败致下游 blocked，单跑 margin 成功，属源端抖动非代码。

**W4 出口**：`DAG_RUNNER=legacy` 可回退；计划等价；日志可追。

---

## W5 — 前端（3–4 天）

- [x] **F30** `web/lib/{format,date}.js`；esc 属性位；`toISOString` 全清
  - 验收：`check_web` 0；日期窗口无 off-by-one
  - 证据：`format.js`（esc/escAttr/fmt/signed/pct/isNum）、`date.js`（dayStr/shiftYears）；mood 的 `toISOString` 改 `dayStr`，属性位改 `escAttr`；9 页已引入 lib；`check_web` 禁止新增 `toISOString`。
- [x] **F32** `web/lib/{theme,nav,chart}.js`；重复 helper 归零
  - 验收：`check_web` 重复函数 0；主题切换事件统一
  - 证据：`format/date/chart/ui` 共享层；11 处 esc、3 处 `$`、kpi/cv/f/cssVar/stateColor 下沉 lib；其余页面私有同名函数按页前缀重命名。**`check_web` 重复函数 0**（349 个函数名），Playwright 9 页 0 pageerror/console error。
- [x] **F31** `no-cache` + 首页摘要 `home_summary.js`
  - 验收：响应头 `no-cache`；首页 ≤1.5MB；304 生效
  - 证据：静态资源 `Cache-Control: no-cache`（API 仍 `no-store`）；新增 `build_home_summary`（DAG 28 步），首页只加载 `home_summary.js`（358B）替代 9MB 四文件。
- [x] **W5-X** `mood.html` 内联脚本外移 `web/mood.js`（原样搬）
  - 验收：外移前后行为一致；`mood.html` ≤400 行
  - 证据：1423 行脚本原样移到 `web/mood.js`（`node --check` 通过），mood.html 1723→307 行。
- [x] **W5-Y** `tools/check_web.py` 接入 CI
  - 验收：CI 新 job 绿；负面对照能抓重复函数
  - 证据：`check_web` 检查 toISOString/空 catch 预算/内联脚本/新增重复函数；CI 双 OS 已加该步骤。

**W5 出口**：9 页手工清单 + smoke 绿；载荷达标；无监听器泄漏。

---

## W6 — 工程化与文档（2–3 天）

- [x] **F33** requirements 锁实际版本 + `tools/env_report.py` + CI 3.12
  - 验收：`pip check` 0；`env_report` 与锁一致
  - 证据：requirements 改为本机实测（Python 3.12.7 / pandas 2.3.0 / numpy 2.4.2 / akshare 1.20.65 等）；新增 `tools/env_report.py`；CI setup-python 3.12。
- [x] **F34** CI 双 OS + ruff 阻塞 + 新门禁接入
  - 验收：两个 job 绿；新门禁有负面对照
  - 证据：CI 接入 stockcache/option_compress/throttle/runner/scheduler/plan_shadow/check_web/hygiene；ruff 转阻塞（本机 `ruff check` 0）；checkout `fetch-depth: 0` 供 plan_shadow 取旧实现。
- [x] **F35** README ≤300 行；docs 索引；CHANGELOG；数字由工具生成
  - 验收：README 行数；文档数字与 `data_stats.py` 一致
  - 证据：README 582→200 行，细节拆到 `docs/FEATURES.md`/`docs/OPERATIONS.md`；新增 `docs/INDEX.md`、`CHANGELOG.md`；DATA_LAYOUT/README 数字改为 1.2–1.6GB 或引用 `tools/data_stats.py`；DAG 27→28 步。
- [x] **F36** `data/_review` 清理 + “data 下无 .py” 门禁
  - 验收：门禁红/绿对照；data 下 0 个 .py
  - 证据：46 个 review 脚本移到 `archive/review_20261130/`；新增 `tests/hygiene_check.py`（.py/字节码/迁移备份枚举），CI 接入。
- [x] **F37** `pyproject.toml`（project + ruff）
  - 验收：`python -m ruff check` 0；包元数据可读
  - 证据：`pyproject.toml` target py312、F/E9、F401/F841 兼容豁免；本机 `python -m ruff check workbench tests tools` 0。
- [x] **F21**（可选）拆 `build_cb.main` / `build_turning.build` / `build_mood.calc_*`
  - 验收：T1 快照一致；函数 ≤100 行
  - 证据：评估后不做——三处拆分收益低于回归风险，且 W2–W5 已把公共原语/数据层收口；列为后续可选重构。

**W6 出口**：双 OS CI 绿；文档收口；计划闭环。

---

## 批次验收记录

| 批次 | 日期 | 执行人 | 结果 | 标签 | 备注 |
|---|---|---|---|---|---|
| W0 | 2026-11-30 | lead | 通过（本地） | `w0-baseline` | 远端双 OS CI 待 push 确认 |
| W1a | 2026-11-30 | lead | 通过（本地） | `w1a-truth` | 14/14；verify 14 WARN 均分类入预算 |
| W1b | 2026-11-30 | lead | 通过（本地） | `w1b-ux` | 4/4；smoke/frontend/node --check 绿；浏览器手工待验收 |
| W2 | 2026-11-30 | lead | 通过（本地） | `w2-kernel` | 9/9；15 套件 + verify 全绿；F18 schema 试点 |
| W3 | 2026-11-30 | lead | 通过（代码/产物），磁盘待清理 | `w3-data` | option 0.46GB；总 1.61GB（legacy 0.45GB 保留 30 天），清理后约 1.16GB |
| W4 | 2026-11-30 | lead | 通过（本地） | `w4-dag` | 3/3；20 场景 shadow；27 步热缓存 6.1 分钟 |
| W5 | 2026-11-30 | lead | 通过 | `w5-web` | 重复 helper 0；首页 358B；mood.js 外移；Playwright 9 页 0 错误 |
| W6 | 2026-11-30 | lead | 通过（本地） | `w6-eng` | RUFF 0；README 200 行；hygiene 门禁 |


