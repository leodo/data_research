# 方向性 P(上涨) 研究结果（D1–D8 / directional_v1）

> 回答用户问题：**用这 20 个指标判断沪深300 未来 1/3/5/10/20/60 日涨跌，到底有没有用？**
> 本汇总把 D0→D5 整条研究弧的可证伪证据收敛为一个有效结论。
> 关联：[方向性 V2 设计](../design/RESEARCH_DIRECTIONAL_V2.md)、[因子正确性审计 D0](FACTOR_CORRECTNESS_AUDIT.md)、[研究清单](CHECKLIST.md)、[覆盖结果](COVERAGE_RESULTS.md)、[directional_v1 spec](../../specs/directional_v1.json)。

## 0. 结论摘要（有效结论）

**这些指标不是独立的方向预测器；在「条件化 / 合成」形态下能把 P(上涨) 点估计推入 0.64–0.79 的优秀区间，但经严格样本外验证后衰减到接近随机——至多是一个弱择时倾斜，不足以 promotion 为独立交易信号。`directional_v1` 预登记后 0 verified，这是设计明许可接受的结果。**

分 horizon 的诚实回答：

| horizon | 结论 | 依据 |
|---|---|---|
| **1–5 日** | **≈ 噪声**，不可靠 | 单因子尾部 edge 小且不显著；D1 全 horizon 0/120 存活 FDR |
| **10–20 日** | **弱信号**，条件形态有部分预测力，不足以独立使用 | D2 条件存活集中在 h=20/60；D4 OOS edge 衰减 |
| **60 日** | **最稳健 horizon**：估值（rp/erp）在高波动/底部共振态条件看涨、共振合成把 P(up) 推至 0.64–0.79 | D2 12/320 存活、D4 7/12 持续、D3 共振×高波动 P(up)=0.794 |

**稳健核心**（最值得未来 OOS 确认的信号）：估值因子 **rp / erp_attrib 做多**（高波动 / 底部共振≥60 态）+ **dgz 做空**（confirm=0 态）+ **共振合成**。其中估值簇在 D4 样本外最稳健。

**D6 多指标联立（2026-12-11 补充）**：剂量-反应（共振度计数）与岭 logistic 联立模型同样没有救回信号——D6 族 **0/24 raw 显著（q_min=0.84）**；等权共振计数在 h=60 保留弱余温（+7.6pp，p=0.15），拟合权重模型反而倒挂（高档 −22.5pp）——估计噪声下**等权胜拟合权重**（详见 §3）。

**D7 状态条件联立共振（2026-12-11 补充）**：D2×D6 混合（高波动/底部共振状态 × rp/erp/dgz 核心 × k≥2 等权共振）仍 **0/8（q_min=0.32）**；结构发现——稳健状态内 k≥2 覆盖 91-93% 状态日（核心因子状态内共线，共振是默认而非信号）→ 折端点退化；最佳痕迹为高波动 h=20（格 raw p=0.053 边缘、趋势 ρ=+0.295 p=0.080）与 k=3 全共振小样本迹（详见 §4）。

**D8 跨指数复现（2026-12-11 补充）**：D2 存活格换目标为中证500/中证1000/创业板指——**FDR 复现 8/36、零显著反转**：估值核心（底部共振 h=60）与 breadth 过热（高波动 h=60 负格）是市场-wide 现象（创业板指 +39.0 ≈ 参考 +39.2）；情绪/换手簇（qschsl/margin/dgz/confirm）三目标全不复现（疑 hs300 特异，N12）。样本内复测、不升级 verified（详见 §5）。

**最终判定**：promotion 门槛不放宽（控价同号 + walk-forward + placebo + 快照 + 全局 q + confirmatory 八项全过才 verified）。当前 D1–D4 均为样本内 / exploratory，**0 verified**；`directional_v1` 已预登记，待**未来新 OOS 样本**确认。

## 1. 证据链（D0→D8，全部零网络、可复现、附 commit + 退出码）

| 阶段 | 内容 | 关键结果 | commit | 测试 |
|---|---|---|---|---|
| **D0** | 因子正确性审计 | 14/20 golden 验证；公式正确 ≠ 因子有效 | `e768d9b`/`9f3f18e`/`6121e03` | `tests.factor_formula_golden` |
| **D1** | 方向性扫描 + BH-FDR | **单因子 0/120 存活**（q_min=0.75）；最佳单因子 dgz h=60 edge +24.1pp（p=0.0117）仍不过 FDR | `cb9dc1f` | `tests.research_directional` |
| **D2** | 条件化 P(上涨) | **12/320 存活条件族 FDR**（q_min=0.0）、联合 11/440；**仅样本内** | `04fe216` | `tests.research_conditional` |
| **D4** | purged walk-forward + 校准 + deflated | OOS 命中 **0.565**、平均 edge +3.8pp、衰减 8.3pp、**deflated 0.503≈随机**、校准过自信（pred 0.669 vs actual 0.492）、**最后一折 2025-08→2026-09 转负 −5.9pp**、7/12 持续 | `f03d8b4` | `tests.research_cv` |
| **D3** | 合成 / 共振正式化 | 通用合成 **0/8** 存活（cluster_equal h=60 P(up)=0.643 edge +10.9pp q=0.174）、弱于单因子 dgz；共振×状态 **0/16**（高波动 h=60 P(up)=0.794 但 n=68 小样本） | `dff9478` | `tests.research_composite` |
| **D5** | directional_v1 预登记 + promotion | 独立 family + spec 锁定（confirmatory）+ global_q 存在（n_tests=320 q_min=0.0，12 格 q<0.05 = D2 存活数）；**0 verified 判定** | `71d3830` | `tests.research_integrity` §13 |
| **D6** | 多指标联立：剂量-反应 + 岭 logistic | **0/24 raw 显著**（q_min=0.84）；h=60 剂量趋势 ρ=+0.09（p=0.28）、高共振 +7.6pp（p=0.15）；logistic 逐折 AUC 0.34~0.82 不稳、最近折反转；等权 > 拟合权重 | `22946a7` | `tests.research_joint` |
| **D7** | 状态条件联立共振（D2×D6 混合） | **0/8 raw 显著**（q_min=0.32）；高波动 h=20 格 raw p=0.053 边缘、趋势 ρ=+0.295（p=0.080）；k≥2 覆盖 91-93% 状态日 → 折端点退化；k=3 迹强但 n=36-46 | `e24a868` | `tests.research_hybrid` |
| **D8** | 跨指数复现（目标换 zz500/zz1000/创业板指） | **FDR 复现 8/36、q_min=0.0、零显著反转**；估值/breadth 簇市场-wide（cyb +39.0 ≈ ref +39.2）；情绪/换手簇三目标全不复现（N12） | `6a928a2` | `tests.research_replicate` |

**核心张力**：D2 条件存活（q=0.0）与 D3 共振把 P(up) 点估计推高，但 D4 样本外 deflated≈0.5、D3 通用合成稀释状态条件信号（0/8）——**点估计优秀 ≠ 样本外可交易**。

## 2. 为什么「条件/合成有效、单因子无效」

- **单因子被多重检验淹没**：20 因子 × 6 horizon = 120 格，BH-FDR 后 0 存活（D1）。单因子尾部优势（dgz +24.1pp）在 120 格族系里不显著。
- **状态条件提取真信号**：信号是状态条件的——估值因子在高波动 / 底部共振态才看涨（D2）。条件化把 320 格压到 12 格存活，且存活格 edge 大（+21~+39pp）。
- **合成稀释状态条件**：通用合成（全样本平均）把状态条件信号稀释（D3 0/8）；只有「共振 × 状态」才保住高点估计（高波动 P(up)=0.794），但小样本损失功效。
- **样本外衰减**：D4 purged walk-forward 显示 OOS edge 衰减 8.3pp、deflated 0.503、最后一折转负——样本内 q=0.0 的「极强」信号在样本外回归现实。

## 3. D6 多指标联立（2026-12-11 补充）：剂量-反应 + 岭 logistic

**动机与方法**（commit `22946a7`）：吸收 N7/N8 负结果教训（样本内挑阈值 / 事件太少 / 需真 OOS），选两种「少检验、无阈值挑选」的联立方法：

- **A 共振剂量-反应**：共振度 k = 当日处于有利侧的指标数（direction 调整）；输出 P(up|k) 全表 + Spearman 趋势检验（循环平移 p，单一检验、不挑阈值）+ 高共振顶尾档格（tail_q=0.20，与 D1/D3 同端点可比）。
- **B 岭 logistic 联立模型**：P(up | 20 因子百分位向量)，L2 正则（截距不罚，IRLS），λ 由每折训练集内层 purged 时序 CV 选（平票取大 λ）；外层 purged walk-forward（非重叠测试折 + embargo）；OOS = log-loss/Brier/AUC/方向准确率 vs **双朴素基准**（OOS 事后基率 / 逐折训练基率——分离水平漂移与条件技巧）+ call(p≥0.5)/high 顶尾档可比格。

**结果**（as_of 2026-12-11，20 因子 × 6 horizons，D6 族 BH-FDR）：

- **0/24 raw 显著（q_min=0.84）**——联立族连 raw 显著都没有。
- 剂量-反应：h=60 最强但仍弱——趋势 ρ=+0.090（p=0.280）、高共振格 edge **+7.6pp（p=0.150）**；h=20 +5.3pp（p=0.197）；1–10d ≈ 0。
- 岭 logistic：内层 CV 的 λ 普遍顶到网格上界 3000（训练内关系弱）；逐折 OOS AUC 极不稳定（h=60：0.348 / 0.532 / **0.819** / 0.338——2024-08→2025-08 折强、首尾折反转）；pooled AUC < 0.5（h≥10）；可靠性表显示 OOS 排序相对实际**倒挂**；最近一折（2025-08→2026-09）与 D4「最后一折转负」一致。
- **关键对比**：等权共振计数在 h=60 保留弱余温（顶尾档 +7.6pp，p=0.15），拟合权重 logistic 的高档格反而 **−22.5pp**（p=0.162）——估计噪声下**等权胜拟合权重**（与 D3 cluster_equal 优于拟合合成、模型平均文献 Granger–Ramanathan 一致）。

**判定**：D6 没有救回方向信号——它**强化**了 D1–D5 的结论。唯一延续的线索仍是 h=60 高共振（估值驱动），与 D2 稳健核心一致但不显著。联立方法为预登记端点（`workbench/research/joint.py` 模块文档 + experiment_log 登记）；未来 OOS 随 directional_v1 family 一并复测，优先「状态条件联立」（D2×D6 混合：稳健状态内跑联立）与「受限因子集」（估值核心 rp/erp/dgz），等权口径优先。

## 4. D7 状态条件联立共振（2026-12-11 补充）：D2×D6 混合

**动机与方法**（commit `e24a868`）：负结果库 N11 的复活判据开示「状态条件联立 + 受限因子集 + 等权优先」。D7 = 三者交汇：D2 状态条件 × D4 稳健核心（rp/erp_attrib/dgz，方向锚=审计 h=60 IC 符号）× D6 等权共振。**预登记**（无阈值挑选、无再拟合）：状态 = 高波动(RV20分位≥70)、底部共振≥60；高共振格 = k≥2 多数共振（k = 有利侧核心因子数，NaN 记不利）；端点 = P(up|状态&k≥2) vs P(up|状态)；循环平移 p 在状态日内做；折间一致性 = D4 口径 purged walk-forward 逐折 edge（回应 D4 最后一折转负）。实现：`workbench/research/hybrid.py` / `hybrid_run.py`。

**结果**（as_of 2026-12-11，D7 族 BH-FDR n=8）：

- **0/8 raw 显著（q_min=0.32）**——状态条件联立也未存活。
- 最佳痕迹：高波动 h=20 格 p_up=0.674（edge +3.9pp，n=316，**raw p=0.053 边缘**）、趋势 ρ=+0.295（p=0.080）；底部共振 h=20 趋势 ρ=+0.178（p=0.132）。BH 后全部 q≥0.32。
- **结构发现（折端点退化）**：稳健状态内 k≥2 覆盖 **91-93% 状态日**（rp/erp 同为估值分位同向移动、dgz 反向亦对齐——核心因子在状态内高度共线，**共振是默认而非信号**）→ 逐折 edge 恒 0（格≈状态），折间一致性端点构造性失效（模块已加 `n_zero_edge` 退化计数）。pooled +3.9pp 实际由状态内 k<2 尾部驱动（高波动 h=20 k=0/1：P(up)=0.10/0.14，n=24）。
- **描述性痕迹（假设而非结论）**：k=3 全共振格强——高波动 h=20 **0.861**（n=36）、底部共振 h=20 **0.891**（n=46）、底部共振 h=60 0.761（n=46）；但 n 小、且属 k 表事后注目（N7 教训：登记为待未来 OOS 的假设，不进本族）。

**判定**：D7 强化总结论——方向信号在「状态条件 × 受限核心 × 等权」的最优组合下仍不存活；**新负发现：受限核心在稳健状态内过于共线，等权计数失去区分力**。最有希望的两条线索（趋势检验 ρ=0.295 p=0.080；k=3 全共振迹）均为预登记端点产物，待未来新 OOS 样本复测。

## 5. D8 跨指数复现（2026-12-11 补充）：市场-wide 还是 hs300 特异？

**动机与方法**（commit `6a928a2`）：D0–D7 全部以 hs300 为目标；D2 的 12 个条件存活格可能是「市场-wide 现象」或「hs300 特异」。D8 只换一个变量——目标收益换成中证500/中证1000/创业板指（`data/index_px` 本地缓存，2016→2026 全覆盖、零网络），因子（市场-wide 分位轨）、状态（hs300 长历史 + turning_panel）、日历同 D2；机器复用 `conditional_directional_scan`（不造第二套）。复现族 = q_cond<0.05 全部 12 格（程序化提取、无二次挑选）× 3 目标 = 36 检验；**复现判据预登记**：同号 + 族内 BH q<0.05。实现：`workbench/research/replicate.py` / `replicate_run.py`。

**结果**（as_of 2026-12-11，D8 族 BH-FDR n=36）：

- **raw 12、FDR 复现 8、q_min=0.0；零显著反转**——按预登记解释守卫（指数高相关→复现成功是弱证据、显著反转才是 hs300 特异的强证据），**零反转 = 无 hs300 特异证据**。
- **复现子集 = 市场-wide 宏观/估值簇**：底部共振≥60 rp/erp_attrib h=60 在 zz500（+35.6）与创业板指（**+39.0 ≈ 参考 +39.2**，几乎相同）FDR 复现；高波动 breadth_ma200 h=60 负格三目标全复现且更强（−47.4/−46.5/−40.9 vs 参考 −28.5）；低波动 margin_participation h=60 仅 zz500 复现（+23.8）。
- **不复现子集 = 情绪/换手簇**：qschsl（上涨/底部共振<60）、margin（底部共振<60/上涨）、confirm=0 dgz——三目标全不显著（p=0.11–0.99，部分同号不显著 → 守卫「居中」，登记 N12）。
- 边缘痕迹：高波动 h=20 估值格（rp/erp/magic）在 cyb 同号 raw 显著（+20~26.4，p=0.025–0.035，q=0.08–0.11）、zz1000 magic 同号 raw（+19.7）；zz500 全不显著。
- rp==erp_attrib 状态内同值（n=95 同日）——再次印证 D7 共线发现。

**解释守卫（不对称性）**：hs300/zz500/zz1000/创业板指高度相关（共同宏观驱动），且这是**样本内同期复测（非 OOS）**——复现成功不把格升级为 verified；但零反转 + 几乎相同的幅度支持「市场-wide 现象」判读。D2 存活格的证据状态由「hs300 样本内」升级为「**市场-wide 样本内、跨指数复现、待 OOS**」。情绪/换手簇不复现提示其可能 hs300 特异，但逐格分解显示 qschsl 是唯一真特异候选、margin 状态条件可转移、高波动 h20 功效受限（N12：逐格重测判据已细化）。

**机制分解（同晚探针 2，细节在 N12）**：格内 n_signal 三目标相同（状态市场-wide、日历对齐）→ 不复现是真实衰减/反转而非样本量差异。衰减率分组：复现 8 格 mean 1.17（breadth 小盘更强 1.43–1.66×）；同号 raw 4 格 mean 1.02（n=68–70 功效受限，MDE≈17pp）；同号不显著 20 格 mean 0.52；**反转 4 格全部 qschsl**（−0.02~−0.28×，不显著，守卫「居中」）。分因子：qschsl（全市场换手率）= 唯一真特异候选；margin（两融参与率）= 低波动 zz500 复现（0.84×/p<0.001）、仅上涨/底部共振<60 格 hs300 特异；高波动 h20 估值格 = 功效受限非特异（cyb 同号 raw 显著）。估值簇可转移但 zz1000 底部共振最弱（0.65×）——估值共振向最小盘传导递减。

**严格时间切分复测（2026-12-11 晚体检，`runtime/strict_split.py`，gitignored 产物可复现）**：回答「能否不等未来数据、直接把历史切样本内/外」——只用 ≤2023 历史重新选格（states 在早期数据上重算、无 lookahead；全宇宙 320 格扫描），再用冻结格定义在 2024-01-02→2026-12-11 holdout（713 交易日）检验。结果：

- **选择不稳定**：早期窗（1940 天）仅 4 格存活（上涨 margin +28.9、上涨 qschsl +25.5、底部共振<60 margin +21.1、高波动 etf300_ratio h20 +24.4），与全历史 12 格重叠仅 **3/12**；其余 9 格早期 edge 相近（底部共振≥60 rp/erp 早期 +32.5 vs 全 +39.2；confirm=0 dgz 早期 +29.5 vs 全 +30.8）但早期 n 小、q 不过（0.44–1.0）——12 格清单对选择窗敏感。
- **Holdout 检验（12 冻结格）**：**严格存活 0/12**（无一格同号 + holdout 族 BH q<0.05）；**同号 10/12**——估值/共振簇与低波动 margin 方向保持（confirm=0 dgz +31.3≈ref+30.8；底部共振≥60 rp/erp +30.3 vs ref+39.2；低波动 margin +23.8 vs +28.3），高波动稀有 4 格方向同号但 n=17–18 不可检验；**反转 2/12——全是上涨态 qschsl/margin**（−19.1/−20.4 vs ref +24.8/+27.7），且恰是早期窗 3 存活格中的 2 个。
- **directional_v1 4 因子端点（无条件 h=60 预览）**：全部与预登记符号同向、幅度 ≥ min_effect 5pp（rp/erp +27.5、dgz +25.3、margin +17.5；n≈131），但块 bootstrap（计 60 日重叠收益自相关）p=0.33–0.65，**无一显著**。
- **判读**：方向持续性是真的（10/12 同号、4/4 端点同向），但 3 年 holdout 上无一可单独确证——稀有态格与无条件端点在短窗口都缺功效；上涨态反转是 D4「近年衰减」的具体化。**体检不替代终考**：holdout 曾被 D4 走查/设计迭代看过（设计层污染仍在），正式终考仍待未来数据；但体检把确认清单收窄了（估值簇 + 低波动 margin + dgz 方向保持，上涨 qschsl/margin 疑 regime 反转，高波动稀有格需更长窗口）。

**前推扩展复测（2026-12-11 深夜 Tier 2，`runtime/tier2_split.py`，零生产改动）**：bond10 源实测有 2002-01-04 起数据（现 2010 是 fetch 参数自截）→ rp/erp 重算到 2002（与卡片重叠段 max|diff|=0.0000 精确复现）；高波动/低波动/上涨态由 hs300 重算到 2002-2003，底部共振/confirm 卡 2016-01（turning_panel 起）。干净严格切分（选 ≤2018 扩展窗 / 考 2019-2026 八年；窗口不重叠、每因子口径前后一致）：**112 格 0 过 BH（q_min=0.555）**——12 存活格从老历史不可发现；其选择窗 edge 多近零或翻转（低波动 margin −0.2→holdout +30.8 全由近期；高波动 erp/rp +3.4→+35.1；magic −1.8→+23.3；上涨 qschsl +20.6 raw p=0.02 唯一近门槛且最时间稳定）。Holdout（污染参照）同号 12/12、FDR 显著 3/12（低波动 margin q=0.0、高波动 rp q=0.03、高波动 erp q=0.047）。**判读：信号是「近期现象」（集中 2019-2026）、非全历史稳健；方向真实性在但 regime 依赖；未来终考仍不可替代且不应假设信号永续。** 源深度：PE 1997、bond10 源 2002、两融户数 ~2015-05 封顶（中证披露限制）、成交额 1990（率/市值 2015 起）、breadth 缓存 2015-01 起。

**B线体检三件套 + A2 终考预登记（2026-12-11 深夜，`runtime/{power_analysis,tier2_placebo,b2_rolling}.py` gitignored 产物可复现）**：三个独立探针回答「3/12 FDR 是不是真的、信号何时 emergence、要多久能确证」——

- **B1 placebo 校准（`tier2_placebo.py`，N=30）**：7 因子 holdout pct 各自随机 circular-roll 平移（保边缘分布+自相关、断 pct↔收益对齐 = 结构 null），重跑 12 格 holdout + BH。观测值精确复现（可检验 12、raw 7、FDR 3）；零分布 raw 均值 0.67/12（max 2）、**FDR 均值 0.10/12（max 1）**、**P(FDR≥3)=P(raw≥7)=0.000**。判读：Tier 2 的 3/12 FDR 几乎确定为真信号而非 BH 假阳性伪影；FDR 机器在 12 格正相关下保守，连带背书 D2/D8/严格切分的 FDR 结果。
- **B2 滚动轨迹（`b2_rolling.py`，滚动 3 年窗步长 6 月）**：**低波动 margin** 2015–2018H1 ≈ 零/负（−4.4~+5.9）→ **2018H2-2019 突变 emergence**（+32.3→+44.0 峰值）→ 2021 起稳定 +20~+50；**上涨 qschsl** 均值正（+6~+27）但**两段翻转**（2018-01 −12.0；2023-01~2024-01 −19~−25），2024-07 后回正；**高波动 rp h20** 2016-2018 负（−4.2~−22.8）、2019 起强正（+34~+51，稀有格 n 小）。三格同在 **2018H2-2019 转变/增强 → regime shift 假设**（注册制/北向扩容/机构化）。对 Tier 2 判读的修正：「上涨 qschsl 最时间稳定」降级为**均值正但 regime 敏感**；**低波动 margin 成为唯一同时满足时间稳健（2021 起稳定）+ 跨指数可转移（D8 zz500 0.84×）+ placebo 验证为真（B1）的候选**。
- **A1 功效分析（`power_analysis.py`）**：由 (edge, n, p) 反推有效方差（n_req=n×(z_req/z_obs)²，z_req=2.80=α0.05 双侧 80% 功效），÷触发率→日历年数：**低波动 margin ~1.7 年**（edge 减半 ~6.7 年）；高波动 rp/erp h20 8.0/9.9 年；margin 端点 8.5 年；**其余全部 >10 年**（上涨 qschsl ~108 年、上涨 margin ~224 年、底部共振簇 13-18 年、rp/erp/dgz 端点 63-109 年）。h=60 重叠收益自相关膨胀下，edge<25pp 的格确证需数十年——**未来终考现实收窄为「低波动 margin（近期）+ 高波动估值簇（中期）」**。
- **A2 预登记（`specs/directional_oos_v1.json`，锁 `53e1a707a385` confirmatory，族=directional_oos_v1，契约测试 `tests.research_oos_spec`）**：数据到达前锁死——PRIMARY 低波动|margin h60（sign −1）；SECONDARY 高波动|rp/erp h20（sign +1）；MONITORING 上涨|qschsl h60（只报轨迹不计确认）。pass = 同号 ∧ 族内 BH q<0.05 ∧ |edge|≥5pp ∧ n≥30；regime 检查（2018-19 regime 是否延续）仅作语境；首次正式复考 ≥24 个月新 OOS（最早 2028-12-31）+ 年度轨迹汇报（B2 方法）+ stop_rule（连续 2 年轨迹翻转且 n≥100 → 降级）。终考用生产口径，Tier 2 扩展口径仅作轨迹证据。与 directional_v1（端点终考）独立并存：两族分跑。

**V3-P4 regime 正式化补遗（2026-12-16，`data/research/regime_formal/`）**：波动(rv20 分位两带)×动量(mom60 符号)四格网格对 D1 全 20 因子 × h{20,60} 重跑条件 edge（160 格 BH：raw 17 / FDR 11 / q_min=0.0）。对终考清单的三条修正证据：
1. **PRIMARY 格 regime 条件依赖实锤**：低波动|margin h60 两子格 BH 均存活（低波动上涨 +29.66pp q=0.025、低波动下跌 +26.18pp q=0.0），但 2024+ holdout 分化——低波动下跌子格 +22.52pp（p=0.01，n=32）同号确证，低波动上涨子格 −41.44pp 翻转。稳定性条件于 mom60 状态。
2. **stop_rule 语义缺陷**：现行「连续 2 年轨迹翻转且 n≥100」按低波动整格评估实测不会触发（无连续翻转），整格轨迹掩盖 regime 结构。建议改为低波动×涨/跌子格分别评估、翻转判定先剔除 regime 切换年（锁定 spec 未动，修订建议登记 negative backlog N19）。
3. **SECONDARY 格体制依赖超预期**：rp/erp_attrib h60 格间极差 59.87pp（低波动下跌 +38.12 q=0.0 vs 高波动上涨 −21.75 翻转）；全样本最强格是低波动下跌而非预登记高波动格——终考复评须带状态条件。margin 滚动轨迹 2018H2-2019 emergence 在子格层面可见且分化（低波动上涨子格最强 +30.68）。轨迹自动化已上线（V3-P9：`workbench/research/trajectory.py` 挂周频刷新链，首条 V3-P9-2026-W51 已落 trial_log）。

## 6. 边界与 caveat（诚实披露）

1. **h=60 方向锚含样本内选择 caveat**：方向锚按全样本 h=60 IC 符号选定；短 horizon 更干净。
2. **D2 存活格 q=0.0 是样本内现象**：p_shift=0.0（强信号循环平移 p）所致；D4 OOS deflated≈0.5 才是样本外真面目。
3. **校准过自信**：预测 P(up) 0.669 vs 实际 0.492（D4）——点估计偏高，使用时须打折。
4. **最近一折转负**：2025-08→2026-09 OOS edge −5.9pp——信号近年衰减，须持续 OOS 监控。
5. **legacy 坏 PE 缓存** `data/mood_all_pe.csv` 不被读取（生产用 `data/mood_all_pe_lg.csv`）。
6. **共振×状态探针**（`runtime/d3_state_conditional.py`）是 gitignored runtime 产物，可复现但未提交。

## 7. 后续（非结论必需）

- **未来 OOS 确认**：`directional_v1` 已预登记 + 锁定，待新 OOS 样本（显式 lock + 全局 FDR）确认；D6 联立方法（剂量-反应/岭 logistic）与 D7 状态条件联立（含趋势检验与 k=3 全共振假设）为预登记端点，随 family 一并复测。**D8 追加（2026-12-11 晚逐格细化，机制分解见 N12）**：估值/breadth 簇格（复现子集）应在新 OOS 上跨指数同样复现——若不复现则「市场-wide」判读存疑；情绪/换手簇逐格复测：qschsl 格新 OOS × 跨指数反转/消失持续则降级移出确认清单（唯一真特异候选），margin 低波动格应在 hs300+zz500 复现（仅上涨/底部共振<60 格仍不显著则单独降级），高波动 h20 格用更长 OOS 窗口复测（功效受限、不降级），dgz confirm=0 足够 n 下同号衰减持续则降级。这是设计明指的「未来新 OOS 样本」路径。
- **严格切分体检含义（2026-12-11 晚，见 §5）**：确认清单收窄——估值/共振簇（底部共振 rp/erp、confirm=0 dgz）与低波动 margin 在 2024–2026 holdout 方向保持，列为未来 OOS 优先复测对象；上涨态 qschsl/margin holdout 反转（−19/−20pp），未来 OOS 若持续反转→降级移出；高波动稀有 4 格 3 年窗口 n=17–18 不可检验，需更长 OOS 或维持「样本不足」。4 因子端点（rp/erp/dgz/margin）3 年全同向但均不显著——方向信心存在、幅度待终考。
- **Tier 2 前推体检含义（2026-12-11 深夜，见 §5）**：信号集中 2019-2026、老历史不可发现（0/112）——确认清单进一步收窄：**上涨态 qschsl 是唯一既时间稳定（选择窗 +20.6/raw p=0.02）又 holdout 同号的格**，优先跟踪；低波动 margin 全由近期 emergence（−0.2→+30.8），需监控是新 regime 还是噪声；高波动 h20 估值簇近年才 emergence（老数据近零）——未来 OOS 应视作「测新 regime 持续性」而非「复现旧信号」。
- **B线体检 + A2 预登记含义（2026-12-11 深夜，见 §5）**：确认清单重排并锁进 `specs/directional_oos_v1.json`（预登记+锁定，契约测试 `tests.research_oos_spec`）——**低波动 margin 升 PRIMARY**（B2：2018H2 emergence、2021 起稳定；D8：zz500 可转移；A1：~1.7 年可确证；B1：placebo 验证为真）；高波动 rp/erp h20 = SECONDARY（8-10 年）；上涨 qschsl 降 MONITORING（B2：2023-24 两段翻转、regime 敏感——**覆盖上一条「qschsl 优先跟踪」**）。首次正式复考最早 2028-12-31（≥24 个月新 OOS），年度轨迹汇报，stop_rule 已锁。
- **D7 教训 → 方法方向**：等权共振在共线核心上退化（k≥2 覆盖 >90% 状态日）；若再研究联立，应选**状态内低共线的因子组合**或把端点移到 k 表两端（k=3 全共振 / k≤1 尾部），并预登记事件数门槛。
- **D0 可选跟进**：6 个供应商/代理因子的语义保真、7 张非矩阵卡片（审计 §6）。
- **治理项**（2026-12-11 晚完成，`6dca58c`/`ffd542f`/`d107d15`）：composite 基线快照刷新（fx_fe 数据修订，旧基线存 pre_fxfe_20261211）+ research golden 再生（L1 12-11）；`storage:high` 决策 = 预算 1536→2304MB（post-W3 合法增长；CI ruff 门禁修复 7→0，告警清零）；odds_2026Q4/_alt 基线锁（confirmatory `64e8519a`/`12eabbe4`）；W8b promotion = 否（COVERAGE_RESULTS §4，永久 exploratory）。

## 8. 复现命令（零网络）

```
python -m tests.factor_formula_golden     # D0 因子正确性
python -m tests.research_directional      # D1 方向性扫描
python -m tests.research_conditional      # D2 条件化
python -m tests.research_cv               # D4 walk-forward
python -m tests.research_composite        # D3 合成/共振
python -m tests.research_joint            # D6 多指标联立
python -m tests.research_hybrid           # D7 状态条件联立共振
python -m tests.research_replicate        # D8 跨指数复现
python -m tests.research_integrity        # D5 预登记诚信（§13 directional_v1）
# 真实数据产物（写 data/research/directional/）：
python -m workbench.research.directional_run
python -m workbench.research.conditional_run
python -m workbench.research.cv_run
python -m workbench.research.composite_run
python -m workbench.research.joint_run          # D6 跑批（写 joint.{json,md,csv}）
python -m workbench.research.hybrid_run         # D7 跑批（写 hybrid.{json,md,csv}）
python -m workbench.research.replicate_run      # D8 跑批（写 replicate.{json,md,csv}）
python -m workbench.research.directional_promote   # D5 audit + family global_q
```
