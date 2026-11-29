# 期权专栏数据治理整改清单（转期权作者）

发出方：治理侧（verify / repair / governance_gate / CI owner）　日期：2026-11-30
依据：[AGENTS.md](../AGENTS.md)、[DATA_REPAIR_SPEC.md §7](DATA_REPAIR_SPEC.md)、[VERIFY_REPAIR_DESIGN.md](VERIFY_REPAIR_DESIGN.md)
范围：期权 WIP（`workbench/option_core.py`、`workbench/services/option_feed.py`、
`workbench/pipeline/build_option_chain.py`、config 期权字段、smoke 期权断言、期权文档）。
**治理侧不改这些文件**；本清单是整改要求与验收口径，执行归属期权作者。

## 0. 审计结论总览

| 规则 | 判定 | 关键证据 |
|---|---|---|
| 采集走 core 节流 | 部分不符合 | 11 个请求点仅 2 处节流；6 并发池绕过全局节流 |
| 新序列准入六步 | 不符合 | REGISTRY 0 期权条目；13 个写点无 stamp；无 audit |
| 修数只准工具链 | 不符合（间接） | 未登记 → verify/repair/--deep 对期权缓存全盲 |
| 死源孤本保护 | 不适用 | 全活源；保留期政策未登记规范 §5 |
| data/ 不入库 | 符合 | 期权缓存全在 data/ |
| 连续性门禁 | 不符合 | eod 日链无日历审计，probe 只看末日 |
| clone 一口气补齐 | 部分 | 默认仅最近 120 交易日窗口；全历史需手动 --backfill |
| 手写数值 | 符合 | IV/远期均为官方价派生；eod 离线 rebase/郑商所 remap 属确定性派生变换 |

## R1（P0）请求点全走全局节流

现状：仅 [option_core.py:839](../workbench/option_core.py#L839)（DCE 合约表）与 :875（`_em_get`）节流。
**9 处裸请求**：:212 日历、:365/:367 标的收盘价循环、:533 SSE 风险指标、:560 深交所、:592 CFFEX zip、
:674 上期所、:700 大商所快照、:718 广期所、:828 DCE 月份清单。
收盘链构建用 6 并发池（[build_option_chain.py:288](../workbench/pipeline/build_option_chain.py#L288)），
裸请求在池内并发打出——全局节流（≥0.35s/请求）正是为并发池设计的防封禁纪律，此处被绕过。
盘中 feed 路径合规（`_em_get` 节流 + OPTION_POLL_SEC=60 + 观察者心跳停采），保持。

要求：每个网络请求前 `core.throttle()`，或收敛进统一请求 wrapper（参照 `_em_get`）；
并发池可保留，但池内所有请求必须经全局节流。日历等单次请求若豁免须注释理由。

验收（可证伪）：新增零网络测试——mock ak/requests/urllib 跑 `_build_day` 与 backfill 单日，
断言 throttle 调用次数 == 网络请求次数；并发小样本实测相邻请求间隔 ≥0.35s。

## R2（P0）登记 REGISTRY，接入 verify/repair

现状：`workbench/verify.py` REGISTRY 29 条全为旧序列，期权 0 条 → 校验/修复/--deep 对期权缓存全盲，
坏期权数据工具链发现不了也修不了。

要求：eod 日链（`option_chain/cache/eod/`）与各所日档源缓存（SSE 风险指标、czce/shfe/gfex 官方日档、
dce 快照）登记 REGISTRY：key/file/value/freq=D/start(观测起点)/step=option_chain/
refetch 指向**与采集完全相同的函数**；窗口政策用显式豁免字段（如 retain_window=120、tail_exempt），
不得静默放宽 max_gap。非代表品种 120 日窗口、em jsonl 7 天清理登记进规范 §5 保留期表。

验收：`verify --keys <期权键> --no-network` 退出 0；`--sample` L3 逐值相符；
`repair --dry-run` 能列出期权隔离目标；`--deep` 覆盖期权源缓存。

## R3（P0）源缓存写点补出处章

现状：13 个写点无一处 stamp_manifest（option_core.py :214/:309/:323/:371/:550/:685/:705/:725/:859/:954/:988/:1082，
option_feed.py :101-105）。

要求：写点收敛或逐点 `core.stamp_manifest`（source/collector/freq/start）；
页面产物（option_chain.json/live.json）属派生，可走 `run_steps._stamp_step_outputs` 补章
（前提：R2 的 step 归属已登记）。

验收：`data/_manifest.json` 期权键 collector 非 unknown；verify 报告期权无「出处未知」WARN。

## R4（P1）eod 连续性门禁 + clone 首跑补齐

现状：eod 日链无 audit，probe 只看末日日期（与老版换手率同款盲区）；
clone 首跑默认只建最近 OPTION_EOD_RETAIN=120 窗口（[config.py:16](../workbench/config.py#L16)、
[build_option_chain.py:285](../workbench/pipeline/build_option_chain.py#L285)），
CFFEX/商品代表品种全历史需手动 `--backfill`（:297）。

要求：eod 链加 audit json（日期覆盖对照官方日历，窗口豁免显式登记）并进 STEPS 的 audit 字段
（硬缺口判脏机制沿用 turnover）；clone 首跑二选一：自动 backfill 代表品种全历史，
或把窗口政策登记规范并在页面显式披露——选定后写进文档，不得隐式。

验收：audit 硬缺口 → `build_plan` 判脏（同 turnover 机制测试）；
空 data worktree 首跑期权步产出代表品种全历史，或显式降级登记（探针/页面可见）。

## R5（P1）治理专项测试

现状更正：smoke 期权断言**已有效**（子集覆盖/最近两日/门禁无偏差/持仓字段，
[tests/smoke.py:166](../tests/smoke.py#L166) 等；2026-11-30 实测 WIP smoke ALL PASS 退出 0）。
治理侧早前「11 标的断言陈旧」结论已被作者后续修改取代，**撤回，不列整改项**。
缺口是治理专项测试：节流覆盖（R1 验收）、缓存合并只增不减（czce_first_seen/dce 日增/eod rebase
不得削历史）、窗口清理边界（120 日/7 天不得误删代表品种历史）、离线 rebase/remap 确定性
（同输入两跑哈希一致）。

验收：新套件零网络 ALL PASS；通知治理侧把它纳入 CI 与 AGENTS.md 必跑清单（治理侧同步改 ci.yml）。

## R6（治理侧并行项，已执行 2026-11-30）

治理侧已扩 governance_gate 断言面（R9）：「STEPS 凡产逐日源缓存的步（含其 workbench 内部导入闭包）
必须有 REGISTRY 覆盖或显式豁免」，不再限 mood_ csv；日期命名的派生产物目录（daily_reports/snapshots）
不误报。**扩面已落地：本地门禁期权步（option_chain）红，直到 R2 登记完成——属设计意图**；
CI 只跑提交树（期权步未提交），实测不受影响（提交树+新门禁 ALL PASS 退出 0）。
存量豁免仅 own_iv（自建IV 逐日源缓存未登记，治理侧跟进项）；期权作者不需要改门禁文件，
也不得为消红把期权步加进豁免表。

## 协作纪律与验收流程

- 只改期权范围文件；verify/repair/governance_gate/ci.yml 归治理侧，接口需求（如 REGISTRY 新豁免字段）
  在会话提出协商，不自行改。
- 死源缓存（mood_qvix/fear_greed_qvix_*）与本清单无关，不顺手重构。
- 提交仅自己授权范围；结论附可证伪证据（命令+退出码/哈希/逐日 diff）；未验证项显式披露。
- 整改完成后跑：四套零网络测试 + 期权新套件 + `verify --no-network` +
  `verify --keys <期权键> --sample` + `repair --dry-run`，会话通知治理侧复审；
  治理侧出逐条复审结论（锚点+证据）后才算闭环。