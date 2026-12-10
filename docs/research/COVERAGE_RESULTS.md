# W8b 覆盖扩展：探索性结果与结论（2026-12-10）

> 设计：[RESEARCH_COVERAGE](../design/RESEARCH_COVERAGE.md) · 总纲：[改进计划](../IMPROVEMENT_PLAN_2026Q4.md)
> 性质：**exploratory（探索性）**，不是 confirmatory，不进入 `verified`，不改主 audit。

## 1. 跑批输入

| 项 | odds | IC |
|---|---|---|
| spec | `specs/coverage_odds_2026Q4.json` | `specs/coverage_ic_2026Q4.json` |
| spec_sha1 | `b994915a2a20…` | `a0ca59e20ddb…` |
| as_of | 2026-12-09 | 2026-12-09 |
| 覆盖来源 | `data/research/coverage.json` 中 `testable && !odds.tested` | `testable && !ic.tested` |
| 输出 | `data/research/coverage_audits/odds.json` | `data/research/coverage_audits/ic.json` |

命令（零网络、本地 data）：

```bash
python -m workbench.research.coverage_run --run --kind odds
python -m workbench.research.coverage_run --run --kind ic
```

## 2. 结果

| 指标 | odds | IC |
|---|---:|---:|
| n_series | 26 | 22 |
| n_cells | 52 | 44 |
| n_tested | 48 | 44 |
| n_gated | 4 | 0 |
| 状态分布 | `null 48 / insufficient 4` | 无五态（IC） |
| family_q_min | 0.576 | 0.3887 |
| n_verified | **0** | **0** |

不可测（gated）序列：`dgz`、`m1m2_gap`（20/60 日全部 gated，原因
`尾部分组 imbalance 0.20 < 0.5`，显式 `insufficient`，未伪造）。

## 3. 结论

- 扩展覆盖后仍是 **0 verified**：赔率全部 `null`，IC 无 FDR 显著；这是可接受的
  negative result，不是系统失败。
- `coverage.json` 的 confirmatory counts 不变：`testable 29 / odds_tested 6 /
  ic_tested 10 / event_tested 6`；新增 additive `exploratory` 轴记录本次结果。
- 主 `odds_audit.json` / `ic_audit.json` / `event_audit.json` **逐字节未动**；
  本次输出在 `coverage_audits/`，可删可重建。

## 4. 为什么不做 promotion

本次跑批是在看到已有审计结果之后新增的假设，**不能**用 `--relock` 或加入
`efficacy_v1` family 的方式“转正”——那会把探索性结果包装成预登记 confirmatory，
违反 W1 的诚信约束。若要正式检验这些假设，必须：

1. 用**新数据/新样本**（例如未来一段 OOS）重新预登记；
2. 新建独立 family（不能事后并入 `efficacy_v1`）；
3. 显式 `lock` 并接受更严的全局 FDR。

在此之前，`coverage_odds_2026Q4` / `coverage_ic_2026Q4` 永久保持 exploratory。

## 5. 复现

```bash
python -m tests.research_coverage_run   # 计划/隔离/汇总测试
python -m workbench.research.coverage --check
python -m workbench.research.coverage_run --dry-run
```
