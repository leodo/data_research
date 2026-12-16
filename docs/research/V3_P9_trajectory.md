# V3-P9 轨迹自动化：directional_oos_v1 周频轨迹落盘

> 阶段规格：[RESEARCH_PLAN_V3.md](RESEARCH_PLAN_V3.md) §P9。方法源：runtime/b2_rolling.py（B2，gitignored）→ 生产化。

## 预登记（跑数前锁定）

- 口径：`data/factor_matrix.csv` 的 `<key>__pct_exp`（生产口径；不混入 Tier2 扩展轨 `runtime/bond10_ext.csv`）。
- 状态：`workbench.research.states.compute_states`（与 D2/directional_oos_v1 同机器）；映射预登记：margin_participation→低波动(RV20分位<30)、rp/erp_attrib→高波动(RV20分位>=70)、qschsl→上涨(60日动量>0)。
- edge：`workbench.research.directional.signal_up_rate`，tail_q=0.20、n_boot=1200（与 B2 同参数）；方向锚 = `directional_run._load_directions(AUDIT)` 审计符号，不重选。
- 窗口：滚动 3 年窗步长 6 月（2015-01-01 起，min n=20）+ 日历年轨（min n=15）。
- 幂等：同周重复运行不重复落盘、不重复追加 trial_log（周文件存在性 + entry id 去重）。
- trial_log：每周首跑追加一条 `V3-P9-<week>`，round=V3-P9，append-only。

## 实现

- `workbench/research/trajectory.py`：build_trajectory / _md / _append_trial / run / main（`python -m workbench.research.trajectory [--force] [--now]`）。
- `workbench/research/refresh.py`：周频计划新增 `trajectory` 任务（与 verifiability 同周频触发；run 循环内懒加载调用，异常由既有 run_if_due 降级链兜住）。
- `tests/research_trajectory.py`：12 项断言。

## 证据（2026-12-16）

```text
python -m tests.research_trajectory        → exit 0，ALL PASS（12/12：首跑落盘+trial 恰一条、
                                            append-only 不变量、md 含全部预登记 key、
                                            STATE_LABEL 与 compute_states 对账、
                                            日历年 2015→当年连续、同周幂等）
python -m workbench.research.trajectory --now 2026-12-16
                                            → exit 0，week=2026-W51 落盘
                                            data/research/trajectory/2026-W51.{json,md}
python -c "refresh.plan(now=2026-12-16, force=True)"
                                            → items 含 ['verifiability','trajectory',
                                              'odds_2026Q4','ic_2026Q4','event_2026Q4']
python -m tests.research_golden            → exit 0（P0 重冻结后保持绿）
trial_log：新增条目 V3-P9-2026-W51（append-only，未触碰历史条目）
```

首跑轨迹摘要（生产口径，末窗 edge）：见 `data/research/trajectory/2026-W51.md`；轨迹为语境不替代 directional_oos_v1 正式复考（最早 2028-12-31）。

## 边界

- 周频链当前 due=False（state.last_week=2026-W51 已刷新）；trajectory 任务随下次到期周自动执行。
- 测试会删除并重建当周轨迹文件与同名 trial 条目以测首跑路径——属派生产物幂等语义，历史条目不受影响。