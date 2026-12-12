# -*- coding: utf-8 -*-
"""M4 发布滞后 PIT 审计契约测试：源码事实断言 + 产物对账，零网络。

运行：python -m tests.research_point_in_time
"""
from __future__ import annotations

import csv
import inspect
import json
from pathlib import Path

from tests._harness import Suite
from workbench.research import point_in_time_audit as A

ROOT = Path(__file__).resolve().parents[1]


def _check_source_facts(s: Suite) -> None:
    s.section("1/5 源码事实（不猜，读源码）")
    from workbench.research import panel as P
    src = inspect.getsource(P.load_series)
    # 2026-12-12 用户批准：面板现按 publish_lag 交易日历回退截断，不再是
    # 「只有 as_of 上界截断」；但仍是日期截断、不用 shift（截断≠位移）。
    s.check("panel.load_series 按 publish_lag 截断（_publish_cutoff）",
            "_publish_cutoff" in src and "publish_lag" in src)
    s.check("panel.load_series 用日期截断而非 shift",
            "shift" not in src)
    s.check("_has_panel_truncation 实测返回 True（publish_lag 机制在）",
            A._has_panel_truncation() is True)
    # verify.py 里 lag 的用法是采集新鲜度，不是面板截断。
    vsrc = (ROOT / "workbench" / "verify.py").read_text(encoding="utf-8")
    s.check("verify.py 用 Clock.expected(lag) 判新鲜度",
            "Clock" in vsrc and "expected(lag" in vsrc.replace(" ", "")
            or "expected(lag" in vsrc)
    s.check("lag 与 publish_lag 是两个字段（verify 判新鲜度 / 面板按 publish_lag 截断）",
            A._has_panel_truncation() is True and "expected" in vsrc)


def _check_manifest_index(s: Suite) -> None:
    s.section("2/5 采集章索引（文件级关联）")
    by_file, written = A._manifest_index()
    s.check("章索引非空", len(by_file) > 0 and len(written) > 0,
            f"{len(by_file)}/{len(written)}")
    s.check("章索引的键是文件名（带 .csv/.json 后缀）",
            all(k.endswith((".csv", ".json")) for k in by_file),
            str(list(by_file)[:3]))
    s.check("written 值形如 ISO 时间",
            all(len(v) >= 10 and "T" in v for v in written.values()))
    # 一个 CSV 多列共用一章：mood_arms.csv 应只映射到一个章键。
    arms = by_file.get("mood_arms.csv")
    if arms:
        s.check("一个 CSV 只映射到一个章键（文件级精度）",
                isinstance(arms, str) and arms != "")


def _check_artifact(s: Suite) -> None:
    s.section("3/5 产物结构与内部一致性")
    p = ROOT / "data" / "research" / "directional" / "pit_audit.json"
    if not p.exists():
        print("  SKIP  无 pit_audit.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    for k in ("as_of", "n_entries", "n_declared_lag_gt0",
              "panel_truncates_lag", "evidence", "counts", "rows",
              "method", "disclaimer"):
        s.check(f"产物含 {k}", k in obj)
    rows = obj["rows"]
    s.check("rows 数 = n_entries", len(rows) == obj["n_entries"],
            f"{len(rows)} vs {obj['n_entries']}")
    s.check("counts 合计 = n_entries",
            sum(obj["counts"].values()) == obj["n_entries"])
    s.check("counts 与 rows 逐类一致",
            all(obj["counts"].get(c, 0) ==
                sum(1 for r in rows if r["category"] == c)
                for c in obj["counts"]))
    s.check("panel_truncates_lag 为 True（publish_lag 机制在）",
            obj["panel_truncates_lag"] is True)
    # 2026-12-12：publish_lag>0 的 3 条改归「一致（按 publish_lag 截断）」；
    # 其余 lag>0（未设 publish_lag）仍属前视风险/口径分歧类。
    s.check("publish_lag>0 的行归「一致（面板按 publish_lag 截断）」",
            all(r["category"].startswith("一致（面板按 publish_lag 截断）")
                for r in rows if r.get("publish_lag", 0) > 0),
            str([r["key"] for r in rows
                 if r.get("publish_lag", 0) > 0
                 and not r["category"].startswith("一致（面板按 publish_lag 截断）")]))
    s.check("lag>0 且 publish_lag==0 的行归前视风险/口径分歧类",
            all(r["category"].startswith(("前视风险", "口径分歧"))
                for r in rows if r["lag"] > 0 and r.get("publish_lag", 0) == 0),
            str([r["key"] for r in rows
                 if r["lag"] > 0 and r.get("publish_lag", 0) == 0
                 and not r["category"].startswith(("前视风险", "口径分歧"))][:3]))
    s.check("publish_lag>0 的恰是 bond10/fund_position/shibor_3m 三条",
            sorted(r["key"] for r in rows if r.get("publish_lag", 0) > 0)
            == ["bond10", "fund_position", "shibor_3m"],
            str(sorted(r["key"] for r in rows if r.get("publish_lag", 0) > 0)))
    s.check("前视风险类（若存在）的 pub_gap_days <= 0",
            all((r.get("pub_gap_days") is not None
                 and r["pub_gap_days"] <= 0)
                for r in rows if r["category"].startswith("前视风险")))
    s.check("无章的行标为「无法判定」而非误判为无前视",
            all(r["category"] != "口径分歧但实测无前视（写入晚于数据日）"
                for r in rows if not r.get("manifest_key")))
    s.check("key 唯一", len({r["key"] for r in rows}) == len(rows))
    s.check("disclaimer 披露「只修三条」（2026-12-12 用户批准）",
            "只修" in obj["disclaimer"] and "三条" in obj["disclaimer"])
    s.check("disclaimer 列出两种读法", "两种读法都列出" in obj["disclaimer"])
    s.check("method 说明逐序列 publish_lag 判据", "publish_lag" in obj["method"])


def _check_zero_network_and_csv(s: Suite) -> None:
    s.section("4/5 零网络 + CSV 一致")
    src = (ROOT / "workbench" / "research" /
           "point_in_time_audit.py").read_text(encoding="utf-8")
    s.check("零网络", "requests" not in src and "urlopen" not in src)
    # 「不写数据」不能用子串判断：MODULE 注释里提到了 stamp_collected。
    # 改用 AST 查实际调用。
    import ast
    tree = ast.parse(src)
    calls = {n.func.id for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    s.check("无 stamp_collected 调用（不写数据）",
            "stamp_collected" not in calls, str(sorted(calls)))
    s.check("无 to_csv/to_json 写盘调用",
            not ({"to_csv", "to_json"} & calls), str(sorted(calls)))
    writes = [n for n in ast.walk(tree)
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and n.func.attr == "write_text"]
    s.check("只写产物文件（write_text 用于 pit_audit.*）",
            len(writes) <= 2, f"{len(writes)} 处")
    pj = ROOT / "data" / "research" / "directional" / "pit_audit.json"
    pc = ROOT / "data" / "research" / "directional" / "pit_audit.csv"
    if not (pj.exists() and pc.exists()):
        print("  SKIP  无 pit_audit.csv（CI 正常）")
        return
    obj = json.loads(pj.read_text(encoding="utf-8"))
    with pc.open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    s.check("CSV 行数 = JSON rows 数", len(rows) == len(obj["rows"]),
            f"{len(rows)} vs {len(obj['rows'])}")
    key = lambda r: str(r["key"])  # noqa: E731
    cr = sorted(rows, key=key)
    cj = sorted(obj["rows"], key=key)
    s.check("CSV 与 JSON 逐行 category 一致",
            all(a["category"] == b["category"] for a, b in zip(cr, cj)))
    s.check("CSV 含 pub_gap_days 列", bool(rows) and "pub_gap_days" in rows[0])


def main() -> int:
    s = Suite("research point-in-time audit")
    _check_source_facts(s)
    _check_manifest_index(s)
    _check_artifact(s)
    _check_zero_network_and_csv(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
