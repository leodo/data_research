# P2 整改执行与审查流程

> 配套：[REMEDIATION_PLAN_P2.md](REMEDIATION_PLAN_P2.md)、[REMEDIATION_DESIGN_P2.md](REMEDIATION_DESIGN_P2.md)、[remediation/CHECKLIST_P2.md](remediation/CHECKLIST_P2.md)。
> 目标：让“完成”可证伪，让“审查”有牙齿，让“中断/换人”可恢复。

## 1. 角色

| 角色 | 职责 | 不能做什么 |
|---|---|---|
| Implementer（执行） | 设计、复现、实现、自测、写证据 | 不自己批准自己的 P0/P1 |
| Reviewer（独立审查） | 只读复核设计/代码/证据/回滚；给 PASS/BLOCKED | 不改代码；不接受“应该没问题” |
| Data Guardian（数据守门） | 检查是否手写数值、是否削历史、是否可恢复 | 不参与实现同一项 |
| Coordinator（协调） | 排批次、控 WIP、合并/tag | 不跳过审查 |

同一个 agent 可以承担多个角色，但**P0/P1 的 Implementer 与 Reviewer 必须是不同的执行上下文**（本仓库用独立 subagent 实现）。

## 2. 单项生命周期

```text
DRAFT → DESIGN → REPRO → FIX → VERIFY → REVIEW → DONE
  │        │        │       │       │        │
  │        │        │       │       │        └─ 审查记录 + 证据归档
  │        │        │       │       └─ 目标测试 + 全套门禁 + 数据对比
  │        │        │       └─ 最小实现，一项一提交
  │        │        └─ 失败测试/只读探针（先红）
  │        └─ 设计小节：方案/备选/回滚/验收
  └─ 问题描述、证据、影响、依赖
```

**状态规则**：

- `DRAFT` 只允许写问题与复现，不允许改生产代码；
- `DESIGN` 未通过（至少 1 名 Reviewer 看设计）不得进入 `FIX`；
- `VERIFY` 未全绿不得进入 `REVIEW`；
- `REVIEW` 只能给 `PASS` 或 `BLOCKED`，`BLOCKED` 必须写具体整改项与复验命令；
- `DONE` 必须同时满足 DoD 清单，缺一项都退回 `VERIFY`。

**“先红”证据（P0/P1 强制）**：二选一，不接受口头声明。

1. 批次分支上先提交一个只加测试/探针的 `test(repro): <ID>` 提交（该提交允许 CI 红），再提交修复；审查时 `git show <red>` 并运行测试得到 exit 1。
2. 若不想保留红提交：Reviewer 在 base/父提交上检出后运行同一测试，记录 `exit 1` 与输出；证据包写明命令和提交号。

最终合并到 main 时必须 squash/重排为“测试+修复”一组提交，保证 main 的历史不红；红提交只留在批次分支/证据包中。

## 3. 每项开工前必须回答的 6 个问题

1. **事实**：问题的最小复现命令是什么？现在输出什么？期望什么？
2. **边界**：只改哪些文件/函数？明确“不做什么”。
3. **数据**：会读写哪些产物/缓存？是否需要 `WORKBENCH_DATA` 临时目录？是否有备份/隔离？
4. **回滚**：如果上线后 10 分钟发现更糟，命令是什么？试过吗？
5. **验收**：哪条测试会从红变绿？全套门禁哪几条必须跑？
6. **审查**：谁审？审查清单里哪几条是重点？

答不出 1/4/5 的项，不允许开工。

## 4. 批次节奏

| 阶段 | 动作 | 出口 |
|---|---|---|
| 批次启动 | 从 main 建分支 `p2/<batch>`；打 tag `p2-<batch>-start`；快照产物 | 基线可复现 |
| 批次执行 | 按 ID 顺序；最多 2 项 WIP；每项独立提交 | 每项 DoD |
| 批次验证 | 目标测试 + 全套零网络 + 数据 diff + UI（如适用） | 全绿 |
| 批次审查 | 独立 Reviewer 复核全部变更；给 PASS/BLOCKED | 审查记录 |
| 批次收口 | 合并 main；打 tag `p2-<batch>-done`；更新 CHANGELOG/清单 | 可回滚 |

**WIP 上限 2**：同时只做两个项，避免“大爆炸 diff”。P0 项独占 WIP。

## 5. 审查机制（关键）

### 5.1 审查输入

Reviewer 只读以下材料，不读 Implementer 的口头解释：

- 设计小节（D 编号）；
- `git diff <base>..<head>`；
- 失败测试与修复后测试；
- 证据包（见 §6）；
- 回滚命令实测记录；
- CHECKLIST 勾选与证据。

**Reviewer 必须自己跑**（不能只看 Implementer 的截图/日志）：

1. 在 red commit/base 上运行复现测试，记录 `exit 1`；
2. 在当前 head 上运行同一测试 + 至少一条关键门禁（`governance_gate` 或 `verify --no-network`），记录 `exit 0`；
3. P0/P1 抽查回滚命令（至少执行一次，允许在临时目录/`WORKBENCH_DATA`）；
4. 把实际命令与退出码写进审查结论，不能只写“已验证”。

### 5.2 审查清单（10 问）

1. 复现是否真实？失败测试是否在修复前确实红？（Reviewer 亲自跑过）
2. 修复是否只改必要范围？有没有夹带重构/格式/无关文件？
3. 是否引入第二套事实源（路径/日历/缓存/写入）？
4. 数据写入是否原子？读失败是否会覆盖旧文件？
5. 历史缓存是否只增不减？死源是否绝不隔离/覆盖？
6. 失败是否显性（日志/报告/退出码）？下游是否会吃旧数据？
7. 回滚命令是否实测？回滚后是否回到基线（hash/diff）？（Reviewer 亲自跑过）
8. 测试是否覆盖边界（空/缺字段/节假日/首日/末日/并发）？
9. 文档/CHANGELOG/清单是否同步？数字是否可复核？
10. 是否有未披露的残留风险/未测项？

### 5.3 审查结论模板

```text
REVIEWER: <name>
ITEM: <P2-ID>
VERDICT: PASS | BLOCKED
EVIDENCE CHECKED: <commands/diffs>
BLOCKING:
- <具体问题> → <复验命令>
RESIDUAL RISK:
- <风险>（接受/不接受）
NOTES:
- <可选>
```

**PASS 的条件**：10 问全部有正面回答；BLOCKING 为空；回滚实测通过。

### 5.4 审查频次

- P0/P1：每项一次独立审查；批次结束再做一次“批次级”审查（看交互/回归）。
- P2：每 2–3 项抽一次；批次结束全量看 diff。
- 涉及数据迁移/安全/原子写的项：必须加一名 Data Guardian 复核。

## 6. 证据包格式

每个项在 `CHECKLIST_P2.md` 的对应条目下写：

```text
ITEM: R1-01
BASE: <commit/tag>
RED COMMIT: <commit or "reviewer ran at BASE">
REPRO (before): <command> → exit 1 / wrong output
FIX: <one-line summary>
VERIFY (after):
  - <target test> → exit 0
  - <full gate list> → exit 0
  - <data diff> → 0 unexpected changes
  - <UI> → screenshot path / console 0
ROLLBACK:
  - <command> → <result>
REVIEW: <reviewer> PASS @ <date>
RISK: <residual>
```

**禁止**：

- 只写“已修复/测试通过”不写命令；
- 用 `echo` 伪造退出码；
- 用截图代替可复现命令（UI 项两者都要）；
- 用“手工看过了”代替断言。

## 7. 数据安全规则（不可协商）

1. 禁止手写/手改任何数据数值；只允许 `verify`/`repair`/`build_*` 工具链。
2. 任何改动数据目录的项，先在 `WORKBENCH_DATA` 临时目录演练；生产数据只做增量。
3. 死源缓存（`mood_qvix.csv`、`fear_greed_qvix_*.csv`）禁删、禁隔离、禁整表覆盖。
4. 修复前 `tools/snapshot_products.py`；修复后 `tools/diff_products.py`；差异必须逐条解释。
5. 不删除 `data/` 下无法重建的缓存；legacy 目录清理必须等 30 天且出报告。
6. 任何“清空/重算”先在样本上验证，再全量；全量前备份小产物。

## 8. 质量门禁（每批至少）

```bash
python -m compileall -q workbench tests tools
python -m tests.governance_gate
python -m tests.verify_repair
python -m tests.turnover_gate
python -m tests.data_governance
python -m tests.option_governance
python -m tests.clock_check
python -m tests.core_check
python -m tests.error_budget
python -m tests.manifest_check
python -m tests.truth_check
python -m tests.products_check --fixtures
python -m tests.frontend_check
python tools/check_web.py
python -m tests.hygiene_check
python -m tests.stockcache_check
python -m tests.option_compress_check
python -m tests.own_iv_cache_check
python -m tests.throttle_check
python -m tests.runner_check
python -m tests.scheduler_check
python -m tests.plan_shadow
python -m tests.warn_budget
python -m tests.smoke          # 本地有 data/ 时
python -m tests.futures_history_gate
python -m workbench.verify --no-network
```

**数据项额外**：

```bash
python tools/snapshot_products.py --out data/_snapshots/<batch>-before
python tools/diff_products.py data/_snapshots/<batch>-before data/_snapshots/<batch>-after
python -m workbench.verify --no-network
```

**前端项额外**：

```bash
python -m tests.frontend_check
python tools/check_web.py
# Playwright: 1440/390、深/浅色、console error、transferSize 预算
```

## 9. 停止/升级条件

立即停止并上报，不得“先合并再说”：

- P0 数据 diff 出现无法解释的变化；
- `verify --no-network` 出现 FAIL；
- 回滚命令失败；
- 审查 BLOCKED 未闭环；
- 生产 `data/` 被删除/覆盖/隔离且无法恢复；
- CI 连续两次红且原因不明。

升级动作：冻结该批次 → 写事故记录 → 回滚到批次 tag → 重新设计。

## 10. 与现有工具的关系

| 工具 | 用途 |
|---|---|
| `tools/snapshot_products.py` | 批次前后 canonical 快照（剔除 generated_at） |
| `tools/diff_products.py` | 产物差异；异常退出 1 |
| `python -m workbench.verify` | L1/L2（L3 抽样）只读校验；写报告/manifest |
| `python -m workbench.repair` | 隔离+重采+diff；不得手写数值 |
| `python -m tests.*` | 零网络门禁 |
| Playwright | 页面/预算/控制台/响应式 |
| `git tag/branch` | 批次回滚点 |

## 11. 换人/中断恢复

新执行者第一件事：

1. 读 PLAN 的当前批次 + CHECKLIST 勾选；
2. `git status`、`git log --oneline -8`、`git tag --list 'p2-*'`；
3. 跑 `python -m tests.governance_gate` + `python -m workbench.verify --no-network`；
4. 若基线有漂移，先定位/回滚，不开始新项；
5. 在 CHECKLIST 写“本轮目标/不做/验收”，再开工。

## 12. 完成后的复盘

每个批次结束写 5 行：

- 本批解决了什么（对应 ID）；
- 哪个设计假设被证伪；
- 哪个测试最有价值/最没用；
- 留下的风险；
- 下一批是否需要调整顺序。

复盘写入 `CHECKLIST_P2.md` 的“批次复盘”区，不另开文档。
