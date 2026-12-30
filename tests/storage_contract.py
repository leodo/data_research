# -*- coding: utf-8 -*-
"""存储体检契约：分级单一来源、孤本/共享层保护、覆盖度、只读性、页面接线。

运行：python -m tests.storage_contract
"""
from __future__ import annotations

import ast
from datetime import date
from pathlib import Path

from tests._harness import Suite, temp_dir

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("storage contract")

    s.section("1/6 分级表：硬规则映射")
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

    # W3 Phase 2：底座状态/索引纳入 B（重建昂贵），维护锁 C 禁删
    for k in ("base_assets_status.json", "stock_daily_adj/_index.json",
              "delisted/index.json"):
        p = by_key.get(k, {})
        s.check(f"{k} 是 B 重建昂贵", p.get("level") == "B", str(p))
        s.check(f"{k} 给 base_assets 重建命令",
                "workbench.entry.base_assets" in p.get("rebuild", ""), str(p))
    s.check("_base_assets.lock 是 C（独立维护锁）",
            by_key.get("_base_assets.lock", {}).get("level") == "C",
            str(by_key.get("_base_assets.lock")))

    # 分级值域
    s.check("分级表 level 值合法",
            all(p["level"] in LEVELS for p in STORAGE_POLICY))
    s.check("A/B 级必给重建命令",
            all(p.get("rebuild") and p["rebuild"] != "—"
                 for p in STORAGE_POLICY if p["level"] in ("A", "B")))

    # 2026-12-30 宽基 ETF 当日一览/份额结构新资产登记
    s.check("etf_day 逐日归档是 A",
            by_key.get("etf_day", {}).get("level") == "A", str(by_key.get("etf_day")))
    s.check("etf_day 归档给 build_etf_day 重建命令",
            "workbench.pipeline.build_etf_day" in by_key.get("etf_day", {}).get("rebuild", ""),
            str(by_key.get("etf_day")))
    s.check("cache 分笔源缓存是 B",
            by_key.get("cache", {}).get("level") == "B", str(by_key.get("cache")))
    s.check("cache 给 build_etf_day 重建命令",
            "workbench.pipeline.build_etf_day" in by_key.get("cache", {}).get("rebuild", ""),
            str(by_key.get("cache")))
    for nm in ("etf_day.js", "etf_day.json", "etf_day_index.js",
               "etf_structure.js", "etf_structure.json"):
        s.check(f"{nm} 页面产物归 A", _policy_for(nm)["level"] == "A", str(_policy_for(nm)))

    # 2026-12-30 自适应刷新：观察日志 B（学习样本，删后需重积累）、时窗产物 A
    s.check("refresh_obs.jsonl 观察日志是 B",
            by_key.get("refresh_obs.jsonl", {}).get("level") == "B",
            str(by_key.get("refresh_obs.jsonl")))
    s.check("refresh_obs.jsonl 说明删后回退固定整点档",
            "固定整点档" in by_key.get("refresh_obs.jsonl", {}).get("rebuild", ""),
            str(by_key.get("refresh_obs.jsonl")))
    for nm in ("refresh_windows.js", "refresh_windows.json"):
        s.check(f"{nm} 时窗产物归 A",
                _policy_for(nm)["level"] == "A", str(_policy_for(nm)))

    s.section("2/6 未分类保守禁删")
    u = _policy_for("data/绝不存在的怪文件.xyz")
    s.check("未登记资产归 U", u["level"] == "U", str(u))
    s.check("未分类理由说明禁删", "禁删" in u["reason"], u["reason"])
    # 修复前备份归 C（不被 REGISTRY 动态规则误降为 A）
    b = _policy_for("_mood_before_refactor.json")
    s.check("修复前备份归 C", b["level"] == "C", str(b))

    s.section("3/6 扫描只读性（AST 静态断言）")
    src = (ROOT / "workbench" / "storage.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    calls = [n.func.attr for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)]
    banned = {"unlink", "rmdir", "remove", "rename", "replace", "rmtree", "mkdir"}
    s.check("扫描器无删改文件系统调用",
            not (set(calls) & banned), str(set(calls) & banned))
    s.check("扫描器不含网络请求",
            "requests" not in src and "urlopen" not in src and "akshare" not in src)

    s.section("4/6 报告产物与 REGISTRY 覆盖")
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

    s.section("5/6 嵌套底座索引分层与扫描（W3 Phase 2）")
    from workbench.storage import NESTED_ASSETS, scan
    s.check("NESTED_ASSETS 声明两个底座索引",
            NESTED_ASSETS == ("stock_daily_adj/_index.json", "delisted/index.json"),
            str(NESTED_ASSETS))
    for rel in NESTED_ASSETS:
        pol = _policy_for(rel)
        s.check(f"{rel} 精确匹配 B 级", pol["level"] == "B", str(pol))
    with temp_dir("wb_storage_") as td:
        (td / "stock_daily_adj").mkdir()
        (td / "stock_daily_adj" / "_index.json").write_text("{}", encoding="utf-8")
        (td / "delisted").mkdir()
        (td / "delisted" / "index.json").write_text("{}", encoding="utf-8")
        (td / "base_assets_status.json").write_text("{}", encoding="utf-8")
        (td / "_base_assets.lock").write_text("", encoding="utf-8")
        obj = scan(td, registry=[])
        levels = {a["name"]: a["level"] for a in obj["assets"]}
        s.check("扫描列出嵌套索引并判 B",
                levels.get("stock_daily_adj/_index.json") == "B"
                and levels.get("delisted/index.json") == "B", str(levels))
        s.check("base_assets_status.json 扫描为 B",
                levels.get("base_assets_status.json") == "B", str(levels))
        s.check("底座父目录仍为 B",
                levels.get("stock_daily_adj") == "B"
                and levels.get("delisted") == "B", str(levels))
        s.check("锁文件不进入资产列表（避免噪音）",
                "_base_assets.lock" not in levels, str(levels))
        s.check("嵌套资产带完整 data/ 相对路径",
                any(a["name"] == "stock_daily_adj/_index.json"
                    and a["path"] == "data/stock_daily_adj/_index.json"
                    for a in obj["assets"]))
        s.check("嵌套资产不计未分类",
                levels.get("stock_daily_adj/_index.json") != "U"
                and obj["summary"]["n_unclassified"] == 0, str(obj["summary"]))
        s.check("嵌套资产不影响汇总一致性",
                obj["summary"]["n_assets"] == len(obj["assets"]),
                str(obj["summary"]["n_assets"]))

    s.section("6/7 快照归档工具（legacy_cleanup 不管 _snapshots 的补位）")
    import importlib.util
    import time as _time
    tool = ROOT / "tools" / "snapshot_cleanup.py"
    s.check("snapshot_cleanup.py 存在", tool.is_file(), str(tool))
    if tool.is_file():
        spec = importlib.util.spec_from_file_location("snapclean", tool)
        sc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sc)
        s.check("默认保护当前基线 P2_BASE_FINAL",
                sc.DEFAULT_KEEP == ("P2_BASE_FINAL",), str(sc.DEFAULT_KEEP))
        src = tool.read_text(encoding="utf-8")
        s.check("只移动不删除（shutil.move，无 unlink/rmtree）",
                "shutil.move" in src and "unlink" not in src and "rmtree" not in src)
        s.check("--apply 仍需 --yes 双闸",
                src.index("--apply") < src.index("--yes")
                and "if not a.yes" in src)
        s.check("归档落 _legacy_archive（可恢复）",
                "_legacy_archive" in src and "ARCHIVE /" in src)
        s.check("零网络：不 import requests/urlopen",
                "requests" not in src and "urlopen" not in src)
        # 计龄语义：按目录内最新 mtime，且有新文件的目录不算旧。
        with temp_dir() as tmp:
            base = Path(tmp)
            old, new = base / "OLD", base / "NEW"
            old.mkdir()
            new.mkdir()
            f_old = old / "a.txt"
            f_old.write_text("x", encoding="utf-8")
            past = _time.time() - 40 * 86400
            import os
            os.utime(f_old, (past, past))
            (new / "b.txt").write_text("y", encoding="utf-8")
            # 直接调内部计龄函数，避免依赖真实 data/_snapshots 布局。
            now = _time.time()
            age_old = sc._dir_age_days(old, now)
            age_new = sc._dir_age_days(new, now)
            s.check("旧目录计龄 >= 阈值", age_old is not None and age_old >= 30,
                    str(age_old))
            s.check("含新文件的目录不算旧",
                    age_new is not None and age_new < 30, str(age_new))
            s.check("空目录计龄 None（不误判到期）",
                    sc._dir_age_days(base / "EMPTY", now) is None
                    or not (base / "EMPTY").exists())
            (base / "EMPTY").mkdir()
            s.check("空目录计龄 None",
                    sc._dir_age_days(base / "EMPTY", now) is None)

    s.section("7/8 A2 年度核查工具（规格 annual_trajectory/stop_rule 的补位）")
    a2p = ROOT / "tools" / "a2_annual_check.py"
    s.check("a2_annual_check.py 存在", a2p.is_file(), str(a2p))
    if a2p.is_file():
        spec = importlib.util.spec_from_file_location("a2chk", a2p)
        ac = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ac)
        src = a2p.read_text(encoding="utf-8")
        s.check("年度工具零网络、不写数值",
                "requests" not in src and "urlopen" not in src
                and "to_csv" not in src and "to_json" not in src)
        s.check("门槛与规格原文一致（n>=100）", ac.MIN_N_ANNUAL == 100)
        s.check("复用复盘页轨迹口径（import trajectory）",
                "from workbench.review.sections import trajectory" in src)

        def ann(*t):
            return [{"year": y, "sign": sg, "max_n": n, "edge_median_pp": 0.0,
                     "edge_min_pp": 0.0, "edge_max_pp": 0.0, "n_windows": 2}
                    for y, sg, n in t]

        # 真实场景：2016/2017 早期反号（sign 与 direction=−1 相反 → +1），
        # 近期 2024–2026 与预登记同号（−1）→ 不应触发。
        r = ac.stop_rule_flag(ann((2015, 1, 455), (2016, -1, 455), (2017, -1, 427),
                                  (2018, 1, 291), (2019, 1, 342), (2020, 1, 354),
                                  (2021, 1, 467), (2022, 1, 507), (2023, 1, 527),
                                  (2024, -1, 363), (2025, -1, 211), (2026, -1, 58)), -1)
        s.check("早期反号不误判为近期触发", r["triggered"] is False, str(r))
        s.check("窗口只取最近 3 个年度",
                r["window"] == [2024, 2025, 2026], str(r.get("window")))
        r2 = ac.stop_rule_flag(ann((2020, 1, 354), (2021, 1, 467), (2022, -1, 507),
                                   (2023, -1, 527), (2024, -1, 363)), 1)
        s.check("近期连续反号触发且只记当前段",
                r2["triggered"] is True and r2["years"] == [2022, 2023], str(r2))
        r3 = ac.stop_rule_flag(ann((2024, 1, 363), (2025, 1, 50), (2026, -1, 60)), 1)
        s.check("样本不足明确记不计入（不是没翻转）",
                r3["triggered"] is False and "n<100 不计入" in r3["reason"], str(r3))
        r4 = ac.stop_rule_flag(ann((2015, -1, 455), (2016, 1, 455), (2017, 1, 427)), 1)
        s.check("单年反号不触发", r4["triggered"] is False and r4["years"] == [], str(r4))
        # 年度汇总：滚动窗按自然年取中位数与符号。
        a = ac.annual_from_windows([
            {"start": "2024-01-01", "edge_pp": 10.0, "n": 100},
            {"start": "2024-07-01", "edge_pp": 20.0, "n": 120},
            {"start": "2025-01-01", "edge_pp": -5.0, "n": 90},
            {"start": "2025-06-01", "edge_pp": None, "n": 5}])
        s.check("年度汇总按年取中位数", len(a) == 2 and a[0]["year"] == 2024
                and a[0]["edge_median_pp"] == 15.0 and a[0]["sign"] == 1, str(a))
        s.check("年度汇总跳过 None edge 窗",
                a[1]["n_windows"] == 1 and a[1]["sign"] == -1, str(a))
        s.check("空窗列表 → 空年度", ac.annual_from_windows([]) == [])
        s.check("距首考月数为正且约 24 个月",
                20 <= ac._months_to("2028-12-31", date(2026, 12, 12)) <= 25,
                str(ac._months_to("2028-12-31", date(2026, 12, 12))))

    s.section("7/7 页面接线")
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
