# -*- coding: utf-8 -*-
"""存储体检契约：分级单一来源、孤本/共享层保护、覆盖度、只读性、页面接线。

运行：python -m tests.storage_contract
"""
from __future__ import annotations

import ast
from pathlib import Path

from tests._harness import Suite

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("storage contract")

    s.section("1/5 分级表：硬规则映射")
    from workbench.storage import STORAGE_POLICY, LEVELS, _policy_for
    by_key = {p["key"]: p for p in STORAGE_POLICY}

    # 死源孤本必须是 C 级禁止清理（AGENTS.md 硬规则 4）
    s.check("mood_qvix.csv 是 C 禁删",
            by_key.get("mood_qvix.csv", {}).get("level") == "C",
            str(by_key.get("mood_qvix.csv")))
    s.check("fear_greed_qvix_ 系列是 C 禁删",
            by_key.get("fear_greed_qvix_", {}).get("level") == "C")
    s.check("隔离件 _quarantine 是 C",
            by_key.get("_quarantine", {}).get("level") == "C")
    s.check("复盘归档 review 是 C 只增不减",
            by_key.get("review", {}).get("level") == "C")

    # 共享核心必须是 D 级且列消费者（用户数据共享硬约定）
    for k in ("stock_daily", "breadth_prices", "crowding_amounts"):
        p = by_key.get(k, {})
        s.check(f"{k} 是 D 共享核心", p.get("level") == "D", str(p))
        s.check(f"{k} 列消费者", bool(p.get("consumers")), str(p.get("consumers")))
    s.check("stock_daily 消费者含 sector",
            "sector" in by_key.get("stock_daily", {}).get("consumers", []))
    s.check("legacy 副源清理走官方工具",
            all("legacy_cleanup.py" in by_key[k]["rebuild"]
                for k in ("breadth_prices", "crowding_amounts")))

    # 回测底座三件套的新增资产必须登记，不能落在 U 未分类
    for k in ("stock_daily_adj", "delisted"):
        p = by_key.get(k, {})
        s.check(f"{k} 是 B 重建昂贵", p.get("level") == "B", str(p))
        s.check(f"{k} 给重建命令", "workbench.pipeline" in p.get("rebuild", ""), str(p))
    for k in ("stock_daily_adj_bad", "delisted_bad"):
        s.check(f"{k} 隔离区是 C 禁删",
                by_key.get(k, {}).get("level") == "C", str(by_key.get(k)))

    # 分级值域
    s.check("分级表 level 值合法",
            all(p["level"] in LEVELS for p in STORAGE_POLICY))
    s.check("A/B 级必给重建命令",
            all(p.get("rebuild") and p["rebuild"] != "—"
                for p in STORAGE_POLICY if p["level"] in ("A", "B")))

    s.section("2/5 未分类保守禁删")
    u = _policy_for("data/绝不存在的怪文件.xyz")
    s.check("未登记资产归 U", u["level"] == "U", str(u))
    s.check("未分类理由说明禁删", "禁删" in u["reason"], u["reason"])
    # 修复前备份归 C（不被 REGISTRY 动态规则误降为 A）
    b = _policy_for("_mood_before_refactor.json")
    s.check("修复前备份归 C", b["level"] == "C", str(b))

    s.section("3/5 扫描只读性（AST 静态断言）")
    src = (ROOT / "workbench" / "storage.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    calls = [n.func.attr for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
    banned = {"unlink", "rmdir", "remove", "rename", "replace", "rmtree", "mkdir"}
    s.check("扫描器无删改文件系统调用",
            not (set(calls) & banned), str(set(calls) & banned))
    s.check("扫描器不含网络请求",
            "requests" not in src and "urlopen" not in src and "akshare" not in src)

    s.section("4/5 报告产物与 REGISTRY 覆盖")
    from workbench.storage import scan
    obj = scan()
    s.check("产物顶层键完整",
            all(k in obj for k in ("assets", "summary", "levels", "generated_at")))
    s.check("分级字段齐全",
            all(all(k in a for k in ("name", "path", "bytes", "mb", "level",
                                     "reason", "rebuild", "consumers"))
                for a in obj["assets"]))
    s.check("汇总与明细一致",
            obj["summary"]["n_assets"] == len(obj["assets"]),
            str(obj["summary"]["n_assets"]))
    s.check("总占用等于各级之和",
            abs(obj["summary"]["total_mb"] -
                sum(a["mb"] for a in obj["assets"])) < 0.2)
    # REGISTRY 里登记的文件必须都有非 U 的分级（动态规则兜底）
    from workbench.registry import REGISTRY
    registered = {r["file"] for r in REGISTRY if isinstance(r, dict) and r.get("file")}
    asset_names = {a["name"] for a in obj["assets"]}
    missing = {f for f in registered if f in asset_names and
               next(a["level"] for a in obj["assets"] if a["name"] == f) == "U"}
    s.check("REGISTRY 序列不落未分类", not missing, str(sorted(missing)[:8]))

    s.section("5/5 页面接线")
    s.check("storage.html 存在且引用报告",
            (ROOT / "web" / "storage.html").exists() and
            "storage_report.js" in (ROOT / "web" / "storage.html").read_text(encoding="utf-8"))
    s.check("页面有四类总览卡片",
            all(k in (ROOT / "web" / "storage.html").read_text(encoding="utf-8")
                for k in ("可自由清理", "重建昂贵", "共享核心", "受保护")))
    s.check("页面接 readiness",
            "lib/readiness.js" in (ROOT / "web" / "storage.html").read_text(encoding="utf-8"))
    server = (ROOT / "workbench" / "web" / "server.py").read_text(encoding="utf-8")
    s.check("server 路由含 storage.html", '"/storage.html"' in server)
    nav = (ROOT / "web" / "nav.js").read_text(encoding="utf-8")
    s.check("nav 含数据体检", "storage.html" in nav)
    start = (ROOT / "workbench" / "entry" / "start_site.py").read_text(encoding="utf-8")
    s.check("DAG 注册 storage 步", 'key="storage"' in start)
    s.check("storage 步零网络（依赖派生）", 'depends=("sector",)' in start)

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
