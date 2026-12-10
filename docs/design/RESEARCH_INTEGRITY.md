# W1 设计：研究诚信与全局试验族

> 关联：[改进计划](../IMPROVEMENT_PLAN_2026Q4.md) · [研究引擎设计](../RESEARCH_ENGINE_DESIGN.md)
> 状态：W1/W1b 已实现（锁/exploratory/归档/全局 FDR；runner 与 runner_alt 均接入）

## 1. 问题

当前研究引擎在“统计纪律”上已经做了很多：预登记字段、`spec_sha1`、`data_sha1`、
BH FDR、OOS、placebo、五态判定。但有三处**机器没有强制**：

1. **spec 变更可静默覆盖审计**。`experiment.py` 文档写“运行后改 spec 只能标
   exploratory”，但代码里没有 `exploratory` 字段，`runner` 也不会拿上次
   `spec_sha1` 对比。今天改一行 `min_effect_pp` 重跑，`odds_audit.json` 直接覆盖，
   历史审计只剩 `data/research/runs/` 里的旧 run，没有“这次是探索性”的标记。
2. **没有跨 spec 的全局 FDR**。odds / odds_alt / zz500 / zz1000 / IC / event
   各自族内 BH；六个 audit 合起来是一个更大的试验族，却没有全局 q。
3. **审计可被覆盖**。`odds_audit.json` 是单文件，后一次跑批替换前一次；没有
   按时间归档，事后无法回答“当时发布的是哪一版”。

这三条不影响“0 verified”的诚实性，但影响**结论的可追溯与可辩护**。

## 2. 目标与非目标

### 目标

- 任何 confirmatory 跑批必须先有**已提交的锁定记录**（name + spec_sha1）；
- spec 变更后，未显式 `--relock` 或 `--exploratory` 时**拒绝运行**；
- exploratory 跑批可运行、可出证据，但**永不 `verified`**、不参与 promotion；
- 每次跑批前把旧 audit **归档**，审计文件只增不减；
- 所有 audit 报告**族系全局 q**；`verified` 同时满足局部 q 与全局 q；
- 已有 audit 可无损迁移，不重跑、不改数字。

### 非目标

- 不改变任何统计口径、阈值、seed 策略；
- 不自动翻 `catalog.odds`；
- 不把 exploratory 结果从页面隐藏——只是明确标注；
- 不引入数据库/外部服务。

## 3. 不变量

1. `specs/` 是唯一的预登记事实源；锁定记录随 git 提交。
2. `spec_sha1` 是 spec 的唯一身份；任何字段变化都会改变 hash。
3. 审计、归档、trial_log 只追加；修订用新条目。
4. `verified` 是四重条件：局部 q<α、全局 q<α、OOS 通过、placebo 通过、控价通过
   （控价仅对需要控价的序列）。
5. exploratory 的结论不能进入 `catalog.odds`，也不能被 `promotion_blocked_by` 清除。

## 4. 概念模型

### 4.1 三种运行模式

| 模式 | 触发 | 审计标记 | 可 `verified` | 用途 |
|---|---|---|---|---|
| `confirmatory` | spec 已锁定且 hash 一致 | `mode=confirmatory` | 是（需全部门槛） | 正式结论 |
| `exploratory` | `--exploratory` 或 spec 未锁定但显式允许 | `mode=exploratory` | **否** | 探索、调试、敏感性 |
| `legacy` | 迁移期的旧 audit | `mode=legacy` | 否（只读展示） | 历史证据 |

### 4.2 生命周期

```text
draft ──lock──► locked ──run──► audited ──relock(reason)──► locked(v2)
  │                │                 │
  └──exploratory──► audited(exploratory)  （不改变 locked）
```

- `lock` 写入/追加 `specs/registry.json` 的条目；
- `relock` 追加新条目，旧条目保留；旧 audit 归档；
- `exploratory` 不写 registry，只在 audit/trial_log 标记。

## 5. 设计

### 5.1 预登记注册表（git 内）

新增 `specs/registry.json`（**入库**，append-only）：

```json
{
  "_schema": 1,
  "entries": [
    {
      "name": "odds_2026Q4",
      "spec_sha1": "64e8519a7c53c2e9...",
      "registered_at": "2026-12-09T20:30:00+08:00",
      "locked_at": "2026-12-10T09:00:00+08:00",
      "author": "lead",
      "git_sha": "029432c",
      "mode": "confirmatory",
      "note": "R4 首跑锁定",
      "supersedes": null
    }
  ]
}
```

规则：

- 同一 `name` 允许多条；**最新一条**是当前有效锁。
- `lock` 只在“无有效锁”或 `--relock` 时追加。
- `--relock` 必须带 `--reason`，写 `supersedes` 指向上一条 `spec_sha1`。
- 文件损坏/JSON 非法 → 拒绝运行，提示恢复 git 版本。
- 该文件变更随代码提交；`tests.research_integrity` 用临时路径，不写仓库。

为什么放 git 而不是 `data/`：预登记的价值在于**时间可证**。`data/` 不入库，
clone 后无法证明“这个 spec 是跑之前锁的”；放 `specs/` 则 git history 就是时间戳。

### 5.2 运行前检查（runner）

```python
def ensure_run_allowed(spec, *, exploratory, relock, reason, registry_path):
    lock = latest_lock(registry_path, spec.name)
    if exploratory:
        return Mode.EXPLORATORY
    if relock:
        append_lock(registry_path, spec, reason, supersedes=lock.sha1)
        return Mode.CONFIRMATORY
    if lock is None:
        raise SystemExit(
            f"{spec.name} 未锁定：先 `python -m workbench.research.lock --spec ...`；"
            "仅探索请加 --exploratory --reason ...")
    if lock.spec_sha1 != spec.sha1():
        raise SystemExit(
            f"{spec.name} 的 spec 已变更（锁定 {lock.spec_sha1[:12]} vs 当前 "
            f"{spec.sha1()[:12]}）。确认要改结论请 --relock --reason ...；"
            "只是探索请 --exploratory --reason ...")
    return Mode.CONFIRMATORY
```

- `preregistered_at` 为空或晚于 `locked_at` → 拒绝 confirmatory（只能 exploratory）。
- `--exploratory` 必须带 `--reason`，写进 audit/trial_log。
- 检查发生在 `Panel.load` 之前，避免白跑。

### 5.3 审计归档（只增不减）

每次写 audit 前：

```text
data/research/audits/<experiment>/<UTC>__<spec12>.json
```

- 内容 = 即将被覆盖的旧 `odds_audit.json` 的完整副本；
- 若旧文件不存在则跳过；
- 写入用 `core.atomic_write_text`；目录不存在则建；
- 不删除、不覆盖同名（时间戳 + spec 前缀，冲突加序号）；
- 同时在 `data/research/audits/index.json` 追加
  `{experiment, path, written_at, spec_sha1, mode, sha256}`，供 family/replay 查找。

存储分级：B（重建昂贵但可删；实际建议保留全部，单文件约 20–60KB）。

### 5.4 全局试验族与 FDR

新增 `specs/families.json`（入库）：

```json
{
  "_schema": 1,
  "families": {
    "efficacy_v1": {
      "desc": "指标有效性 v1：赔率/IC/事件/多指数",
      "members": ["odds_2026Q4", "odds_2026Q4_alt",
                  "odds_2026Q4_zz500", "odds_2026Q4_zz1000",
                  "ic_2026Q4", "event_2026Q4"],
      "alpha": 0.05
    }
  }
}
```

派生报告 `data/research/family/<family>.json`（可重建）：

```json
{
  "family": "efficacy_v1",
  "generated_at": "...",
  "alpha": 0.05,
  "n_tests": 43,
  "n_cells": 58,
  "members": [{"name": "...", "spec_sha1": "...", "audit": "data/research/audits/..."}],
  "q_min": 0.87,
  "tests": [{"id": "odds_2026Q4:below_net_ratio:odds:20", "p": 0.42, "q_global": 0.87}]
}
```

算法：

1. 遍历 family 成员的最新 audit `results`；
2. 只收 `p != null` 的 tested 格子（gated 不参与）；
3. 用 `stats.bh_fdr(p_values)` 得全局 q；`id = spec:key:kind:horizon[:benchmark]`；
4. 写回每个 audit 的 `meta.global_q_min` 与 `promotion_blocked_by`（若全局不过）；
5. family 报告只读、可重建；不修改 audit 的数字。

`verified` 判定新增：

```text
verified = local_q < α
        and global_q < α
        and wf_pass and placebo_ok and price_control_ok
        and mode == confirmatory
```

**注意**：全局 q 只影响 `verified`，不影响 `null/insufficient` 的展示；不改变
effect/CI。

### 5.5 audit schema 增加字段（向后兼容）

```json
"meta": {
  "mode": "confirmatory",
  "spec_registry_sha1": "…",
  "preregistered_sha1": "…",
  "family": "efficacy_v1",
  "global_q_min": 0.87,
  "exploratory_reason": null,
  "snapshot": {"sha256": "…", "as_of": "…"}   // W2
}
```

- 旧 reader 不认识新字段不影响；实现选择**保持 `schema_version=1`**（纯增量字段，
  `tests.research_contract` 仍断言 1）；升 2 留到下一次真正不兼容的 schema 变更。

> **实现反馈（2026-12-10）**：基线 registry 对 `odds_2026Q4` / `_alt` 发现“当前 spec
> hash 与旧 audit 不一致”，因此只导入 `mode=legacy`，不自动 confirmatory；下次正式
> 跑批前必须显式 `lock` 或 `--exploratory`。这是设计 §7 迁移规则在真实数据上的
> 预期行为，不是要放宽。
- `promotion_blocked_by` 追加 `"exploratory"` / `"global_fdr"` / `"no_snapshot"`。

### 5.6 CLI

```bash
python -m workbench.research.lock --spec specs/odds_2026Q4.json --author lead
python -m workbench.research.lock --spec specs/odds_2026Q4.json --relock --reason "修正 min_effect"
python -m workbench.research.runner --spec specs/odds_2026Q4.json --exploratory --reason "敏感性"
python -m workbench.research.family --family efficacy_v1
python -m workbench.research.family --family efficacy_v1 --check   # CI/本地校验
```

## 6. 失败模式与回滚

| 场景 | 行为 |
|---|---|
| registry 缺失 | confirmatory 拒绝；提示 lock；exploratory 可跑 |
| registry 损坏 | 拒绝，提示 `git checkout specs/registry.json` |
| hash 不匹配 | 拒绝，打印锁定/当前 hash 与 relock 命令 |
| family 缺失 | audit 仍写，`global_q_min=null`，`verified` 被 `global_fdr` 阻断 |
| 归档写失败 | 中止跑批（不允许覆盖未归档审计） |
| 回滚 | 删除新 registry 条目需人工 git revert；audit 归档保留；family 报告可删重建 |

## 7. 迁移（已有 audit）

1. `python -m workbench.research.lock --import-audits`：
   - 读取现有 `odds_audit/ic_audit/event_audit/*_zz*` 的 `meta.spec_sha1` 与
     `meta.as_of`；
   - 在 `specs/registry.json` 追加 `mode=confirmatory, source=legacy` 条目；
   - 不重跑、不改 audit 数字。
2. 现有 audit 补 `mode=legacy`、`global_q_min`：
   - `python -m workbench.research.family --family efficacy_v1 --backfill`；
   - 只写新增字段，不动 results。
3. 旧 `data/research/runs/` 保留；新归档从实现日开始。

## 8. 测试清单（`tests/research_integrity.py`）

1. 无锁 + confirmatory → `SystemExit`，错误含 lock 提示；
2. 无锁 + exploratory → 跑通，audit `mode=exploratory`，`verified=0`；
3. 锁定后同 hash → 通过；
4. 改 spec 后 confirmatory → `SystemExit`，错误含两个 hash；
5. `--relock` → registry 追加，旧条目保留，`supersedes` 正确；
6. `preregistered_at` 晚于 `locked_at` → 拒绝；
7. 旧 audit 迁移 → registry 有 legacy 条目，audit 数字不变；
8. 归档：第二次跑批前旧 audit 复制到 `audits/`，sha256 一致；
9. family BH known-answer（固定 p 向量，q 与手算一致）；
10. 全局 q 不过 → `verified` 被阻断，`promotion_blocked_by` 含 `global_fdr`；
11. registry 损坏 → 拒绝且不写 audit；
12. 归档失败（只读目录）→ 不覆盖 audit。

全部零网络、临时目录；不写仓库 `specs/registry.json`（用 fixture 副本）。

## 9. 验收

```bash
python -m tests.research_integrity        # 12 条全过
python -m workbench.research.lock --spec specs/odds_2026Q4.json --author lead
python -m workbench.research.runner --spec specs/odds_2026Q4.json --no-write --no-artifacts
# 故意改 min_effect 后：
python -m workbench.research.runner --spec specs/odds_2026Q4.json   # 必须拒绝
python -m workbench.research.runner --spec specs/odds_2026Q4.json --exploratory --reason t
python -m workbench.research.family --family efficacy_v1
```

通过标准：拒绝信息可操作；exploratory 不产生 `verified`；family 报告 `n_tests`
与六个 audit 的 tested 格子数一致；现有 audit 数字零变化。

## 10. 风险

- **锁定过严**：研究人员为了快而复制 spec 改名绕过；缓解：`--exploratory` 是合法
  路径，只限制 promotion；registry 评审。
- **全局 FDR 过保守**：43 个 tested 格子后 q 更大，可能永远无 verified；这是
  统计事实，不是缺陷；可另设“族系分层”（先验分组）但不得在同一族内挑选。
- **git 冲突**：registry.json 每次 lock 追加，多人并发会冲突；单人本地为主，
  预留“合并时保留双方条目 + 人工确认”的文档。
- **归档膨胀**：每次 20–60KB，100 次约 6MB；可接受；不自动删。
