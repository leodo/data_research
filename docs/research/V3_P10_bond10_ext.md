# V3/P10 — bond10 生产缓存历史扩展（2010 → 2002-01-04）与 rp/erp 生产链重建

- **轮次**：V3 / P10（trial id `T_V3_P10`，登记于 `data/research/bond10_ext/trial_entry.json`）
- **动机**：V3 弧对「功效物理瓶颈」的唯一实质解法——rp/erp 终考样本 16 年（2010 起）→ 24 年（2002 起）。
  Tier2 已证东财源实测有 2002-01-04 起数据，生产 2010 起点纯属 `fetch_bond10` 的
  `start_date="20100101"` 参数自截（证据：`docs/research/DIRECTIONAL_V1_RESULTS.md` §5 Tier2 块，
  重叠段 max|diff|=0.0000 精确复现；扩展轨样本 `runtime/bond10_ext.csv`，gitignored）。

## 1. 预登记（2026-12-16T15:08+08:00 补丁落盘时定稿）

1. **扩展起点**：2002-01-04（源实测首日 2002-01-02 因 10 年列 NaN 被 fetch dropna，缓存实际首日即 2002-01-04）。
   fetch 参数 `start_date="20100101"` → `"20020101"`，走同一 `fetch_bond10` → `core.get_or_fetch` 链，
   raw 缓存（`data/mood_bond10_raw.csv`）整段覆盖、源缓存（`data/mood_bond10.csv`）merge_series 只增不减。
2. **审计口径**：`core.audit_daily_continuity`（同 below_net 惯例）对照官方日历
   `data/_trade_calendar.csv`，max_gap=7，expected_start=序列首日，raise_on_hard=True：
   内部短缺口线性插值并逐日登记 `data/bond10_audit.json`；硬缺口/边界缺口抛错使 mood 步判脏重采
   （registry `audit="bond10_audit.json"` + start_site mood 步 `audit=` 双登记，plan.audit_hard_gaps 生效）。
   不静默填值。
3. **重叠段 diff 断言**：2010-01-04→2026-12-15 重叠段 rp/erp **raw** 值 max|diff| 应为 0.000000
   （同源同值，Tier2 已证）；**pct_exp** 允许非零（expanding 基从 2010 前移到 2002，分位排名分母变化，
   属预期，披露即可）；rolling126/250/500、z、detrend、chg60、logmod 等尾窗变换重叠段应不变
   （窗口完全落在 bond10 覆盖内）。
4. **矩阵起点机制**：`factor_matrix` 起点由 `C.FACTOR_START`（2016-01-11）固定，与最早序列无关
   → 行数不变（2655），只改 rp/erp 相关列值；L1 `efficacy_audit` base_date/start 不变，单行 n 不变，
   仅 rp/erp_attrib 6 行 IC/p 微调。
5. **golden 重冻结时刻**：链重建完成后立即执行 `python tests/fixtures/research/_make_golden.py`
   （从新 `data/efficacy_audit.json` 提取，只读生产产物），随后 `python -m tests.research_golden` 必须 exit 0。
6. **门禁集**：research_golden / point_in_time / governance_gate / research_stats / turnover_gate /
   workbench.verify --no-network；另加与本次改动耦合的 docs_contract / research_registry / research_panel /
   factor_formula_golden / research_consistency。只修本任务引入的红。

## 2. 生产链摸底登记（步骤 1 产物）

| 环节 | 锚点 | 说明 |
|---|---|---|
| registry 声明 | `workbench/registry.py` L10-13 | bond10 file=mood_bond10.csv freq=D lag=0 refetch=mood_core.fetch_bond10(full)；start 2010-01-04→**2002-01-04**，新增 audit=bond10_audit.json |
| fetch 自截点 | `workbench/pipeline/mood_core.py` fetch_bond10 | `ak.bond_zh_us_yield_em(start_date="20100101")`→**"20020101"**；raw 缓存整段覆盖（守卫：fresh.max≥old.max） |
| 源缓存写入 | `core.get_or_fetch`（mood_core.load_sources L530） | merge_series 只增不减 + stamp_manifest（start=2002-01-04）|
| 连续性审计 | mood_core `_audit_bond10`（新增） | audit_daily_continuity + bond10_audit.json 登记 + 插值日写回缓存（保留源自带周末行） |
| rp/erp 计算 | mood_core `calc_rp` / `build_erp_attrib`（load_sources 后） | rp = 100/PE(月频 ffill) − bond10(日频 ffill)，并集日历 dropna；面板 history 进 mood_data.json |
| factor_matrix | `workbench/pipeline/build_factor_matrix.py` | 读 mood_data.json 卡片 history；起点 FACTOR_START=2016-01-11 固定；pct_exp=卡片 history.pct 原样 |
| efficacy_audit | `workbench/pipeline/audit_efficacy.py` | 读 factor_matrix.csv（唯一因子值来源）；meta.base_date=矩阵末日；单行 60 = 20 因子 × h{20,60,120} |
| golden | `tests/fixtures/research/_make_golden.py` → `tests/research_golden.py` | fixture 从 efficacy_audit.json 提取 60 行；research_golden 用 l1_parity 重算比对（容差 1e-6） |
| lag 治理 | `workbench/research/registry.py` _PUBLISH_LAG bond10:1 | 不变；point_in_time 审计 bond10 声明 lag>0、面板不截断 |
| 下游消费方 | build_turning（读 mood_bond10.csv）、review/catalog.py SeriesSpec、research/lag_sensitivity+panel（lag=1 截断轨） | 均读缓存原文，扩展后自动继承；turning 窗口起点不变 |

代码改动清单（本任务引入，未碰他人 WIP）：
`workbench/pipeline/mood_core.py`（fetch 起点 + _audit_bond10 + load_sources 挂钩 + calc_rp 面板源文本 2010→2002）、
`workbench/registry.py`（bond10 start/audit）、`workbench/entry/start_site.py`（mood 步 audit 登记）。

## 3. 结果（2026-12-16T15:11–15:30+08:00 实测）

### 3.1 缓存扩展前后

| 产物 | 前 | 后 |
|---|---|---|
| data/mood_bond10.csv | 4236 行，2010-01-04→2026-12-15，sha256 `d8e6b3fc6e3e…` | **6240 行，2002-01-04→2026-12-15**，sha256 `06a43da70ace…`（+2004 行：2002-2010 段交易日 + 8 插值日 + 该段周末行） |
| data/mood_bond10_raw.csv | 4520 行（2010-01-04 起） | 6647 行（2002-01-02 起），整段覆盖 |
| data/mood_erp_attrib.csv | 4236 行 | 6240 行（2002-01-04 起） |
| mood_data.json rp 卡片 history | 4236 点 | 6240 点（2002-01-04→2026-12-15） |

### 3.2 连续性审计（data/bond10_audit.json，generated_at 2026-12-16T15:13:19）

- n_calendar=6052，n_present=6044，**硬缺口 0**，插值登记 8 日：
  2002-08-23、2003-04-30、2003-06-19、2003-08-08、2003-08-15、2003-08-18、2003-11-27、2004-04-02
  （与 Tier2 扩展样本实测缺失日完全一致；均 ≤2 日孤立段，线性插值写回缓存并登记，非静默）。
- verify L2（registry expected_start=2002-01-04）：bond10 **PASS**（无尾部缺口、无插值残留警告）。

### 3.3 链重建 diff（pre 快照：runtime/v3_p10_pre/）

- **rp/erp raw 重叠段（2010-01-04→2026-12-15，n=4236）：max|diff| = 0.000000**（rp 与 erp_attrib 双序列），预登记断言成立，与 Tier2 一致。
- rp/erp_attrib pct_exp（卡片口径）重叠段 max|diff|=76.98、均值 6.81——expanding 基前移所致，预期内。
- factor_matrix：**行数 2655→2655 不变**（起点 FACTOR_START=2016-01-11 固定），列 241→241，index 逐日相同。
  - 变化列：rp__pct_exp / logit_pct / dual_gap 与 erp_attrib 同三列（max|diff| 8.90 / 2.90 / 8.90，~2653 行变）。
  - 不变列：rp__raw、rp__pct_r126/r250/r500、z_r250、robust_r250、detrend_r500、chg60、logmod（max|diff|=0）。
- efficacy_audit：base_date 2026-12-15 不变、start 2016-01-11 不变；单行 60→60，**n 逐行不变**（2635/2595/2535）；
  仅 rp/erp_attrib × h{20,60,120} 共 6 行微调（rp h60：IC 0.0845→0.0800，p 0.4733→0.4750）；
  verdict 不变、q 不变（0.9142+）、FDR 后显著数 0。方向锚符号不变（rp/erp_attrib h60 仍为正）。
- L0 PIT 回放 64 次通过（max_abs_diff=0.0），生产轨道同步 sync_ok=True。

### 3.4 golden 重冻结

| 产物 | 前 sha256 | 后 sha256 | 行数 |
|---|---|---|---|
| tests/fixtures/research/l1_golden.json | `0e5643c737b08fbd2e84cb3cfeb6ef3f361ffd247c60765ed79e09c73f7d6da8` | `9926c871cf553ec3dfb886e54062a1598d7ea4ffa7315e6425f3ba310618e514` | 60 → 60 |
| data/efficacy_audit.json（fixture 源） | `764f2563d4e0d78c95de7348fa799d30f39b0a784a0ecaf91558808f90efda3b` | `88f4671b168d9eed3d880f6bd3f09f68507776795e62de6e338fbb84d6b5d82f` | — |

披露：重冻结前 `tests.research_golden` 本就 exit 1（fixture 冻结 2026-12-09 vs efficacy_audit base_date
2026-12-15 的预期漂移，见 docs/research/RESEARCH_PLAN_V3.md P0 记录）；本次重冻结同时消除该存量红，
重冻结后 parity maxΔIC=0 / maxΔp=0 / maxΔq=0。

### 3.5 门禁退出码（全录）

| 门禁 | exit | 备注 |
|---|---|---|
| python -m tests.research_golden | **0** | 60 行全一致，maxΔIC=0，FDR_sig=0 |
| python -m tests.point_in_time | **0** | bond10 lag=1 语义不变 |
| python -m tests.governance_gate | **0** | registry/STEPS/出处全过 |
| python -m tests.research_stats | **0** | — |
| python -m tests.turnover_gate | **0** | bond10 无涉及项，照跑全绿 |
| python -m workbench.verify --no-network | **0** | 59 序列 FAIL 0；bond10 PASS 6240 行 2002-01-04~2026-12-15；其余 WARN 均为存量（qvix 死源尾部/bond_idx 稀疏/own_iv 尾部等），非本任务引入 |
| python -m tests.docs_contract | **0** | 补充（改动耦合面） |
| python -m tests.research_registry | **0** | 补充 |
| python -m tests.research_panel | **0** | 补充 |
| python -m tests.factor_formula_golden | **0** | 补充；R6 rp 独立复算 n=6203 max|diff|<0.5pp、R11 erp_attrib n=6240 全过 |
| python -m tests.research_consistency | **0** | 补充 |

## 4. 对终考的影响

1. **rp/erp 样本 16 年→24 年**：生产口径 rp/erp pct_exp 现从 2002-01-04 起 expanding；终考窗口
   2016-01-11→2026-12-15 不变（矩阵起点固定），但 pct_exp 分位基样本扩充至 2002，IC 微调已落盘
   （rp h60 0.0845→0.0800），方向锚符号不变。Tier2「选 ≤2018 / 考 2019-2026」扩展轨与生产口径现已
   同源（同一东财抓取，生产多 8 日插值登记）。
2. **specs 锁定件修订建议（不动，由 lead 处理）**：`specs/directional_oos_v1.json` L62 basis_note
   「终考用生产口径（矩阵 pct_exp：rp/erp 2010 起…）」应同步修订为「rp/erp 2002 起（2026-12-16
   V3_P10 扩展）」；`tests/research_oos_spec.py` 对 basis_note 字段的存在性检查不受影响。
3. **功效物理瓶颈**：rp/erp 终考 n 从 ~2595（h60）不变——矩阵窗 2016 起，样本量瓶颈在矩阵窗而非因子历史；
   本次扩展的实际增益是 **pct_exp 分位基从 8 年扩到 24 年**（历史分位口径更稳）与未来若矩阵窗
   前移（如 2002 起）时 rp/erp 立即获得 24 年样本。若要真正吃满 24 年终考样本，需另动 FACTOR_START
   或终考专用矩阵口径——登记为后续候选，本任务未动。

## 5. 产物路径

- 缓存/审计：`data/mood_bond10.csv`、`data/mood_bond10_raw.csv`、`data/bond10_audit.json`、`data/mood_erp_attrib.csv`
- 链重建：`data/mood_data.json`、`data/factor_matrix.csv`、`data/factor_matrix.json`、`data/efficacy_audit.json`
- golden：`tests/fixtures/research/l1_golden.json`
- pre 快照与对比脚本（gitignored）：`runtime/v3_p10_pre/`、`runtime/v3_p10_cmp.py`
- trial 登记：`data/research/bond10_ext/trial_entry.json`（id=T_V3_P10）