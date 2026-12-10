# W8 设计：研究覆盖扩展与页面结论一致性

> 关联：[改进计划](../IMPROVEMENT_PLAN_2026Q4.md) · [W1 诚信](RESEARCH_INTEGRITY.md) · [W2 快照](RESEARCH_SNAPSHOTS.md)
> 状态：一致性 + 覆盖矩阵 + exploratory 扩展跑批已实现（odds 48/52、IC 44/44，0 verified）；promotion 仍需 lock/family 决策

## 1. 问题

1. **覆盖不足**：71 条 canonical 里 29 条 testable，但赔率只测 6 条、IC 10 条、
   事件 6 条；大多数卡片只有“可检验/失衡”元信息，没有方向结论。
2. **三份副本**：`research_cards.js`、`daily_report` 的 `research` 字段、
   `review_data` 的 `research` 字段分别在不同构建时刻生成；只靠各自 `as_of`，
   没有一致性断言。
3. **旧赔率断言与新审计并存**：`catalog.odds` 的 5 条“历史赔率依据”与
   `odds_audit` 0 verified 同时展示；页面已区分，但读者仍可能误读。
4. **“可检验”文案**：灰色徽章容易被读成“有效”；需要图例/帮助。

## 2. 目标与非目标

### 目标

- 对 29 条 testable 序列，按 W1 预登记 + 全局 FDR 扩展赔率/IC 覆盖；
- 生成 `data/research/coverage.json`：每条序列“测过什么、结果、还缺什么”；
- 保证三处 research 摘要**同源可验**：`research_cards_sha1` 一致；
- 卡片/日报/复盘对 `verified/weak/null/insufficient/unverifiable` 的措辞一致；
- 扩展失败也留下可审计的 negative result，不反复试同一假设。

### 非目标

- 不为凑数把 60 日稳健性当主检验；
- 不为翻 verified 放宽 α/MDE/最小效应；
- 不合并 catalog 旧赔率与审计结论（保留两轴，但明确标注）。

## 3. 覆盖矩阵

`data/research/coverage.json`（可重建）：

```json
{
  "_schema": 1,
  "as_of": "2026-12-10",
  "family": "efficacy_v1",
  "keys": {
    "below_net_ratio": {
      "verifiability": "unbalanced",
      "odds": {"tested": false, "reason": "tail_imbalance", "h": [20, 60]},
      "ic": {"tested": true, "best_q": 0.867, "h": [20, 60]},
      "event": {"tested": true, "best_q": 0.95, "h": [60]},
      "verdict": "insufficient",
      "missing": ["odds_20", "odds_60"]
    }
  },
  "counts": {"testable": 29, "odds_tested": 6, "ic_tested": 10, "event_tested": 6}
}
```

用途：

- 页面“可验证性总览”可直接显示“还缺什么”；
- 研究排期按 `testable && !odds.tested` 排序；
- 防止“忘了测”与“重复测”两种浪费。

## 4. 扩展顺序（按信息量/成本）

1. **已有 odds 的 6 条**：保持 20 日主检验，60 日稳健性；不重复跑。
2. **29 条 testable 中未测 odds 的**：先做 20 日、单基准 HS300；通过预登记
   spec 批量登记；每批 ≤10 条，全局 FDR 纳入同一 family。
3. **IC 已有 10 条**：补到 29 条 testable（IC 成本低）。
4. **事件**：只对“有明确阈值语义”的尾部序列做，不强行覆盖。
5. **多指数**：只在主检验有 weak 信号时做稳健性，不把 ZZ500/ZZ1000 当独立
   发现；多指数结果进 family，避免“换指数找显著”。

每批 spec 必须：

- 走 W1 锁定 + W2 快照；
- 用 `--exploratory` 先看可行性，再 `--relock` 成 confirmatory；
- trial_log 记录批次与停止理由。

## 5. 停止规则

为避免无限试：

- 同一 key × horizon × kind 在 family 内只允许一个 confirmatory 版本；
- 连续两批（≥10 条）无 `weak` 以上，暂停扩展，写 negative result；
- 任何阈值调整必须新建 family/版本，不得在原 family 内改 α/MDE；
- 0 verified 是可接受终点；报告要写“不可测/无显著”，不写“系统失败”。

## 6. 三处副本一致性

### 6.1 构建时

`research_cards.js` 生成时写 `meta.cards_sha1 = sha256(by_key)`（或 payload 的
canonical hash）。`daily_report`/`review_data` 在嵌入 `research` 时带：

```json
"research": {
  "available": true,
  "as_of": "2026-12-10",
  "cards_sha1": "9f2c…",
  "counts": {"testable": 29}
}
```

### 6.2 断言

`tests/research_consistency.py`：

- 若三份产物同日构建：`research_cards.meta.cards_sha1 == daily.meta.research.cards_sha1
  == review.sections.audit.research.cards_sha1`；
- 不同日构建：允许不同，但必须各自 `as_of` 且页面显示；测试只断言“同日一致”；
- 不通过则构建失败（或 warn+红，按阶段）。

### 6.3 运行时

- mood 读 `research_cards.js`；daily/review 用嵌入副本，但显示 `cards_sha1` 前 8 位；
- 若用户在 review 页看到“审计日 12-09 / 卡片 12-10”，点“校验”可跳转并对齐；
- 后续可选：review 运行时直接 fetch `research_cards.json`，减少副本（性能允许时）。

## 7. 文案与图例

- `testable` → “可做检验（不代表已验证）”；
- `unbalanced` → “尾部失衡：70/30 读法不成立”；
- `low_power` → “样本/功效不足”；
- `null` → “无显著证据”；
- `insufficient` → “样本不足”；
- `verified` → “已验证（OOS+placebo+控价+全局 FDR 全过）”。

页面加一个“?”图例，解释五态；徽章 hover 已有 tooltip，图例降低误读。

## 8. 测试

1. `coverage.json` 计数与 audit/verifiability 对账；
2. `cards_sha1` 计算稳定；同 payload 同 hash；
3. 同日构建三处一致；人为改一处 → 红；
4. 不同日构建不误报；
5. 覆盖排期：`testable && !odds.tested` 列表正确；
6. 停止规则：连续两批无 weak → 状态 `paused`；
7. 文案枚举封闭（与 `verdict.LABELS` 一致）。

## 9. 验收

```bash
python -m tests.research_consistency
python -m workbench.research.coverage
python -m tests.research_cards
python -m tests.daily_contract   # 若新增
```

通过标准：coverage 计数与审计一致；同日三处 hash 一致；29 条 testable 的
“测过/缺什么”可查；扩展批次有预登记与快照；0 verified 不影响交付。

## 10. 风险

- **多重检验膨胀**：扩展 29 条后全局 q 更严；这是预期，不能拆 family 规避；
- **重复试验**：靠 W1 的 key 唯一 + 停止规则；
- **页面副本**：若未来 review 运行时直读，需处理异步加载与降级；
- **文案变更**：需同步 `verdict.LABELS`、前端、测试，避免三套说法。
