# -*- coding: utf-8 -*-
"""data/ 存储体检：只读扫描 + 资产分级表（单一来源）
====================================================
定位：微信式「存储空间管理」的后端。回答三个问题——多大 / 在哪 / 能不能清理。
**只读、零网络、不删任何文件**：清理动作只产出命令提示，由用户自行在终端执行。

分级依据来自 docs/DATA_LAYOUT.md 的可删性表 + AGENTS.md 数据硬规则，结构化到
STORAGE_POLICY。新增资产只在此表加一行，页面与 tests.storage_contract 同时生效。

四级 + 未分类默认：
  A free    自由清理：页面产物/派生产物，零网络秒重建。页面可给删除命令。
  B costly  重建昂贵：可重建但需大量请求/分钟级。只提示成本，不建议删。
  C protected 受保护：死源孤本、隔离件、归档。硬规则禁删，删了找不回。
  D shared  共享核心：被多页面/功能消费（stockcache 等）。绝不删，列消费者。
  未分类    默认按 C 处理（禁止清理），并在页面显著提示「未登记，勿动」。

共享数据约定（用户 2026-12-09）：
  - stock_daily 是唯一主源，breadth_prices/crowding_amounts 是 legacy 副源；
    后者清理只能走 tools/legacy_cleanup.py --apply --yes（移动非删除，可恢复），
    且必须满足 stock_daily 覆盖≥1000、dual=0、30天未更新。
  - 消费者只读共享层，本模块只做元数据扫描，不触碰任何数据文件内容。
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from workbench.core import DATA
from workbench.paths import DOCS

# 分级表：key 是 data/ 下的顶层文件名/目录名（glob 风格前缀匹配见 _match）。
# level: A free / B costly / C protected / D shared / U unclassified
# consumers: 消费该资产的功能/页面（D 级必填，其余可选）
# rebuild: 重建命令或工具（A/B 级必填；C 级给出原因）
# reason: 为什么是这个等级（写进页面，可证伪）
STORAGE_POLICY: list[dict[str, Any]] = [
    # ---- D 共享核心：删了连累其他页面 ----
    dict(key="stock_daily", level="D", group="共享缓存", label="全市场逐股日线（主源）",
         consumers=["breadth", "crowding", "sector"],
         rebuild="python -m workbench.entry.start_site --only=crowding（走统一缓存层重采）",
         reason="stockcache 唯一主源；breadth/crowding/sector 共同消费。禁止直接删。",
         note="约 5583 只 / 330MB；重建需逐股抓取约 33 分钟"),
    dict(key="breadth_prices", level="D", group="共享缓存", label="逐股收盘价（legacy 副源）",
         consumers=["breadth"],
         rebuild="python tools/legacy_cleanup.py --apply --yes（移入 _legacy_archive，可恢复）",
         reason="legacy 副源，30 天迁移窗口内只读保留；只能走官方工具归档，不可直接删。",
         note="约 205MB；与 stock_daily 重复，迁移后是可释放空间的主力"),
    dict(key="crowding_amounts", level="D", group="共享缓存", label="逐股成交额（legacy 副源）",
         consumers=["crowding"],
         rebuild="python tools/legacy_cleanup.py --apply --yes（移入 _legacy_archive，可恢复）",
         reason="legacy 副源，30 天迁移窗口内只读保留；只能走官方工具归档，不可直接删。",
         note="约 271MB；与 stock_daily 重复，迁移后是可释放空间的主力"),

    # ---- C 受保护：硬规则禁删 ----
    dict(key="stock_daily_adj_bad", level="C", group="回测隔离", label="复权坏文件隔离区",
         rebuild="不可直接重建：源数据本身为负价/跳空或北交所 hfq 异常",
         reason="build_adj_close --repair 隔离的不合格文件，保留用于追溯；评审期禁删。",
         note="不进 stock_daily_adj，不参与回测"),
    dict(key="delisted_bad", level="C", group="回测隔离", label="退市股坏文件隔离区",
         rebuild="不可直接重建：腾讯 hfq 源返回负价",
         reason="build_delisted 隔离的源数据异常股票，保留用于追溯；评审期禁删。",
         note="18 只负价退市股已从可用池移除"),
    dict(key="mood_qvix.csv", level="C", group="死源孤本", label="恐慌指数（QVIX 孤本）",
         rebuild="不可重建：optbbs 源已不可达",
         reason="AGENTS.md 硬规则 4：死源缓存是孤本，禁删、禁隔离、禁整表覆盖削历史。",
         note="全站唯一副本，删除后永久丢失"),
    dict(key="fear_greed_qvix_", level="C", group="死源孤本", label="恐贪指数（QVIX 孤本系列）",
         rebuild="不可重建：源已不可达",
         reason="AGENTS.md 硬规则 4：fear_greed_qvix_*.csv 死源孤本，禁删禁隔离。",
         note="前缀匹配，覆盖该系列全部文件"),
    dict(key="_quarantine", level="C", group="修复隔离", label="修复隔离件",
         rebuild="评审期内不可删；30 天后按策略清理",
         reason="DATA_LAYOUT：修复前旧数据的唯一备份，评审期内不要手动删。",
         note="隔离不删除是 AGENTS.md 硬规则 3 的要求"),
    dict(key="_legacy_archive", level="C", group="归档", label="legacy 归档区",
         rebuild="归档区内可恢复；30 天后按策略清理",
         reason="legacy_cleanup.py 移入的旧缓存，保留期内的可恢复副本。",
         note="30 天保留期"),
    dict(key="review", level="C", group="派生归档", label="每日复盘归档",
         rebuild="data/review/ 只增不减，禁止整表覆盖削历史",
         reason="AGENTS.md 硬规则 7：data/review/ 是日期命名派生产物归档，只增不减。",
         note="不是源缓存，禁止整表覆盖"),
    dict(key="bootstrap_status.json", level="C", group="运行状态", label="全站就绪信号",
         rebuild="由编排层自动重写", reason="运行时状态文件，删掉不影响数据但会触发前端重新引导。"),
    dict(key="module_catalog.json", level="C", group="运行状态", label="模块引导清单",
         rebuild="python -m workbench.pipeline.build_module_catalog（可重建）",
         reason="运行时清单，删掉会导致 consent 状态丢失（有 web/module_catalog.default.json 兜底）。"),
    dict(key="module_build_status.json", level="C", group="运行状态", label="模块构建状态",
         rebuild="由模块服务自动重写", reason="运行时状态文件，删掉不影响数据。"),
    dict(key="step_state.json", level="C", group="运行状态", label="步骤日期状态",
         rebuild="由编排层自动重写", reason="运行时状态，删掉会让 scheduler 重跑当日步骤。"),
    dict(key="_manifest.json", level="C", group="元数据", label="采集出处登记",
         rebuild="由 stamp_collected 自动累积", reason="数据出处契约，删掉会丢失 provenance。"),
    dict(key="_manifest.lock", level="C", group="元数据", label="出处登记锁",
         rebuild="自动重建", reason="并发锁文件，勿手动删。"),
    dict(key="_run.lock", level="C", group="运行状态", label="编排运行锁",
         rebuild="服务停止后自动释放", reason="并发锁文件，运行中被占用时删除会导致重复抓取。"),
    dict(key="_base_assets.lock", level="C", group="运行状态", label="底座维护锁",
         rebuild="维护结束后自动释放", reason="base_assets.run_due 独立于 DAG 的并发锁，勿手动删。"),

    # ---- B 重建昂贵：提示成本，不直接删 ----
    dict(key="stock_daily_adj", level="B", group="回测底座", label="后复权收盘价（hfq）",
         rebuild="python -m workbench.pipeline.build_adj_close --repair",
         reason="独立回测底座；首次 5225 只（排除北交所）约 30 分钟逐股抓取，断点续抓。",
         note="与 stock_daily 不复权价物理隔离，回测专用；回测消费者只读"),
    dict(key="delisted", level="B", group="回测底座", label="退市股历史池",
         rebuild="python -m workbench.pipeline.build_delisted",
         reason="退市名单 + hfq 逐股历史；重建需逐只抓取，消除幸存者偏差用。",
         note="369 只名单 / 351 只可用；quality.json 标记 113 只跳空"),
    dict(key="base_assets_status.json", level="B", group="回测底座", label="回测底座新鲜度状态",
         rebuild="python -m workbench.entry.base_assets --status",
         reason="回测消费者 assert_fresh 的唯一输入（as_of/stale_days/state）；"
                "删后需重扫底座重建，且回测入口会拒跑。",
         note="由 base_assets 生成；回测/研究入口显式校验，看板不消费"),
    # 底座索引文件：扫描页按相对路径单列（NESTED_ASSETS），与父目录同为 B（重建昂贵）
    dict(key="stock_daily_adj/_index.json", level="B", group="回测底座", label="复权底座索引",
         rebuild="python -m workbench.entry.base_assets --status",
         reason="n_files/coverage/last_date 是状态机唯一输入；删后需全量扫描 5000+ 文件重建。",
         note="与 stock_daily_adj/ 同等级；有效索引时扫描不读逐股文件"),
    dict(key="delisted/index.json", level="B", group="回测底座", label="退市池索引",
         rebuild="python -m workbench.entry.base_assets --status",
         reason="退市池 n_codes/last_date 是状态输入；删后需扫描逐股文件重建。",
         note="与 delisted/ 同等级"),
    dict(key="option_chain", level="B", group="期权", label="波动率曲面链缓存",
         rebuild="python -m workbench.entry.start_site --only=option_chain",
         reason="DATA_LAYOUT：eod 链删后重跑约 1.5 分钟；商品三所代表品种需 --backfill。",
         note="约 539MB，全站最大单项；非代表品种仅最近 120 日窗口"),
    dict(key="futures_history", level="B", group="期指", label="期指逐日历史缓存",
         rebuild="python -m workbench.entry.start_site --only=futures",
         reason="DATA_LAYOUT：删后首次补最近 500 个交易日约 15–25 分钟（逐日节流）。",
         note="约 28MB / 509 文件"),
    dict(key="futures_holdings", level="B", group="期指", label="期指持仓缓存",
         rebuild="python -m workbench.entry.start_site --only=futures",
         reason="DATA_LAYOUT：可重生成，重建需逐日抓取。", note="约 23MB"),
    dict(key="cb_cache", level="B", group="可转债", label="可转债原始缓存",
         rebuild="python -m workbench.entry.start_site --only=cb",
         reason="源端缓存，重建需重新抓取。", note="约 52MB / 7 文件"),
    dict(key="own_iv", level="B", group="期权", label="自建 IV 缓存",
         rebuild="python -m workbench.entry.start_site --only=own_iv",
         reason="重算需依赖期权链数据，非秒级。", note="约 33MB"),
    dict(key="strength_", level="B", group="成分股强度", label="指数成分股强度缓存",
         rebuild="python -m workbench.entry.start_site --only=breadth_extra",
         reason="DATA_LAYOUT：成分股强度约 13 分钟重建。",
         note="前缀匹配 strength_zz2000/zz1000/zz500/hs300/cyb/kcb 等"),
    dict(key="zz1000_newhigh_cache.csv", level="B", group="成分股强度", label="中证1000新高缓存",
         rebuild="python -m workbench.entry.start_site --only=breadth_extra",
         reason="逐股计算缓存，重建需重新抓取。", note="约 29MB"),
    dict(key="us_dark", level="B", group="暗盘", label="暗盘快照",
         rebuild="python -m workbench.entry.start_site --only=us_dark",
         reason="DATA_LAYOUT：snapshots/ 每日 jsonl.gz 保留 7 天，脚本自动清理。",
         note="约 30MB"),
    dict(key="sw_industries", level="B", group="行业", label="申万一级行业指数",
         rebuild="python -m workbench.entry.start_site --only=sw_industries",
         reason="历史行业指数缓存，重建需逐行业抓取。", note="约 2.9MB / 31 文件"),
    dict(key="cn_stress", level="B", group="压力面板", label="A股压力面板原始缓存",
         rebuild="python -m workbench.entry.start_site --only=cn_stress",
         reason="DATA_LAYOUT：中债原始表删后重抓约 12 次请求（~10秒）。",
         note="约 912KB"),
    dict(key="_yahoo", level="B", group="外部源", label="Yahoo 原始缓存",
         rebuild="由对应 pipeline 重新抓取", reason="外部源缓存，重建需联网抓取。",
         note="约 1.4MB"),
    dict(key="factor_matrix.csv", level="B", group="因子", label="因子矩阵",
         rebuild="python -m workbench.entry.start_site --only=factor_matrix",
         reason="因子计算产物，重建需依赖上游序列。", note="约 5.9MB"),
    dict(key="mood_holder_change_raw.csv", level="B", group="股东", label="股东户数原始缓存",
         rebuild="python -m workbench.entry.start_site --only=holder_change",
         reason="原始逐股缓存，重建需重新抓取。", note="约 20MB"),

    # ---- A 自由清理：零网络秒重建 ----
    dict(key="sector_crowding", level="A", group="板块浓度", label="板块浓度页面产物",
         rebuild="python -m workbench.pipeline.build_sector_crowding",
         reason="纯派生零网络，59 秒全量重建（读共享层）。", note="summary json/js 约 0.5MB"),
    dict(key="sector_crowding_full", level="A", group="板块浓度", label="板块浓度全量回退产物（?full=1）",
         rebuild="python -m workbench.pipeline.build_sector_crowding",
         reason="纯派生零网络；默认页用 summary，?full=1 才加载。", note="json/js 各 2.3MB"),
    dict(key="em_sector_flow", level="B", group="板块浓度", label="东财板块小单资金流源缓存",
         rebuild="python -m workbench.pipeline.build_sector_emflow",
         reason="东财日频资金流缓存，重建需约 129 次请求（发现页+128 板块）；datacenter 双主机。",
         note="约 0.9MB"),
    dict(key="em_sector_flow_audit", level="A", group="板块浓度", label="板块资金流连续性审计",
         rebuild="随 em_sector_flow 步自动重建", reason="审计产物，零网络秒级重建。"),
    dict(key="_runs", level="A", group="运行日志", label="跑批运行记录",
         rebuild="由编排层自动重建", reason="运行日志，不影响数据；删掉只丢历史记录。",
         note="49 文件"),
    dict(key="daily_reports", level="A", group="每日报告", label="每日报告历史",
         rebuild="python -m workbench.entry.start_site --only=daily_report",
         reason="DATA_LAYOUT：可重生成；删掉会丢历史日期，页面只保留最新。", note="10 文件"),
    dict(key="_research", level="A", group="研究", label="中间研究产物",
         rebuild="python -m workbench.research.<对应模块>",
         reason="DATA_LAYOUT：研究产物可重建，供报告复现。"),
    # ---- 2026-12-18 agent-6 P1/P2：研究/期权审计产物分级补登记（原落 U 级致 storage 页红警告）----
    dict(key="odds_audit", level="A", group="研究审计", label="赔率审计产物（无页面消费）",
         rebuild="python -m workbench.research.odds_audit（或 start_site --only=research）",
         reason="纯派生零网络秒级重建；页面不消费，供研究核验与报告引用。"),
    dict(key="odds_audit_alt", level="A", group="研究审计", label="赔率审计 alt 口径产物（无页面消费）",
         rebuild="随 odds_audit 步重建", reason="纯派生零网络秒级重建。"),
    dict(key="odds_audit_zz500", level="A", group="研究审计", label="赔率审计中证500口径产物（无页面消费）",
         rebuild="随 odds_audit 步重建", reason="纯派生零网络秒级重建。"),
    dict(key="odds_audit_zz1000", level="A", group="研究审计", label="赔率审计中证1000口径产物（无页面消费）",
         rebuild="随 odds_audit 步重建", reason="纯派生零网络秒级重建。"),
    dict(key="own_iv.js", level="A", group="期权", label="自建 IV 页面派生（秒级）",
         rebuild="随 own_iv 步重建", reason="由 data/own_iv/ 源缓存秒级派生；源缓存本体仍 B 级。"),
    dict(key="target_audit", level="A", group="研究审计", label="目标审计产物（无页面消费）",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="verifiability", level="A", group="研究审计", label="可验证性审计产物（无页面消费）",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="verifiability.md", level="A", group="研究审计", label="可验证性审计报告 markdown",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="bottom_final", level="A", group="研究审计", label="底部分位终检产物（无页面消费）",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="ic_audit", level="A", group="研究审计", label="IC 审计产物（无页面消费）",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="confirm_probe", level="A", group="研究审计", label="确认探针产物（无页面消费）",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="event_audit", level="A", group="研究审计", label="事件审计产物（无页面消费）",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="long_history_audit", level="A", group="研究审计", label="长历史审计产物（无页面消费）",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="bottom_oos", level="A", group="研究审计", label="底部 OOS 产物（无页面消费）",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="pooling", level="A", group="研究审计", label="池化审计产物（无页面消费）",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="pooling.md", level="A", group="研究审计", label="池化审计报告 markdown",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="_ec_test.js", level="A", group="研究审计", label="EC 测试产物（无页面消费）",
         rebuild="随 research 链重建", reason="纯派生零网络秒级重建。"),
    dict(key="pages_sig", level="A", group="运行时件", label="页面签名缓存",
         rebuild="随启动链自动重建", reason="启动时页面签名快照，删掉只丢历史签名。"),
    dict(key="index_px", level="B", group="源缓存", label="指数价格缓存",
         rebuild="随恐贪链 fetch_index 重抓", reason="东财指数日线源缓存，重建需逐指数抓取。"),
    dict(key="research", level="D", group="研究", label="研究产物目录",
         rebuild="随 research 链重建", reason="daily/mood 页面消费的研究产物目录，多页面共享。"),
    dict(key="sw_industry_cons.json", level="B", group="行业", label="申万行业成分映射元数据",
         rebuild="随 sector cons 步重抓申万接口", reason="字典型元数据（代码→行业），重建需逐行业抓申万接口。"),
    dict(key="sw_industry_hist.json", level="B", group="行业", label="申万点时行业历史元数据",
         rebuild="随 sector hist 步重抓申万接口", reason="字典型元数据（股票→逐日行业归属），重建需重抓申万接口。"),
    dict(key="mood_all_pe.csv", level="A", group="坏缓存", label="坏缓存（无消费者）",
         rebuild="不需要重建", reason="DATA_LAYOUT：已知历史遗留，无消费者，可删。"),
    dict(key="mood_total_mv.csv", level="A", group="坏缓存", label="坏缓存（无消费者）",
         rebuild="不需要重建", reason="DATA_LAYOUT：已知历史遗留，无消费者，可删。"),
    dict(key="pcr_recent_probe.csv", level="A", group="坏缓存", label="探测缓存（无消费者）",
         rebuild="不需要重建", reason="DATA_LAYOUT：已知历史遗留，无消费者，可删。"),
    # ---- 2026-12-30 宽基 ETF 当日一览/份额结构：逐日归档 + 分笔源缓存 ----
    dict(key="etf_day", level="A", group="宽基ETF", label="宽基ETF逐日当日一览归档",
         rebuild="python -m workbench.pipeline.build_etf_day --date <YYYYMMDD>（按日重建）",
         reason="逐日派生产物，只增不减；根 etf_day.js/index 由最新日构建时同步刷新。",
         note="约 20 个交易日 × 每日一份"),
    dict(key="cache", level="B", group="宽基ETF", label="ETF 分笔源缓存",
         rebuild="python -m workbench.pipeline.build_etf_day --date <YYYYMMDD>（tdx_bins）+ 打开逐笔弹框自动回填（etf_tick）",
         reason="cache/etf_day/tdx_bins_<code>_<date>.json 是 TDX 历史分笔半小时分箱源缓存；"
                 "cache/etf_tick/YYYYMMDD/<code>.json 是逐笔弹框磁盘缓存（last_seq 续采）。",
         note="删后下次构建/打开自动重建"),
    # ---- 2026-12-30 自适应刷新：探针观察日志 + 时窗产物 ----
    dict(key="refresh_obs.jsonl", level="B", group="刷新观察", label="刷新探针观察日志（时窗学习样本）",
         rebuild="自动积累（每次探针追加）；删后时窗回退固定整点档",
         reason="记录每次探针的 step/own/exp 与 build 完成，是时窗学习的唯一输入；"
                "删后需重新积累数日样本才能恢复学习时窗。",
         note="每行一条 JSON；启动时截断到最近 5000 行"),
    dict(key="_snapshots", level="A", group="整改快照", label="产物回滚快照基线",
         rebuild="python tools/snapshot_products.py --out data/_snapshots/<ts>",
         reason="docs/remediation/CHECKLIST：整改期 diff/回滚基线，产物可随时重算。",
         note="约 54MB；确认整改结束后可清"),
    # mood_*.csv / 页面产物 / 修复前备份：由 _policy_for 动态定级（见下）
]

LEVELS = {
    "A": dict(name="可自由清理", status="success",
              desc="零网络 / 秒级重建，可安全删除"),
    "B": dict(name="重建昂贵", status="warning",
              desc="可重建但需分钟级抓取，不建议删"),
    "C": dict(name="受保护", status="danger",
              desc="硬规则禁删，删了找不回"),
    "D": dict(name="共享核心", status="info",
              desc="多页面共同消费，删了连累其他功能"),
    "U": dict(name="未分类", status="danger",
              desc="未在分级表登记，按禁删处理，勿动"),
}

# 页面产物：这些 data/*.json/.js 是纯展示产物，可秒级重建。
# 用 REGISTRY/PAGES 派生，避免手写清单。见 _policy_for。
PAGE_ARTIFACT_PREFIXES = (
    "mood_data", "mood_summary", "index_data", "option_summary", "option_chain.json",
    "option_chain.js", "vix_panel", "cb_data", "futures_data", "home_summary",
    "daily_report", "review_data", "odds_audit", "cn_stress.json", "cn_stress.js",
    # 2026-12-18 agent-6 P2 batch 2：web/ 实测消费产物补登（消费扫描证据见提交说明）。
    "composite_v2", "confidence_data", "confirm_data", "efficacy_audit", "factor_matrix",
    "horizon_profile", "research_cards", "rsi_breadth", "sector_emflow", "storage_report",
    "alerts", "last_update",
    # 2026-12-30：宽基ETF当日一览（etf_day.js/.json + etf_day_index.js）与份额结构
    # （etf_structure.js/.json）页面产物，零网络秒级重建。
    "etf_day", "etf_structure",
    # 2026-12-30：自适应刷新时窗产物（零网络由 refresh_obs 重算）
    "refresh_windows",
)

# 源端原始缓存精确集：重建需重新抓取（B 级），与 etf_share 豁免理由同源。
_RAW_CACHE_EXACT = frozenset((
    "mood_turnover_raw.csv", "mood_turnover_raw2.csv", "mood_turnover_sse.csv",
    "mood_turnover_amt.csv", "mood_turnover_done.csv", "zz2000_index_cache.csv",
    "mood_erp_attrib.csv", "etf_share_wide.csv", "etf_share_tdx_cnfebd.csv",
    "etf_share_quarterly.csv", "mood_etf_shares_raw.csv", "mood_bond10_raw.csv",
))

# 派生状态/日志前缀：秒级重建（A 级）。
_DERIVED_STATE_PREFIXES = (
    "native_freq", "noise_check", "rolling_origin", "state_strat", "cross_market",
    "hs300_fear_greed", "trial_log", "horizon_profile_runs", "mood_holder_change_progress",
    "mood_turning_meta", "ops_status",
)

# 需要单独列出的嵌套资产（相对 data/ 的 posix 路径）：回测底座索引是状态机输入，
# 与父目录同属 B 级；扫描页按完整相对路径匹配分级表里的多段 key。
NESTED_ASSETS: tuple[str, ...] = (
    "stock_daily_adj/_index.json",
    "delisted/index.json",
)


def _match(name: str, key: str) -> bool:
    """key 精确匹配或作为前缀（带 _/ 的目录名、前缀型孤本）。"""
    if key.endswith("_") or key.endswith("/") or key.endswith("."):
        return name.startswith(key)
    return name == key or name.startswith(key + ".")


def _policy_for(name: str, registry: list[dict] | None = None) -> dict[str, Any]:
    """给资产找分级；找不到按未分类（禁删）处理。

    支持两种 name：data/ 顶层名，或 NESTED_ASSETS 里的多段相对路径。
    优先级：精确路径/名称 > 前缀 > 修复前备份 > REGISTRY 日频序列 > 页面产物 > 未分类。
    死源孤本在策略表里靠前，所以 mood_qvix.csv 等不会被日频序列规则覆盖。
    """
    rel = Path(str(name)).as_posix()
    # 精确匹配优先：多段 key（如 stock_daily_adj/_index.json）必须先于父目录前缀规则
    for p in STORAGE_POLICY:
        if rel == p["key"]:
            return p
    for p in STORAGE_POLICY:
        if "/" in p["key"]:
            continue
        if _match(rel, p["key"]):
            return p
    # 2026-12-18 agent-6 P2 batch 2：审计后缀 / 原始缓存精确集 / 派生态前缀规则。
    if name.endswith("_audit.json"):
        return dict(key=name, level="A", group="研究审计", label=name,
                    rebuild="随对应审计链零网络重建", reason="审计产物，秒级重建，无页面消费。")
    if name in _RAW_CACHE_EXACT:
        return dict(key=name, level="B", group="源缓存", label=name,
                    rebuild="随对应抓取步重抓", reason="源端原始缓存，重建需重新抓取。")
    if name.startswith(_DERIVED_STATE_PREFIXES):
        return dict(key=name, level="A", group="派生态", label=name,
                    rebuild="随对应链重建", reason="派生状态/日志产物，秒级重建。")
    # 修复前备份：_mood_before_*.json / _futures_before_*.json 等，保守禁删
    if name.startswith(("_mood_before_", "_futures_before_", "_turnover_rate_before_")):
        return dict(key=name, level="C", group="修复备份", label=name,
                    rebuild="修复前快照；确认修复已验收后可清",
                    reason="修复前旧数据备份，是评审期回退依据；未登记清理策略前禁删。")
    # REGISTRY 登记的日频序列：DATA_LAYOUT「源端缓存（便宜）可删，重抓几分钟」
    if registry and any(isinstance(r, dict) and r.get("file") == name for r in registry):
        rec = next(r for r in registry if isinstance(r, dict) and r.get("file") == name)
        return dict(key=name, level="A", group="日频序列", label=name,
                    rebuild=f"python -m workbench.entry.start_site --only={rec.get('step', '?')}",
                    reason="DATA_LAYOUT：源端缓存（便宜）mood_*.csv 日频汇总，可删，重抓几分钟。",
                    note=f"REGISTRY 登记；采集者 {rec.get('collector', '')}")
    # 页面产物兜底：.json/.js 且不是元数据/状态文件
    if name.endswith((".json", ".js", ".jsonl")) and not name.startswith(("_", "module_", "bootstrap")):
        if any(name.startswith(pre) for pre in PAGE_ARTIFACT_PREFIXES):
            return dict(key=name, level="A", group="页面产物", label=name,
                        rebuild="python -m workbench.entry.start_site（对应步骤）",
                        reason="纯展示产物，可由构建链秒级重建。")
    # 2026-12-18 agent-6 P2：下划线运行时/探针件分级（原 80 项落 U 级致 storage 页红警告）。
    if name.startswith("_"):
        if name.startswith("_quarantine"):
            return dict(key=name, level="C", group="修复隔离区", label=name,
                        rebuild="修复链隔离产物", reason="规则 3：隔离不删除；验收后可清。")
        if name in ("_manifest.json", "_verify_report.json"):
            return dict(key=name, level="D", group="状态输入", label=name,
                        rebuild="随校验链重生成", reason="verify/governance 门禁共享状态输入，多消费者。")
        if name.endswith(("_probe.json", "_probe.js")):
            return dict(key=name, level="A", group="探针产物", label=name,
                        rebuild="随对应探针链零网络重建", reason="探针中间产物，秒级重建。")
        if name.endswith(".png"):
            return dict(key=name, level="A", group="截图产物", label=name,
                        rebuild="随 review/复盘链重生成", reason="评审截图，可重生成。")
        if name.endswith(".log"):
            return dict(key=name, level="A", group="运行日志", label=name,
                        rebuild="运行期自动追加", reason="运行日志，删掉只丢历史。")
        return dict(key=name, level="A", group="运行时件", label=name,
                    rebuild="运行期自动重建", reason="下划线运行时中间件，秒级重建。")
    return dict(key=name, level="U", group="未分类", label=name,
                rebuild="—", reason="未在分级表登记，保守按禁删处理；如需清理请先登记等级。")


def _size_of(path: Path) -> tuple[int, int]:
    """返回 (bytes, files)。目录递归，文件算 1。"""
    if path.is_file():
        return path.stat().st_size, 1
    total, n = 0, 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += (Path(root) / f).stat().st_size
                n += 1
            except OSError:
                # 扫描期文件被删/无权访问：跳过该单个文件，不拖垮整次体检。
                from workbench.core import log
                log(f"[storage] 跳过不可读文件：{root}/{f}")
    return total, n


def _mtime_of(path: Path) -> str:
    try:
        ts = path.stat().st_mtime
    except OSError:
        return ""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _load_manifest() -> dict[str, Any]:
    p = DATA / "_manifest.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        from workbench.core import log
        log(f"[storage] 读取出处清单失败，按无出处处理：{type(e).__name__}")
        return {}


def _consumers_for(name: str, registry: list[dict]) -> list[str]:
    """从 REGISTRY 反查：哪些 step 消费该文件（作为出处线索，非严格依赖图）。"""
    out = []
    for rec in registry:
        if isinstance(rec, dict) and rec.get("file") == name and rec.get("step"):
            out.append(rec["step"])
    return sorted(set(out))


def scan(data_dir: Path | None = None, registry: list[dict] | None = None) -> dict[str, Any]:
    """只读扫描 data/ 顶层全部资产，合并分级表与出处。

    data_dir 可注入（测试隔离）；registry 可注入（避免循环 import）。
    """
    root = Path(data_dir or DATA)
    if registry is None:
        from workbench.registry import REGISTRY
        registry = list(REGISTRY)
    manifest = _load_manifest() if root == DATA else {}
    if not root.exists():
        return {"assets": [], "summary": {}, "generated_at": datetime.now().isoformat(timespec="seconds")}

    assets = []
    for p in sorted(root.iterdir(), key=lambda x: x.name.lower()):
        if p.name.endswith(".lock"):
            continue  # 锁文件单独在分级表声明，不重复列
        if p.is_dir() and p.name.startswith("__pycache__"):
            continue
        size, files = _size_of(p)
        pol = _policy_for(p.name, registry)
        level = pol["level"]
        consumers = list(pol.get("consumers") or [])
        # D 级若无显式消费者，从 REGISTRY 补
        if level == "D" and not consumers:
            consumers = _consumers_for(p.name, registry)
        # manifest 出处：精确 key 或 collector 含资产名
        prov = manifest.get(p.name) if isinstance(manifest, dict) else None
        if prov is None and isinstance(manifest, dict):
            for k, v in manifest.items():
                if isinstance(v, dict) and p.name.rstrip(".csv") in str(v.get("collector", "")):
                    prov = v
                    break
        assets.append({
            "name": p.name,
            "path": f"data/{p.name}" + ("/" if p.is_dir() else ""),
            "kind": "dir" if p.is_dir() else "file",
            "bytes": size,
            "mb": round(size / 1024 / 1024, 1),
            "files": files,
            "updated": _mtime_of(p),
            "level": level,
            "level_name": LEVELS[level]["name"],
            "group": pol.get("group", "未分类"),
            "label": pol.get("label", p.name),
            "reason": pol.get("reason", ""),
            "rebuild": pol.get("rebuild", "—"),
            "note": pol.get("note", ""),
            "consumers": consumers,
            "source": (prov or {}).get("source", "") if isinstance(prov, dict) else "",
            "collector": (prov or {}).get("collector", "") if isinstance(prov, dict) else "",
        })

    # 嵌套资产：回测底座索引（状态机输入）单列，分级按多段相对路径精确匹配
    for rel in NESTED_ASSETS:
        fp = root / rel
        if not fp.is_file():
            continue
        size, files = _size_of(fp)
        pol = _policy_for(rel, registry)
        level = pol["level"]
        assets.append({
            "name": rel,
            "path": f"data/{rel}",
            "kind": "file",
            "bytes": size,
            "mb": round(size / 1024 / 1024, 1),
            "files": files,
            "updated": _mtime_of(fp),
            "level": level,
            "level_name": LEVELS[level]["name"],
            "group": pol.get("group", "未分类"),
            "label": pol.get("label", rel),
            "reason": pol.get("reason", ""),
            "rebuild": pol.get("rebuild", "—"),
            "note": pol.get("note", ""),
            "consumers": list(pol.get("consumers") or []),
            "source": "",
            "collector": "",
        })
    assets.sort(key=lambda a: a["path"].lower())

    summary = {
        "total_mb": round(sum(a["mb"] for a in assets), 1),
        "free_mb": round(sum(a["mb"] for a in assets if a["level"] == "A"), 1),
        "costly_mb": round(sum(a["mb"] for a in assets if a["level"] == "B"), 1),
        "protected_mb": round(sum(a["mb"] for a in assets if a["level"] in ("C", "U")), 1),
        "shared_mb": round(sum(a["mb"] for a in assets if a["level"] == "D"), 1),
        "n_assets": len(assets),
        "n_unclassified": sum(1 for a in assets if a["level"] == "U"),
    }
    return {
        "assets": assets,
        "summary": summary,
        "levels": {k: v["name"] for k, v in LEVELS.items()},
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "policy_source": "docs/DATA_LAYOUT.md + AGENTS.md 数据硬规则",
    }
