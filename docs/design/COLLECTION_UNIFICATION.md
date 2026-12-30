# 采集统一化设计与实施计划

> 状态：已完成（2026-12-18 起，2026-12-30 四阶段全部落地并通过 §5 验收）。上位规范：[DATA_REPAIR_SPEC.md](../DATA_REPAIR_SPEC.md) §0/§1/§7 与根目录 [AGENTS.md](../../AGENTS.md)。
> 本文回答：编排层已优雅、builder 层不统一的问题，分几步收敛到「一个原语、一道门禁、一套形态」。

## 1. 现状基线（可证伪）

| 面 | 现状 | 证据 |
|---|---|---|
| 步数 | 38 步、7 个 group | `python -c "from workbench.entry.start_site import STEPS; print(len(STEPS))"` → 38 |
| 编排 | scheduler → `build_plan` → `runner`（子进程）→ builder → `core` | `workbench/entry/{scheduler,plan,runner,start_site}.py` |
| 统一原语覆盖 | `get_or_fetch` 仅 3 文件：`mood_core`（7）、`build_cn_stress`（3）、`build_industry_pe`（2） | 全仓 grep |
| B 类整抓 | `build_pb` / `build_money_supply` / `build_fund_position` / `build_margin` 各自复制「末日倒退守卫」+ 直接 `df.to_csv` | 四文件 `main()` |
| 日期快照 | 18 个 pipeline 文件用 import 期 `TODAY`/`TODAY_TAG`（`mood_core` 19 处） | 全仓 grep |
| 脚本形态 | `build_factor_matrix`、`audit_efficacy` 无 `main()`/`__main__`，顶层执行 | AST 检查 |
| 单体 | `mood_core.py` 2480 行：fetch（65–486）+ calc 面板（494–2033）+ build（2034–末） | AST 函数清单 |
| 门禁 | `tests/governance_gate.py` 11 节全过；R5 只查「有 throttle 或 sleep」 | `python -m tests.governance_gate` exit 0 |
| 文档 | 规范 §1 写「DAG 29 步」，与 38 步脱节 | `docs/DATA_REPAIR_SPEC.md:16` |

## 2. 设计原则

1. **编排不动，builder 收敛。** DAG / plan / runner / scheduler 的判定逻辑已验证，不重构；改动集中在采集原语与写盘纪律。
2. **一个原语管一类写盘。** 单列序列走 `get_or_fetch`+`merge_series`；多列整表走新增 `guarded_write_frame`；逐股目录走 `stockcache`；逐日目录走既有 `day_cache` 约定。禁止第四种自写合并。
3. **门禁卡住原则。** 能用静态扫描断言的（用没用原语、走没走原子写、是否 `main()` 形态），全部进 `governance_gate`，不靠自觉。
4. **只增不减是硬约束。** 任何写盘路径：源回退（末日倒退）保留旧缓存；中间缺日只增不减；同日新值覆盖；旧缓存不可读时拒绝覆盖（`CacheCorrupt` 语义）。
5. **日期在调用时取。** 新代码只用 `today_tag()`/`today()`；import 期 `TODAY`/`TODAY_TAG` 保留为兼容常量并标注弃用。
6. **不碰他人 WIP。** 本轮只改授权范围内的文件；`data/` 不入库。

## 3. 目标架构

```
scheduler（时点 + done 落盘）
  → build_plan（探针 / lag / 硬缺口 / 上游级联）
    → runner（depends 分层，环告警；子进程隔离；probe 前后校验）
      → builder
          ├─ 单列序列：core.get_or_fetch(expected, retry_hours)   [日期门]
          ├─ 多列整表：core.guarded_write_frame（覆盖守卫 + 只增不减 + 原子写）
          ├─ 逐股：stockcache（四列统一）
          └─ 逐日目录：day_cache 模板 + stamp
      → core：throttle / retry / atomic_write_text / stamp_collected
门禁：governance_gate（R5 升级 + 原子写断言 + main 形态断言）
```

## 4. 分步计划

### 阶段 1 — core 原语 + B 类迁移（地基）
- `workbench/core.py` 新增 `guarded_write_frame(path, df, *, label)`：
  - `df` 空 → 不写、返回 `None`；
  - 旧文件存在且新末日 < 旧末日 → 日志 + 返回 `None`（保留旧缓存，行为与旧守卫一致）；
  - 否则与旧表按日期索引合并（只增不减、同日新值覆盖、去重排序），`atomic_write_text` 写出，返回合并后 DataFrame；
  - 旧文件读失败 → 拒绝覆盖（CacheCorrupt 语义），返回 None 待下轮重试。
- 迁移 `build_pb` / `build_money_supply` / `build_fund_position` / `build_margin`：删各自定义守卫，`fetch()` 内 `TODAY` 改 `today()` 调用时取；`main()` 改调 `guarded_write_frame`，统计日志用返回的合并表。
- `tests/core_check.py` 补 `guarded_write_frame` 用例：末日倒退保留、中间缺日补齐、同日覆盖、原子写无 tmp 残留。

### 阶段 2 — 门禁与文档同步
- `tests/governance_gate.py`：
  - R5 升级：daily 型 refetch 模块必须含 `throttle(` 或 `sleep(` 调用（不再只查 `sleep` 字样）；
  - 新增 R12：4 个 B 类整表 builder（`build_pb` / `build_money_supply` / `build_fund_position` / `build_margin`）必须用 `guarded_write_frame` 且不再直接 `.to_csv(OUT`；其余逐股/逐日目录写盘按既有 `stockcache`/`day_cache` 约定，不在本节重复卡；
  - 新增 R13：每个 STEPS 模块必须有 `__main__` 守卫（实测仅 `build_factor_matrix`、`audit_efficacy` 缺失，改 `main()` 后生效）；
  - 新增检查：规范 §1 的步数与 `len(STEPS)` 一致（或改为「以 `STEPS` 为准」的表述）。
- `docs/DATA_REPAIR_SPEC.md` §1：29 → 38，并注明以 `STEPS` 为准；§7 准入清单补「整表走 `guarded_write_frame`」。
- `build_factor_matrix.py` / `audit_efficacy.py`：顶层代码收进 `main()` + `if __name__ == "__main__": main()`。

### 阶段 3 — 日期与调度收尾
- pipeline 内 `TODAY`/`TODAY_TAG` 逐文件替换为 `today()`/`today_tag()`（调用时取）；`core` 保留兼容常量并加弃用注释。逐文件验证：只换「取日期」语义，不改口径。
- `start_site.start_scheduler`：`done` 集合落盘 `data/_scheduler_done.json`（只存当日 tag，重启不重复触发已跑时点）；`scheduled_refresh` 失败计数同样落盘（次日重置）。
- `runner.levels`：遇环时 `print` 告警并列出剩余 key，不再静默吞掉。
- `tests/scheduler_check.py` / `tests/runner_check.py` 补对应用例。

### 阶段 4 — mood_core 拆分（低风险切片）
- 新建 `workbench/pipeline/mood_sources.py`：迁入无 calc 依赖的纯 fetch —— `fetch_hs300`、`fetch_bond_idx`、`fetch_fund_index`、`fetch_fund_issue`（+ 顶部 `ak`/`throttle`/`sjoin`/`today` 依赖）。
- `mood_core` 保留 `from .mood_sources import ...` 重导出，REGISTRY 的 `refetch` 路径（`workbench.pipeline.mood_core.fetch_*`）不变；`load_sources` 调用点不变。
- 其余 fetch（pcr 家族、turnover、etf_ratio 等与 calc/缓存耦合）留在 `mood_core`，待补单元测试后再拆第二刀——不为拆而拆。
- `tests/mood_split_contract.py` 补「重导出可导入 + 函数签名不变」断言。

## 5. 验收标准

- [x] `python -m tests.governance_gate` exit 0（含新增 R12/R13 与步数一致）
- [x] `python -m tests.core_check` exit 0（含 `guarded_write_frame`）
- [x] `python -m tests.scheduler_check` / `tests.runner_check` / `tests.plan_shadow` exit 0
- [x] `python -m tests.mood_split_contract` exit 0
- [x] `python -m tests.smoke_static` / `tests.doc_stats_check` exit 0
- [x] `python -m ruff check workbench tests tools` exit 0
- [x] 四个 B 类 builder `python -m py_compile` 通过；`build_factor_matrix`/`audit_efficacy` 可 `python -m` 正常跑（有 `data/` 时）
- [x] `git diff --stat` 只含本轮授权文件；他人 WIP 未动

## 6. 风险与回滚

- `guarded_write_frame` 合并语义变化：旧守卫「末日倒退保留旧表」与新版一致；新增「中间缺日补齐」只会补旧数据，不删新数据，风险低。回滚：`git checkout` 四个 builder + core 新增段。
- `main()` 化两个脚本：顶层代码整体缩进进函数，模块级常量（`START` 等）保留在函数外；用 `py_compile` + 实跑验证。
- `TODAY` 替换：只换「取日期」调用点；凡测试 monkeypatch `core.TODAY` 的先 grep 确认（已查 `tests/` 无引用）。
- mood 拆分：重导出保证旧导入路径不变；REGISTRY 不动。

## 7. 非目标（本轮不做）

- 不改 DAG 判定逻辑（lag / 硬缺口 / 上游级联）与 `workers` 并行策略。
- 不改 `base_assets` 与盘中 feed 的独立调度（刻意分层）。
- 不动 `data/` 产物与前端。
