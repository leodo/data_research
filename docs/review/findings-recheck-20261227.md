# Findings 复核报告（2026-12-27）

复核人：lead（glimmer-uncensored）。方法：逐条实跑门禁/计数/代码锚点，与 R1/R2 ledger 交叉。

> **后续复核勘误**：本表是初次复核。F-6 的 composite/smoke 共享上游归因不成立，F-2/F-4/F-5/F-9/F-10 有计数或措辞错误；后续实测与修复验收以同目录 `findings-remediation-20261227.md` 为准。原表保留审计轨迹，不重写。

| ID | 结论 | 关键证据（命令+退出码/计数） | 修改建议 |
|---|---|---|---|
| F-1 | ✅ 真实 | `tests.manifest_contract` exit=1；manifest 6 个 strength 键，registry 仅登记 5 条（95–109），`strength_932000_cache` 缺失；文件 `strength_zz2000_cache.csv` 60,472,948 字节存在；registry:94 注释「zz2000 未入 manifest」已过时 | registry 补 `dict(key="strength_932000_cache", file="strength_zz2000_cache.csv", ...)` 并改注释；重跑 manifest_contract |
| F-2 | ✅ 真实（口径风险，非值漂移） | `factor_utils.py:25/63/75` vs `audit/transform.py:89/119/130` 两套 spearman/year_ks/year_medians，签名/阈值不同 | 统一真源：audit/transform 改 `from workbench.factor_utils import ...`；加契约测试断言两处输出 diff=0 |
| F-3 | ✅ 真实（长进程跨日风险） | `core.py:26` import 期 `DATA.mkdir`；`:28-29` TODAY_TAG/TODAY import 期冻结；`clock.py` 仅一处读 TODAY_TAG | DATA 惰性初始化（`get_data_dir()`）；TODAY_TAG/TODAY 改为 `today_tag()/today()` 调用时取，保留兼容常量但标注只读一次；加跨日单测 |
| F-4 | ✅ 真实 | `build_own_iv.py:75-135` 7 函数与 `option_core.py:150-367` 逐字相同，build_own_iv 不 import option_core | `from workbench.option_core import norm_cdf, bs_price, ...` 删除本地 7 定义（bs_iv 保留 S/K None 守卫）；重跑 own_iv_cache_check + composite_contract |
| F-5 | ✅ 真实 | `mood_core.py` 2344 行 / 79 def，11 个分区注释 | 按分区拆 `mood_fetch.py` / `mood_panels.py` / `mood_scores.py`，mood_core 保留 re-export 薄壳；import 契约测试不变 |
| F-6 | ✅ 真实（P1，未定位） | `composite_contract` exit=1 max_drift=3.4900 n_shift=168/1264；`smoke` exit=1：000852 2026-12-25 chain_iv 30.43 vs own_iv 26.94 diff 3.49 | 先定位上游时点：断言 chain_iv 与 own_iv 同 data_date；检查链用收盘价日期 vs own_iv 用前一日；composite 补 data_date 对齐断言后再调阈值 |
| F-7 | ✅ 真实（非逻辑漂移） | `research_golden` exit=1：60 行全 n 差 1，max ΔIC=0.0011、max Δp=0.0484、max Δq=0.11；golden 冻结于 2026-12-24，数据已至 12-25；截断到 12-24 重跑 n-diff=0、Δq=0.0 | owner 批准后重冻 golden（`tools/_freeze_l1_golden.py`）；门禁加 data_date 校验：数据前进时自动提示重冻而非误报 |
| F-8 | ✅ 真实（低优先） | `workbench/research/*.py` `def main` 60 个与 `if __name__` 60 个一一对应，runner 纪律统一 | 保持薄壳；补 `docs/research/entries.md` 索引，或 runner 加 `--list`；不急于合并 |
| F-9 | ✅ 真实（设计取舍） | `narrative.py` 848 行/25 def 为 review 最大模块；`us_dark.py:183` WsClient 手写 RFC6455 stdlib-only，security_http 通过 | narrative 按章节拆分；WsClient 抽到 `services/ws.py` 并加帧解析单测 |
| F-10 | ✅ 真实（残留风险） | AGENTS 120 条 vs ci.yml `gate()` 46 步 + 独立步骤已同步（R2 集合差为空）；`ci_contract` exit=0 但只抽查 10+3 | ci_contract 扩展：解析 AGENTS 清单与 ci.yml `gate tests.*` 集合断言相等（豁免条件门禁清单化） |
| F-11 | ✅ 真实 | `ruff check workbench tests tools` exit=1 共 93 错误：gen_oneoff 51 + _probe2 3 + _probe3 12 + _probe4 16 + _probe5 5 + _probe_latest 6；`workbench tests` exit=0 | 清理 6 个未提交 WIP：_probe* 移 `tools/_scratch/`（ruff exclude）或删除，gen_oneoff 提交或删除；重跑 ruff |
| F-12 | ✅ 真实（维护成本） | `docs/FEATURES.md` 109,687 字节；docs 顶层 25 篇 | 按主题拆 `docs/features/*.md` + 索引页；doc_stats_check 不变 |
| F-13 | ✅ 真实 = F-6 的 R2 复核 | 同 F-6 证据 | 与 F-6 合并去重（见下） |
| F-14 | ✅ 真实 = F-7 的 R2 复核 | 同 F-7 证据 | 与 F-7 合并去重 |
| F-15 | ✅ 真实 = F-1 的 R2 复核 | 同 F-1 证据 | 与 F-1 合并去重 |
| F-16 | ✅ 真实 = F-4 的 R2 复核 | 同 F-4 证据 | 与 F-4 合并去重 |
| F-17 | ✅ 真实 = F-5 的 R2 复核 | 同 F-5 证据 | 与 F-5 合并去重 |
| F-18 | ✅ 真实 = F-10 的 R2 复核 | 同 F-10 证据 | 与 F-10 合并去重 |
| F-19 | ✅ 真实 = F-11 的 R2 复核 | 同 F-11 证据 | 与 F-11 合并去重 |
| F-20 | ✅ 真实 = F-8 的 R2 复核 | 同 F-8 证据 | 与 F-8 合并去重 |

## 总体结论

- 20 条全部真实存在，无误报；R1 的 12 条经 R2 角度复核后，8 条升为 F-13..F-20 的重复登记（建议下一轮合并为「R2 复核确认」标注，避免双计）。
- P1 两条（F-6/F-7）均为数据时点问题，非逻辑错误：F-6 上游时点未定位、F-7 golden 冻结滞后 1 天。
- 建议修复顺序：F-1（1 行登记）→ F-7（重冻 golden）→ F-6（定位时点）→ F-4（BS 收敛）→ F-2/F-10/F-11（口径/门禁/卫生）→ F-5/F-9/F-12（结构拆分）→ F-8（索引）。

## 未做

本报告只复核不改代码；修复需 owner 批准后按上表逐条落批并重跑对应门禁。
