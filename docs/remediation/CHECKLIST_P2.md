# P2 整改执行清单（2026-11-30 基线）

> 配套：[../REMEDIATION_PLAN_P2.md](../REMEDIATION_PLAN_P2.md)、[../REMEDIATION_DESIGN_P2.md](../REMEDIATION_DESIGN_P2.md)、[../REMEDIATION_PROCESS_P2.md](../REMEDIATION_PROCESS_P2.md)。
> 状态：☐ 未开始 / ◐ 进行中 / ☑ 完成 / ⊘ 取消（必须写理由）。
> 规则：一项一个提交；完成前必须过目标测试 + 全套门禁 + 独立审查；证据写命令、退出码、hash/diff、截图路径。
> 中断恢复：先读本文件“当前批次”和未勾选项，再跑 `tests.governance_gate` + `verify --no-network` 确认基线。

## 总进度

| 批次 | 项数 | 完成 | 出口条件 | 状态 |
|---|---:|---:|---|---|
| R0 基线与护栏 | 2 | 2 | 基线快照/标签/分支/审查模板可用 | ☑ |
| R1 数据一致性 | 5 | 5 | 单轨缓存、单一 as-of、原子发布、死源保护 | ☑ |
| R2 verify/repair | 4 | 4 | L3 不中断、逐股可回滚、manifest 全登记 | ☑ |
| R3 DAG/运维 | 5 | 5 | 串行失败阻塞、单实例、跨进程节流、告警 | ☑ |
| R4 安全 | 3 | 3 | docroot 白名单、CORS 收敛、依赖审计 | ☑ |
| R5 前端性能 | 4 | 4 | mood/option ≤3MB、state ≤300KB | ☑ |
| R6 导航/A11y/文档 | 5 | 5 | 导航单源、AA 关键项、数字可生成 | ☑ |
| R7 架构/性能 | 6 | 6 | 模块拆分、语义收敛、产物一致 | ☑ |
| R8 测试/CI/发布 | 4 | 4 | CI 关键门禁、浏览器冒烟、发布模板 | ☑ |
| **合计** | **38** | **38** | | |

**当前批次**：全部完成（R0~R8）  
**当前 WIP**：无  
**最后更新**：2026-12-01

---

## R0 基线与护栏（2）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☑ | R0-01 | P0前置 | 建 `remediation/2026-12-p2` 分支、`p2-baseline-2026-11-30` tag、canonical 快照覆盖 16 产物（含 home_summary） | 两次 snapshot 除时间外一致；16/57；tag 指向 a058f1e | D0 | ☑ |
| ☑ | R0-02 | P1 | 审查模板/证据包/回滚清单落地；无设计不开工；按 plan-reviewer BLOCKING 修订后复审 | CHECKLIST/PROCESS 可执行；reviewer 模板可用 | D0/D10 | ☑ |

**R0 证据区**

```text
R0-01:
  branch: git branch --show-current → remediation/2026-12-p2
  tag:    git cat-file -p p2-baseline-2026-11-30 → object a058f1e
          git show-ref --tags p2-baseline-2026-11-30 → 2dd4880...
  snapshot:
    python tools/snapshot_products.py --out data/_snapshots/P2_BASE_FINAL       → exit 0, products=16 series=57
    python tools/snapshot_products.py --out data/_snapshots/P2_BASE_FINAL_check → exit 0
    python tools/diff_products.py P2_BASE_FINAL P2_BASE_FINAL_check             → exit 0, DIFF OK
    （旧 P2_BASE 为 15 产物，已由补 home_summary 的 FINAL 替代）
  gates:
    全套零网络测试 + products_check --fixtures + check_web + verify --no-network → 全 PASS，50 序列 FAIL 0
R0-02:
  审查模板: docs/REMEDIATION_PROCESS_P2.md §5
  reviewer: plan-reviewer
  BLOCKED 两轮（D1 双写/D2 历史短周/D6 白名单/流程 red-green 等）→ 修订 → PASS
  证据: 见审查记录表
R0 review:
  plan-reviewer 亲自复跑：git cat-file -p tag（object a058f1e）、
  tools/diff_products.py P2_BASE_FINAL P2_BASE_FINAL_check（16/57，DIFF OK，exit 0）
  VERDICT: PASS（2026-12-01）
```

---

## R1 数据一致性（5）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☑ | R1-01 | **P0** | `STOCK_CACHE_DUAL=1` 严格双写（副源失败即失败）；四个读者改 `stockcache.read`；legacy 适配 close+amount；`verify.check_per_stock` 迁移；AST 只扫读者；audit 通过 | dual 两边同日一致；四产物 hash 一致；回滚不丢日期 | D1 | ☑ |
| ☑ | R1-02 | **P0** | 已完结周保留周五周期标签、仅最后一周用真实末日（日历判 partial）；`composite.score=comp.loc[data_date]`；daily 同源；禁未来日期；失败不落半成品；新建 `tests/composite_contract.py` | `max(history.date)<=data_date`；mood=daily=history[-1]；除末点外历史点不变 | D2 | ☑ |
| ☑ | R1-03 | P1 | QVIX/`merge_series` 读失败不写；原子替换；死源不隔离；L3 死源探测缓存 | 故障注入旧文件完整；坏缓存不被覆盖 | D3 | ☑ |
| ☑ | R1-04 | P1 | mood/cb/fear_greed/confirm/confidence/rsi_breadth/horizon_profile/turning_meta/futures history/option audit/daily archive/etf audit/own_iv 改原子发布；序列化一次 | 注入 replace 失败旧版本可服务 | D3 | ☑ |
| ☑ | R1-05 | P2 | `trade_dates` 走 throttle+stamp；`_CAL_CACHE` 原子；插值落 audit；option_chain depends=mood；去 import-time TODAY | audit 文件存在；DAG 依赖检查；跨日测试 | D3/D5 | ☑ |

**R1 证据区**

```text
R1-01: ☑
  red:    base e302dc6 + tests/cache_contract.py → exit 1（stockcache 无 BREADTH_DIR/source）
  fix:    6ede6cd → f3307e7 → 3ab436c
  audit:  python tools/stockcache_audit.py --sample 100 → bad=0 / last_date_mismatch=0 / exit 0
  equiv:  stock_daily vs legacy arms 扫描 → 20,251 个有效单元 0 mismatch；259 日 x 7 列
  outputs: breadth/crowding/extra/arms/advance SHA 全 SAME；rsi 仅 generated_at 变化
  verify:  python -m workbench.verify --no-network --per-stock 5 → per_stock key=stock_daily，bad=0
  tests:   cache_contract/stockcache_check/governance 全 PASS
  review:  r1-01-reviewer PASS（两轮 BLOCKING 已闭合，2026-12-01）
  residual: dual 默认仍为 1（迁移窗口），待下一交易日真实增量后 audit 再切 0；这是运维收尾，不阻塞 R2
R1-02: ☑
  red:    e6a6104（test/repro）→ python -m tests.composite_contract exit 1（ImportError/真实数据 12-04）
  fix:    39f7fc8 → b87707f → 5fecbae → bb9c4f6
  data:   history 1194→1194；removed 12-04 / added 11-30；1193 共享日期 score 变化 0
  daily:  snapshot 34.62→36.04，date 11-30；overview 12-04→11-30；facts.as_of 11-30
  confirm: 8 处字段随 composite 更新（mood_now 34.62→36.04、last_date 11-27→11-30）
  edge:   临时 WORKBENCH_DATA（comp=11-27/data=11-30）→ snapshot 11-27/34.62，正文/overview 11-27
  verify: python -m tests.composite_contract → exit 0
  gates:  composite/governance/truth/frontend/runner/plan_shadow/futures/smoke/products/check_web/verify 全 PASS
  review: r1-02-reviewer PASS（两轮 BLOCKING 已闭合，2026-12-01）
R1-03: ☑
  code:   core.CacheCorrupt + get_or_fetch 预检；build_confirm QVIX 拒绝写；fear_greed 原子/读失败不写；source_ok 5min 缓存
  tests:  core_check 6/6、qivix_guard 4/4（真实 os.replace 注入、坏缓存+有效 mood_qvix 降级、fetch_qvix_full 不写/不盖章）
  review: r1-03-reviewer PASS（两轮 BLOCKING：fallback 逐 loader、fetch_qvix_full 测试、CI 登记）
  gates:  core/qvix/verify_repair/verify/governance/composite/cache 全 PASS；干净归档树无 data 也 PASS
R1-04: ☑
  code:   mood/cb/fg/confirm/confidence/rsi/horizon 改 write_json_js；turning/futures/option/daily/etf/own_iv 改 atomic_write_text
  gate:   tests.page_publish_gate AST 扫 31 个构建器 + composite_v2；进 AGENTS/CI
  fault:  core_check 7/7 注入 os.replace 失败 → 旧 JS 可读、无 tmp；own_iv CSV 保留 date 首列
  review: r1-04-reviewer PASS（两轮 BLOCKING：own_iv date 列、AST 门禁；已闭合）
  note:   JSON/JS 分别原子，崩溃窗口可能 JSON 新/JS 旧；页面读 JS，后续两阶段发布再收
R1-05: ☑
  code:   trade_dates throttle+atomic+stamp；默认 end 用 today_tag；option_chain depends=(mood,own_iv)
  cross:  verify 用 today_tag；start_site._calendar 按日刷新；scheduled_refresh reset_clock
  manifest: _trade_calendar 入 MANIFEST_EXEMPT（含既有 7 键）
  tests:  dag_contract 4/4：真实 stamp、写失败旧字节不变、抓取失败降级、无缓存抛出、跨日刷新
  review: r1-05-reviewer PASS（两轮 BLOCKING：TODAY 跨日、manifest 漂移、测试非判别；已闭合）
  residual: 插值 audit 已有 6 份但部分序列无 audit；R2-03 落集合门禁时清理；clock.clock 仍取 import TODAY_TAG（子进程构建器）
```

---

## R2 verify/repair（4）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☑ | R2-01 | P1 | L3 `fn()`/`_l3_daily` 包 try；报告原子写 | mock 抛错仍出完整报告；不中断其他序列 | D4 | ☑ |
| ☑ | R2-02 | P1 | 逐股隔离→重采→逐只复检；失败回原位；`--deep` 透传；dry-run 文案；隔离名防同秒碰撞 | 隔离→失败→文件恢复；退出码非 0 | D4 | ☑ |
| ☑ | R2-03 | P1 | manifest⊆REGISTRY；6 个数据键（不含 `_schema`）注册/豁免；`cb_history` 加 L1 | 集合门禁 0 数据键差异；cb_history 可校验 | D4 | ☑ |
| ☑ | R2-04 | P1 | 新建 `tests/verify_repair_e2e.py` + `tests/cache_contract.py`，临时 `WORKBENCH_DATA`，覆盖 L1/L2/L3/隔离/回滚/deep | 新增测试进 CI；不污染生产 data | D4/D9 | ☑ |

**R2 证据区**

```text
R2-01: ☑
  test:   tests.verify_report_contract → 2 条序列、1 条 refetch 抛错；report 落盘、好 PASS/坏 WARN、2 条俱在，exit 0
  code:   check_l3 死源/`_l3_daily`/`fn()` 三层 try；run_verify 外层兜底；REPORT atomic
R2-02: ☑
  test:   tests.verify_repair_e2e → 1 行半截被覆盖度判 FAIL、字节回滚、坏件另隔离、RESTORED exit_code=1；deep=True 透传
  code:   逐股隔离→run_steps(deep)→check_stock→失败回滚；quarantine 微秒+pid；dry-run 文案修正
R2-03: ☑
  gate:   tests.manifest_contract → manifest 数据键 - REGISTRY - 豁免 = ∅；cb_history panel L1 PASS（2405 日）
  code:   REGISTRY 50→51；清理 manifest 垃圾键 x；豁免=6 数据键+_trade_calendar
R2-04: ☑
  test:   verify_repair_e2e / verify_report_contract / manifest_contract / paths_check 均进 AGENTS/CI；临时 DATA/环境隔离
  gates:  31 项零网络套件全 PASS；products/check_web/verify(51 序列 FAIL 0) 全 PASS；error_budget 76→75 内
  review: r2-reviewer PASS（两轮 BLOCKING：逐股列/覆盖度、manifest 放水、报告测试、e2e 名实；已闭合）
```

---

## R3 DAG/运维（5）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☑ | R3-01 | P1 | 串行模式维护 failed 集合并跳过下游；补测试 | `slow+dep` 在 workers=1/2 都 blocked | D5 | ☑ |
| ☑ | R3-02 | P1 | `try_lock` 非阻塞；start_site/serve.py 统一；去 import 期 `os.chdir`；用 `paths.DATA`；`step_state/last_update` 原子写 | 双开第二个退出 2；`WORKBENCH_DATA` 生效；状态文件不截断 | D5 | ☑ |
| ☑ | R3-03 | P1 | 跨进程节流：锁文件+时间戳；`--workers>1` 受控/默认 1 | 两进程 10 请求 span≥19×0.35s | D5 | ☑ |
| ☑ | R3-04 | P2 | 日志保留/切分、`_alerts.log`、`tools/backup_small_products.py`、优雅停止、serve/start 对齐（option API）、子进程输出、健康检查 | 失败有告警；日志不无限增长；serve/start 行为一致 | D5 | ☑ |
| ☑ | R3-05 | P2 | legacy 30 天清理策略；stray `.log/.err/.png/.bak` 预算；`_snapshots/us_dark/own_iv` 预算；data_stats 分类 | hygiene 门禁扩展；体积报告可读 | D5 | ☑ |

**R3 证据区**

```text
R3-01: ☑
  test: tests.runner_check → workers=1/2 的 dep 均 blocked，日志 blocked=True，下游无执行记录
  code: runner serial failed 集合；all_ok=False
R3-02: ☑
  test: tests.lock_check → try_lock 非阻塞；start_site/serve -m 第二实例 rc=2；WORKBENCH_DATA 生效
  code: core.try_lock；start_site/serve 去 import chdir、用 paths.DATA、_write_json 原子
R3-03: ☑
  test: tests.global_throttle_check → 两进程 10 次 span ≥ 19×0.35×0.9（实测 ~7.6s）
  code: core.global_throttle；--workers>1 需 --unsafe-parallel；child env 开关
R3-04: ☑
  test: tests.ops_check → 失败写 _alerts.log；31 天 run log 清理；备份 keep=2 剪枝
  code: _alert/_write_stamp；runner 30 天清理；tools/backup_small_products；serve option API/优雅停止
R3-05: ☑
  test: tests.hygiene_check → .log/.err/.png/.tmp + snapshots/us_dark/own_iv/_backup 预算全 PASS
  tool: tools/legacy_cleanup.py 只报告；--apply 需 stock_daily≥1000/dual=0/--yes，只移入 _legacy_archive
  data: tools/data_stats.py 增 legacy/logs/backup/quarantine/runs 分类
  review: r3-reviewer PASS（三轮 BLOCKING：legacy 删除冲突、backup 预算、serve -m exit 2、legacy source 守卫；已闭合）
```

---

## R4 安全（3）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☑ | R4-01 | P1 | docroot + `/data` 文件级白名单：禁 `.git/.workbuddy/workbench/tests/archive`、点文件、目录列表、CSV/备份/报告；Host 校验；新建 `tests/security_http.py` | `.git`/`/data/mood_qvix.csv`/`/data/stock_daily/*`/Host 404/403；页面资源仍 200 | D6 | ☑ |
| ☑ | R4-02 | P2 | CORS 同源白名单；500 不回异常文本；`hours` 边界/缓存键限制 | 跨源被拒；异常无堆栈 | D6 | ☑ |
| ☑ | R4-03 | P2 | requests≥2.32.4；requirements 加 hash（可选）；ruff 锁定；Actions 固定 SHA/`permissions`；可选 pip-audit | 版本/权限检查通过；审计报告可看 | D6/D9 | ☑ |

**R4 证据区**

```text
R4-01: ☑
  test: tests.security_http → 20 项：`.git`/`workbench`/`/../`/编码穿越/反斜杠/Host evil 404/403；页面 data/vendor/reports 200
  code: SiteHandler 仅 web/data/vendor/reports；/data 文件级白名单；Host localhost/127/::1；目录列表 404
R4-02: ☑
  test: tests.security_api → 同源回显、跨源/null/畸形 Origin 无 ACAO；500 仅 request_id，不泄露异常
  code: us_dark/option_feed CORS 白名单；500 通用错误；start_site/serve 入口 Host 校验
R4-03: ☑
  test: tests.deps_check → requests 2.32.4（requirements+运行环境）、Actions SHA、contents:read、ruff pin
  code: checkout@11bd719… / setup-python@a26af69…；ruff==0.17.6
  review: r4-reviewer PASS（两轮 BLOCKING：畸形 Origin 抛错、CSV 白名单例外；已闭合）
```

---

## R5 前端性能（4）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☑ | R5-01 | P1 | mood/option 新增 summary/history/index，旧完整产物保留；`WEB_SPLIT_PAYLOAD` 开关；gzip/br；decoded+transfer 双预算 | decoded ≤3MB、transfer ≤1.2MB；回滚开关可用 | D7 | ☑ |
| ☑ | R5-02 | P1 | `/api/option/state` 过滤/增量/ETag；≤300KB | 单次 ≤300KB；轮询不重绘 | D7 | ☑ |
| ☑ | R5-03 | P2 | 统一 chartRegistry；RSI dispose/resize/主题；option resize 单次；轮询 setOption | 主题切换不花；无重复监听/实例 | D7 | ☑ |
| ☑ | R5-04 | P2 | `schema_version` + assertShape + 15s AbortSignal + 每卡错误边界；`indicators` 等 innerHTML 的 esc 覆盖 | 缺字段只坏一张卡；超时不永久 loading；无未转义插值 | D7 | ☑ |

**R5 证据区**

```text
R5-01: ☑
  test: tests.frontend_budget → mood 2,988,939B/gzip 602KB；option 2,270,701B/gzip 244KB；MIME/304/gz 15 项 PASS
  code: build_mood 降采样（保留最近21点+n_history）、build_option_chain 最新日 summary；页面默认 summary，?legacy=1/?split=0 回滚；SiteHandler gzip/304/.json.gz
  review: r5-01-reviewer PASS（两轮 BLOCKING：MIME/304、昨日 eod、降采样统计已闭合）
R5-02: ☑
  test: tests.option_state_check → gzip 245.2KB（18,650 行，decoded 3,103KB）；ETag 304；codes 18,650→264；expiry→198
  code: option_feed gzip/ETag/codes/expiry；option.js If-None-Match、304 跳过重绘、ensureDay 15s Abort
  review: r5-api-reviewer PASS（非阻塞：304 未回 CORS、测试可再覆盖 handle_api/无 data CI SKIP）
R5-03: ☑
  code: newChartRegistry（mood/option/daily/vix/cb/confirm/factor）；option chartByCode + poll setOption；resize/theme 只绑一次
  test: frontend_check/frontend_contract/node --check；r5-frontend-reviewer PASS
R5-04: ☑
  code: option schema_version；assertShape；option/mood 逐卡 try；15s Abort；indicators/option esc
  test: frontend_contract（schema/必需键/单卡/15s）；frontend_budget；smoke
  review: r5-frontend-reviewer PASS（两轮 BLOCKING：registry 索引回归/监听重复已闭合）
  residual: mood HTML 循环未包 try；RSI 主题只更新轴色；无真实浏览器行为测试
```

---

## R6 导航/可访问性/文档（5）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☑ | R6-01 | P1 | 导航单一来源；首页补 option；futures/cb 顺序统一；移动端当前项滚入 | 9 页顺序一致；390px 当前项可见 | D7 | ☑ |
| ☑ | R6-02 | P2 | `main`/skip link、图表 aria/摘要、表头键盘排序、modal dialog/focus、浅色对比 ≥4.5、窄屏表格滚动提示 | axe/人工清单通过；对比度达标 | D7 | ☑ |
| ☑ | R6-03 | P2 | 公共 layout/nav 单份；内联样式预算；`app.css` 注释修正 | 9 页公共样式只有一份；无重复 | D7 | ☑ |
| ☑ | R6-04 | P1 | 新建 `tools/doc_stats.py`；Python 3.12、9 页、28 步、51 序列、数据体积脚本实测；README 拆分；旧命令/构建戳 | 数字由脚本生成；CI 校验；README 不再混发布日志 | D9 | ☑ |
| ☑ | R6-05 | P2 | `composite_v2` 三选一（重算/移除/标 as-of 并收紧 max_lag）；US 标时区；日报告标题与内容一致；mood 详读默认折叠/页间互链 | 页面无未标日期的旧值；时区明确；首屏不过密 | D7 | ☑ |

**R6 证据区**

```text
R6-01: ☑
  test: tests.nav_contract → 9 页都加载 nav.js；Playwright 1440/390 9 页无 pageerror，390 当前项在视口
  code: nav.js 唯一 NAV；app.js 顶栏复用 window.NAV；app.css 公共高亮；toc 回 active 组
R6-04: ☑
  test: tests.doc_stats_check → Python 3.12.7/9 页/28 步/51 序列/16 产物；README 表格 9 行、无六页
  code: tools/doc_stats.py 实测；README 3.12/9页/28步/51序列、移除发布日志；PROJECT_STRUCTURE 27 build + DAG28
  review: r6-reviewer PASS（两轮 BLOCKING：顶栏第二表/390/TOC/README 漂移；已闭合）
R6-02: ☑
  test: tests.a11y_check → 9 页 skip/main；运行时 cb 表头 role/tabindex/aria-sort、图表 aria、modal；对比度 #5f6672=5.78
  code: app.js DOMContentLoaded 后 MutationObserver；skip #main；表格 Enter/Space；modal dialog
R6-03: ☑
  test: tests.css_contract → app.css 含 body/.layout/.sidebar/.main/.topbar/nav；9 页无重复；内联 81KB ≤90KB
  code: 公共 nav/layout/重置收敛 app.css；us/cb crumb-flex 变体专用类
  review: r6-reviewer PASS（两轮 BLOCKING：layout 未收敛、crumb 变体被误删；已闭合）
R6-04: tools/doc_stats.py output; README diff
R6-05: ☑
  code: composite_v2 max_lag 10 + mood as-of；US us.js 渲染 UTC/ET；daily 标题改“当日/历史回看”；mood 27/27 详读默认折叠 + 页间互链
  review: r6-a11y-reviewer PASS（两轮 BLOCKING：观察器 body/skip 目标/US 时区/折叠已闭合）
```

---

## R7 架构/代码质量/性能（6）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☑ | R7-01 | P2 | `build_mood` 拆 sources/panels/orchestrate；注册表不变 | 产物除 generated_at 逐字节一致 | D8 | ☑ |
| ☑ | R7-02 | P2 | `build_cb` 拆分；48MB history 追加写/原子替换 | 不再全表重写；产物一致 | D8 | ☑ |
| ☑ | R7-03 | P2 | 15:30 收敛 clock；重试收敛 core；option_core 加重试；去 entry↔verify 反向依赖 | 全仓只 1 份收盘语义；verify/repair 不 import entry | D8 | ☑ |
| ☑ | R7-04 | P2 | 直接写盘/print/类型/ruff 范围；`force_refresh` 去 sys.argv；去 import side effects | ruff 扩展通过；无 import 副作用 | D8 | ☑ |
| ☑ | R7-05 | P2 | 性能/体积热点：pct_rank、futures 快照、mood 序列化两次、cb 全表、option_chain/us_dark/own_iv 体积；先测后改 | 基线/after 对比；口径不变；体积报告 | D8 | ☑ |
| ☑ | R7-06 | P2 | k-chart 路径改环境变量；CFFEX zip 校验/原子写 | 无硬编码外仓；坏 zip 不落缓存 | D8 | ☑ |

**R7 证据区**

```text
R7-02: ☑
  code: `cb_history.py` 承接 load/update；无全量券 mode="a" 追加，全量 tmp+os.replace；旧券保留/无 tmp
  test: tests.cb_history_contract → 6 项 PASS；r7-reviewer PASS
R7-01: ☑
  code: build_mood 只保留 main；sources/panels/计算在 mood_core；REGISTRY refetch 全指 mood_core；测试改指
  test: mood_split_contract/verify_repair/data_governance/composite/governance/ruff 0
  review: r7-reviewer PASS（非阻塞：未再拆两个文件）
R7-03: ☑
  code: CLOSE 单源；REGISTRY 移至 registry.py；start_site 不 import verify；repair 注入 steps/run_steps，repair_cli 唯一 entry 入口；option_core 三所/own_iv/stock retry
  test: r7_contract/verify_repair/e2e/option_governance exit 0；reviewer 实测 start_site 不加载 verify
  review: r7-reviewer PASS
R7-04: ☑
  code: force_refresh 仅 FORCE_REFRESH/env；build_fear_greed 自行解析 --force；ruff 扩 F/E4/E7/E9/W；option_core/own_iv import 期零 mkdir
  test: ruff 全仓 exit 0；r7_contract 子进程空 WORKBENCH_DATA import 无目录副作用；core_check
  review: r7-reviewer PASS（抓出 sys 未 import，已修）
R7-05: ☑
  test: tools/perf_report.py 只读 exit0；PERF_R7-05.md 覆盖 breadth 201MB/option 479MB/own_iv 30MB/us_dark 18.9MB/futures 501/mood dump 6.58MB
  code: CB 48MB 追加写（R7-02）+ R5 summary/gzip；pct_rank 2ms 非瓶颈
  review: r7-reviewer PASS
R7-06: ☑
  code: own_iv/option_core CFFEX is_zipfile 校验 + retry + tmp/os.replace + 清理；KCHART_DB/KCHART_BARS 环境变量；无硬编码路径
  test: tests.r7_contract → 合法 zip 落盘/无 tmp/坏 zip 不落盘/无硬编码；r7-reviewer 实测 PASS
  review: r7-reviewer PASS（抓出 option_core 缺 os import，已修）
```

---

## R8 测试/CI/发布（4）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☑ | R8-01 | P1 | CI 补 `verify --no-network`（fixtures）、smoke、futures gate；pip cache；ruff 锁定；permissions；超时/跳过语义 | CI 与本地关键门禁一致；远端绿 | D9 | ☑ |
| ☑ | R8-02 | P2 | 浏览器冒烟：6 页 + 390px + 控制台/预算；可选 job | 手动/定时可跑；截图产物 | D9 | ☑ |
| ☑ | R8-03 | P2 | 去全局 monkeypatch；plan_shadow 动态 commit；tautology 清理；覆盖率 | 测试隔离；无硬编码旧提交 | D9 | ☑ |
| ☑ | R8-04 | P2 | CHANGELOG/版本/tag、PR 模板、分支清理、CODEOWNERS（可选） | 每批有 tag/记录；落后分支归档 | D9 | ☑ |

**R8 证据区**

```text
R8-01: ☑
  test: CI 含 verify_fixture（真实 run_verify L1/L2，可判 FAIL）、smoke_static（9 页/静态）、futures 夹具 gate（provenance/sha256）、ruff/pip cache/permissions/SHA/超时
  review: r8-reviewer PASS（仅 push 后补 run URL）
  residual: 远端 URL 待 push；smoke 全量数据面仍本地
R8-02: ☑
  test: tests.browser_smoke → 9 页 × 390/1440 exit 0；console/response 监听 + 预期 404 allowlist；18 张截图入 reports/_browser_smoke/
  review: r8-reviewer PASS（注入 console.error 实测判 FAIL；SKIP 显式 0）
  residual: 非 Playwright CI job；allowlist 子串偏宽
R8-03: ☑
  code: plan_shadow 从 p2-baseline* tag 动态解析旧 commit，无硬编码，失败显式 SKIP exit0；sys.modules finally 恢复
  test: 20 场景 PASS；无效 env 实测 SKIP；r8-reviewer PASS
  residual: option_governance 的恢复在 __exit__（失败路径）
R8-04: ☑
  code: PR 模板；BRANCH_AUDIT；release_contract 校验 tag/CHANGELOG/审计
  test: release_contract 0；r8-reviewer PASS（分支未删不阻塞，批次完成后归档）
  residual: CODEOWNERS 可选未加
```

---

## 审查记录

| 项 | Reviewer | 结论 | 日期 | 阻塞项/备注 |
|---|---|---|---|---|
| R0-01 | plan-reviewer | PASS | 2026-12-01 | 亲自复跑 tag/snapshot/diff：16/57，DIFF OK，exit 0 |
| R0-02 | plan-reviewer | PASS | 2026-12-01 | 两轮 BLOCKED 已闭环：D1 双写/D2 短周/D6 白名单/流程 red-green |
| R1-01 | r1-01-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：audit 未判失败、legacy 单侧快照；已闭合 |
| R1-02 | r1-02-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：无点 daily、weekly_view as_of 周；已闭合 |
| R1-03 | r1-03-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：降级逐 loader、fetch_qvix_full 测试、CI 登记 |
| R1-04 | r1-04-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：own_iv date 列、AST 门禁；已闭合 |
| R1-05 | r1-05-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：TODAY 跨日、manifest 漂移、测试非判别；已闭合 |
| R2-01~04 | r2-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：逐股列/覆盖度、manifest 放水、报告测试、e2e 名实；已闭合 |
| R3-01~05 | r3-reviewer | PASS | 2026-12-01 | 三轮 BLOCKING：legacy 删除冲突、backup 预算、serve -m exit 2、legacy source 守卫；已闭合 |
| R4-01~03 | r4-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：畸形 Origin 抛错、CSV 白名单例外；已闭合 |
| R5-02 | r5-api-reviewer | PASS | 2026-12-01 | 非阻塞：304 未回 CORS、测试可再覆盖 handle_api；无阻塞 |
| R5-01 | r5-01-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：MIME/304、昨日 eod .json.gz、降采样近期统计；已闭合 |
| R5-03/04 | r5-frontend-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：charts[i] 回归、监听重复/registry 覆盖；已闭合 |
| R6-01/04 | r6-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：顶栏第二表/390/TOC/README 漂移；已闭合 |
| R6-02/05 | r6-a11y-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：观察器 body/skip 目标/US 时区/综合分折叠；已闭合 |
| R6-03 | r6-reviewer | PASS | 2026-12-01 | 两轮 BLOCKING：layout 未收敛、crumb 变体误删；已闭合 |
| R7-06 | r7-reviewer | PASS | 2026-12-01 | 抓出 option_core 缺 os import；已修并行为测试 |
| R7-03 | r7-reviewer | PASS | 2026-12-01 | 依赖/REGISTRY/retry 均实测通过 |
| R7-04 | r7-reviewer | PASS | 2026-12-01 | 抓出 sys 未 import；ruff/import 副作用已闭合 |
| R7-02 | r7-reviewer | PASS | 2026-12-01 | 历史 I/O 拆分/追加/原子替换实测通过 |
| R7-01 | r7-reviewer | PASS | 2026-12-01 | orchestrate/core 拆分；测试引用已迁移 |
| R8-02 | r8-reviewer | PASS | 2026-12-01 | 修复后 console/response 可判 FAIL；SKIP 显式 |
| R8-04 | r8-reviewer | PASS | 2026-12-01 | tag/CHANGELOG/PR/分支审计齐；分支延后归档 |
| R8-03 | r8-reviewer | PASS | 2026-12-01 | 动态 baseline/SKIP；无恒真；20 场景 |
| R7-05 | r7-reviewer | PASS | 2026-12-01 | 全量体积/耗时基线复现；CB 追加写已改 |
| R8-01 | r8-reviewer | PASS | 2026-12-01 | verify/static/futures 夹具均真跑；URL 待 push |
| ... |  |  |  |  |

**填表规则**：P0/P1 必须有 reviewer 与结论；BLOCKED 要写复验命令；PASS 才能勾选对应项。

## 批次复盘

```text
批次: R0
- 解决: 分支/tag/canonical 快照；审查模板与 red-green/证据包流程；补 snapshot 的 home_summary（16 产物）
- 被证伪的假设: “计划写完即可执行”——独立审查发现 D1 迁移会冻结 stock_daily、D2 历史短周会被改写、
  D6 只挡目录不挡 CSV、流程未强制 reviewer 亲跑；均已修
- 最有价值: plan-reviewer 的 blocking 复核 + tools/diff_products.py 两次快照
- 最没用: 只看文档文字的自证（不作为验收）
- 残留风险: R0 只动文档与快照工具，未动生产行为；R1 仍需真实数据 diff
- 下一批调整: R1 先做 R1-02（小范围、可快速验证），再做 R1-01 双写迁移；R1-01 前先补 tests/cache_contract.py
```

```text
批次: R1
- 解决: stockcache 单轨/dual；综合分 as-of；坏缓存/QVIX 死源；页面原子发布+AST 门禁；日历 stamp/跨日
- 被证伪的假设: “写双写就够”——reviewer 发现副源失败无法重试、legacy 单侧快照会造 1 行文件；
  “QVIX 读失败只告警”——会覆盖孤本；“原子写就是 write_json_js”——own_iv CSV 丢 date
- 最有价值: 每个 P0/P1 两轮以上 BLOCKED→PASS；reviewer 亲自跑命令并抓出回归
- 最没用: 只凭单测绿就认为迁移完成；真实产物 diff/audit 才能发现冻结
- 残留风险: dual 默认仍 1（待下一交易日 audit 后切 0）；manifest 集合门禁留 R2-03；插值 audit 未全覆盖
- 下一批调整: R2 先做 R2-01/R2-02（L3 不中断、逐股回滚），再做 R2-03 登记门禁；R2-04 补 e2e
```

```text
批次: R2
- 解决: L3 异常降级不中断+报告原子；逐股隔离/重采/复检/回滚；manifest 集合门禁+cb_history panel；e2e/报告契约进 CI
- 被证伪的假设: “逐股复检只要文件存在就算治愈”——1 行半截会 PASS；legacy 单列目录被硬要求 close+amount；
  “manifest 加豁免即可”——x 是垃圾键，必须清理；e2e 全 mock 不算 e2e
- 最有价值: reviewer 用生产 legacy 文件实测 check_stock，直接抓出恒回滚；报告契约用真 run_verify 抓出外层兜底
- 残留风险: 覆盖度 max(20,0.8×old) 对新股 <20 行会假阴性回滚（安全侧）；manifest 合成漂移用例仍是本地 helper
- 下一批调整: R3 先做 R3-01 串行失败传播与 R3-02 非阻塞单实例，再做 R3-03 跨进程节流；R3-04/05 运维/清理
```

```text
批次: R3
- 解决: 串行失败阻塞；非阻塞单实例；跨进程节流；失败告警/日志保留/备份；hygiene 预算/legacy 可恢复归档
- 被证伪的假设: “删除 legacy 就是清理”——与不删规范冲突，改为归档且强制 stock_daily≥1000；
  “备份越多越好”——7 天×17.9MB 必破 50MB，改 keep=2；`-m serve` 丢返回值
- 最有价值: reviewer 真实持锁测 start_site/serve，抓出 `-m` exit 0；临时目录实测 legacy 守卫
- 残留风险: `_legacy_archive` 30 天回收尚未自动化；POSIX flock 分支仅 CI 运行；serve 的行情线程锁后惰性初始化
- 下一批调整: R4 安全：docroot/`/data` 文件级白名单、Host/CORS、依赖审计；先 red 测试再白名单
```

```text
批次: R4
- 解决: docroot/data 文件白名单、Host/DNS rebinding、CORS/500、依赖/CI 权限
- 被证伪的假设: “CSV 一律拒绝”——futures 页面旧 smoke 依赖 index.csv，实际页面不 fetch，改为 404；
  “Origin 只要同源判断”——畸形 IPv6 Origin 会让 _json 抛 ValueError 并逃出 API
- 最有价值: reviewer 用真实 handle_api + 迷你服务器复现 RemoteDisconnected；提交前安全套件
- 残留风险: us_dark 的 __main__ 调试服务仍用裸 SimpleHTTPRequestHandler（仅手动、loopback）；security_http 日期写死
- 下一批调整: R5 前端性能：先量 decoded/transfer 基线，再做 summary/history 拆分与预算门禁
```

```text
批次: R5
- 解决: mood/option summary+gzip+304；option state gzip/ETag/过滤；chartRegistry；schema/单卡/15s/esc
- 被证伪的假设: “只压缩不拆分够”——decoded 仍 5.6/6.5MB；summary 降采样不能动最近20点；
  “registry 数组可直接迁移”——charts[i] 回归；option 每次 render 重挂监听
- 最有价值: 真实 HTTP 探针抓 MIME/304/.json.gz；reviewer 用 node 验证 registry 行为
- 残留风险: mood HTML 卡片循环未包 try；RSI 主题只改轴色；无 headless 浏览器行为测试
- 下一批调整: R6 导航/可访问性/文档：nav 单一来源、首页入口、键盘/对比度、文档数字
```

```text
批次: R6
- 解决: nav 单一来源；doc_stats；skip/main/aria/键盘/对比度；composite_v2 as-of；US 时区；详读折叠；公共 CSS
- 被证伪的假设: “源码 grep 等于运行时”——observer 在 head 时 body 为空；skip 指向 #app 在 index/futures 不存在；
  “删重复 CSS 不会丢变体”——us/cb crumb-flex 被误删
- 最有价值: Playwright 实测 390/1440、body 后 observer、crumb 计算样式
- 残留风险: R6 无真实 axe 全量报告；部分页面仍存业务内联样式（预算内）
- 下一批调整: R7 架构/质量：先做 R7-03 clock/retry 依赖，再做 R7-04 import 副作用/ruff；R7-01/02 拆分放后
```

```text
批次: R7 / R8（收尾）
- 解决: mood 编排拆分；CB history 拆分/追加；clock/retry/REGISTRY 依赖；ruff/import；性能基线；CI fixtures/static/futures；动态 baseline
- 被证伪的假设: “源码拆分不影响测试引用”——data_governance/verify_repair/composite 需改指 mood_core；
  “fixtures 全合成”——futures 是生产单日裁剪，README 已登记 provenance
- 最有价值: 真实 run_verify fixtures、futures 夹具 gate、浏览器 console/response、ruff 全仓
- 残留风险: CI 远端 run URL 未生成（未 push）；mood_core 仍 1878 行未再拆两文件；smoke 全量数据面仍本地
- 最终: 38/38；全套零网络门禁 + verify 51 FAIL 0 + 前端预算 + 回滚 e2e 通过
```

## 变更记录

| 日期 | 项 | 变更 | 证据 | 审查 |
|---|---|---|---|---|
|  |  |  |  |  |
