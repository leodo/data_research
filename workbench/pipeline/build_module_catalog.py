# -*- coding: utf-8 -*-
"""
模块化首次引导清单（声明式模块注册表 → 前端 JSON）
====================================================
用途：让每个页面/功能自己声明「需要哪些共享数据、多大、要不要 consent」，
实现按模块的可选建立，而不是全站一刀切。

数据大小按**边际量**评估：共享 asset 若已存在（本地缓存命中），不计入下载量；
只有缺失部分才累加。这样已有其他模块的用户不会被 330MB 吓退。

模块定义（W4 Phase 2 起**从 `workbench.pages.MODULES` 派生**，W7 扩面到
core + sector/option/futures/cb/vix optional 模块，不再另写一份）：
  id, page, title, artifact(产物文件), assets(依赖的共享 asset key),
  build_step(触发的 DAG 步), requires(依赖的其他模块), threshold_mb(超过才需 consent)

共享 asset 体积表（实测 2026-12-10）：
  stock_daily: 5400+ 文件 / 330MB（统一四列缓存，最常用）
  sw_industry_cons: 228KB（行业映射）
  mood_sources: 43 个 mood_*.csv / 约 26MB（情绪源缓存）
  factor_matrix: 约 6MB（L0 因子矩阵）
  own_iv: 约 3000 文件 / 约 29MB（自建 IV 逐日缓存）
  option_chain: 约 6700 文件 / 约 523MB（期权链逐日缓存）
  futures_holdings / futures_history: 约 17MB / 26MB（期指持仓源缓存与回看快照）
  cb_cache: 7 个文件 / 约 51MB（可转债源缓存）
  us_dark: 约 22MB（暗盘 5 秒快照，7 天滚动）
  fg: index_data.json（恐贪指数，VIX 面板的 RV20 回退来源）

模块声明了哪些 asset 就评估哪些：`ASSETS` 的 key 集合由 `pages.MODULES` 的 assets
派生，体积元数据（`ASSET_META`）只保留“怎么估体积”，不再声明“有哪些 asset”。
输出：data/module_catalog.json（供 web/lib/module_gate.js 读取）
"""
from __future__ import annotations

import json
from pathlib import Path

from workbench.config import STOCK_FULL_CODES
from workbench.core import DATA, atomic_write_text
from workbench.pages import BY_KEY as PAGES_BY_KEY
from workbench.pages import MODULES as PAGE_MODULES
from workbench.pages import ModuleSpec
from workbench.paths import ROOT

OUT = DATA / "module_catalog.json"
# 冷启动默认清单：data/ 不入库，新 clone 首次打开页面时 data/ 里没有任何
# 清单/产物。此文件随代码入库，供前端在 data/ 清单缺失时 fallback 读取。
# 它按"全部依赖缺失"构造，展示的是最坏情况评估（保守，不低估体积）。
DEFAULT_OUT = ROOT / "web" / "module_catalog.default.json"


def _module_decl(spec: ModuleSpec) -> dict:
    """ModuleSpec → 前端清单的模块条目；页面文件/产物取该模块主页面。"""
    page = PAGES_BY_KEY[spec.pages[0]]
    return {
        "id": spec.id,
        "page": page.path,
        "title": spec.title,
        "artifact": page.artifact,
        "assets": list(spec.assets),
        "build_step": spec.build_step,
        "steps": list(spec.steps),
        "requires": list(spec.requires),
        "threshold_mb": spec.threshold_mb,
        "threshold_requests": spec.threshold_requests,
        "desc": spec.desc,
    }


# 模块注册表：来自 workbench.pages.MODULES（单一事实源）。
# 只读模块（无 build_step，如 core 核心包 / storage 数据体检 / us 实时服务）
# 只展示或由 start_site 维护，不进入按需构建引导。
MODULES: list[dict] = [_module_decl(m) for m in PAGE_MODULES if not m.read_only]

# 共享 asset 体积评估：(kind, path, 单文件平均KB, 说明)。
# kind：
#   file  —— 单文件，present 判存在且非空；
#   dir   —— 目录下顶层 *.csv（stock_daily 历史口径，要求文件数达到 expect_files）；
#   tree  —— 目录递归文件（逐日缓存类，文件数达到 80% expect_files 即视为已就绪）；
#   glob  —— 目录下扁平通配（如 mood_*.csv）。
# req_per_unit / req_fixed 只用于 consent 的请求数粗估：
#   req = missing_units * req_per_unit + (0 if present else req_fixed)
# volume 元数据不能从模块声明推导，但“有哪些 asset”必须来自 pages.MODULES：
# 多一个/少一个由 tests.module_contract 断言。
ASSET_META: dict[str, dict] = {
    "stock_daily": {
        "kind": "dir", "path": "stock_daily", "expect_files": STOCK_FULL_CODES,
        "avg_kb": 62, "req_per_unit": 1, "label": "全市场逐股日线（统一缓存）",
        "note": "一次抓取，全站模块共享；已存在则不重复下载",
    },
    "sw_industry_cons": {
        "kind": "file", "path": "sw_industry_cons.json", "avg_kb": 228, "req_fixed": 31,
        "label": "申万一级行业成分映射",
        "note": "31 行业 / 约 4900 只股票",
    },
    "em_sector_flow": {
        "kind": "file", "path": "em_sector_flow.json", "avg_kb": 900, "req_fixed": 129,
        "label": "东财板块小单资金流",
        "note": "东财行业板块日频资金流（小单口径），深度约 138 交易日；日增量约 129 请求（1 发现页 + 128 板块）",
    },
    "mood_sources": {
        "kind": "glob", "path": "mood_*.csv", "expect_files": 43, "avg_kb": 614,
        "req_fixed": 100, "label": "情绪源缓存（mood_*.csv）",
        "note": "换手率/两融/宽度/ETF 占比等日频源端缓存；核心包由每日增量补齐",
    },
    "factor_matrix": {
        "kind": "file", "path": "factor_matrix.csv", "avg_kb": 6015, "req_fixed": 0,
        "label": "L0 因子变换矩阵",
        "note": "由情绪链派生的面板矩阵，重建约数分钟",
    },
    "own_iv": {
        "kind": "tree", "path": "own_iv", "expect_files": 3000, "avg_kb": 10,
        "req_per_unit": 1, "label": "自建 IV 逐日缓存",
        "note": "交易所期权反推的 IV 序列 + 逐日缓存；首次约 16–20 分钟",
    },
    "option_chain": {
        "kind": "tree", "path": "option_chain", "expect_files": 6700, "avg_kb": 80,
        "req_fixed": 600, "label": "期权链逐日缓存",
        "note": "最近窗口逐日合约链 + 三所官方日档；首次约 1.5 分钟起，历史回填更慢",
    },
    "futures_holdings": {
        "kind": "tree", "path": "futures_holdings", "expect_files": 20500, "avg_kb": 7,
        "req_per_unit": 1, "label": "期指持仓逐日源缓存",
        "note": "每日 4 品种会员排名 + 日行情；默认全窗口（2010-04-16 上市至今约 4000 交易日），首次全量约 2 小时",
    },
    "futures_history": {
        "kind": "tree", "path": "futures_history", "expect_files": 4100, "avg_kb": 53,
        "req_fixed": 0, "label": "期指持仓回看快照",
        "note": "由源缓存派生的逐日截面，零网络全窗口重建约 5–8 分钟",
    },
    "cb_cache": {
        "kind": "tree", "path": "cb_cache", "expect_files": 7, "avg_kb": 7471,
        "req_fixed": 60, "label": "可转债源缓存",
        "note": "中证指数/东财列表/集思录/新债日历 + 逐券长历史",
    },
    "us_dark": {
        "kind": "tree", "path": "us_dark", "expect_files": 8, "avg_kb": 2811,
        "req_fixed": 0, "label": "暗盘 5 秒快照",
        "note": "实时服务落盘，只保留最近 7 天；不是 DAG 步",
    },
    "fg": {
        "kind": "file", "path": "index_data.json", "avg_kb": 2722, "req_fixed": 20,
        "label": "恐贪指数（7 指数）",
        "note": "VIX 面板的 RV20 回退序列来源；由 fg 步生成",
    },
}

# dir/tree/glob 类 asset 的“存在”判定比例：允许 20% 缺口的缓存视为已就绪
# （逐日缓存偶有缺日不应反复触发整包重下）；stock_daily 的 dir 口径保持原样
# （必须达到 STOCK_FULL_CODES，避免残缺池子算指标）。
READY_RATIO = 0.8

_DECLARED_ASSETS: tuple[str, ...] = tuple(
    dict.fromkeys(key for m in PAGE_MODULES for key in m.assets))
_missing_asset_meta = [key for key in _DECLARED_ASSETS if key not in ASSET_META]
if _missing_asset_meta:  # 声明了 asset 却没体积元数据：宁可启动即报错，不静默漏估
    raise RuntimeError(f"模块声明的共享 asset 缺少体积元数据：{_missing_asset_meta}")

ASSETS: dict[str, dict] = {key: ASSET_META[key] for key in _DECLARED_ASSETS}


def _count(meta: dict, data_dir: Path) -> int:
    """按 kind 统计当前数据文件数；目录不存在返回 0。"""
    path = data_dir / meta["path"]
    kind = meta["kind"]
    if kind == "file":
        try:
            return 1 if path.exists() and path.stat().st_size > 0 else 0
        except OSError:
            return 0
    if kind == "glob":
        return sum(1 for p in data_dir.glob(meta["path"]) if p.is_file())
    if not path.is_dir():
        return 0
    if kind == "dir":
        return len(list(path.glob("*.csv")))
    # tree
    return sum(1 for p in path.rglob("*") if p.is_file())


def _expected(meta: dict) -> tuple[int, float]:
    """冷启动最坏估计：(缺失文件数, 缺失MB)。"""
    kind = meta["kind"]
    if kind == "file":
        return 1, round(meta["avg_kb"] / 1024, 2)
    missing = int(meta["expect_files"])
    return missing, round(missing * meta["avg_kb"] / 1024, 1)


def _presence(meta: dict, n: int) -> bool:
    """当前文件数 n 是否算“已存在”。"""
    if meta["kind"] == "file":
        return n > 0
    expect = int(meta["expect_files"])
    if meta["kind"] == "dir":
        return n >= expect          # 逐股缓存必须齐全（历史口径不变）
    return n >= max(1, int(expect * READY_RATIO))


def _status_dict(key: str, n: int) -> dict:
    meta = ASSETS[key]
    present = _presence(meta, n)
    expect, cold_mb = _expected(meta)
    if present:
        # 已存在（含 tree/glob 的 20% 容差）即不计入边际量，避免每天补几格缓存
        # 就把 consent 卡片重新弹出来；真实补齐由每日增量负责。
        missing, missing_mb = 0, 0.0
    elif meta["kind"] == "file":
        missing, missing_mb = 1, cold_mb
    else:
        missing = max(0, expect - n)
        missing_mb = round(missing * meta["avg_kb"] / 1024, 1)
    return {
        "key": key, "label": meta["label"], "note": meta["note"],
        "present": present, "missing_units": missing, "missing_mb": missing_mb,
    }


def _asset_status(key: str, data_dir: Path) -> dict:
    """真实场景：扫描本地 data/ 现状。"""
    meta = ASSETS[key]
    return _status_dict(key, _count(meta, data_dir))


def _asset_requests(asset: dict) -> int:
    """缺失量 → 请求数粗估（元数据里的 req_per_unit/req_fixed）。"""
    meta = ASSETS[asset["key"]]
    req = int(asset["missing_units"]) * int(meta.get("req_per_unit", 0))
    if not asset["present"]:
        req += int(meta.get("req_fixed", 0))
    return req


def _assemble(assets: dict[str, dict], artifacts: dict[str, bool]) -> dict:
    """按给定的 asset 状态 / 产物就绪状态组装清单。两种场景共用同一套判定。"""
    out = []
    for m in MODULES:
        ast = [assets[k] for k in m["assets"]]
        artifact_ready = artifacts.get(m["id"], False)
        marginal_mb = round(sum(a["missing_mb"] for a in ast), 1)
        # 请求数粗估：逐股/逐日缓存按缺失文件数，固定请求源按 req_fixed。
        reqs = sum(_asset_requests(a) for a in ast)
        out.append({
            **m,
            "artifact_ready": artifact_ready,
            "assets": ast,
            "marginal_mb": marginal_mb,
            "est_requests": reqs,
            "est_minutes": max(1, round(reqs * 0.4 / 60, 1)),
            # 体积或请求数任一超标即视为"数据特别大"，需用户确认。
            # 新 clone 场景：327MB < 500MB 但 5431 次请求 > 500 → 仍弹 consent。
            "consent_required": (not artifact_ready) and (
                marginal_mb > m["threshold_mb"] or reqs > m.get("threshold_requests", 10**9)),
        })
    return {"modules": out}


def build() -> dict:
    """真实场景：扫描本地 data/ 现状（边际量）。"""
    assets = {k: _asset_status(k, DATA) for k in ASSETS}
    artifacts = {m["id"]: (DATA / m["artifact"]).exists()
                 and (DATA / m["artifact"]).stat().st_size > 0 for m in MODULES}
    return _assemble(assets, artifacts)


def cold_start() -> dict:
    """冷启动场景：所有依赖视为缺失、所有产物视为未建立。

    用于 data/ 为空的新 clone——前端读不到 data/module_catalog.json 时回退到
    入库的 web/module_catalog.default.json。展示值按最坏情况给，宁可多报不可漏报。
    """
    assets = {k: _status_dict(k, 0) for k in ASSETS}
    return _assemble(assets, {m["id"]: False for m in MODULES})


def main() -> None:
    obj = build()
    atomic_write_text(OUT, json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    # 冷启动默认清单随代码入库；每次 build 同步刷新，避免与 MODULES 漂移。
    atomic_write_text(DEFAULT_OUT,
                      json.dumps(cold_start(), ensure_ascii=False, separators=(",", ":")))
    for m in obj["modules"]:
        print(f"[{m['id']}] ready={m['artifact_ready']} 边际={m['marginal_mb']}MB "
              f"请求≈{m['est_requests']} consent={m['consent_required']}")


if __name__ == "__main__":
    main()
