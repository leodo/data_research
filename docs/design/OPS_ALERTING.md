# W5 设计：运维可观测、告警与守护

> 关联：[改进计划](../IMPROVEMENT_PLAN_2026Q4.md) · [运维手册](../OPERATIONS.md)
> 状态：Phase 0/2 已实现（ops_status/API/webhook/watchdog/模块加固）；真实拉起与 Windows 杀树待人工验证

## 1. 问题

当前运维可见性只有三样：控制台日志、`data/step_state.json`、`bootstrap_status.json`。
它们回答“刚才这步成没成”，但不回答：

1. **连续失败**：某步今天失败 2 次后不再重试，没人知道；第二天仍失败也没人知道。
2. **整轮失败**：12 个上游任一失败，复盘被跳过；只有控制台一行 `[跳过]`。
3. **数据过期**：产物在、日期旧，页面照常显示；readiness 只看文件存在。
4. **研究刷新失败**：`run_if_due` 捕获异常只写日志；周频刷新可能静默停摆。
5. **进程死了**：`start_site` 是长驻单进程；崩溃后没有 watchdog 拉起。
6. **模块构建**：`module_build` 用 `capture_output=True` 把 30–60 分钟日志放内存；
   超时只杀直接子进程，Windows 下可能留下进程树。
7. **改路由要重启**：`PAGE_MAP` 是启动时读的；不重启就 404，今晚已实测。

## 2. 目标与非目标

### 目标

- 一个机器可读的 `ops_status.json`：最近一轮、每步、告警；
- 一套**纯函数**告警规则，known-answer 可测；
- 告警落在文件 + `/api/ops/status` + 可选 webhook，不依赖外部服务；
- `tools/watchdog.py`：`start_site` 退出自动拉起，带退避与熔断；
- 模块构建日志落文件、超时杀进程树、状态可查；
- `/api/health` 暴露 pages 签名；前端/脚本能判断“服务是否需重启”。

### 非目标

- 不引入 Prometheus/Grafana/Sentry；
- 不做远程监控/多机；
- 不自动修改数据或跳步；
- 不发短信/电话；webhook 是可选增强。

## 3. 运行状态模型

`data/ops_status.json`（派生产物，可重建）：

```json
{
  "_schema": 1,
  "generated_at": "2026-12-10T23:30:00+08:00",
  "last_run": {
    "started": "2026-12-10T23:10:02+08:00",
    "finished": "2026-12-10T23:28:41+08:00",
    "ok": false,
    "n_plan": 6,
    "n_ok": 5,
    "n_failed": 1,
    "failed": ["futures"]
  },
  "steps": {
    "mood": {"last_ok": "2026-12-10T23:12:00+08:00",
             "last_fail": "2026-12-09T17:20:00+08:00",
             "consecutive_failures": 0,
             "attempts_today": 1}
  },
  "assets": {
    "stock_daily_adj": {"state": "ok", "stale_days": 1},
    "delisted": {"state": "ok", "stale_days": 3}
  },
  "alerts": [
    {"id": "step:futures:fail2", "severity": "critical",
     "since": "2026-12-10T23:28:00+08:00",
     "title": "期指持仓连续 2 轮失败",
     "detail": "最新错误：HTTP 503；下游 review 被阻塞",
     "ack": false}
  ]
}
```

生成器 `workbench/ops/status.py`（**纯函数**）：

```python
def build_status(*, step_state, run_records, bootstrap, verify_report,
                 base_assets, now) -> dict:
    ...
```

- 输入全部来自已有文件，不新增采集；
- 不写业务数据；只写 `ops_status.json`；
- 缺失输入按“未知”处理，不 crash。

## 4. 告警规则

`workbench/ops/rules.py`，每条规则是纯函数：

```python
@dataclass(frozen=True)
class Alert:
    id: str
    severity: str   # info | warn | critical
    title: str
    detail: str
    since: str

def evaluate(ctx) -> list[Alert]: ...
```

| id | 条件 | severity | 说明 |
|---|---|---|---|
| `run:failed` | 最近一轮 `ok=false` | critical | 整轮失败 |
| `step:<key>:fail2` | 连续 2 轮 `ok=false` | critical | 自动重试已耗尽 |
| `step:<key>:stale` | 最近成功早于 `max_lag+1` 天 | warn | 数据过期 |
| `verify:fail` | `_verify_report.n_fail > 0` | critical | 结构/值校验失败 |
| `research:refresh` | 周频刷新 `error` 或超过 2 周未跑 | warn | 研究停止更新 |
| `base:<key>:stale` | 底座 `state=stale` | warn | 复权/退市/行业旧 |
| `module:<id>:error` | 模块构建 error 或 running >30min | warn | 模块不可用 |
| `storage:high` | 总占用 > 90% 磁盘或 U 类 > 50% | warn | 存储治理 |
| `server:restart` | `PAGE_MAP` 签名与页面文件不一致 | warn | 路由需重启 |

去重与抑制：

- `id` 稳定（不含时间）；
- 同一 `id` 持续存在只保留一条，更新 `since/detail`；
- `critical` 不抑制；`warn` 6 小时内不重复通知；
- 告警消除后从 `alerts` 移除（历史在 `alerts.jsonl`）。

## 5. 通知通道

1. **文件**：`data/ops_status.json` + `data/alerts.jsonl`（append-only）；
2. **HTTP**：`GET /api/ops/status` 返回 `ops_status.json`（只读、localhost）；
3. **页面**：首页/数据体检页顶部横幅（仅 critical/warn），可点开详情；
4. **webhook（可选）**：环境变量 `WORKBENCH_ALERT_WEBHOOK`，POST JSON；
   - 3 秒超时、失败只记录，不重试风暴；
   - 不写任何密钥到仓库；
   - 默认关闭，文档给 curl 示例。

## 6. Watchdog

`tools/watchdog.py`：

```text
python tools/watchdog.py            # 前台守护
python tools/watchdog.py --once     # 只检查/拉起一次
python tools/watchdog.py --dry-run  # 只打印
```

行为：

- 用 `_run.lock` 判断是否已有实例；有则等待/退出；
- 启动 `python start_site.py`，等待退出；
- 非 0 退出：指数退避 10s/30s/60s…，最多 5 次/小时；超过熔断并写 critical；
- 正常退出（0）：不重启；
- 日志 `data/_runs/watchdog.log`；
- Windows 任务计划程序 XML 与 Linux systemd unit 示例放 `docs/OPERATIONS.md`。

> 不在代码里“后台 fork 自己”；用系统级守护或前台 watchdog，避免双实例。

## 7. 模块构建加固

`workbench/services/module_build.py` 改动：

1. **日志落文件**：`data/_runs/module_<id>.log`，不再 `capture_output=True`；
2. **进程组**：`subprocess.Popen(..., start_new_session=True)`（POSIX）/
   `CREATE_NEW_PROCESS_GROUP`（Windows）；
3. **超时杀树**：复用 `workbench.entry.runner._kill_tree`；
4. **心跳**：子进程每 30 秒写 `module_build_status.json` 的 `updated_at`；
   父进程 30 分钟无心跳判 stale；
5. **状态字段**：`progress/message/pid/log/started_at`；
6. **错误文本**：仍不返回异常文本；日志文件本地可查。

## 8. 健康检查与重启检测

`GET /api/health`：

```json
{"ok": true, "git_sha": "029432c", "started_at": "...",
 "pages_sig": "13:8f2a...", "app_sig": "…"}
```

- `pages_sig` = `sha256(sorted(PAGE_MAP) + sorted(web/*.html 的 mtime/size))`；
- 页面/脚本可对比 `data/pages_sig`（构建时写）与 live `pages_sig`；
- 不一致时 `refresh.html`/首页提示「服务需重启」；
- `tools/check_routes.py` 静态检查 `PAGE_MAP` 覆盖所有 `web/*.html`，CI 可跑。

## 9. 测试（`tests/ops_status.py` + `tests/watchdog.py`）

1. `build_status`：空输入、正常、单步失败、整轮失败；
2. 规则 known-answer：每个 `id` 触发/不触发各一例；
3. 去重：同 id 两次只一条；消除后移除；
4. 抑制：warn 6 小时内不重复；critical 不抑制；
5. `/api/ops/status` 只读、404/405 正确；
6. webhook：无环境变量不调用；有则超时 3s 不阻塞；
7. watchdog dry-run 不启动；`--once` 无实例时调用；有实例时跳过；
8. 模块构建：超时杀树（Windows skip）、日志文件存在、状态 heartbeat；
9. `check_routes`：PAGE_MAP 缺页 → 红；多余页 → 红；
10. `ops_status.json` schema 稳定（字段只增不改）。

## 10. 验收

```bash
python -m tests.ops_status
python -m tests.watchdog
python -m tests.check_routes
python tools/watchdog.py --dry-run
# 故障注入：把 step_state 某步改成连续失败，跑 build_status，必须出现 critical
```

通过标准：连续失败/整轮失败/verify FAIL/底座 stale 在一个周期内可见；
watchdog 被杀进程后 60 秒内拉起；模块构建不再内存爆/残留进程。

## 11. 分阶段与风险

- Phase 0：只读 `ops_status` + 规则 dry-run，不改调度；
- Phase 1：文件/HTTP/页面告警；webhook 可选；
- Phase 2：watchdog + 模块加固 + health/restart。
- 风险：告警噪声 → 稳定 id + 抑制；webhook 泄密 → 只从环境变量读、日志脱敏；
- 风险：watchdog 双实例 → 复用 `_run.lock`；熔断防重启风暴；
- 回滚：删除调度调用/停 watchdog 即回到手动；告警文件可删重建。
