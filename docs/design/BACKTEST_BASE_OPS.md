# W3 设计：回测底座运维（复权 / 退市 / 点时行业）

> 关联：[改进计划](../IMPROVEMENT_PLAN_2026Q4.md) · [数据布局](../DATA_LAYOUT.md)
> 状态：Phase 0/2 已实现（状态/索引/调度钩子/assert_fresh）；真实 18:10 档期待上线验证

## 1. 问题

2026-12-10 新增了三类回测底座：

| 资产 | 位置 | 构建 | 现状 |
|---|---|---|---|
| 后复权收盘 | `data/stock_daily_adj/` | `build_adj_close` | **手动**，无 probe/调度 |
| 退市股池 | `data/delisted/` | `build_delisted` | **手动**，无 probe/调度 |
| 点时行业 | `data/sw_industry_hist.json` | `build_sector_hist` | 由 `sector` 步 `ensure()` 顺带维护 |
| 行业成分 | `data/sw_industry_cons.json` | `build_sector_cons` | 同上 |

问题：

1. **底座会悄悄过期**。复权价、退市名单不更新，回测仍能跑，只是用了旧世界；
   没有任何状态告诉消费者“这是哪天的底座”。
2. **没有新鲜度契约**。消费者不知道“最多允许落后几天”，也没有统一拒绝入口。
3. **维护成本不可见**。`build_adj_close` 首次 30–60 分钟；失败/部分成功没有状态，
   只能看日志。
4. **不该进 daily DAG**。30–60 分钟的底座构建不能阻塞每日报告/复盘；但也不能
   永远手动。

## 2. 目标与非目标

### 目标

- 每个底座有 `as_of / n_files / coverage / stale_days / state`；
- `adj` 每日增量（只补缺失/坏文件），周六全量修复；`delisted` 周频；`sector_hist`
  月频或行业成分变更时；
- 维护任务**独立于 daily DAG**，不阻塞日报/复盘，失败不影响站点；
- 消费者有统一 `assert_fresh(kind, max_lag)`，stale 时拒绝或显式 override；
- 存储页与 ops 状态可见；失败进 W5 告警；
- 只增不减：旧文件不删，坏文件隔离。

### 非目标

- 不把底座并入 `stock_daily` 看板共享层（保持物理隔离）；
- 不在盘中更新；
- 不为底座单独做一套采集/节流（复用 `core` 与现有 builder）。

## 3. 资产与新鲜度契约

| key | 产物 | 更新频率 | 允许滞后（交易日） | 失败策略 |
|---|---|---|---|---|
| `stock_daily_adj` | `stock_daily_adj/*.csv` + `_index.json` | 每日 18:10 增量；周六全量 repair | 3 | 保留旧文件；部分成功标 `partial` |
| `delisted` | `delisted/list.json` + `quality.json` + 逐股 | 周六 10:10 | 45 | 保留旧池；源失败不隔离 |
| `sw_industry_hist` | `sw_industry_hist.json` | 月频/成分变更 | 45 | 保留旧映射 |
| `sw_industry_cons` | `sw_industry_cons.json` | 月频/成分变更 | 45 | 保留旧映射 |

> `adj` 的“3 个交易日”是消费者默认值；研究/回测可显式放宽，但必须记录
> `allow_stale_days` 与原因。

## 4. 状态模型

`data/base_assets_status.json`（派生产物，可重建）：

```json
{
  "_schema": 1,
  "generated_at": "2026-12-10T18:20:00+08:00",
  "assets": {
    "stock_daily_adj": {
      "as_of": "2026-12-09",
      "n_files": 5200,
      "expected": 5225,
      "coverage": 0.995,
      "last_run": "2026-12-10T18:10:00+08:00",
      "stale_days": 1,
      "state": "ok",
      "partial": false,
      "note": "22 只跳空/3 只负价已隔离"
    },
    "delisted": {
      "as_of": "2026-12-06",
      "n_codes": 351,
      "last_run": "2026-12-06T10:12:00+08:00",
      "stale_days": 3,
      "state": "ok"
    },
    "sw_industry_hist": {"as_of": "2026-11-30", "n_codes": 5944, "stale_days": 9, "state": "ok"}
  }
}
```

状态取值：`ok | stale | partial | error`。

- `stale`：`stale_days > max_lag`；
- `partial`：本次只补了部分（源限流/超时），`as_of` 可能未推进；
- `error`：构建失败且无可用旧产物（极少）。

### 4.1 索引文件

`build_adj_close` / `build_delisted` 每次结束后写：

- `data/stock_daily_adj/_index.json`：
  `{n_files, expected, last_date, min_date, coverage, generated_at, quarantined}`
- `data/delisted/index.json`：
  `{n_codes, last_date, generated_at, n_bad, n_gap_flagged}`

索引是状态机的唯一输入，避免扫描 5000+ 文件算 as_of。

读侧保护（2026-12-16）：索引自报超期（as_of 越过容忍界）且目录内任一 CSV 新于索引 `generated_at` 时，索引判为不可信，全量扫描重建；容忍界内、或超期但文件自上次扫描未变时照旧复用（scandir 只读 mtime，零内容读取）。防止文件推进后索引滞后、stale 告警永不自愈。

## 5. 维护任务

新增 `workbench/entry/base_assets.py`（**不是 DAG 步**）：

```text
python -m workbench.entry.base_assets --due        # 到期才跑（调度器调用）
python -m workbench.entry.base_assets --asset adj  # 单项
python -m workbench.entry.base_assets --full       # 全量 repair（周六）
python -m workbench.entry.base_assets --dry-run
```

### 5.1 调度

在 `start_site` 的调度线程里，每小时增量之后调用 `base_assets.run_due()`：

- 每日 18:10 后：`adj --incremental`（只补缓存陈旧/缺失/坏文件；全命中时 <2 分钟）；
- 周六 10:10：`delisted` + `adj --full --repair`；
- 每月第一个周六：`sector_hist/cons`（或 `sector` 步检测到成分变更时）。

`run_due()` 用独立锁 `data/_base_assets.lock`，不与 DAG 抢 `_run.lock`；
超时 5400 秒/项；失败只写状态与告警，不退出站点。

### 5.2 增量语义

`build_adj_close` 已有：

- `_fresh_cutoff = TODAY - 1`；缓存末日 >= 截止日 → 跳过；
- `quality_reason`：空/负价/>50% 跳空 → 隔离重抓；
- `repair_cache()`：扫描旧缓存隔离坏文件。

新增：

- `--incremental`：只对 `_index.json` 中“缺失/坏/滞后 >1 天”的代码抓；
- `--full --repair`：全量扫描 + 修复；
- `--max-workers` 保持现有进程池与共享节流；
- 结束写 `_index.json` 与状态。

### 5.3 退市池

`build_delisted` 周频：

- 名单变化（新增退市）→ 补新代码；
- 已有代码只补尾部（`hfq` 到最近交易日）；
- 负价隔离到 `delisted_bad/`；跳空写入 `quality.json`；
- `index.json` 记录 `n_codes/last_date/n_bad`。

## 6. 消费者契约

新增 `workbench/backtest/base.py`（回测侧统一入口）：

```python
def load_adj(code: str, *, allow_stale_days: int | None = None) -> pd.DataFrame:
    assert_fresh("stock_daily_adj", allow_stale_days)
    ...

def assert_fresh(key: str, allow_stale_days: int | None = None) -> dict:
    st = read_status()[key]
    limit = allow_stale_days if allow_stale_days is not None else MAX_LAG[key]
    if st["state"] == "error":
        raise StaleBaseError(f"{key} 不可用：{st}")
    if st["stale_days"] > limit:
        raise StaleBaseError(
            f"{key} 已落后 {st['stale_days']} 天（允许 {limit}）；"
            "先跑 base_assets 或显式 allow_stale_days=...")
    return st
```

- 回测脚本必须在入口调用一次 `assert_fresh("stock_daily_adj")`；
- 研究脚本若用复权价，同样；
- 允许显式放宽，但输出必须带 `base_assets` 状态与 `allow_stale_days`。

## 7. 失败与安全

| 场景 | 行为 |
|---|---|
| 单只抓取失败 | 保留旧文件；`partial=true`；重试下一轮 |
| 源限流/超时 | 停止本轮，写 `partial`，不删任何文件 |
| 坏文件 | 隔离到 `stock_daily_adj_bad/` / `delisted_bad/`，不删除 |
| 索引损坏 | 全量扫描重建索引，状态标 `rebuild` |
| 索引自报超期且文件已推进 | 全量扫描重建索引，更新 `generated_at` |
| 磁盘满 | 中止，保留旧索引/旧文件 |
| 误删 | 不在代码中出现 unlink 清除；只有隔离 rename |

## 8. 存储与文档

- `DATA_LAYOUT` 增加 `base_assets_status.json`、`_index.json`；
- 存储分级：`stock_daily_adj`/`delisted` B（重建昂贵）；隔离区 C（禁删）；
- 存储页展示 `state/stale_days`；
- `FEATURES`/`OPERATIONS` 写明“看板不消费、回测显式加载”。

## 9. 测试（`tests/base_assets.py`）

1. `_index.json` 生成/读取；缺索引时全量扫描重建；
2. `stale_days` 计算（as_of 与时钟注入）；
3. `state` 枚举：ok/stale/partial/error；
4. `assert_fresh`：ok 通过；stale 拒绝；显式放宽通过；error 拒绝；
5. `run_due`：未到期不跑；到期跑；锁冲突返回 busy；
6. 失败注入：单只异常不删除旧文件、状态 partial；
7. 隔离：坏文件 rename 到 bad，不删除；
8. `--dry-run` 不写任何文件；
9. 调度时点：18:10/周六 10:10/月首；
10. 存储页/ops_status 读取状态。

## 10. 验收

```bash
python -m tests.base_assets
python -m workbench.entry.base_assets --dry-run
python -m workbench.entry.base_assets --asset adj
# 伪造 stale 状态后：
python -c "from workbench.backtest.base import assert_fresh; assert_fresh('stock_daily_adj')"  # 必须拒绝
```

通过标准：状态可读、到期自动跑、stale 消费者拒绝、旧文件零删除、日报构建时间
不受影响（底座不在 DAG）。

## 11. 迁移与风险

- 首次上线：先只生成 `_index.json` + 状态（Phase 0），不接调度；确认后再开
  `run_due`。
- 风险：`adj` 增量仍可能因 5000+ 文件 IO 超过 2 分钟；用 `_index.json` 只扫
  缺失列表，实测超时则退回周频。
- 风险：Tencent hfq 限流；沿用 `core.throttle/retry`，失败保留旧值。
- 回滚：删除调度调用即可回到手动；索引/状态文件可删重建。
