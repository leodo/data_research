# 指标研究引擎（IC / 赔率）设计

> 状态：v1.0 设计冻结（2026-12-09）  
> 配套：[research/CHECKLIST](research/CHECKLIST.md)（批次、验收、证据）  
> 上位规范：[AGENTS.md](../AGENTS.md)、[DATA_REPAIR_SPEC](DATA_REPAIR_SPEC.md)  
> 与生产审计的关系：本文只设计**研究层**；L1 生产审计、策略回测的边界见 §2、§11。

## 0. 一句话

把「指标有没有信息」（研究层）和「按信号交易赚不赚钱」（策略层）分开；研究层只回答前者，输出证据表与判定，不输出 PnL。

## 1. 为什么现在要建

### 1.1 三套系统被同一个词混在一起

| 系统 | 回答的问题 | 现状 | 能否用于赔率/IC 研究 |
|---|---|---|---|
| [backtest-tool 日志](../runtime/logs/backtest/backtest-tool.log)（策略回测） | 这套规则扣成本后赚不赚钱 | 外部工具，多品种、分钟级、逐笔回合 | **不能**：收益混杂仓位/执行/品种，样本是「交易」不是「市场窗口」 |
| L0 + L1 生产审计 | 20 个固定因子的 IC 是否显著 | DAG 常驻、零网络、35 秒、60 次检验 | **部分**：只有 IC，无赔率/事件/OOS/功效；输入只有 25 张卡 |
| `research/*.py` | 一次性问题 | 50 多个脚本，各写一套统计 | **不能**：不可复用、不可复现 |
| **研究引擎（本文）** | 任意指标的 IC / 赔率 / 事件是否有信息 | 不存在 | — |

### 1.2 现有 L0/L1 的定位与硬伤

L0/L1 的定位是**生产审计**，不是研究引擎：它只读、零网络、不进综合分、不改共振板（[FEATURES.md](FEATURES.md#L353-L381)）。作为生产审计它是合格的；作为研究引擎有五个结构性问题：

1. **输入范围窄。** L0 只读 `mood_data.json` 的 25 张卡（[build_factor_matrix.py](../workbench/pipeline/build_factor_matrix.py#L35-L69)）；63 条 review 序列进不来；8 个因子因全局 2016 起点 + 80% 覆盖率被排除，含 `pcr`、`fund_position`、`m1m2`、`holder_change`、`repurchase`——恰恰是赔率轴最需要的慢变量（[build_factor_matrix.py](../workbench/pipeline/build_factor_matrix.py#L164-L214)）。
2. **两套身份体系。** L0 key（`below_net`、`margin_growth`、`etf300_ratio`）与 review key（`below_net_ratio`、`mnt_chg20`、`etf_ratio`）各写一套，无别名映射。
3. **单体 + 固定口径。** [audit_efficacy.py](../workbench/pipeline/audit_efficacy.py) 554 行，horizons/bootstrap/track 写死；加 odds/事件/OOS 要动主线，不是加插件。
4. **全局 RNG 顺序依赖。** 一个 `rng` 顺序消费（[audit_efficacy.py](../workbench/pipeline/audit_efficacy.py#L40)），L0 注释明确写「重排会使 p 值不可复现」（[build_factor_matrix.py](../workbench/pipeline/build_factor_matrix.py#L215-L218)）。加一个因子会扰动所有历史结果。
5. **没有功效门禁、预登记、OOS。** 60 日只有约 48 个独立窗口，MDE≈0.39/11pp；用这种样本逐条测 20 个因子，注定只能得到「不显著」和偶发假阳性。`trial_log` 靠人工追加（[build_horizon_profile.py](../workbench/pipeline/build_horizon_profile.py#L363-L381)），无 spec/data hash。

### 1.3 结论

**保留** L0 的变换定义与 PIT 回放、`factor_utils` 的统计原语、`review.sources` 的统一取数、产品/DAG/契约测试的治理；**新建** `workbench/research/` 研究层；**L1 保留为 legacy recipe**，直到新引擎精确复现它的 60 个结果。**不要**在 `audit_efficacy.py` 上继续加功能。

## 2. 目标与非目标

### 2.1 目标

- 任意指标可接入：63 条 review 序列、28 个 L0 因子、未来新增指标，统一一个 key。
- 支持 IC、赔率（尾部分组）、事件研究、条件分层、walk-forward、placebo。
- 先功效后检验：`n_eff`/`MDE` 门禁，不足直接判 `insufficient`。
- 预登记 + 全族系 FDR + `trial_log` 自动追加。
- 结果可复现：`spec_sha1` + `data_sha1` + 确定性 seed。
- 输出判定，喂给 `review.catalog` / 复盘页 / 前端；`odds != 0` 只对应 `verified`。
- 零网络、只读、派生层；不新增源序列，不碰采集/修复。

### 2.2 非目标

- **不做策略回测**：不下单、不算滑点/仓位/资金曲线。策略层由 backtest-tool 承担，研究层只导出 `signal_panel.csv` / `positions.csv`。
- **不替代 L1**：L1 继续做生产审计；研究层是它的上游与扩展。
- **不新增数据源**：数据接入只读 `data/` 已落盘产物；新序列必须先走 AGENTS.md 六步准入。
- **不做实时信号**：批处理研究，不是盘中服务。
- **不做 LLM 叙事**：结论由规则与枚举生成，可复现。

## 3. 设计原则（10 条不变量）

1. **单一身份**：每条序列一个 canonical key；旧 key 只作 `aliases`，不得再新增第二套命名。
2. **原生频率**：按原生频率存储与统计；对齐到日历时显式 `ffill_limit`，并保留 `filled` 掩码，绝不把 ffill 的重复值当独立观测。
3. **PIT by construction**：任何特征、标签、分位只使用 `as_of` 及之前可见的信息；发布滞后 `lag` 显式参与对齐。
4. **功效先于检验**：先算 `n_eff` 与 `MDE`；`MDE > min_effect` 或 `n_eff < min_blocks` 直接判 `insufficient`，不进入检验族。
5. **预登记**：假设的 sign / horizon / tail / 成功标准先写进 spec 并冻结 hash；跑完再改 spec 的结果只能标 `exploratory`。
6. **全族系校正**：FDR 的族系 = 本次实验所有实际检验的格子；`trial_log` 记录所有尝试，不能只报显著的。
7. **确定性**：每个检验的 seed 由 `sha1(experiment|key|test|label|horizon)` 派生；禁用全局 RNG；加序列不改变已有格子的 p/CI（q 随族系变化是预期）。
8. **OOS 才算数**：`verified` 必须包含滚动起点最后一折同号 + 幅度达标；in-sample 只作假设生成。
9. **研究与生产分离**：研究引擎不进 DAG；生产只消费 `data/odds_audit.json` 的 `verified` 判定。
10. **结论是枚举**：`verified / weak / null / insufficient / n/a`；不允许自由文本当判定；每个判定必须带 `n / n_eff / effect / CI / MDE / q`。

## 4. 分层架构

```
┌──────────────────────────────────────────────────────────────┐
│ L5 报告/产品   odds_audit.json / ic_audit.json → catalog/UI   │
├──────────────────────────────────────────────────────────────┤
│ L4 实验管理   ExperimentSpec / Manifest / Prereg / RunStore   │
├──────────────────────────────────────────────────────────────┤
│ L3 功效与判定 n_eff / MDE / BH / Verdict                      │
├──────────────────────────────────────────────────────────────┤
│ L2 检验       IC / Odds / Event / Conditional / WF / Placebo  │
├──────────────────────────────────────────────────────────────┤
│ L1 研究对象   Panel / Transform / Label / Universe            │
├──────────────────────────────────────────────────────────────┤
│ L0 数据       SeriesRegistry / PanelStore / AsOf snapshot      │
└──────────────────────────────────────────────────────────────┘
```

| 层 | 职责 | 不允许做什么 |
|---|---|---|
| L0 数据 | 统一 key、别名、原生频率、发布滞后、as-of 快照 | 不做统计、不写源缓存 |
| L1 研究对象 | 取数、对齐、PIT 变换、标签、市场 | 不做显著性判定 |
| L2 检验 | 纯函数：给定 Panel + Label + TestSpec，输出统计量 | 不读文件、不写盘 |
| L3 功效/判定 | n_eff、MDE、FDR、verdict | 不重新计算检验 |
| L4 实验 | spec 冻结、manifest、run store、trial_log | 不改生产产物 |
| L5 报告 | 生成 `odds_audit.json`、复盘章节、前端标签 | 不手改判定 |

## 5. 核心对象与接口

> 目标是「加一个指标 = 加一行 registry + 一行 hypothesis」，不碰检验/报告/前端。

```python
@dataclass(frozen=True)
class SeriesSpec:
    key: str                       # canonical，如 "below_net_ratio"
    aliases: tuple[str, ...] = ()  # ("below_net", "破净率")
    file: str = ""                 # 相对 data/；从 review.catalog 继承时可为空
    field: str = ""
    freq: str = "D"                # D / W / M，原生频率
    lag: int = 0                   # 发布滞后（交易日）
    unit: str = ""
    group: str = ""
    source: str = ""
    start: str | None = None       # 该序列自己的可用起点，不受全局 2016 限制
```

```python
class Panel:
    """date × key 的原生值 + filled 掩码 + 元数据；所有取数在 as_of 截断。"""
    def load(self, keys: Sequence[str], as_of: str) -> "Panel": ...
    def align(self, calendar: pd.DatetimeIndex, ffill_limit: int) -> "Panel": ...
    def transform(self, name: str) -> pd.DataFrame: ...   # pct_exp / pct_r250 / ...
    def hash(self) -> str: ...                            # 稳定 sha1
```

```python
@dataclass(frozen=True)
class LabelSpec:
    kind: str                      # fwd_return | excess | event
    horizon: int
    benchmark: str = "hs300"
    event: str | None = None       # botC / topC / botD / topD
    cost_bp: float = 0.0
    execution: str = "close"       # close | next_open
```

```python
class Test(Protocol):
    name: str
    def run(self, panel: Panel, label: LabelSpec, spec: TestSpec) -> TestResult: ...

@dataclass
class TestResult:
    key: str; test: str; label: str; horizon: int
    n: int; n_eff: float
    effect: float; ci: tuple[float, float]
    p: float | None; q: float | None
    mde: float
    subperiod: dict[str, float]
    placebo_p: float | None
    verdict: str                   # verified / weak / null / insufficient
    diagnostics: dict
```

```python
@dataclass(frozen=True)
class ExperimentSpec:
    name: str
    series: tuple[str, ...]
    labels: tuple[LabelSpec, ...]
    transforms: tuple[str, ...]
    tests: tuple[TestSpec, ...]
    start: str; end: str
    min_blocks: int = 30
    min_effect: float = 2.0        # pp，按实验预登记
    min_balance: float = 0.5       # 尾部分组平衡下限
    alpha: float = 0.05
    fdr: str = "BH"
    n_boot: int = 4000
    seed_salt: str = ""
```

## 6. 检验插件

所有检验都是 `(Panel, LabelSpec, TestSpec) → TestResult` 的纯函数；零 IO、零隐式状态。

### 6.1 IC

- **断言**：指标值与未来 h 日收益存在单调关联。
- **统计量**：Spearman 秩相关；可加 Pearson 作诊断。
- **推断**：非重叠块 bootstrap（块长 = h）或 HAC；`n_eff ≈ n / h`。
- **最小样本**：`n_eff >= min_blocks`。
- **输出**：`ic`、`ci`、`p`、`q`、`ir`（块 IC 均值/标准差）、分半符号。
- **边界**：IC 是全样本平均，尾部单边效应会被稀释；不能拿 IC 代替赔率。IC 由 `runner_alt` 单跑（`specs/ic_2026Q4.json`），不混用五态。

### 6.2 Odds（赔率）

- **断言**：高分位（≥70）的未来 h 日收益优于低分位（≤30），符号与预登记一致。
- **统计量**：
  - `effect = mean(y | p>=70) - mean(y | p<=30)`；
  - 辅助：`mean(y | p>=70) - mean(y)`、胜率差、70/80/90 阈值敏感性、分位单调性。
- **推断**：块 bootstrap（块长 = h）对 `effect` 取 CI/p；循环平移作为零分布稳健性（事件检验主用）；BH-FDR。
- **第二零分布（诊断）**：另算 `p_shift`（随机平移 y，保留自相关，只打破 x↔y 对齐）。当前不参与 verdict；placebo 已显示块 bootstrap 在少块时偏乐观，后续再把 `p_shift` 纳入硬门槛。
- **控制**：用价格位置（200 日线偏离的 expanding 分位）的 10 档哑变量做饱和回归，取残差再比尾部分组；报告 `price_controlled_pp` 与保留率。等价于层内均值调整，但对与价格共线的指标仍有定义。
- **最小样本**：`n_eff >= min_blocks`（默认 30）。
- **平衡门禁**：`min(n_hi, n_lo) / max(n_hi, n_lo) < min_balance`（默认 0.5）判 `insufficient`。趋势型序列的 expanding 分位会天然失衡（高分组占 50%+、低分组只剩早期几年），这时 70/30 比的不是"高 vs 低"，而是"近期 vs 早期"；应改用 rolling 分位/变化量，或明确判不可测。
- **判定**：见 §7.4。
- **边界**：阈值必须与 UI 的 `odds_of` 完全一致（70/30），否则验证的不是展示的断言；阈值敏感性只作稳健性，不用于挑阈值。**「中期」的操作定义已定为 20 个交易日**（主检验）；60 日只作稳健性，不以它单独下结论。

### 6.3 Event

- **断言**：高分位/低分位首次进入事件后，K 日内出现顶/底区域或收益分布偏移，优于基准率。
- **统计量**：命中率、基准率、超额、Wilson CI、事件后 h 日收益。
- **推断**：循环平移零分布；事件 20 日去重；BH-FDR。
- **最小样本**：事件数 ≥ 8（与现有 target audit 一致），且 `n_eff` 达标。
- **边界**：事件数少、重叠、regime 聚集；只能作辅助证据，不单独给 `verified`。事件由 `runner_alt` 单跑（`specs/event_2026Q4.json`）。

### 6.4 Conditional

- **断言**：在给定市场状态（趋势/波动/共振）下，指标与未来收益的关系仍在。
- **统计量**：状态内 IC / 赔率；状态定义必须 PIT。
- **推断**：状态内独立 FDR；报告状态间符号一致性。
- **边界**：状态定义含阈值、样本重叠；显著格子只作假设生成。

### 6.5 WalkForward

- **断言**：历史段发现的关系在后续样本外仍同号且幅度达标。
- **切分**：滚动起点（默认 2019-01 起每 6 个月一个起点，测试后续 2 年）。赔率检验**没有拟合参数**，所以这里不是"重新训练模型"，而是直接在每个 OOS 窗口重算尾部分组效应。
- **判定**：最后一折同号 + `|effect| >= min_effect * 0.5` 且 `n_eff >= 6`；所有折同号率 ≥ 2/3。
- **输出**：每折 `origin / n / effect_pp / n_eff / sign / pass`；`wf_pass`。

### 6.6 Placebo

- **目的**：校准流程，不是给指标判定。
- **做法**：把 y 随机平移（保留自相关与分布，只打破 x↔y 对齐），跑同一检验；每个可测格子重复 `n_placebo` 次（runner 默认 30）。
- **输出**：每格 `placebo_rate` 与 `placebo_ok`（≤ `alpha + 0.03`）；`placebo_ok` 直接进入该格的五态判定，不是整实验一刀切。通过率明显偏高说明该格的块 bootstrap p 偏乐观，不能给 `verified`。

## 7. 功效、校正与判定

### 7.1 n_eff 与 MDE

对 h 日重叠标签，独立窗口数约 `n_eff = n_valid / h`；低频序列按原生更新点计，不把 ffill 重复值当独立观测。下式取 80% power（β=0.2）、双侧 α：

- IC 的可检测效应：
  `MDE_IC ≈ tanh((z_{1-α/2} + z_{1-β}) / sqrt(n_eff - 3))`
- 尾部分组的可检测差：
  `MDE_group ≈ (z_{1-α/2} + z_{1-β}) * σ_h * sqrt(1/n1 + 1/n2)`，`n1 = n2 ≈ 0.3 * n_eff`。

这两个数是**诊断**，不是精确功效保证；引擎必须在结果里同时给出 `n_eff` 与 `MDE`。

### 7.2 PowerGate

```python
if n_eff < spec.min_blocks:            verdict = "insufficient"
elif mde > spec.min_effect:            verdict = "insufficient"
else:                                  进入检验
```

`min_effect` 由实验预登记（例如赔率 20 日 2pp、60 日 5pp）。**不测**也是结论，必须写进结果表，不能静默丢弃。

### 7.3 多重检验

- 族系 = 本次实验所有实际检验的 `(key, label, horizon, test)` 格子。
- BH-FDR 在族系内校正；报告 `q`。
- bootstrap 分辨率必须细于 BH 阈值：`1/(B+1) < alpha / n_tests`；否则标 `resolution_limited`，不得声称显著。
- 跨实验的序贯检验：`trial_log` 记录历史族系；v1 只报告累计尝试数，不做跨实验 deflation（v2 可加）。

### 7.4 Verdict

| 判定 | 条件（默认；可按实验预登记更严） |
|---|---|
| `verified` | 符号一致 + `q<0.05` + `abs(effect)>=min_effect` + ≥2/3 子期同号 + 控价后同号 + `wf_pass` + placebo 通过 |
| `weak` | 符号一致 + (`q<0.20` 或 `abs(effect)<min_effect`) + ≥2/3 子期同号 |
| `null` | CI 足够窄，能排除 `min_effect`，且 `q>=0.20` |
| `insufficient` | `n_eff < min_blocks` 或 `MDE > min_effect` |
| `n/a` | 序列按设计不提供赔率结论（状态量/不适用） |

`verified` 与 `weak` 的区别是「能不能写进 `catalog.odds`」：只有 `verified` 允许 `odds != 0`。

### 7.5 与 catalog.odds 的映射

| audit verdict | `catalog.odds` | 展示标签 |
|---|---:|---|
| `verified` + sign | `+1 / -1` | 赔率偏有利 / 赔率偏差 |
| `weak` | `0` | 先验方向（未达显著） |
| `null` | `0` | 无显著证据 |
| `insufficient` | `0` | 样本不足 |
| `n/a` | `0` | 状态量·不适用 |

契约测试：`spec.odds != 0` ⇔ 审计中存在 `verified` 且 sign 一致；`spec.odds == 0` 不得有 `verified`。

**v1 接入方式（2026-12-09，R5）**：先在 `review` 做 **display-only**——`catalog.ODDS_SCOPE` 只声明"这条序列需不需要赔率结论"（strong 6 条 / weak 3 条 / 其余 none），`evidence.py` 增加 `odds_state`/`odds_label`/`odds_audit` 字段与 `odds_state_counts`，页面按五态展示；**不直接改 `SeriesSpec.odds`**。强制"odds 只由 verified 驱动"留到 OOS/placebo 补齐、audit 完整之后，避免首跑 0 verified 把现有 5 条历史依据清零。

## 8. 实验管理

### 8.1 ExperimentSpec

- 一个实验 = 一个 JSON/YAML，提交在 `specs/` 下；包含假设、标签、检验、门槛、预登记时间。
- `spec_sha1 = sha1(canonical_json(spec))`；运行前写入 manifest。
- 运行后修改 spec → hash 不匹配 → 结果只能标 `exploratory`。

### 8.2 Manifest

```json
{
  "experiment": "odds_2026Q4",
  "spec_sha1": "…",
  "data_sha1": "…",
  "as_of": "2026-12-09",
  "git_sha": "…",
  "python": "3.12.x",
  "n_series": 7,
  "n_cells": 56,
  "n_tests": 42,
  "n_gated": 14,
  "seed_policy": "per-test sha1",
  "started_at": "…",
  "finished_at": "…"
}
```

### 8.3 产物路径

| 产物 | 路径 | 说明 |
|---|---|---|
| 规范产物 | `data/odds_audit.json` + `.js` | 页面/契约消费；原子写 |
| 运行记录 | `data/research/runs/<run_id>/manifest.json` | 可复现 |
| 结果表 | `data/research/runs/<run_id>/results.csv` | 一行一个格子 |
| 冻结面板 | `data/research/runs/<run_id>/panel.csv` | 可选；便于回放 |
| 实验 spec | `specs/<name>.json` | 入库；预登记 |
| 试验日志 | `data/trial_log.json` | append-only；自动追加 |
| 缓存 | `data/research/cache/` | 按 `panel_hash + spec_hash` 失效 |

`data/` 仍为派生目录；运行记录可删，规范产物可重建；`specs/` 与 `docs/` 入库。

## 9. 扩展点

| 要加什么 | 改哪里 | 不该改哪里 |
|---|---|---|
| 新指标 | `registry.py` 一行 + `specs/` 一个 hypothesis | 检验/报告/前端 |
| 新标签 | `labels.py` 一个 builder | 数据/检验 |
| 新检验 | `tests/` 一个插件 + 注册一行 | 数据/标签/报告 |
| 新校正 | `corrections.py` 一个函数 | 检验 |
| 新周期 | 只传 `horizon` | 代码 |
| 新市场 | `universe.py` 一个条目 | 检验 |
| 新报告 | `report.py` 一个模板 | 引擎 |

**验收标准**：加一个指标 ≤3 行配置，不碰生产卡、不碰 DAG。

## 10. 目录与命名

目标布局（R1 起生效）：

```
workbench/research/
├─ __init__.py
├─ registry.py       # SeriesSpec、别名、原生频率、发布滞后
├─ panel.py          # Panel：load/align/transform/hash
├─ universe.py       # 日历、基准、多指数
├─ labels.py         # fwd_return / excess / event
├─ stats.py          # spearman / bh_fdr / block_boot / circular_shift / wilson / n_eff / mde
├─ power.py          # PowerGate
├─ verdict.py        # 枚举与判定规则
├─ corrections.py    # BH / BY / 层次合并（v2）
├─ tests/
│  ├─ __init__.py    # TEST_REGISTRY
│  ├─ base.py        # Test 协议、TestSpec、TestResult
│  ├─ ic.py
│  ├─ odds.py
│  ├─ event.py
│  ├─ conditional.py
│  ├─ walkforward.py
│  └─ placebo.py
├─ experiment.py     # ExperimentSpec、manifest、预登记
├─ runner.py         # CLI：python -m workbench.research.runner
└─ report.py         # odds_audit.json / ic_audit.json
```

测试：

```
tests/research_registry.py   # 覆盖/别名
tests/research_panel.py      # 对齐/PIT/哈希
tests/research_stats.py      # known-answer
tests/research_engine.py     # 合成数据：planted effect / null / placebo
tests/research_golden.py     # 复现 L1 60 个结果（本地；CI 用 fixture）
tests/research_contract.py   # catalog odds ↔ verdict
```

CI 只跑 fixture 版；完整 golden 用 `data/factor_matrix.csv` 在本地跑，证据写 CHECKLIST。

## 11. 与现有系统的关系

| 现有 | 关系 | 处理 |
|---|---|---|
| L0 `build_factor_matrix.py` | 变换定义与 PIT 回放的事实来源 | **保留**；研究层可复用 `make_transforms`，但不再以 `factor_matrix.csv` 为唯一入口 |
| L1 `audit_efficacy.py` | 生产审计 / legacy recipe | **保留**；新引擎先复现它的 60 个结果，再逐步接管研究部分 |
| `factor_utils.py` | 统计原语 | **保留**；新 `stats.py` 以它为参考并补 known-answer 测试 |
| `review.catalog` | 展示契约 | **保留**；`odds` 改为由 verdict 驱动，`odds_scope` 显式声明 |
| `review.sources` | 统一取数 | **复用**；`Panel` 的 CSV/JSON 读取走同一套 `read_series` |
| `backtest-tool` | 策略层 | **不合并**；研究层导出 `signal_panel.csv` / `positions.csv`，由策略层消费 |
| `trial_log.json` | 试验日志 | **保留**；新引擎自动追加，格式兼容 |

## 12. 迁移路线

| 批次 | 内容 | 出口条件 |
|---|---|---|
| R0 基线与护栏 | 冻结 `efficacy_audit` golden；设计文档/清单；分支/tag | 60 个结果可复现；生产零改动 |
| R1 注册表与数据层 | `registry` / `panel` / `universe` | 63 review + 28 L0 全覆盖；PIT/哈希测试通过 |
| R2 统计原语与 golden | `stats` / known-answer / IC 移植 | 精确复现 L1 的 n/IC/CI/q；加序列不扰动已有 seed |
| R3 检验插件 | IC / Odds / Event / Power / Verdict | 合成数据能检出 planted effect；placebo 假阳性≈5% |
| R4 实验管理 | spec / manifest / runner / report / trial_log | 重跑同 hash 同数字；零网络；运行 <2 分钟 |
| R5 集成 | catalog 五态 / review / 前端 / 产品契约 | 契约测试通过；缺 `odds_audit` 时降级为「未验证」 |
| R6 收尾 | 文档 / 全量零网络门禁 / 证据 / 评审 | 全套绿；无 L1 行为变化；tag |
| R7 滚动 OOS / placebo | `walkforward.py` + runner 逐格接入 wf/placebo | 每格证据进入五态判定 |
| R8 趋势型第二口径 | `Hypothesis.transform` + `odds_2026Q4_alt` | pct_r250 对照；20 日主检验定案 |
| R9 可验证性 / 组级合并 | `verifiability.py` / `pooling.py` / 研究审计章节 | 71 序列地图；DL 区间；页面降级 0 |
| R10 IC/事件 runner | `runner_alt.py` + IC/event spec + 多指数 | IC/event 单跑；多指数无新 edge |
| R11 信号导出 / 快照清理 | `export.py` + `tools/us_dark_snapshot_cleanup.py` | 只导出不 PnL；raw 合并只增不减 |
| R12 卡片研究校验 | `cards.py` + `mood.js` 徽章/详情 | 可检验性/五态/IC 上卡；回放隐藏、缺文件降级 |
| R13 构建联动 | daily 构建 `cards.publish()` + 日报/复盘同源 | 自动刷新；缺产物不写空文件、不阻塞构建 |
| R14 点击联动 | 徽章链到 `review.html?k=...#audit` + `research_link.js` | 审计行定位/高亮 |
| R15 过期提醒 | `research_age.js` 30 天阈值 | 超期置灰；只提示不改判定 |
| R16 周频研究刷新 | `refresh.py` + daily 钩子 | verifiability 周频；odds/IC 变更才跑；state 去重 |
| R17 可验证性总览 | `sections/verifiability.py` + `review.js` | 71 序列筛选/搜索；只读 research_cards |
| R18 条件格校验与轨迹 | `cards.py` conditional 块 + `sections/trajectory.py` + `review.js` | A2 层级/D2 存活格/D8 可复现性上卡（日报悬停/情绪面板）；B2 滚动 3 年窗轨迹上复盘页；样本内体检非终考；缺产物降级 |
| R19 结论层研究背景 | `sections/narrative.py` 研究背景行 + 日报 balance 研究佐证 | 叙事卡结论附只读体检状态行（verdict/closing 判定逻辑不动）；日报支持/逆风项带 A2/D2/D8 佐证；缺 research_cards 降级；BANNED 预测词纪律沿用 |
| R20 标签白话层 | `lib/research/labels.js` + mood/daily 接线 | 可折叠「徽章说明」区（默认收起）+ 悬停文字白话片段（TIPS 唯一出处，labTip 拼接）；模块缺失全降级；不含预测词 |
| R21 条件格拆单卡计数 | `_research_for` / `_balance_research` / `research_line` / daily.js | 一个 canonical 行挂多条 l0 序列时（rp 与 erp_attrib 同映射 erp）按序列归组、逐条计数并标来源：日报 `conditional.series[{l0_key,tiers,n_d2_cells,d8_replicated}]` + `n_series`，D2 格数不再把两卡混成 4、tiers 去重、叙事行不再整段重复；单序列不加来源噪音 |
| R22 A2 年度轨迹核查 | `tools/a2_annual_check.py` | 补位规格 `oos_schedule.annual_trajectory` 与 `stop_rule`（此前全仓零实现）：复用复盘页轨迹口径按自然年汇总 edge 中位数，判「近 3 年内连续 2 年反号且 n>=100」→ 降级预警；**只报不改 specs**，判定权在人；样本不足明确记「不计入」而非「没翻转」；快照归档另补 `tools/snapshot_cleanup.py`（legacy_cleanup 只管逐股缓存）。两者均为**手动运行**的只读工具，不挂定时器（2026-12-12 用户定：本仓库不用定时任务） |

每批一个提交或一组小提交，必须过该批目标测试 + 相关零网络门禁；证据写 [research/CHECKLIST](research/CHECKLIST.md)。

## 13. 验收标准（DoD）

1. **扩展性**：加一个新指标只需 registry 一行 + hypothesis 一行，不改代码；加一个新检验只需一个插件 + 注册一行。
2. **复现性**：同 `spec_sha1` + `data_sha1` 重跑，结果逐字节一致；加一个序列不改变已有格子的 `p/CI`（`q` 随族系变化是预期）。
3. **统计纪律**：每个结果都有 `n / n_eff / effect / CI / MDE / q`；没有 MDE 的结果不得进入判定。
4. **流程校准**：合成 planted effect 能检出；null 的假阳性在 α 附近（模拟 100 次，2–12%，目标 ~5%）；placebo 通过率 ≤ α+0.03。
5. **生产隔离**：R0–R4 不改任何生产产物；R5 的 catalog 改动有契约测试与回退开关。
6. **性能**：63 条 × 4 标签 × 4 周期 × 3 检验的完整研究跑批 <2 分钟（功效门禁后只对可测格子做 bootstrap）。
7. **文档**：设计/清单/`FEATURES`/`PROJECT_STRUCTURE`/`DATA_LAYOUT` 同步；`docs/INDEX.md` 有入口。

## 14. 风险、边界与回滚

| 风险 | 表现 | 缓解 |
|---|---|---|
| 统计风险：多重比较 | 跑很多格子，偶发显著 | 全族系 BH + 预登记 + placebo |
| 统计风险：p 分辨率 | B 不够，q=0 假象 | `1/(B+1) < alpha/n_tests`，否则 `resolution_limited` |
| 统计风险：样本重叠 | 把 2900 天当 2900 个独立样本 | `n_eff=n/h` + 块 bootstrap；报告 MDE |
| 统计风险：in-sample 阈值 | 挑阈值挑出显著 | 阈值敏感性只作稳健性，不作判定 |
| 工程风险：数据漂移 | 重跑数字变 | `data_sha1` + 冻结面板；manifest 记录 |
| 工程风险：性能 | bootstrap 太慢 | 两阶段：先点估计/门禁，再只对可测格子 bootstrap |
| 工程风险：身份漂移 | 新旧 key 混用 | registry 唯一来源 + 契约测试 |
| 产品风险：误读 | `weak` 被当成 `verified` | 五态标签 + 前端文案 + `odds != 0` 硬约束 |
| 回滚 | 新引擎有问题 | 纯增量；删除 `workbench/research/` 与 `data/odds_audit.*` 即回滚；L1 不动 |

## 15. 未决问题

1. **赔率主周期（已定，2026-12-09）**：20 日主检验、60 日只作稳健性；「中期」的操作定义 = 20 个交易日，60 日用于方向一致性。理由：20 日 MDE≈3.6pp，60 日≈11pp，后者只可能验证极强效应。
2. **层次合并（v1 已做）**：`pooling.py` 用 DerSimonian-Laird 随机效应，把同组同周期的 effect 合并成组级区间；完整 beta-binomial / 正态 partial pooling 仍可后续。
3. **策略层对接（已做，2026-12-09）**：`workbench/research/export.py` 按 hypothesis 的 `transform` 导出 `signal_panel.csv`（PIT 分位 + sign）与 `positions.csv`（70/30 示例位置）；只导出，不做 PnL，也不允许用策略 PnL 反挑指标。是否真正接 backtest-tool 仍是产品决策。
4. **页面接入**：`odds_audit` 是否进复盘页？建议 R5 先做 `evidence` 表的五态标签，独立章节后置。
5. **旧研究脚本**：`research/` 下 50 多个脚本是否迁移/归档？建议只迁移被新引擎覆盖的统计部分，其余保留为一次性探针，不删。
6. **趋势型序列的第二口径（已做，2026-12-09）**：`below_net_ratio` / `erp` / `safety_gap` 在 `pct_exp` 下尾部分组失衡（balance 0.04/0.07/0.44），改跑 `pct_r250` 的 `odds_2026Q4_alt`：6/6 可测、全部 `null`、`q_min=0.969`、效应 −0.7~+1.2pp。结论：失衡不是"藏了 edge"，而是掩盖了"无信号"；第二口径只作稳健性对照，不替代 UI 的 `pct_exp` 断言。
7. **可验证性地图（已做，2026-12-09）**：全量 71 序列在 20 日主检验下：29 `testable`、38 `unbalanced`、4 `low_power`。结论：多数指标不是"没信号"，是当前 `pct_exp` 尾部结构下不可测；先看 `data/verifiability.md` 再决定要不要跑。
8. **多指数（已做，2026-12-09）**：ZZ500 / ZZ1000 复跑主 spec，均 0 verified（ZZ500 5 null/7 insufficient，ZZ1000 2 null/10 insufficient）；没有翻出新的 edge。 

## 16. 术语

| 术语 | 含义 |
|---|---|
| IC | 指标值与未来收益的秩相关 |
| Odds / 赔率 | 高分位与低分位的未来收益差，对应 UI 的「赔率轴」 |
| Label | 被预测对象：前瞻收益、事件、超额收益 |
| n_eff | 非重叠窗口数，重叠样本的有效样本量 |
| MDE | 给定样本与功效下能检出的最小效应 |
| Verdict | 五态判定：verified / weak / null / insufficient / n/a |
| Family | 一次实验内所有实际检验的格子集合，FDR 的校正范围 |
| Pre-registration | 运行前冻结假设、周期、阈值、成功标准 |
| Placebo | 随机序列/平移标签的负对照，校准流程 |

---

*本文只定义研究层；策略回测、生产审计、数据采集仍按各自规范执行。*
