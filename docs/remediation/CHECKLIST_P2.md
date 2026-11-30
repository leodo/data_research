# P2 整改执行清单（2026-11-30 基线）

> 配套：[../REMEDIATION_PLAN_P2.md](../REMEDIATION_PLAN_P2.md)、[../REMEDIATION_DESIGN_P2.md](../REMEDIATION_DESIGN_P2.md)、[../REMEDIATION_PROCESS_P2.md](../REMEDIATION_PROCESS_P2.md)。
> 状态：☐ 未开始 / ◐ 进行中 / ☑ 完成 / ⊘ 取消（必须写理由）。
> 规则：一项一个提交；完成前必须过目标测试 + 全套门禁 + 独立审查；证据写命令、退出码、hash/diff、截图路径。
> 中断恢复：先读本文件“当前批次”和未勾选项，再跑 `tests.governance_gate` + `verify --no-network` 确认基线。

## 总进度

| 批次 | 项数 | 完成 | 出口条件 | 状态 |
|---|---:|---:|---|---|
| R0 基线与护栏 | 2 | 1 | 基线快照/标签/分支/审查模板可用 | ◐ |
| R1 数据一致性 | 5 | 0 | 单轨缓存、单一 as-of、原子发布、死源保护 | ☐ |
| R2 verify/repair | 4 | 0 | L3 不中断、逐股可回滚、manifest 全登记 | ☐ |
| R3 DAG/运维 | 5 | 0 | 串行失败阻塞、单实例、跨进程节流、告警 | ☐ |
| R4 安全 | 3 | 0 | docroot 白名单、CORS 收敛、依赖审计 | ☐ |
| R5 前端性能 | 4 | 0 | mood/option ≤3MB、state ≤300KB | ☐ |
| R6 导航/A11y/文档 | 5 | 0 | 导航单源、AA 关键项、数字可生成 | ☐ |
| R7 架构/性能 | 6 | 0 | 模块拆分、语义收敛、产物一致 | ☐ |
| R8 测试/CI/发布 | 4 | 0 | CI 关键门禁、浏览器冒烟、发布模板 | ☐ |
| **合计** | **38** | **0** | | |

**当前批次**：R0（未开始）  
**当前 WIP**：无  
**最后更新**：2026-11-30

---

## R0 基线与护栏（2）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☑ | R0-01 | P0前置 | 建 `remediation/2026-12-p2` 分支、`p2-baseline-2026-11-30` tag、canonical 快照 | 两次 snapshot 除时间外一致；tag 指向 a058f1e | D0 | ☑ |
| ◐ | R0-02 | P1 | 审查模板/证据包/回滚清单落地；无设计不开工 | CHECKLIST/PROCESS 可执行；reviewer 模板可用 | D0/D11 | ◐ |

**R0 证据区**

```text
R0-01:
  branch: git branch --show-current → remediation/2026-12-p2
  tag:    git cat-file -p p2-baseline-2026-11-30 → object a058f1e
          git show-ref --tags p2-baseline-2026-11-30 → 2dd4880...
  snapshot:
    python tools/snapshot_products.py --out data/_snapshots/P2_BASE       → exit 0, products=15 series=57
    python tools/snapshot_products.py --out data/_snapshots/P2_BASE_check → exit 0
    python tools/diff_products.py P2_BASE P2_BASE_check                   → exit 0, DIFF OK
  gates:
    22 个零网络测试 + products_check --fixtures + check_web + verify --no-network → 全 PASS，50 序列 FAIL 0
R0-02:
  审查模板: docs/REMEDIATION_PROCESS_P2.md §5
  首个 reviewer: plan-reviewer（进行中，PASS 后勾选）
```

---

## R1 数据一致性（5）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☐ | R1-01 | **P0** | 四个读者改 `stockcache.read`；默认先 legacy，等价后切 stock_daily；AST 门禁 | 四产物 legacy/stock_daily hash 一致；下次增量不冻结 | D1 | ☐ |
| ☐ | R1-02 | **P0** | 综合分 `weekly_view` 真实末日 + partial；daily 用当日值；禁未来日期；失败不落半成品 | `max(history.date)<=data_date`；mood=daily=36.04；失败不发布 | D2 | ☐ |
| ☐ | R1-03 | P1 | QVIX/`merge_series` 读失败不写；原子替换；死源不隔离 | 故障注入旧文件完整；坏缓存不被覆盖 | D3 | ☐ |
| ☐ | R1-04 | P1 | mood/cb/fear_greed/confirm/futures history/option audit/daily archive 改原子发布；序列化一次 | 注入 replace 失败旧版本可服务 | D3 | ☐ |
| ☐ | R1-05 | P2 | `trade_dates` 走 throttle+stamp；`_CAL_CACHE` 原子；插值落 audit；option_chain depends=mood；去 import-time TODAY | audit 文件存在；DAG 依赖检查；跨日测试 | D3/D5 | ☐ |

**R1 证据区**

```text
R1-01:
  repro:  <command> → 读者最后日期 11-30 / 写者 12-01（示例）
  verify: <target test> → exit 0
  equiv:  legacy vs stock_daily canonical hash → 0 diff
  rollback: STOCK_CACHE_SOURCE=legacy → <result>
R1-02:
  repro:  jq '.composite.history[-1]' data/mood_data.json → 2026-12-04
  verify: python -m tests.composite_contract → exit 0
  page:   mood 36.04 == daily 36.04；x 轴末日 <= data_date
R1-03/04:
  fault injection: <command> → old file sha256 unchanged
R1-05:
  audit: <file> exists; <DAG assert>; <cross-midnight test>
```

---

## R2 verify/repair（4）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☐ | R2-01 | P1 | L3 `fn()`/`_l3_daily` 包 try；报告原子写 | mock 抛错仍出完整报告；不中断其他序列 | D4 | ☐ |
| ☐ | R2-02 | P1 | 逐股隔离→重采→逐只复检；失败回原位；`--deep` 透传；dry-run 文案；隔离名防同秒碰撞 | 隔离→失败→文件恢复；退出码非 0 | D4 | ☐ |
| ☐ | R2-03 | P1 | manifest⊆REGISTRY；6 键注册/豁免；`cb_history` 加 L1 | 集合门禁 0 差异；cb_history 可校验 | D4 | ☐ |
| ☐ | R2-04 | P1 | verify/repair E2E：临时 `WORKBENCH_DATA`，L1/L2/L3/隔离/回滚/deep | 新增测试进 CI；不污染生产 data | D4/D9 | ☐ |

**R2 证据区**

```text
R2-01: <fault injection test> → exit 0; report has WARN, not traceback
R2-02: <quarantine/replay test> → file restored; exit code
R2-03: python -c "manifest keys - registry" → empty
R2-04: WORKBENCH_DATA=<tmp> python -m tests.verify_repair_e2e → exit 0
```

---

## R3 DAG/运维（5）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☐ | R3-01 | P1 | 串行模式维护 failed 集合并跳过下游；补测试 | `slow+dep` 在 workers=1/2 都 blocked | D5 | ☐ |
| ☐ | R3-02 | P1 | 启动先取 `_run.lock`；去 import 期 `os.chdir`；用 `paths.DATA`；`step_state/last_update` 原子写 | 双开第二个退出 2；`WORKBENCH_DATA` 生效；状态文件不截断 | D5 | ☐ |
| ☐ | R3-03 | P1 | 跨进程节流：锁文件+时间戳；`--workers>1` 受控/默认 1 | 两进程 10 请求 span≥19×0.35s | D5 | ☐ |
| ☐ | R3-04 | P2 | 日志保留/切分、`_alerts.log`、小产物备份、优雅停止、serve/start 对齐（option API）、子进程输出、健康检查 | 失败有告警；日志不无限增长；serve/start 行为一致 | D5 | ☐ |
| ☐ | R3-05 | P2 | legacy 30 天清理策略；stray `.log/.err/.png/.bak` 预算；`_snapshots/us_dark/own_iv` 预算；data_stats 分类 | hygiene 门禁扩展；体积报告可读 | D5 | ☐ |

**R3 证据区**

```text
R3-01: <runner test workers=1/2> → blocked
R3-02: <two launches> → second exit 2; WORKBENCH_DATA path used
R3-03: <two-process throttle test> → span
R3-04: <alert/log/backup drill>
R3-05: <hygiene/data_stats output>
```

---

## R4 安全（3）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☐ | R4-01 | P1 | docroot 白名单 `/web,/data,/vendor,/reports`；禁 `.git/.workbuddy/workbench/tests/archive`、点文件、目录列表；Host 校验 | 6 个穿越/点文件/Host 用例 404/403 | D6 | ☐ |
| ☐ | R4-02 | P2 | CORS 同源白名单；500 不回异常文本；`hours` 边界/缓存键限制 | 跨源被拒；异常无堆栈 | D6 | ☐ |
| ☐ | R4-03 | P2 | requests≥2.32.4；requirements 加 hash（可选）；ruff 锁定；Actions 固定 SHA/`permissions`；可选 pip-audit | 版本/权限检查通过；审计报告可看 | D6/D9 | ☐ |

**R4 证据区**

```text
R4-01: GET /.git/config → 404; /data/ → 404; /../ → 404; Host evil → 403
R4-02: Origin cross-site → no ACAO; 500 → generic message
R4-03: pip show requests; ruff pin; workflow permissions
```

---

## R5 前端性能（4）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☐ | R5-01 | P1 | mood/option 拆 summary + 按需 history/chain；gzip/br；预算测试 | mood/option 首屏 ≤3MB；预算 CI 失败可复现 | D7 | ☐ |
| ☐ | R5-02 | P1 | `/api/option/state` 过滤/增量/ETag；≤300KB | 单次 ≤300KB；轮询不重绘 | D7 | ☐ |
| ☐ | R5-03 | P2 | 统一 chartRegistry；RSI dispose/resize/主题；option resize 单次；轮询 setOption | 主题切换不花；无重复监听/实例 | D7 | ☐ |
| ☐ | R5-04 | P2 | `schema_version` + assertShape + 15s AbortSignal + 每卡错误边界；`indicators` 等 innerHTML 的 esc 覆盖 | 缺字段只坏一张卡；超时不永久 loading；无未转义插值 | D7 | ☐ |

**R5 证据区**

```text
R5-01: Playwright transferSize mood/option → <MB; screenshot
R5-02: /api/option/state size → KB
R5-03: theme toggle screenshots; chart instance count
R5-04: corrupt payload test → one card error, rest render
```

---

## R6 导航/可访问性/文档（5）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☐ | R6-01 | P1 | 导航单一来源；首页补 option；futures/cb 顺序统一；移动端当前项滚入 | 9 页顺序一致；390px 当前项可见 | D7 | ☐ |
| ☐ | R6-02 | P2 | `main`/skip link、图表 aria/摘要、表头键盘排序、modal dialog/focus、浅色对比 ≥4.5、窄屏表格滚动提示 | axe/人工清单通过；对比度达标 | D7 | ☐ |
| ☐ | R6-03 | P2 | 公共 layout/nav 单份；内联样式预算；`app.css` 注释修正 | 9 页公共样式只有一份；无重复 | D7 | ☐ |
| ☐ | R6-04 | P1 | 文档单一事实源：Python 3.12、9 页、28 步、50 序列、1.57GB；README 拆分；旧命令/构建戳 | 数字由 `tools/doc_stats.py` 生成；CI 校验 | D9 | ☐ |
| ☐ | R6-05 | P2 | `composite_v2` 11-20 标 as-of/或移除；US 标时区；日报告标题与内容一致；mood 详读默认折叠/页间互链 | 页面无未标日期的旧值；时区明确；首屏不过密 | D7 | ☐ |

**R6 证据区**

```text
R6-01: 9-page nav diff; 390 screenshot
R6-02: contrast values; keyboard/aria checklist
R6-03: css line/size diff; no duplicate selectors
R6-04: tools/doc_stats.py output; README diff
R6-05: composite_v2 as-of; US timezone label
```

---

## R7 架构/代码质量/性能（6）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☐ | R7-01 | P2 | `build_mood` 拆 sources/panels/orchestrate；注册表不变 | 产物除 generated_at 逐字节一致 | D8 | ☐ |
| ☐ | R7-02 | P2 | `build_cb` 拆分；48MB history 追加写/原子替换 | 不再全表重写；产物一致 | D8 | ☐ |
| ☐ | R7-03 | P2 | 15:30 收敛 clock；重试收敛 core；option_core 加重试；去 entry↔verify 反向依赖 | 全仓只 1 份收盘语义；verify/repair 不 import entry | D8 | ☐ |
| ☐ | R7-04 | P2 | 直接写盘/print/类型/ruff 范围；`force_refresh` 去 sys.argv；去 import side effects | ruff 扩展通过；无 import 副作用 | D8 | ☐ |
| ☐ | R7-05 | P2 | 性能/体积热点：pct_rank、futures 快照、mood 序列化两次、cb 全表、option_chain/us_dark/own_iv 体积；先测后改 | 基线/after 对比；口径不变；体积报告 | D8 | ☐ |
| ☐ | R7-06 | P2 | k-chart 路径改环境变量；CFFEX zip 校验/原子写 | 无硬编码外仓；坏 zip 不落缓存 | D8 | ☐ |

**R7 证据区**

```text
R7-01/02: canonical diff before/after → 0 (除 generated_at)
R7-03: rg '15:30' workbench → 1 source; retry tests
R7-04: ruff config/output; import side-effect test
R7-05: timing before/after; data diff
R7-06: env var test; bad zip test
```

---

## R8 测试/CI/发布（4）

| 状态 | ID | 级别 | 动作 | 验收 | 设计 | 审查 |
|---|---|---|---|---|---|---|
| ☐ | R8-01 | P1 | CI 补 `verify --no-network`（fixtures）、smoke、futures gate；pip cache；ruff 锁定；permissions；超时/跳过语义 | CI 与本地关键门禁一致；远端绿 | D9 | ☐ |
| ☐ | R8-02 | P2 | 浏览器冒烟：6 页 + 390px + 控制台/预算；可选 job | 手动/定时可跑；截图产物 | D9 | ☐ |
| ☐ | R8-03 | P2 | 去全局 monkeypatch；plan_shadow 动态 commit；tautology 清理；覆盖率 | 测试隔离；无硬编码旧提交 | D9 | ☐ |
| ☐ | R8-04 | P2 | CHANGELOG/版本/tag、PR 模板、分支清理、CODEOWNERS（可选） | 每批有 tag/记录；落后分支归档 | D9 | ☐ |

**R8 证据区**

```text
R8-01: CI run URL + jobs; local equivalent commands
R8-02: Playwright report/screenshots
R8-03: test isolation run order; plan_shadow skip/pass
R8-04: tag list; PR template; branch prune report
```

---

## 审查记录

| 项 | Reviewer | 结论 | 日期 | 阻塞项/备注 |
|---|---|---|---|---|
| R0-01 |  |  |  |  |
| R0-02 |  |  |  |  |
| R1-01 |  |  |  |  |
| R1-02 |  |  |  |  |
| ... |  |  |  |  |

**填表规则**：P0/P1 必须有 reviewer 与结论；BLOCKED 要写复验命令；PASS 才能勾选对应项。

## 批次复盘

```text
批次: R0
- 解决:
- 被证伪的假设:
- 最有价值/最没用的测试:
- 残留风险:
- 下一批调整:
```

```text
批次: R1
...
```

## 变更记录

| 日期 | 项 | 变更 | 证据 | 审查 |
|---|---|---|---|---|
|  |  |  |  |  |
