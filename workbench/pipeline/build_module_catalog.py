# -*- coding: utf-8 -*-
"""
模块化首次引导清单（声明式模块注册表 → 前端 JSON）
====================================================
用途：让每个页面/功能自己声明「需要哪些共享数据、多大、要不要 consent」，
实现按模块的可选建立，而不是全站一刀切。

数据大小按**边际量**评估：共享 asset 若已存在（本地缓存命中），不计入下载量；
只有缺失部分才累加。这样已有其他模块的用户不会被 330MB 吓退。

模块定义（W4 Phase 2 起**从 `workbench.pages.MODULES` 派生**，不再另写一份）：
  id, page, title, artifact(产物文件), assets(依赖的共享 asset key),
  build_step(触发的 DAG 步), threshold_mb(超过才需 consent)

共享 asset 体积表（实测 2026-12-09）：
  stock_daily: 5583 文件 / 330MB（统一四列缓存，最常用）
  sw_industry_cons: 228KB（行业映射）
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
        "threshold_mb": spec.threshold_mb,
        "threshold_requests": spec.threshold_requests,
        "desc": spec.desc,
    }


# 模块注册表：来自 workbench.pages.MODULES（单一事实源）。
# 只读模块（无 build_step，如 storage 数据体检）只展示/扫描，不进入按需构建引导。
MODULES: list[dict] = [_module_decl(m) for m in PAGE_MODULES if not m.read_only]

# 共享 asset 体积评估：(目录, 单文件平均KB, 说明)。volume 元数据不能从模块声明推导，
# 但“有哪些 asset”必须来自 pages.MODULES：多一个/少一个由 module_contract 断言。
ASSET_META = {
    "stock_daily": {
        "kind": "dir", "path": "stock_daily", "expect_files": STOCK_FULL_CODES,
        "avg_kb": 62, "label": "全市场逐股日线（统一缓存）",
        "note": "一次抓取，全站模块共享；已存在则不重复下载",
    },
    "sw_industry_cons": {
        "kind": "file", "path": "sw_industry_cons.json", "avg_kb": 228,
        "label": "申万一级行业成分映射",
        "note": "31 行业 / 约 4900 只股票",
    },
}

_DECLARED_ASSETS: tuple[str, ...] = tuple(
    dict.fromkeys(key for m in PAGE_MODULES for key in m.assets))
_missing_asset_meta = [key for key in _DECLARED_ASSETS if key not in ASSET_META]
if _missing_asset_meta:  # 声明了 asset 却没体积元数据：宁可启动即报错，不静默漏估
    raise RuntimeError(f"模块声明的共享 asset 缺少体积元数据：{_missing_asset_meta}")

ASSETS: dict[str, dict] = {key: ASSET_META[key] for key in _DECLARED_ASSETS}


def _asset_status(key: str) -> dict:
    spec = ASSETS[key]
    if spec["kind"] == "dir":
        p = DATA / spec["path"]
        files = list(p.glob("*.csv")) if p.exists() else []
        n = len(files)
        # present 与 missing 共用同一下界：80% 也算"缺"（会触发补齐），
        # 否则 4320 只时被判为已就绪，sector 用残缺池子算浓度且无提示。
        present = n >= spec["expect_files"]
        missing = max(0, spec["expect_files"] - n)
        mb = round(missing * spec["avg_kb"] / 1024, 1)
    else:
        p = DATA / spec["path"]
        present = p.exists() and p.stat().st_size > 0
        missing = 0 if present else 1
        mb = 0 if present else round(spec["avg_kb"] / 1024, 2)
    return {
        "key": key, "label": spec["label"], "note": spec["note"],
        "present": present, "missing_units": missing, "missing_mb": mb,
    }


def _assemble(assets: dict[str, dict], artifacts: dict[str, bool]) -> dict:
    """按给定的 asset 状态 / 产物就绪状态组装清单。两种场景共用同一套判定。"""
    out = []
    for m in MODULES:
        ast = [assets[k] for k in m["assets"]]
        artifact_ready = artifacts.get(m["id"], False)
        marginal_mb = round(sum(a["missing_mb"] for a in ast), 1)
        # 请求数粗估：逐股缓存按缺失文件数，映射按 31 次接口。
        reqs = 0
        for a in ast:
            if a["key"] == "stock_daily":
                reqs += a["missing_units"]
            elif a["key"] == "sw_industry_cons" and not a["present"]:
                reqs += 31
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
    assets = {k: _asset_status(k) for k in ASSETS}
    artifacts = {m["id"]: (DATA / m["artifact"]).exists()
                 and (DATA / m["artifact"]).stat().st_size > 0 for m in MODULES}
    return _assemble(assets, artifacts)


def cold_start() -> dict:
    """冷启动场景：所有依赖视为缺失、所有产物视为未建立。

    用于 data/ 为空的新 clone——前端读不到 data/module_catalog.json 时回退到
    入库的 web/module_catalog.default.json。展示值按最坏情况给，宁可多报不可漏报。
    """
    assets = {}
    for k, spec in ASSETS.items():
        if spec["kind"] == "dir":
            n, missing = 0, spec["expect_files"]
            mb = round(missing * spec["avg_kb"] / 1024, 1)
        else:
            missing, mb = 1, round(spec["avg_kb"] / 1024, 2)
        assets[k] = {"key": k, "label": spec["label"], "note": spec["note"],
                     "present": False, "missing_units": missing, "missing_mb": mb}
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
