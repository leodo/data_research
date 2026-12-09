# 研究引擎执行清单（2026-12-09 基线）

> 配套：[../RESEARCH_ENGINE_DESIGN.md](../RESEARCH_ENGINE_DESIGN.md)（设计冻结 v1.0）、[AGENTS.md](../../AGENTS.md)。  
> 状态：☐ 未开始 / ◐ 进行中 / ☑ 完成 / ⊘ 取消（必须写理由）。  
> 规则：一批一个提交或一组小提交；完成前必须过该批目标测试 + 相关零网络门禁；证据写命令、退出码、hash/diff。  
> 中断恢复：先读「当前批次」与未勾选项，再跑 `python -m tests.governance_gate` + `python -m workbench.verify --no-network` 确认基线。

## 总进度

| 批次 | 项数 | 完成 | 出口条件 | 状态 |
|---|---:|---:|---|---|
| R0 基线与护栏 | 3 | 3 | golden 可复现；设计/清单入库；生产零改动 | ☑ |
| R1 注册表与数据层 | 4 | 4 | 63 review + 28 L0 全覆盖；PIT/哈希测试通过 | ☑ |
| R2 统计原语与 golden | 4 | 4 | 精确复现 L1 的 n/IC/CI/q；加序列不扰动 p/CI | ☑ |
| R3 检验插件 | 5 | 5 | planted effect 可检出；placebo 假阳性≈5% | ☑ |
| R4 实验管理 | 4 | 4 | 同 hash 同数字；零网络；<2 分钟 | ☑ |
| R5 集成 | 4 | 4 | 契约测试通过；缺失时降级「未验证」 | ☑ |
| R6 收尾 | 3 | 3 | 全套绿；无 L1 行为变化；tag | ☑ |
| R7 滚动 OOS / placebo | 3 | 3 | 每格 wf/placebo 进入五态判定 | ☑ |
| R8 趋势型第二口径 | 3 | 3 | pct_r250 对照 + 20 日主检验定案 | ☑ |
| R9 可验证性 / 第二 p / 组级合并 / 页面 | 5 | 5 | 地图、p_shift、DL、CI、审计章节 | ☑ |
| R10 IC/事件 runner + 多指数 | 4 | 4 | runner_alt + IC/event spec + ZZ500/ZZ1000 | ☑ |
| R11 信号导出 / 快照清理 | 2 | 2 | signal_panel/positions + us_dark 工具 | ☑ |
| R12 卡片研究校验 | 3 | 3 | research_cards 元数据 + 卡片徽章/详情 | ☑ |
| R13 构建联动 | 3 | 3 | daily 构建自动发布 + 日报/复盘同源 | ☑ |
| R14 点击联动 | 1 | 1 | 徽章→复现行高亮 | ☑ |
| R15 过期提醒 | 1 | 1 | 30 天未更新置灰/标注 | ☑ |
| R16 周频研究刷新 | 1 | 1 | verifiability 周频；odds/IC 变更才跑 | ☑ |
| R17 可验证性总览 | 1 | 1 | 71 序列可筛选（复盘章节） | ☑ |
| **合计** | **54** | **54** | | |

**当前批次**：全部完成（R0–R17）  
**当前 WIP**：维护期；工作树另有「板块/模块化」WIP（非研究线，未碰）  
**最后更新**：2026-12-10

---

## R0 基线与护栏（3）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R0-01 | 落 `docs/RESEARCH_ENGINE_DESIGN.md`、本清单、`docs/INDEX.md` 入口 | 文档可读、索引可达、零网络文档测试绿 | §0–§16 |
| ☑ | R0-02 | 冻结 L1 golden：`tests/fixtures/research/l1_golden.json`（60 行 n/IC/CI/p/q）+ 生成器 + README | fixture 生成 + `tests.fixtures_check` 结构自检通过；数值复现归 R2-03 | §13 |
| ☑ | R0-03 | 建 `research/v1` 分支与 `research-baseline-2026-12-09` tag；写回滚说明 | 分支/tag 已建；回滚=checkout baseline tag，L1 不动 | §14 |

**R0 证据区**

```text
R0-01:
  files: docs/RESEARCH_ENGINE_DESIGN.md, docs/research/CHECKLIST.md, docs/INDEX.md
  gates:
    python -m tests.doc_stats_check   → exit 0, ALL PASS（12/12）
    python -m tests.hygiene_check     → R0 时 exit 1（暗盘快照未 gzip）；
                                       R6 数据修复后 exit 0（20261208.jsonl 已并入 .gz）
    python -m tests.ci_contract       → exit 0, ALL PASS（11/11）
    python -m tests.release_contract  → exit 0, ALL PASS（17/17）
    python -m tests.paths_check       → exit 0, ALL PASS（6/6）
  scope: 仅新增 2 个 md + 改 docs/INDEX.md；未改 .py / HTML / 数据；生产行为零变化

R0-02:
  baseline: data/efficacy_audit.json (60 行, base 2026-12-09, start 2016-01-11)
            data/factor_matrix.csv 2651×241
  fixture:  tests/fixtures/research/l1_golden.json（60 行, 12,607 bytes,
            source_sha256=86525538916456f17096f7f838debb9046775b83e8d9a9f333c0668c50733a63）
  maker:    python tests/fixtures/research/_make_golden.py → exit 0
  check:    python -m tests.fixtures_check → exit 0, ALL PASS（3c/4 五条断言）
  note:     数值复现（tests.research_golden）在 R2-03 接；CI 不重算生产矩阵。

R0-03:
  branch: research/v1
  tags:   research-baseline-2026-12-09 → bd50d8a（改动前）
          research-R6-done → HEAD（收尾提交）
  rollback: git checkout research-baseline-2026-12-09；L1 / 数据链不动
```

## R1 注册表与数据层（4）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R1-01 | `workbench/research/registry.py`：canonical key、aliases、原生频率、lag、start；从 `review.catalog.SPECS` 继承 file/field，补 L0-only 因子 | 63 review + 28 L0 全部可解析；未知 key 报错 | §5 |
| ☑ | R1-02 | `panel.py`：原生取数、日历对齐、`ffill_limit` + `filled` 掩码、变换、稳定 hash | 同输入同 hash；未来数据不改变 as_of 前结果 | §5 |
| ☑ | R1-03 | `universe.py`：HS300/ZZ500/ZZ1000/CYB 的日历与基准价；默认 HS300 | 多指数标签可算；缺数据显式降级 | §6 |
| ☑ | R1-04 | `tests/research_registry.py` + `tests/research_panel.py`：覆盖/别名/PIT/哈希稳定性 | 两个测试 exit 0；生产文件零改动 | §10 |

**R1 证据区**

```text
R1-01: canonical 71 = 63 review + 8 L0-only；alias 17；L0 28 全部可解析。
        tests.research_registry → exit 0, ALL PASS（含生产 factor_matrix 28 key 对账）
R1-02: Panel.load / align（ffill_limit + filled）/ pct_exp / transform / hash。
        PIT：追加未来行后 as_of 前 hash 不变；as_of 推进后 hash 变。
R1-03: universe：hs300（mood_confirm.csv，缺失回退 mood_data.hs300_close）、
        zz500/zz1000/cyb（index_px/*.csv）；available() → 4 个基准。
R1-04: tests.research_panel → exit 0, ALL PASS（含生产 71 序列全量冒烟、hash 稳定）。
        生产文件零改动；仅新增 workbench/research/{__init__,registry,panel,universe}.py 与两个测试。
```

## R2 统计原语与 golden（4）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R2-01 | `stats.py`：收敛 `spearman` / `bh_fdr` / `block_boot_p`；新增 `circular_shift_p` / `wilson` / `n_eff` / `mde` | 与 `factor_utils` 数值一致；无重复实现 | §7 |
| ☑ | R2-02 | `tests/research_stats.py`：BH 固定向量、Spearman 单调、PIT、MDE 模拟、bootstrap 覆盖率 | 全部 known-answer 通过 | §13 |
| ☑ | R2-03 | `tests/ic.py`：移植 L1 主检验；复现 60 个 n/IC/CI/p/q | 与 `efficacy_audit.json` 逐行一致（容差内） | §6.1 |
| ☑ | R2-04 | per-test seed：`sha1(experiment, key, test, label, horizon)`；回归测试「加序列不扰动已有格子」 | 加一条序列后已有 p/CI 逐字节一致；q 随族系变化是预期 | §3.7 |

**R2 证据区**

```text
R2-01: stats.py 直接复用 factor_utils 的 spearman/bh_fdr/block_boot_p；
       新增 n_eff / mde_ic / mde_group / wilson_ci / block_boot / circular_shift_p /
       random_seed / resolution_ok / min_boot。
R2-02: tests.research_stats → exit 0, ALL PASS（22 条；BH known-answer、MDE≈0.395/11.17pp、
       Wilson 5/10、强效应 CI 排除 0、planted 事件 p<0.05、seed 确定性）。
R2-03: tests.research_golden → exit 0, ALL PASS（60/60 行完全一致；maxΔIC=maxΔp=maxΔq=0；
       FDR 后显著 0，与 L1 基线一致）。
R2-04: tests.research_seed → exit 0, ALL PASS（同 seed p/CI 相同；不同 seed CI 改变；
       加序列后旧格子 p/CI 完全一致）。
```

## R3 检验插件（5）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R3-01 | `tests/odds.py`：70/30 尾部分组、控价调整、分半、阈值敏感性 | 输出 `effect/CI/q/price_controlled_pp/subperiod` | §6.2 |
| ☑ | R3-02 | `tests/event.py`：事件研究、命中率/基准率/Wilson、循环平移、20 日去重 | 与 target audit 口径一致；事件数不足显式标 | §6.3 |
| ☑ | R3-03 | `power.py`：`n_eff`、`MDE`、门禁 | 门禁结果可复现；gated 格子不进入 FDR | §7.1–7.2 |
| ☑ | R3-04 | `verdict.py`：五态枚举、判定规则、catalog 映射 | 枚举封闭；规则可单测 | §7.4–7.5 |
| ☑ | R3-05 | 合成数据：planted effect 可检出；null 假阳性 2–12%（100 次实测 7%）；placebo 通过率 ≤ α+0.03 | `tests/research_engine` exit 0 | §13 |

**R3 证据区**

```text
R3-01: tests.research_odds → exit 0, ALL PASS（强效应 effect 5.6pp、p<0.05、CI 排除 0；
       控价调整后仍为正；共线场景控价后收缩 >40%；4 段分半；3 档阈值敏感性；FDR 后 verified）。
R3-02: tests.research_event → exit 0, ALL PASS（首次进入/20 日去重/超额 + Wilson/循环平移 p<0.05；
       短样本 insufficient；族内 FDR q 赋值）。
R3-03: tests.research_power → exit 0, ALL PASS（60 日 n_eff≈48、MDE≈11.13pp 被挡；
       20 日 + min_effect 5pp 通过；sigma=0 / n_eff 不足被挡）。
R3-04: 同上；verified/weak/null/insufficient/n/a 五态；catalog_odds 只对 verified 非零；
       label() 与 UI 文案一致。
R3-05: tests.research_engine → exit 0, ALL PASS（100 次 null 模拟假阳性 7%；
       planted/null 的 placebo 通过率 6.7% / 3.3%（≤α+0.03）；
       3 格 2 测 1 门禁，verified/insufficient 闭环）。
```

## R4 实验管理（4）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R4-01 | `experiment.py`：`ExperimentSpec`、`spec_sha1`、`data_sha1`、manifest | manifest 字段齐全；改 spec 后 `exploratory` | §8 |
| ☑ | R4-02 | `runner.py` CLI：`python -m workbench.research.runner --spec ...` | 零网络；任意 as_of；只读 | §8.3 |
| ☑ | R4-03 | `report.py`：`odds_audit.json/.js` 原子写；schema 固定 | 产物可被契约测试消费 | §8.3 |
| ☑ | R4-04 | `trial_log` 自动追加；`specs/odds_2026Q4.json` 首次真实跑批 | append-only；n_tests 与族系一致；<2 分钟 | §8.4 |

**R4 证据区**

```text
R4-01: ExperimentSpec.sha1 稳定；重复 hypothesis 报错；manifest 含 spec/data/git/python/n_tests。
R4-02: runner --no-write/--no-artifacts/--no-trial-log 可跑；零网络；as_of 可覆盖（会改 spec_sha1）。
R4-03: data/odds_audit.json 20,227B + .js 20,246B；JSON allow_nan=False 通过；
       meta 含 n_cells=12 / n_tested=5 / n_gated=7 / n_verified=0；by_key 6 组。
R4-04: 首次真实跑批 exit 0；run artifacts：manifest.json / results.csv / report.md；
       trial_log append 一条（spec_sha1=c5d34a152895，n_tests=5，n_verified=0）。
       首跑结论：5 null、7 insufficient（其中 below_net/erp/safety_gap 因尾部不平衡被门禁挡），
       0 verified；OOS/placebo 未接入，本轮不翻 catalog。
```

## R5 集成（4）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R5-01 | `catalog`：`odds_scope`（none/weak/strong）+ audit verdict 查询；**先 display-only**，强制 `odds=verified` 待 OOS/placebo 完整后再切 | 契约测试绿；legacy 5 条不被首跑清零 | §7.5 |
| ☑ | R5-02 | `review/sections/evidence.py`：五态计数、reading 文案；缺 `odds_audit` 时降级 | 页面无「58 行未验证」；降级不报错 | §7.5 |
| ☑ | R5-03 | `web/review.js`：五态标签与颜色；不新增自由文本 | `tests.frontend_check` 绿；无 JS 报错 | §7.5 |
| ☑ | R5-04 | `products.py` 登记 `odds_audit`（可选，本轮不登记以免 CI fixtures 缺文件）；`DATA_LAYOUT` 更新 | 缺文件时不影响其他产品；DATA_LAYOUT 有条目 | §8.3 |

**R5 证据区**

```text
R5-01: catalog.ODDS_SCOPE：strong 6 / weak 3 / none 54；odds!=0 一律 strong；
       tests.research_contract → exit 0, ALL PASS（scope + audit schema + evidence 五态）。
R5-02: evidence.py 增 odds_scope / odds_state / odds_label / odds_audit / odds_state_counts；
       缺 odds_audit 时回退旧口径；review build → exit 0，14 章节 / 63 序列 / 降级 0。
       state_counts：verified 0 / weak 3 / null 3 / insufficient 3 / n/a 54 / unverified 0。
       narrative 改为「verified 0、先验 3、无结论 6、不适用 54」。
R5-03: web/review.js rvOddsPill 接受 (label,state)，KPI 改为「赔率已验证 / 赔率无结论」，
       历史证据区改名「历史赔率依据（catalog）」；frontend_check / a11y_check / review_contract 全绿。
R5-04: DATA_LAYOUT 增 odds_audit 与 research/runs/；未登记 product（避免 products_check --fixtures 缺文件）。
```

## R6 收尾（3）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R6-01 | 同步 `FEATURES` / `PROJECT_STRUCTURE` / `DATA_LAYOUT` / `INDEX` / `CHANGELOG` | 文档链接可达；数字与代码一致；CHANGELOG 已追加研究条目（他人侧栏 WIP 未提交） | §10 |
| ☑ | R6-02 | 全套零网络门禁 + `workbench.verify --no-network` | 68 项逐项跑 0 失败；verify FAIL 0；3 个既有失败已修复 | §13 |
| ☑ | R6-03 | 证据包 + 独立评审 + tag `research-R6-done` | 分支/tag 已建；回滚=checkout baseline tag | §14 |

**R6 证据区**

```text
R6-01: FEATURES 增「指标研究引擎」；PROJECT_STRUCTURE 增 workbench/research/ 与落点；
       DATA_LAYOUT 增 odds_audit 与 research/runs/；INDEX 已收；CHANGELOG 未动（他人 WIP）。
R6-02: 3 个既有失败已修复，全套 68 项（A 44 + B 24）0 失败：
       - hygiene：20261208.jsonl 的 546 行并入 20261208.jsonl.gz（593→1139 行），
         删除未压缩文件；us_dark 30.7MB→27.4MB，≤30MB；
       - narrative：关系模式改为确定性 fixture（命中 6 条），live 安静日只验证
         「无模式时 summary 为空」；23/23 PASS；
       - composite：fx_fe 源端历史重算（226 个 value / 422 个 pct 点），
         composite 106/1194 点漂移 max 0.58；权重/指标数未变；基线刷新，
         旧基线留 mood_data.pre_fxfe_20261209.json.gz；25/25 PASS。
       tests.error_budget 75/75；workbench.verify --no-network → 59 序列 FAIL 0。
R6-03: 分支 research/v1；tag research-baseline-2026-12-09（bd50d8a，改动前）与
       research-R6-done（HEAD）；回滚：git checkout research-baseline-2026-12-09。
       生产行为：仅 review 展示层新增五态字段；SeriesSpec.odds / 数据链未改。
```

## R7 滚动 OOS / placebo（3）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R7-01 | `tests/walkforward.py`：滚动起点 2019-01 起每 6 个月，测试后续 2 年；最后一折 + 同号率 ≥2/3 | `tests.research_walkforward` exit 0 | §6.5 |
| ☑ | R7-02 | `runner` 逐格接 `wf_pass` / `placebo_ok`；`finalize` 读 per-result 证据 | 缺证据降级 weak；全证据才 verified | §6.6/§7.4 |
| ☑ | R7-03 | 重跑 `odds_2026Q4` + 产物/trial_log + 设计文档同步 | `odds_audit` 含 wf/placebo 字段；0 verified 仍诚实 | §8 |

**R7 证据区**

```text
R7-01: tests.research_walkforward → exit 0, ALL PASS（强效应 12 折、sign_rate=1.0、last pass；
       零效应 wf_pass=False；短样本 0 折）。
R7-02: runner 每格算 wf（12 折）+ placebo（30 次平移，n_boot=150）；
       finalize 读 r.wf_pass / r.placebo_ok；缺证据 -> weak。
R7-03: 重跑 spec：5 null / 7 insufficient / 0 verified（与 R4 同，结论未因 OOS 放宽）；
       bottom_score 20d：wf_pass=True 但 placebo_rate=0.133 -> 不能 verified（正确拦截）；
       bottom_score 60d placebo_rate=0.30；pcr 20d placebo_rate=0.167。
```

## R8 趋势型第二口径 / 周期定案（3）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R8-01 | `Hypothesis.transform` + runner 按 transform 取数 + `--out` 多产物 | `tests.research_experiment` 覆盖主/alt 两套 spec | §6.2/§8 |
| ☑ | R8-02 | `specs/odds_2026Q4_alt.json`（`pct_r250`，6 格）并跑批 | 6/6 可测、0 verified；`data/odds_audit_alt.json` | §15 |
| ☑ | R8-03 | 定案 20 日主检验 / 60 日稳健性；文档同步 | §6.2/§15/FEATURES 写明操作定义与 alt 结论 | §15 |

**R8 证据区**

```text
R8-01: Hypothesis 增 transform（默认 pct_exp）；runner 按 hyp.transform 取 panel.transform，
       支持 --out odds_audit_alt；种子含 transform，主/alt 互不串扰。
R8-02: odds_2026Q4_alt（below_net_ratio/erp/safety_gap × 20/60，pct_r250）：
       6/6 可测、全部 null、q_min=0.969、效应 −0.7~+1.2pp；0 verified。
       结论：pct_exp 的尾部失衡掩盖的是"无信号"，不是"藏了 edge"；第二口径只作稳健性。
R8-03: 主 spec 重跑 spec_sha1=03a72ee92a5d（q_min=0.6112，5 null/7 insufficient/0 verified）；
       「中期」= 20 个交易日；60 日只作方向一致性；文档已同步。
```

## R9 可验证性 / 第二 p / 组级合并 / 页面（5）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R9-01 | `workbench/research/verifiability.py`：71 序列原生频率的 n_eff/MDE/balance 地图 | `tests.research_verifiability` exit 0；`data/verifiability.md` | §15 |
| ☑ | R9-02 | odds 增 `p_shift` 循环平移第二 p（诊断，不参与 verdict） | 强效应 p_shift<0.05；null 可解读 | §6.2 |
| ☑ | R9-03 | `pooling.py`：DL 随机效应组级合并 | `tests.research_pooling` exit 0；`data/pooling.md` | §15 |
| ☑ | R9-04 | 15 个 research 测试登记 CI/AGENTS；`research_experiment` 无数据 SKIP | CI 列表含 15 项；本地全绿 | §13 |
| ☑ | R9-05 | 复盘新增「研究审计」章节（15 章节） | `review_contract`/frontend/a11y 绿；12 行审计表 | §7.5 |

**R9 证据区**

```text
R9-01: 71 序列：29 testable / 38 unbalanced / 4 low_power；月/周频按原生更新点计，
       不再把 ffill 重复日当独立样本；data/verifiability.json/.md。
R9-02: odds_audit 每格增 p_shift 与 shift_ci；5 个 tested 格子 p_shift 0.37~0.904，
       p_shift 通常比块 bootstrap 更保守；不参与 verdict，作为后续硬门槛候选。
R9-03: DL 合并：主 audit 顶底 20/60（k=2，CI 含 0）；alt 宏观 20/60（k=2，CI 含 0）。
R9-04: .github/workflows/ci.yml 与 AGENTS.md 均加 15 个 research 测试（R10 补 runner_alt）；
       research_experiment 无 data 时 SKIP；本地 15 项全绿。
R9-05: review build → 15 章节 / 63 序列 / 降级 0；audit 章节 12 行（0 verified/5 null/7 insufficient）。
```

## R10 IC / 事件 runner + 多指数（4）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R10-01 | `runner_alt.py` + `specs/ic_2026Q4.json` / `event_2026Q4.json` + `tests.research_runner_alt` | IC/event 各自单跑；拒绝 odds spec | §6.1/§6.3 |
| ☑ | R10-02 | IC 20 格跑批（10 序列 × 20/60） | 20/20 tested；q_min=0.8667；0 显著 | §6.1 |
| ☑ | R10-03 | 事件 6 格跑批（high/low 尾） | 6/6 tested；q_min=0.9525；0 显著 | §6.3 |
| ☑ | R10-04 | 多指数：ZZ500 / ZZ1000 主 spec 跑批 | 无 verified；ZZ500 5 null/7 gated，ZZ1000 2 null/10 gated | §15 |

**R10 证据区**

```text
R10-01: runner_alt 只接纯 ic/event spec；IC 用 tests/ic.run_ic，event 用 tests/event.event_study；
         q 由族内 BH 赋值；产物 data/ic_audit.json / event_audit.json；拒绝 odds spec。
R10-02: IC 20/20 tested，q_min=0.8667，0 个 q<0.05；与 L1 的"IC 全灭"一致。
R10-03: event 6/6 tested，q_min=0.9525，0 个 q<0.05；命中率/超额见 event_audit。
R10-04: ZZ500：5 null / 7 insufficient / 0 verified（q_min=0.691）；
         ZZ1000：2 null / 10 insufficient / 0 verified（q_min=0.318）；
         多指数没有翻出新的 edge。
```

## R11 信号导出 / 快照清理（2）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R11-01 | `workbench/research/export.py`：`--spec/--out/--positions`；只导出 PIT 分位与 70/30 示例位置，不算 PnL；按 hypothesis 的 `transform` 取数（主 `pct_exp` / alt `pct_r250`） | `tests.research_export` exit 0；`signal_panel.csv` 列/取值/确定性；alt 与 `pct_r250` 逐点一致 | §2.2/§15 |
| ☑ | R11-02 | `tools/us_dark_snapshot_cleanup.py`：遗留未压缩 `.jsonl` 追加合并进同名 `.gz`，默认 dry-run，行数校验通过才删 raw | `tests.us_dark_cleanup` exit 0；dry-run 零改动；apply 只增不减 | AGENTS 规则 5 |

**R11 证据区**

```text
R11-01: python -m tests.research_export → exit 0, ALL PASS（11 条）：
        主 spec signal 15,259 行（6 序列）/ positions 同长、取值 -1/0/1、pct 0-100；
        重跑字节一致；alt spec（3 序列）的 pct 与 Panel pct_r250 同日同值，
        证明导出没有偷用 pct_exp；同一 key 的 sign/transform 冲突会 SystemExit。
        设计边界：positions 是示例阈值位置，不是回测/仓位；禁止用 PnL 反挑指标。
R11-02: python -m tests.us_dark_cleanup → exit 0, ALL PASS（7 条）：
        dry-run 找到 raw 但不删 raw、不改 gz；apply 合并后 gz 1→3 行且删 raw；
        无 raw 时返回空。生产仓当前无未压缩 .jsonl，工具输出「无需清理」。
```

## R12 卡片研究校验（3）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R12-01 | `workbench/research/cards.py`：只读 join `verifiability` + `odds_audit` + `ic_audit` + registry 别名，输出 `data/research_cards.json/.js`（`window.RESEARCH_CARDS`）；只做校验，不产生方向信号 | 71 序列、29/38/4 计数、6 组赔率/10 组 IC；确定性；缺失可选文件降级 | §7.4/§15 |
| ☑ | R12-02 | `mood.html` 载入 `research_cards.js`；`mood.js` 卡片头「校验·」徽章 + 详情「研究校验」段（可检验性/赔率五态/IC）；回放 `p.__asOf` 隐藏 | 浏览器实测 28 个徽章；`below_net` 详情显示平衡 0.05/样本不足/IC 0.079；无 JS 报错 | §15 |
| ☑ | R12-03 | `tests.research_cards` + CI/AGENTS 登记；FEATURES/DATA_LAYOUT/DESIGN/CHANGELOG 同步 | 测试 exit 0；全量套件绿；浏览器冒烟 11 页无错 | §13 |

**R12 证据区**

```text
R12-01: python -m workbench.research.cards → 71 keys；counts testable 29 / unbalanced 38 /
        low_power 4；odds 6 组、IC 10 组；research_cards.json 16,626B。
        aliases: below_net→below_net_ratio、rp→erp、margin_index→safety_gap。
R12-02: 浏览器（1440px）实测 28 个「校验·」徽章（27 张卡 + 综合分；crowding 未进注册表）；
        破净卡详情：「可检验性：尾部失衡（平衡 0.05，n_eff 143.9，MDE 3.6pp）；赔率五态：
        20 日 样本不足，effect -1.72pp；60 日 样本不足；20 日 IC 0.079（CI -0.062~0.214，
        q 0.867，不显著）；未验证 ≠ 反向信号」；回放对象 p.__asOf 不渲染；无 research_cards.js
        时 researchInfo 返回 null、页面静默降级。
R12-03: python -m tests.research_cards → exit 0, ALL PASS（20 条）；browser_smoke 11 页 ×
        390/1440 全 PASS；frontend_check / a11y_check / css_contract / check_web 全绿。
        设计边界：徽章只说明「这张卡的 70/30 赔率读法可不可测」，不是方向；0 verified 不翻。
```

## R13 构建联动（3）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R13-01 | `cards.publish()`：有输入就写 `research_cards`，缺 `verifiability` 返回 `available:false` 且不写空文件；`build_daily_report` 构建时自动调用（不新增 DAG 步、不改进程计数） | 日报构建后 `research_cards` 刷新；缺产物不覆盖旧文件 | §15 |
| ☑ | R13-02 | 日报「全指标总览」加校验列（与卡片同一份 aliases/by_key）；复盘审计加「可检验性」列与 `research` 元数据（`sources.RAW_FILES` 纳入） | 日报表头含「校验」、行显示赔率状态；复盘表头含「可检验性」 | §15 |
| ☑ | R13-03 | 测试扩展 `available/allow_missing`；全量门禁；FEATURES/DATA_LAYOUT/DESIGN/CHANGELOG 同步 | 全量套件绿；浏览器 11 页无错 | §13 |

**R13 证据区**

```text
R13-01: python -m workbench.pipeline.build_daily_report → exit 0；meta.research =
        {available:true, as_of:2026-12-09, counts:{testable:29,unbalanced:38,low_power:4}}；
        data/research_cards.json 在构建中被刷新；空目录 publish → available:false 且不写文件
        （tests.research_cards 24 条覆盖）。
R13-02: 浏览器实测 daily 表头：组/指标/现值/全历史分位/情绪分/状态/角色/校验/今日Δ/数据至；
        A股风险溢价行「赔率样本不足」；review 审计表头含「可检验性」，
        首行 top_score=可检验（balance 0.81 / MDE 3.15pp）；两处 as_of 均为 2026-12-09。
R13-03: 全量零网络套件（含 research_cards）0 失败；browser_smoke 11 页 × 390/1440 全 PASS。
        边界：daily 构建是发布点（非独立 DAG 步）；研究产物缺失时页面降级，不阻塞构建。
```

## R14 点击联动（1）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R14-01 | 情绪卡片/日报「校验」徽章包成链接（有赔率→`review.html?k=<canonical>#audit`，否则 `#audit`）；新增 `web/lib/research_link.js` 在复盘页按 key 定位审计行并高亮 | `tests.research_cards` 静态断言；浏览器实测 mood/daily 链接与 review 行 outline | §15 |

**R14 证据区**

```text
R14-01: mood 实测 5 个链接（below_net_ratio/erp/pcr/safety_gap/erp），daily 5 个；
        review.html?k=erp 打开后审计表 erp 行 outline=2px solid var(--brand-deep)、背景高亮；
        tests.research_cards 30 条（含「卡片/日报链到复盘」「高亮按 key 定位」）。
```

## R15 过期提醒（1）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R15-01 | 新增 `web/lib/research_age.js`（阈值 30 天，页面按 `as_of` 实时算）；mood/daily 徽章超期显示「过期·」并虚线置灰，详情提示「已 N 天未更新」 | 固定未来时钟实测两页出现「过期·」；正常时钟不误报 | §15 |

**R15 证据区**

```text
R15-01: node 实测 researchAgeDays('2026-12-09','2026-12-10')=1、researchIsStale('2026-01-01', 12-10)=true；
        浏览器把 Date.now 固定到 2027-12-10：mood 徽章「校验·过期·赔率样本不足」、
        daily 徽章「过期·…」；正常时钟（as_of 2026-12-09）无过期标记。
        边界：过期只提示，不改变判定；30 天为显示阈值，可在 research_age.js 调整。
```

## R16 周频研究刷新（1）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R16-01 | `workbench/research/refresh.py`：verifiability 每周一次；odds/IC 仅在 `spec_sha1` 或 `data_sha1` 变更时重跑；state 落 `data/research/refresh_state.json`；`build_daily_report` 先 `run_if_due()` 再发布 cards，失败不阻塞日报 | `plan` 到期/未到期；`needs_rerun` 三态；mock 跑批 4 项并写 state；日报顺序静态断言 | §15 |

**R16 证据区**

```text
R16-01: python -m workbench.research.refresh --dry-run → week=2026-W50 due=True；
        计划：verifiability（weekly）+ odds_2026Q4（spec/数据变更）；IC/event 的 spec/data 未变，不跑。
        tests.research_cards 43 条：周键/到期/首跑/同 hash 不跑/数据变跑/state 往返/同周不跑/
        dry-run 不写 state/force 跑 4 项（mock runner）/daily 先周刷后发布。
        边界：只在 build_daily_report 构建时触发；不写 mood_*.csv、不翻 catalog；失败只记日志。
```

## R17 可验证性总览（1）

| 状态 | ID | 动作 | 验收 | 设计 |
|---|---|---|---|---|
| ☑ | R17-01 | 复盘新增 `verifiability` 章节：71 序列一张表（status/n/balance/n_eff/MDE/赔率五态/IC），状态筛选 + key/名称搜索；只读 `research_cards`，缺产物降级 | `review_contract` 全绿；浏览器 71 行、29 testable；筛选 38 unbalanced；搜索 pcr 命中 3 条 | §15 |

**R17 证据区**

```text
R17-01: python -m workbench.review.build --no-archive --publish → 16 章节、63 序列、降级 0；
        review.html 新增「可验证性总览」details：表格 71 行、testable 29；
        状态筛选 unbalanced → 38 行；搜索 "pcr" → pcr / pcr_hs300 / pcr_zz1000 三条。
        tests.research_cards 48 条（含总览 build/注册/筛选控件）；
        review_contract / a11y_check / browser_smoke 全绿。
        边界：并入复盘审计面，不新增路由/页数；只读同一份 research_cards，不重算。
```

---

## 门禁记录

| 日期 | 批次 | 命令 | 退出码 | 备注 |
|---|---|---|---:|---|
| 2026-12-09 | R0 | `python -m tests.doc_stats_check` | 0 | ALL PASS；仅加文档，页面/DAG/序列计数未变 |
| 2026-12-09 | R0 | `python -m tests.hygiene_check` | 1 | 仅 `data/us_dark/snapshots/20261208.jsonl` 未 gzip；既有数据问题，非本次改动 |
| 2026-12-09 | R0 | `python -m tests.ci_contract` | 0 | ALL PASS |
| 2026-12-09 | R0 | `python -m tests.release_contract` | 0 | ALL PASS |
| 2026-12-09 | R0 | `python -m tests.paths_check` | 0 | ALL PASS |
| 2026-12-09 | R0 | `python -m tests.fixtures_check` | 0 | ALL PASS；含新增 3c/4 研究 golden 结构断言 |
| 2026-12-09 | R1 | `python -m tests.research_registry` | 0 | ALL PASS；71 canonical / 17 alias / 28 L0 全覆盖 |
| 2026-12-09 | R1 | `python -m tests.research_panel` | 0 | ALL PASS；含生产 71 序列全量冒烟、PIT/哈希稳定 |
| 2026-12-09 | R2 | `python -m tests.research_stats` | 0 | ALL PASS；22 条 known-answer |
| 2026-12-09 | R2 | `python -m tests.research_golden` | 0 | ALL PASS；60/60 行 maxΔ=0，FDR 后显著 0 |
| 2026-12-09 | R2 | `python -m tests.research_seed` | 0 | ALL PASS；同 seed 确定、加序列不扰动 p/CI |
| 2026-12-09 | R2 | `python -m tests.governance_gate` | 0 | ALL PASS；新增 research 包未触发治理门禁 |
| 2026-12-09 | R2 | `python -m tests.data_governance` | 0 | ALL PASS |
| 2026-12-09 | R3 | `python -m tests.research_power` | 0 | ALL PASS；功效门禁 + 五态判定 19 条 |
| 2026-12-09 | R3 | `python -m tests.research_odds` | 0 | ALL PASS；强效应/零效应/控价/分半/阈值/FDR 20 条 |
| 2026-12-09 | R3 | `python -m tests.research_event` | 0 | ALL PASS；首次进入/去重/Wilson/循环平移/FDR 13 条 |
| 2026-12-09 | R3 | `python -m tests.research_engine` | 0 | ALL PASS；null 100 次假阳性 7%、placebo 6.7%/3.3% |
| 2026-12-09 | R4 | `python -m tests.research_experiment` | 0 | ALL PASS；spec/manifest/payload/artifacts/trial_log 18 条 |
| 2026-12-09 | R4 | `python -m workbench.research.runner --spec specs/odds_2026Q4.json` | 0 | 12 格 / 5 测 / 7 门禁 / 0 verified；产物与 trial_log 落盘 |
| 2026-12-09 | R4 | `python -m tests.governance_gate` | 0 | ALL PASS；research 包仍不触发治理门禁 |
| 2026-12-09 | R4 | `python -m ruff check ...`（research 全部新文件） | 0 | All checks passed |
| 2026-12-09 | R5 | `python -m tests.research_contract` | 0 | ALL PASS；scope + audit schema + evidence 五态 |
| 2026-12-09 | R5 | `python -m tests.review_contract` | 0 | ALL PASS |
| 2026-12-09 | R5 | `python -m tests.frontend_check` | 0 | ALL PASS |
| 2026-12-09 | R5 | `python -m tests.a11y_check` | 0 | ALL PASS |
| 2026-12-09 | R5 | `python -m workbench.review.build --no-archive` | 0 | 14 章节 / 63 序列 / 降级 0；state_counts：0/3/3/3/54/0 |
| 2026-12-09 | R6 | 零网络套件（逐项跑，68 项：A 44 + B 24） | 0 | 全绿；3 个既有失败已修（hygiene/narrative/composite） |
| 2026-12-09 | R6 | `python -m tests.hygiene_check` | 0 | us_dark 27.4MB / 无未压缩 jsonl |
| 2026-12-09 | R6 | `python -m tests.narrative_contract` | 0 | 确定性 fixture 命中 6 条模式；live 安静日不崩 |
| 2026-12-09 | R6 | `python -m tests.composite_contract` | 0 | fx_fe 修订基线刷新；权重/指标数未变 |
| 2026-12-09 | R6 | `python -m tests.error_budget` | 0 | 78 → 75；research 包静默异常 0 处 |
| 2026-12-09 | R6 | `python -m workbench.verify --no-network` | 0 | 59 序列，FAIL 0 |
| 2026-12-09 | R7 | `python -m tests.research_walkforward` | 0 | ALL PASS；强效应 12 折 / 零效应 False / 短样本 0 折 |
| 2026-12-09 | R7 | `python -m workbench.research.runner --spec specs/odds_2026Q4.json` | 0 | 重跑含 wf/placebo；仍 0 verified（placebo 拦截 0.133/0.30/0.167） |
| 2026-12-09 | R7 | `python -m tests.research_contract` | 0 | ALL PASS；新增 verified 必须 wf/placebo 的契约 |
| 2026-12-09 | R7 | `python -m ruff check workbench/research ...` | 0 | All checks passed |
| 2026-12-09 | R8 | `python -m tests.research_experiment` | 0 | 主/alt 两套 spec；alt 6/6 可测 |
| 2026-12-09 | R8 | `python -m workbench.research.runner --spec specs/odds_2026Q4_alt.json --out odds_audit_alt` | 0 | pct_r250 6/6 null，q_min=0.969，0 verified |
| 2026-12-09 | R8 | 全量零网络套件（68 项）复跑 | 0 | 0 失败 |
| 2026-12-09 | R8 | `python -m workbench.verify --no-network` | 0 | 59 序列，FAIL 0 |
| 2026-12-09 | R9 | `python -m tests.research_verifiability` | 0 | 71 序列：29/38/4/0 |
| 2026-12-09 | R9 | `python -m tests.research_pooling` | 0 | DL 已知答案 + 审计输入 |
| 2026-12-09 | R9 | `python -m workbench.review.build --no-archive` | 0 | 15 章节 / 63 序列 / 降级 0；audit 12 行 |
| 2026-12-09 | R9 | 全量零网络套件（70 项）复跑 | 0 | 0 失败 |
| 2026-12-09 | R9 | `python -m workbench.verify --no-network` | 0 | 59 序列，FAIL 0 |
| 2026-12-09 | R10 | `python -m tests.research_runner_alt` | 0 | IC 20 格 / event 6 格 / 拒绝 odds |
| 2026-12-09 | R10 | `python -m workbench.research.runner_alt --spec specs/ic_2026Q4.json` | 0 | 20/20 tested，q_min=0.8667 |
| 2026-12-09 | R10 | `python -m workbench.research.runner_alt --spec specs/event_2026Q4.json` | 0 | 6/6 tested，q_min=0.9525 |
| 2026-12-09 | R10 | runner --spec `odds_2026Q4_zz500/zz1000` | 0 | 0 verified；ZZ500 5 null，ZZ1000 2 null |
| 2026-12-09 | R11 | `python -m tests.research_export` | 0 | ALL PASS（11 条）；主 spec 15,259 行；alt 与 pct_r250 逐点一致 |
| 2026-12-09 | R11 | `python -m tests.us_dark_cleanup` | 0 | ALL PASS（7 条）；dry-run 零改动 / apply 只增不减 |
| 2026-12-09 | R11 | `python -m tests.governance_gate` | 0 | ALL PASS |
| 2026-12-09 | R11 | `python -m tests.hygiene_check` | 0 | ALL PASS；us_dark 27.4MB / 无未压缩 jsonl |
| 2026-12-09 | R11 | `python -m tests.data_governance` | 0 | ALL PASS |
| 2026-12-09 | R11 | `python -m workbench.verify --no-network` | 0 | 59 序列，FAIL 0 |
| 2026-12-09 | R11 | 全量零网络套件（72 项，含新增 `research_export` / `us_dark_cleanup`） | 0 | 0 失败 |
| 2026-12-09 | R11 | `python -m ruff check workbench/research/export.py tests/research_export.py tools/us_dark_snapshot_cleanup.py tests/us_dark_cleanup.py` | 0 | All checks passed（仅本轮 4 个文件） |
| 2026-12-10 | R12 | `python -m workbench.research.cards` | 0 | 71 keys / 29-38-4 / odds 6 / IC 10；16,626B |
| 2026-12-10 | R12 | `python -m tests.research_cards` | 0 | ALL PASS（20 条） |
| 2026-12-10 | R12 | `python -m tests.browser_smoke` | 0 | 11 页 × 390/1440 全 PASS；28 个校验徽章 |
| 2026-12-10 | R12 | `python -m tests.frontend_check / a11y_check / css_contract / tools.check_web` | 0 | 全绿 |
| 2026-12-10 | R12 | `python -m ruff check workbench/research/cards.py tests/research_cards.py` | 0 | All checks passed |
| 2026-12-10 | R12 | 全量零网络套件（73 项，含 `research_cards`） | 0 | 0 失败 |
| 2026-12-10 | R12 | `python -m workbench.verify --no-network` | 0 | 59 序列，FAIL 0 |
| 2026-12-10 | R13 | `python -m workbench.pipeline.build_daily_report` | 0 | 29 卡；meta.research available=true；research_cards 刷新 |
| 2026-12-10 | R13 | `python -m workbench.review.build --no-archive --publish` | 0 | 15 章；审计含「可检验性」 |
| 2026-12-10 | R13 | `python -m tests.research_cards` | 0 | ALL PASS（24 条） |
| 2026-12-10 | R13 | `python -m tests.browser_smoke` | 0 | 11 页 × 390/1440 全 PASS |
| 2026-12-10 | R13 | 全量零网络套件（73 项，含 `research_cards`） | 0 | 0 失败 |
| 2026-12-10 | R14/R15 | `python -m tests.research_cards` | 0 | ALL PASS（30 条；链接/年龄静态断言） |
| 2026-12-10 | R14/R15 | `python -m tests.browser_smoke` | 0 | 11 页全 PASS；过期/高亮浏览器实测 |
| 2026-12-10 | R16 | `python -m workbench.research.refresh --dry-run` | 0 | due=True；verifiability + odds 变更；IC/event 不跑 |
| 2026-12-10 | R16 | `python -m tests.research_cards` | 0 | ALL PASS（43 条；含 refresh 计划/state/mock 执行） |
| 2026-12-10 | R17 | `python -m workbench.review.build --no-archive --publish` | 0 | 16 章节；可验证性总览 71 行 |
| 2026-12-10 | R17 | `python -m tests.research_cards` | 0 | ALL PASS（48 条；含总览 build/注册/筛选） |
| 2026-12-10 | R17 | `python -m tests.review_contract` + browser_smoke | 0 | 全绿；筛选/搜索实测 |
| 2026-12-10 | R17 | 全量零网络套件（73 项 + 新增 module/storage/PIT/adj 5 项） | 0 | 0 失败 |

## 变更记录

| 日期 | 变更 | 说明 |
|---|---|---|
| 2026-12-09 | 初版 | 设计冻结 v1.0；R0-01 完成（文档+索引+门禁）；R0-02 完成（golden 60 行 + 结构自检）；R0-03 待拍板 |
| 2026-12-09 | R1 完成 | 新增 `workbench/research/{__init__,registry,panel,universe}.py` + `tests/research_{registry,panel}.py`；71 序列全量可加载；生产零改动 |
| 2026-12-09 | R2 完成 | 新增 `stats.py` / `tests/ic.py` + 三个测试；L1 的 60 个结果逐行复现（maxΔ=0）；per-test seed 落地 |
| 2026-12-09 | R3 完成 | 新增 `power.py` / `verdict.py` / `tests/{odds,event,placebo}.py` + 四个测试；赔率、事件、功效门禁、五态判定闭环；合成数据假阳性 7% |
| 2026-12-09 | R4 完成 | 新增 `experiment.py` / `runner.py` / `report.py` + `specs/odds_2026Q4.json` + 测试；首次真实跑批 12 格，5 null / 7 insufficient / 0 verified；`data/odds_audit.*` 与 run artifacts 落盘 |
| 2026-12-09 | R5 完成 | `catalog.ODDS_SCOPE` + `evidence` 五态 + `review.js` 五态；review 重建 14 章节/63 序列/降级 0；legacy 5 条 odds 未被清零 |
| 2026-12-09 | R6 完成 | 68 项零网络套件全绿；hygiene/us_dark、narrative 模式 fixture、composite fx_fe 基线三项已修；分支 research/v1 与 tag 已建 |
| 2026-12-09 | R7 完成 | 新增 `tests/walkforward.py` + `tests/research_walkforward.py`；runner 逐格接 wf/placebo；重跑仍 0 verified（placebo 拦截），设计 §6.5/§6.6 同步 |
| 2026-12-09 | R8 完成 | 新增 `Hypothesis.transform` + `--out` 多产物；`odds_2026Q4_alt`（pct_r250）6/6 可测全 null；「中期」定为 20 日主检验/60 日稳健性；CHANGELOG 已追加 |
| 2026-12-09 | R9 完成 | 可验证性地图（29/38/4/0）、p_shift 第二 p、DL 组级合并、复盘「研究审计」章节、15 个 research 测试入 CI/AGENTS；R10 后全套 71 项 0 失败 |
| 2026-12-09 | R10 完成 | `runner_alt` + IC 20 格 / event 6 格；多指数 ZZ500/ZZ1000 复跑；IC/event 均 0 显著，无新 edge |
| 2026-12-09 | R11 完成 | 新增 `workbench/research/export.py`（按 hypothesis transform 导出 signal_panel/positions，不算 PnL）与 `tools/us_dark_snapshot_cleanup.py`（raw 合并只增不减）；两个测试登记 CI/AGENTS；清单 44/44 |
| 2026-12-10 | R12 完成 | 新增 `workbench/research/cards.py`（可检验性+赔率五态+IC → `research_cards.json/.js`）与 `mood.js` 卡片「校验」徽章/详情；`tests.research_cards` 入 CI/AGENTS；清单 47/47 |
| 2026-12-10 | R13 完成 | 构建联动：daily 构建自动 `cards.publish()`（缺产物 `available:false` 不写空文件）；日报加校验列、复盘审计加可检验性列；清单 50/50 |
| 2026-12-10 | R14 完成 | 校验徽章→复盘审计行高亮（`research_link.js`）；清单 51/51 |
| 2026-12-10 | R15 完成 | 30 天过期提醒（`research_age.js`，两页实时算）；清单 52/52 |
| 2026-12-10 | R16 完成 | 周频刷新（`refresh.py`：verifiability 周频、odds/IC 变更才跑、state 去重、daily 钩子）；清单 53/53 |
| 2026-12-10 | R17 完成 | 复盘新增「可验证性总览」章节（71 序列、状态筛选、搜索）；清单 54/54 |

---

*本清单是执行状态的事实来源；设计口径以 [RESEARCH_ENGINE_DESIGN.md](../RESEARCH_ENGINE_DESIGN.md) 为准。*
