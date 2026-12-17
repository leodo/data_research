# 混杂审计清单（CONFOUNDER AUDIT CHECKLIST）

> 适用范围：所有标 `verdict=negative` / 进 negative_results_backlog / trial_log failure_mode 非 not_applicable 的研究路径。
> 动机：负面结果登记制度若不区分失败归因，会把「数据脏/方法错/标准化错」误判为「真 null」，
> 导致路径因错误原因永久死亡。本清单强制在锁死 negative 前过一遍混杂审计。
> 最后更新：2026-12-17（四层混杂审计落地日）。

## 一、failure_mode 分类学（trial_log schema 字段）

| failure_mode | 定义 | 复活条件类型 |
|---|---|---|
| `true_null` | 数据干净、方法正确、样本够，就是无效应 | 仅当出现结构性变化锚点时复活 |
| `data_confounded` | 数据缺失/脏/插值毒化/源侧整段缺失 | **修复具体混杂源后原 spec 重跑** |
| `method_artifact` | 标准化/窗口/lag/整格vs子格/方向锚错 | **换正确方法重测原假设** |
| `power_insufficient` | 效应量真实但样本不够/BH 功率不足 | 样本延长或换更高功率检验重测 |
| `regime_dependent` | 信号只在特定 regime 存在 | 条件化复评（带状态边界） |
| `not_applicable` | 非信号失败（工程上线/边界注记/诊断演练） | 无需复活 |

每条 trial_log T_V3_* 条目必须有 `failure_mode`（枚举内）+ `confounder_detail`（data_confounded/method_artifact/power_insufficient 三模式必填）。docs_contract 5/6 节门禁断言此约束。

## 二、verdict=negative 前置混杂审计清单（5 项强制）

锁死 negative 前逐项过，未过不许标 true_null：

- [ ] **连续性审计 pass？** 对照官方交易日历审计硬缺口；插值率逐日登记审计 json；源侧整段缺失显式披露（如 P2c 801950 的 2017-2021 共 1188 日）。未过 → `data_confounded`。
- [ ] **插值/缺失毒化检查？** rolling/expanding 窗口的有效天占比披露（如 P2 dist_high250 rolling250 有效天仅 1058/2655=40%，点时归属缺失逐日平均 22%）。有效天 <50% → `data_confounded` 主因。
- [ ] **expanding 窗口敏感性测过？** min_periods=250 vs 500 vs 滚动对照；窗口选择翻转符号/显著性 → `method_artifact`。
- [ ] **lag/发布对齐验证过？** T+1 早晨发布 vs 当日傍晚 vs 收盘口径；衰减 >50% → 边界注记候选（P8 m1m2_gap 85.6% 衰减先例）。lag 错配翻转结论 → `method_artifact`。
- [ ] **跨截面标准化语义对照过？** 行业内时序 expanding pct（相对自己历史）vs 跨行业当日 z-score（相对今天其他行业）vs raw 横截面 z-score；符号翻转 → `method_artifact`（P2c 对照实验 h60 轨C −0.0178 vs 轨A +0.0020 先例）。
- [ ] **整格 vs 子格对比测过？** regime 状态分层后整格轨迹掩盖子格结构（P4 margin 上涨子格 2016-17 翻转 vs 整格不触发先例）。子格 surfacing 信号 → `method_artifact` 已修复轨。

## 三、复活条件模式特异化规则

backlog 每条 N 条目的复活条件必须绑定 failure_mode：

- `data_confounded` → 「修复 [具体混杂源：缺口/毒化/归属] 后原 spec 重跑，OOS 同号过 BH」
- `method_artifact` → 「换 [具体正确方法：标准化口径/窗口/lag/子格] 重测原假设，同号过 BH」
- `power_insufficient` → 「样本延长至 [n] 日或换 [更高功率检验：deflated Sharpe/事件研究功率校正] 重测」
- `true_null` → 「仅当出现 [结构性变化锚点：监管 regime 切换/市场微观结构突变] 时复活」
- `regime_dependent` → 「条件化复评带状态边界；终考按修订规则子格口径执行」
- `not_applicable` → 无需复活条件

已模式化落地：N14(power_insufficient) / N15(data_confounded+power_insufficient 分轨) / N16(power_insufficient) / N17(power_insufficient+method_artifact 分轨) / N18(power_insufficient) / N19(method_artifact 已修复轨) / N20(not_applicable) / N21(method_artifact 已确认+data_confounded 次因)。

## 四、季度混杂扫描协议

每季度把所有 `data_confounded` / `method_artifact` 条目捞出来：
1. 修复混杂源（补采数据/换标准化口径/换窗口/换 lag）；
2. 原 spec 重跑一遍（零网络，产物在盘上）；
3. 若符号/显著性变化 → 升级复活候选；若仍不变 → 降级 `true_null`（混杂已排除仍无效=真 null）；
4. 扫描结果追加 trial_log 条目（id 格式 `Q-CONFOUNDER-SCAN-<YYYY-Qn>`，append-only）。

P4 整格→子格的 ad-hoc 发现证明此协议有效；制度化后避免「因错误原因永久死亡」。

## 五、已确认混杂源登记（跨条目共享）

| 混杂源 | 影响条目 | 状态 |
|---|---|---|
| 行业指数散布缺失毒化 rolling250（dist_high250 有效天 40%→54.2%） | N15 data_confounded→revival_candidate | **R4 已修复**（7日系统缺口线性插值 218日+legulegu单点；有效IC天 1058→1439=54.2%≥50%）；终考原spec完整重跑确认符号/显著性后最终判定 |
| swsresearch 801950 整段缺失 2017-2021（1188 日） | N21 data_confounded 次因 | 待修复（乐咕乐股行业 PE 或 SW API 补采） |
| 行业内时序 pct vs 跨行业当日 z-score 语义未对照 | N21 method_artifact | **已对照确认**（h60 sign_flip）；换口径终考复评触发 |
| 整格轨迹掩盖 regime 子格结构 | N19 method_artifact | **已修复**（stop_rule_revision_v1 子格评估+剔除 regime 切换年） |
| slope 预登记方向锚错（倒挂=动量延续非底部反弹） | N17 method_artifact | 待换方向锚重测（状态日 ≥300 触发） |
| m1m2_gap 收盘口径高估（45 日 lag 衰减 85.6%） | N20 not_applicable | 已卡片边界注记，无需复活 |

## 六、门禁兜底

- `tests/docs_contract.py` 5/6 节：trial_log T_V3_* 条目 failure_mode 枚举断言 + confounder_detail 必填断言 + PLAN §5 覆盖断言（下划线前缀匹配）。
- `tests/research_cross_section_xsect_z.py`：P2c 对照实验契约（6 格+幂等+artifact 判定一致性+failure_mode 与 payload 一致）。
- backlog N14-N21 复活条件全部模式特异化，无泛化 OOS 触发器残留。
