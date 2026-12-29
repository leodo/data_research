# AGENTS.md — 本仓库对所有 AI 协作者与开发者的硬约束

本文件与 [docs/DATA_REPAIR_SPEC.md](docs/DATA_REPAIR_SPEC.md) 同为上位规范；冲突时以规范为准。
任何新功能（含新栏目、新指标、新数据源）涉及数据采集/补充/修复时，必须遵守以下规则，**不得绕过**。

## 数据硬规则

1. **采集只走统一核心**：网络请求经 `workbench.core.throttle`（全局 ≥0.35s/请求）或逐日 `time.sleep(0.35)`；
   源缓存读写优先 `core.get_or_fetch`；写缓存必须 `core.stamp_collected` 登记出处
   （`stamp_manifest` 为兼容别名；派生序列由 `start_site.run_steps._stamp_step_outputs` 补章）。禁止自建第二套采集/节流代码。
2. **新序列准入六步**（见规范「新序列准入清单」）：登记 `workbench.verify.REGISTRY` →
   fetcher 走 core → 写缓存盖章 → DAG 步登记 probe（日频源加 audit）→ 补测试 → 更新 docs。
   漏任何一步，`tests.governance_gate` 会红。
3. **修数只准工具链**：`python -m workbench.verify` 校验、`python -m workbench.repair` 修复
   （隔离不删除 + 走同一套采集函数重采 + 门禁 diff 验收）。**禁止手写/手改任何数据数值**，
   禁止用 AI 生成数值填缓存；verify/repair 自身不写数值（门禁断言）。
4. **死源缓存是孤本**：`mood_qvix.csv`、`fear_greed_qvix_*.csv`（optbbs 不可达）禁删、禁隔离、
   禁整表覆盖削历史；合并只增不减。源不可达时 repair 绝不隔离（已内置守卫）。
5. **data/ 不入库**：全部产物可由构建链重建；昂贵逐股缓存（breadth_prices/crowding_amounts）**不要直接清**。迁移后只允许 `tools/legacy_cleanup.py --apply --yes` 移入 `_legacy_archive`（保留 30 天、可恢复），且必须 stock_daily 覆盖 ≥1000 只、dual=0、30 天未更新。
   目录与可删性见 [docs/DATA_LAYOUT.md](docs/DATA_LAYOUT.md)。
6. **连续性门禁**：日频序列对照官方交易日历审计（`core.audit_daily_continuity`），
   硬缺口判脏重采；插值必须登记审计 json，不得静默填值。
7. **复盘是纯派生层**：`workbench/review/` 只读已落盘产物，零网络、零新序列、不写 `data/mood_*.csv`；
   新增章节 = `catalog.SeriesSpec`（或复用现有序列）+ 一个 `sections/*.py` 插件 + `SECTIONS` 注册一行 +
   `web/review.js` 的 `RV_RENDER` 注册一行 + 契约测试 + 文档；需要新序列时必须回到规则 2 走六步准入。
   `data/review/` 是日期命名的派生产物归档（只增不减），不是源缓存，禁止整表覆盖削历史。

## 提交前必跑（零网络）

```
python -m tests.governance_gate
python -m tests.verify_repair
python -m tests.turnover_gate
python -m tests.data_governance
python -m tests.cb_history_contract
python -m tests.mood_split_contract
python -m tests.verify_fixture
python -m tests.fixtures_check
python -m tests.smoke_static
python -m tests.option_governance
python -m tests.clock_check
python -m tests.core_check
python -m tests.error_budget
python -m tests.manifest_check
python -m tests.truth_check
python -m tests.products_check --fixtures
python -m tests.frontend_check
python -m tests.js_syntax_check
python -m tests.frontend_unit
python -m tests.composite_contract
python -m tests.cache_contract
python -m tests.qivix_guard
python -m tests.page_publish_gate
python -m tests.dag_contract
python -m tests.manifest_contract
python -m tests.verify_report_contract
python -m tests.verify_repair_e2e
python -m tests.paths_check
python -m tests.global_throttle_check
python -m tests.lock_check
python -m tests.ops_check
python -m tests.ops_status
python -m tests.watchdog
python -m tests.security_http
python -m tests.web_compress
python -m tests.security_api
python -m tests.deps_check
python -m tests.option_state_check
python -m tests.frontend_budget
python -m tests.frontend_contract
python -m tests.nav_contract
python -m tests.doc_stats_check
python -m tests.pages_contract
python -m tests.docs_contract
python -m tests.review_contract
python -m tests.narrative_contract
python -m tests.readiness_check
python -m tests.etf_share_contract
python -m tests.module_contract
python -m tests.module_coldstart
python -m tests.data_bundle
python -m tests.storage_contract
python -m tests.point_in_time
python -m tests.adj_contract
python -m tests.base_assets
python -m tests.backtest_guard
python -m tests.a11y_check
python -m tests.css_contract
python -m tests.r7_contract
python -m tests.ci_contract
python -m tests.release_contract
python -m tests.research_registry
python -m tests.research_panel
python -m tests.research_stats
python -m tests.research_seed
python -m tests.research_snapshot
python -m tests.research_integrity
python -m tests.research_oos_spec
python -m tests.research_golden
python -m tests.research_power
python -m tests.research_odds
python -m tests.research_event
python -m tests.research_engine
python -m tests.research_experiment
python -m tests.research_contract
python -m tests.research_walkforward
python -m tests.research_verifiability
python -m tests.research_pooling
python -m tests.research_runner_alt
python -m tests.research_cards
python -m tests.research_consistency
python -m tests.research_coverage
python -m tests.research_coverage_run
python -m tests.research_export
python -m tests.research_directional
python -m tests.factor_formula_golden
python -m tests.research_conditional
python -m tests.research_robustness
python -m tests.research_calibration
python -m tests.research_threshold
python -m tests.research_ledger
python -m tests.research_leadlag
python -m tests.research_regime
python -m tests.research_point_in_time
python -m tests.research_weight_compare
python -m tests.research_cost_layer
python -m tests.research_portfolio_layer
python -m tests.research_reexam
python -m tests.research_expansion_value
python -m tests.research_publish_lag
python -m tests.research_cv
python -m tests.research_composite
python -m tests.research_joint
python -m tests.research_hybrid
python -m tests.research_replicate
python -m tests.us_dark_cleanup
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
python -m tests.smoke
python -m tests.premium_full_recompute
python -m tests.futures_premium_contract
python -m tests.futures_history_gate
python -m workbench.verify --no-network
```

注：CI 无生产数据时 `warn_budget` 用 `--optional` 跳过、`smoke`/`verify --no-network` 仅当 `data/mood_data.json` 存在才跑、`futures_premium_contract`/`premium_full_recompute` 仅当 `data/futures_premium_data.json` 存在才跑（见 ci.yml 条件步骤）；本地有数据时全跑。`fixtures_check`/`futures_history_gate` 用测试夹具运行（无生产数据）。CI 末步另有阻塞门禁 `python -m ruff check workbench tests tools`（钉 `ruff==0.17.6`，零网络），提交前本地跑一遍。

GitHub Actions（`.github/workflows/ci.yml`）在 push/PR 自动跑上述零网络套件（Linux + Windows 双 OS）；
值级 L3 抽样（`verify --sample`，联网节流）留本地手动跑，CI 不覆盖值级漂移——这条边界不要误读为全保证。

## 协作纪律

- 只提交自己授权范围内的改动；他人未提交 WIP 不碰、不顺手重构。
- 结论必须附可证伪证据（命令+退出码/哈希/逐日 diff）；未验证项显式披露，不过度承诺。
- 修复批次结束给逐条结论（代码锚点+证据）与未做清单。
- **定时归属**：数据采集的定时由本程序自己做（`start_site.py` 启动时的
  `start_scheduler` 守护线程，每日 16:10–23:10 每小时 + 00:10 补落后步骤、周六 10:10
  同样跑全量计划（2026-12-18 名实对齐：旧打印称「加查周频」实为全量计划）；
  `--no-schedule` 关闭），**不要**由外部助手（DSH 等）另建调度器
  去驱动本仓库。2026-12-12 用户明确：「数据采集由程序执行的时候程序自己做，
  不要由 dsh 来定时做」。分析类工具（`tools/a2_annual_check.py`、
  `tools/snapshot_cleanup.py`）默认**手动运行**，需要周期性时优先考虑挂进
  程序自身的采集/刷新链，而非新建外部定时器。