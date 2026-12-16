# V3/P1 共线性聚类剪枝 + 代表因子重扫（2026-12-16）

> 上位约束：[AGENTS.md](../../AGENTS.md)。规格来源：[RESEARCH_PLAN_V3.md](RESEARCH_PLAN_V3.md) §3 P1（预登记端点已锁死，照做不改）。
> 前置证据：[DIRECTIONAL_V1_RESULTS.md](DIRECTIONAL_V1_RESULTS.md) §1–§2（D1 口径：20 因子 × 6 horizon = 120 格，单因子 0/120 存活 FDR，q_min=0.75）；D7 结构发现（rp==erp 状态内同值，n=95 同日，核心因子高共线）；[specs/directional_v1.json](../../specs/directional_v1.json)。

## §预登记（跑数前锁定：2026-12-16T12:31+08:00）

**假设**：D1 族系（20 因子 × 6 horizon = 120 格）被共线性冗余压低 BH 功效；剪枝后族系缩小、真实效应相对通过率上升。D7 已证 rp==erp 状态内同值。

**输入与样本窗**：`data/factor_matrix.csv` 的 `__pct_exp` 轨 × D1 20 因子；样本窗 **2016-01-11 → 最新**（矩阵实测 2016-01-11→2026-12-15，2655 行；与 D1 scan.json start 对齐）。

**D1 因子清单（程序化提取，不手抄）**：从 `data/research/directional/scan.json` 的 rows 提取 key 集合 → 与矩阵 `__pct_exp` 列求交集 → 要求方向锚（`data/efficacy_audit.json` h=60 IC 符号，与 D1 同源）非零。实测 20 因子全部满足，清单登记进 `data/research/cluster/prune.json` 的 `factor_list` 字段。

**聚类口径（固定值，不扫描）**：

| 项 | 预登记值 |
|---|---|
| 距离 | 1 − **带符号** Spearman ρ（`workbench.factor_utils.spearman` 两两计算；ρ NaN → 距离 1.0，视为远） |
| 带符号的含义 | rp/erp 这类同向高相关必须并簇（ρ≈+1 → 距离≈0）；反相关对（ρ≈−1 → 距离≈2）必须分开 |
| 层次聚类 | average linkage（`scipy.cluster.hierarchy.linkage`，precomputed 距离矩阵） |
| 切割阈值 | ρ ≥ 0.85 ⇔ 平均链接距离 ≤ 0.15（`fcluster(criterion='distance', t=0.15)`），固定不扫描 |
| 代表因子 | 簇内 **medoid**：与簇内其他成员平均带符号 ρ 最大者；平票按 key 字典序取首；每簇恰一个；**不用结果变量挑选**（hs300 收益不参与聚类与代表选择，避免样本内自证） |

**重扫口径 = D1 同口径（机器复用，不造第二套）**：对代表因子集跑 `workbench.research.directional.directional_scan` + `apply_directional_fdr`——pct_exp × h∈{1,3,5,10,20,60}（`DEFAULT_HORIZONS`），有利尾档 tail_q=0.20 尾部 edge，方向锚=efficacy_audit h=60 IC 符号，`circular_shift_p` 抗自相关 p（n_boot=1200，seed=`random_seed(key, horizon, 'shift')`），族内 BH-FDR（α=0.05；族 = p_shift 非 None 的格子）。剪枝前基线数字程序化读自 `data/research/directional/scan.json` 的 `fdr` 块（n_tests=120 / raw_sig=5 / fdr_sig=0 / q_min=0.75），不手抄。

**判据（预登记）**：剪枝后 BH 族系大小 ≤ 原族系 60%（120 格 → 代表因子 ≤ 12 个）；报告 raw 显著数、q_min、fdr_sig、剪枝前后对比表。若剪枝后仍 0 存活（raw 或 FDR），结论记「剪枝不解决功效问题，瓶颈是效应量本身」——同样是有效结论，进 negative backlog 候选。

**rp/erp 同簇预期**：D7/D0 已证 rp==erp 同源共线，预期同簇；实测如实登记——同簇 = 与预期一致；不同簇 = 结构意外，在阶段文档显式披露原因（带符号 ρ 实测值）。

**PIT 契约**：聚类只消费 ≤ as_of 的行；追加未来行不改变历史簇归属（契约测试 `tests/research_cluster.py` §4）。正式跑数 as_of=矩阵最新日，契约由测试在合成数据上验证。

**零网络**：全部只读本地 `data/`。产物：`data/research/cluster/{prune.json,prune.md,prune.csv,rescan.json,rescan.md,trial_entry.json}`、`workbench/research/cluster_prune.py`、`workbench/research/cluster_prune_run.py`、`tests/research_cluster.py`、本文档。trial 条目由 lead 合并进 `data/trial_log.json`（本阶段不碰生产 trial_log）。

## §执行结果（跑数后回填）

**跑批**：`python -m workbench.research.cluster_prune_run`（as_of 2026-12-15，窗口 2016-01-11→2026-12-15，2655 行，20 因子全部通过清单提取）。

### 簇结构（ρ≥0.85 average linkage 切割）

**20 因子 → 17 簇**：仅 3 对通过 ρ≥0.85 切割并簇，其余 14 因子各自独立成簇（单元素簇 medoid = 自身）。

| 簇 | 成员 | ρ | medoid（代表） | tie-break |
|---|---|---|---|---|
| 估值核心 | rp, erp_attrib | **1.0000**（实测 0.99999987） | erp_attrib | 平均 ρ 完全相等 → 字典序取首 |
| 宽度得分 | breadth_score, nhnl | 0.9003 | breadth_score | 同上（单对成员，平均 ρ 对称相等） |
| 参与率/换手 | margin_participation, qschsl | 0.8862 | margin_participation | 同上 |

**rp/erp 同簇核对**：**同簇，与 D7/D0 预期一致**（ρ=0.99999987 ≈ 1，D0 证 erp==rp 同源）。带符号聚类同时验证：magic 与 rp/erp ρ=−0.84（强负）→ 距离 1.84 → 正确分簇（magic 方向锚=空、rp=多，语义一致：magic 高=股相对债贵 ↔ rp 低）。

**结构发现（预登记未料，如实披露）**：全窗 pct_exp 轨的共线性**远弱于 D7 的状态内共线**——D7「核心因子状态内高度共线（rp==erp 状态内同值）」在全窗口口径下只有 rp/erp 一对达标；次高相关对全部落在阈值之下：dgz/margin_index 0.82、erp_attrib/magic −0.84、erp_attrib/zzpgnh −0.81、etf300_ratio/magic −0.77、adv_ratio/arms 0.74。**固定 ρ≥0.85 切割对 pct_exp 轨过于保守**，这是判据未达标的直接原因。

### 剪枝前后对比（D1 同口径重扫，机器复用 directional_scan + apply_directional_fdr）

| 口径 | 因子数 | 族系格数 | raw 显著 | FDR 存活 | q_min |
|---|---|---|---|---|---|
| 剪枝前（D1 发布基线，as_of 2026-12-11） | 20 | 120 | 5 | 0 | 0.75 |
| 剪枝前同窗复现（对照轨，as_of 2026-12-15） | 20 | 120 | 5 | 0 | 0.801 |
| 剪枝后（17 代表因子，同窗） | 17 | **102** | **3** | **0** | **0.765** |

- **判据核对**：族系 102/120 = **85% > 60% → 未达标**（预登记判据如实执行，不改口径）。
- **raw 显著格变化**：D1 发布基线 5 格（dgz h60 +24.1pp p=0.0117、adv_ratio h5 +4.9pp p=0.0200、mcclellan h1 +4.2pp p=0.0233、nhnl h1 +4.2pp p=0.0250、qschsl h60 +14.6pp p=0.0317）→ 剪枝后 3 格（dgz h60 p=0.0117、mcclellan h1 p=0.0150、adv_ratio h5 p=0.0233）。**丢失 2 格**：nhnl h1（代表 breadth_score ρ=0.90 未保住 raw 显著）与 qschsl h60（代表 margin_participation ρ=0.886 未保住）——ρ≈0.89 的相关对，尾档仅部分重叠，显著性不迁移。mcclellan p 0.0233→0.0150 为窗口漂移（基线 as_of 12-11 vs 当前 12-15），同窗对照轨 q_min 0.801→0.765 显示剪枝仅带来边际改善。
- **判定（预登记明许结论路径）**：剪枝后仍 **0/102 存活 BH**（q_min=0.765 ≫ 0.05）——**剪枝不解决功效问题，瓶颈是效应量本身**。与 A1 功效分析（edge<25pp 确证需数十年）、D4 OOS deflated≈0.5 同向。族系缩小 15% 连「真实效应相对通过率上升」的边际收益都没换来（raw 5→3 反而净减）。
- **对终考的含义**：共线性剪枝作为「提功效」手段在本数据上无效；若未来重启方向线，应把资源投向状态条件轨（D2/D7 存活区）与 P2 横截面维度，而非继续压缩时序族系。建议进 negative backlog（复活条件：若未来出现 ρ≥0.85 对数 ≥8 的因子池，或效应量 edge≥25pp 的格，重测剪枝收益）。

### trial 条目

`data/research/cluster/trial_entry.json`（id=T_V3_P1，ts=2026-12-16T13:25:11+08:00，round=V3，spec_sha1=c3c493bc3e4b，n_tests=102）待 lead 合并进 `data/trial_log.json`（本阶段未碰生产 trial_log）。

## §证据区

| 命令 | 退出码 | 结果 |
|---|---|---|
| `python -m tests.research_cluster` | **0** | ALL PASS（30 checks：确定性逐字节/距离对称/medoid 唯一+最大性/带符号分离/PIT 契约/真实矩阵 rp-erp 同簇与族系断言/产物对账） |
| `python -m tests.research_golden` | **0** | ALL PASS（maxΔIC=0/maxΔp=0/maxΔq=0，FDR_sig=0——P0 重冻结后基线绿） |
| `python -m tests.governance_gate` | **0** | ALL PASS（11/11 节） |
| `python -m tests.docs_contract`（加跑，新文档链接合规） | **0** | ALL PASS |
| `python -m workbench.research.cluster_prune_run` | 0 | 落盘 6 产物 |

产物清单：`data/research/cluster/{prune.json, prune.md, prune.csv, rescan.json, rescan.md, trial_entry.json}`；代码：`workbench/research/cluster_prune.py`（纯函数）、`workbench/research/cluster_prune_run.py`（跑批）；测试：`tests/research_cluster.py`。零网络、只读生产缓存、未改 trial_log/计划文档/backlog/DIRECTIONAL_V1_RESULTS。
