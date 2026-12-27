# Findings 修复与复核验收（2026-12-27）

- 日期：2026-12-27
- 实现：本地 Glimmer（glimmer-uncensored）
- 复核 / 验收：lead

本日是发现当天，复核报告先行（见同目录 `findings-recheck-20261227.md`）；本文件记录当日后续实测、修复与验收结果，作为对初次复核的纠偏与落账。原复核表保留审计轨迹，不重写。

## 验收结论

- 本轮代码批次通过。
- 唯一未关闭的集成红项是 `tests.composite_contract`：`fx_fe` 历史修订，需 owner 决定基线，不是本轮故意掩盖。
- 未动 F-5 / F-8 / F-9 / F-12 的结构维护债，未动 F-11 的未跟踪 WIP。

## 改动逐项

| ID | 改动 | 验收 |
|---|---|---|
| F-1 | 新增 REGISTRY `strength_932000_cache` → `strength_zz2000_cache.csv`；README 计数 114→115、强度缓存 5→6 | `manifest_contract` exit=0 |
| F-2 | `audit/transform.py` 删除 5 个统计函数副本，改 `import` 自 `factor_utils`；`fixtures_check` 增加 AST 契约 | `workbench.audit.transform` exit=0；`transform_audit.json` 仅 162 个 `raw_med` 字段因统一为 4 位小数而变化，summary / 其他字段不变 |
| F-3 | `clock()` 改用 `today_tag()`，加跨日 reset 测试；长驻路径修复。`core` 的 import 期 `DATA.mkdir` 与兼容常量按计划保留，不宣称全部 import 副作用已清除 | `clock_check` exit=0 |
| F-4 | `build_own_iv` 改 `import` `option_core` 的 7 个函数，删除本地副本，补身份 / 价格测试 | `own_iv_cache_check` exit=0，`option_governance` exit=0 |
| F-6 | 拆开处理：IV 时点错配修 `px_at` 只接受同日价，缺价返回 `None`。正式 `python -B -m workbench.pipeline.build_own_iv` exit=0，88s，生成 2026-12-27 23:09:37。只改 12-25：hs300 14.72→16.25、zz1000 26.94→30.43、50 12.80→10.48；新增 12-25 zz500 26.69、kcb 43.31、allmarket 16.95；12-24 及以前逐项不变。正式 `build_option_chain` exit=0，97s，`meta.warnings=[]`（此前两项：000852 3.49、000300 1.53），`tests.smoke` exit=0。数据变更来自正式 builder，非手改。composite 的 3.49 不是 IV：最大漂移日 2023-10-27，仅加权输入 `fx_fe` 分位 65.64→40.49，25.15/7.2=3.493 解释；未刷新基线，保留 P1 / 待 owner | `tests.smoke` exit=0；`composite_contract` 保留未关闭 |
| F-7 | `research_golden` 按 `golden.data_date=2026-12-24` 同时截断 `MAT` / `hs` 后再复算，不重冻 fixture | exit=0，max ΔIC / Δp / Δq 均 0 |
| F-10 | `ci_contract` 改全量解析集合，集合 119==119、双向差空；`ci.yml` 去掉“46”过时注释 | exit=0 |

## 验收证据

- 完整按 AGENTS 121 条套件实跑：PASS=120，FAIL=1（唯一 `tests.composite_contract`）。
- AGENTS 不含 ruff；额外 `ruff check workbench tests` exit=0；改动 Python 文件 `ruff` exit=0。
- `git diff --check` exit=0。
- 目标门禁 `manifest_contract`、`fixtures_check`、`clock_check`、`own_iv_cache_check`、`research_golden`、`ci_contract`、`smoke`、`doc_stats_check` 均为 exit=0。
- full `tools` ruff 仍有 93 个错误，只在 6 个未跟踪 WIP 文件（未处理）。

## 未完成 / 待决

- `composite_contract`：需 owner 确认数据基线与 `fx_fe` 修订。
- F-3：legacy import side effects 保留。
- F-5 / F-8 / F-9 / F-12：仅记录，不修。
- F-11：未跟踪 WIP 不动。
- 不提交 git。
- `warn_budget`：首轮读取旧报告曾红，刷新后单独及完整复跑均 exit=0。

以上验收只针对本批次；不要称全仓所有门禁全绿。
