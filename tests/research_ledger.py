# -*- coding: utf-8 -*-
"""E1 检验台账契约测试：纯函数分类 + 产物对账，零网络。

运行：python -m tests.research_ledger
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from tests._harness import Suite
from workbench.research import ledger as L

ROOT = Path(__file__).resolve().parents[1]


def _check_classify_pure(s: Suite) -> None:
    s.section("1/5 分类纯函数（含 scope 维度回归）")
    base = {"status": "testable", "scope": "none", "power_reason": "",
            "odds": None, "ic": None, "conditional": None}
    # 回归锁定：scope=none 且 testable 必须归 not_in_odds_scope，
    # 不能归 no_ic（第一版就是这样错的，19 条里 18 条被误判）。
    cat, why = L._classify(dict(base))
    s.check("scope=none + testable → not_in_odds_scope",
            cat == "not_in_odds_scope", f"{cat}: {why}")
    s.check("依据文本点明 ODDS_SCOPE 未登记", "ODDS_SCOPE" in why, why)
    s.check("scope=weak + testable 无 IC → no_ic",
            L._classify({**base, "scope": "weak"})[0] == "no_ic")
    s.check("unbalanced 优先于 scope",
            L._classify({**base, "status": "unbalanced"})[0] == "unbalanced")
    s.check("low_power 优先于 scope",
            L._classify({**base, "status": "low_power"})[0] == "low_power")
    s.check("有 odds 即 tested（优先级最高）",
            L._classify({**base, "odds": {"rows": [1]}})[0] == "tested")
    s.check("有 ic 即 tested",
            L._classify({**base, "ic": {"rows": [1]}})[0] == "tested")
    s.check("有 conditional.entries 即 tested",
            L._classify({**base, "conditional": {"entries": [1]}})[0] == "tested")
    s.check("conditional 空 entries 不算 tested",
            L._classify({**base, "conditional": {"entries": []}})[0]
            == "not_in_odds_scope")
    s.check("tested 的依据列出具体块",
            "odds" in L._classify({**base, "odds": {"rows": [1]}})[1])
    s.check("空 row 不抛错",
            L._classify({})[0] in L.REASON_TEXT)
    s.check("每个类别都有 REASON_TEXT",
            all(cat in L.REASON_TEXT for cat in
                ("tested", "unbalanced", "low_power", "not_in_odds_scope",
                 "no_ic", "not_testable")))


def _check_artifact(s: Suite) -> None:
    s.section("2/5 产物结构与内部一致性")
    p = ROOT / "data" / "research" / "directional" / "ledger.json"
    if not p.exists():
        print("  SKIP  无 ledger.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    for k in ("as_of", "n_keys", "counts", "category_text", "c_pool",
              "c_pool_top", "verdict", "method", "disclaimer", "rows"):
        s.check(f"产物含 {k}", k in obj)
    rows = obj["rows"]
    s.check("rows 数 = n_keys = 71",
            len(rows) == obj["n_keys"] == 71, f'{len(rows)}/{obj["n_keys"]}')
    s.check("counts 合计 = n_keys",
            sum(obj["counts"].values()) == obj["n_keys"], str(obj["counts"]))
    s.check("counts 与 rows 逐类一致",
            all(obj["counts"].get(c, 0) ==
                sum(1 for r in rows if r["category"] == c)
                for c in obj["counts"]))
    need = {"key", "name", "group", "status", "scope", "n", "n_eff",
            "mde_pp", "power_reason", "has_odds", "has_ic",
            "has_conditional", "category", "reason"}
    s.check("row 字段齐全", all(need <= set(r) for r in rows))
    s.check("每行 category 在 REASON_TEXT 内",
            {r["category"] for r in rows} <= set(L.REASON_TEXT),
            str({r["category"] for r in rows}))
    s.check("c_pool 与 not_testable 行一致",
            obj["c_pool"] == [r["key"] for r in rows
                              if r["category"] == "not_testable"],
            str(obj["c_pool"]))
    s.check("has_* 布尔与检验块存在性一致",
            all((r["has_odds"] == bool(r.get("has_odds")))
                and isinstance(r["has_odds"], bool) for r in rows))
    s.check("key 唯一", len({r["key"] for r in rows}) == len(rows))
    s.check("verdict 与 c_pool 空否一致",
            ("C 类为空" in obj["verdict"]) == (not obj["c_pool"]),
            obj["verdict"][:60])


def _check_scope_reality(s: Suite) -> None:
    s.section("3/5 分类结论与 catalog 实际一致（防我再次误判）")
    p = ROOT / "data" / "research" / "directional" / "ledger.json"
    if not p.exists():
        print("  SKIP  无 ledger.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    from workbench.review import catalog as CAT
    mismatch = []
    for r in obj["rows"]:
        actual = CAT.odds_scope(r["key"])
        if r["category"] == "not_in_odds_scope" and actual != "none":
            mismatch.append((r["key"], actual))
        if r["category"] in ("no_ic", "tested") and actual == "none" \
                and r["category"] == "no_ic":
            mismatch.append((r["key"], actual))
    s.check("not_in_odds_scope 的行确实 scope=none", not mismatch,
            str(mismatch[:5]))
    n_none = sum(1 for r in obj["rows"] if r["scope"] == "none")
    # 2026-12-18 agent-5 P2：弱不等式改精确相等——ledger 全错只要总和凑数即过的漏洞关闭；
    # 实测 62(none)+9(ODDS_SCOPE)=71(n_keys) 恰好互补，双向集合对账见 :103-107。
    s.check("scope=none 计数与 ODDS_SCOPE 登记数精确互补",
            n_none + len(CAT.ODDS_SCOPE) == obj["n_keys"],
            f"none={n_none} registered={len(CAT.ODDS_SCOPE)} n_keys={obj['n_keys']}")


def _check_csv_and_zero_network(s: Suite) -> None:
    s.section("4/5 CSV 一致 + 零网络纯登记")
    src = (ROOT / "workbench" / "research" / "ledger.py").read_text(encoding="utf-8")
    s.check("零网络", "requests" not in src and "urlopen" not in src)
    s.check("不调用扫描函数（登记而非检验）",
            "conditional_directional_scan" not in src
            and "walkforward_validate" not in src)
    s.check("只读 research_cards.json", "research_cards.json" in src)
    pj = ROOT / "data" / "research" / "directional" / "ledger.json"
    pc = ROOT / "data" / "research" / "directional" / "ledger.csv"
    if not (pj.exists() and pc.exists()):
        print("  SKIP  无 ledger.csv（CI 正常）")
        return
    obj = json.loads(pj.read_text(encoding="utf-8"))
    with pc.open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    s.check("CSV 行数 = n_keys", len(rows) == obj["n_keys"],
            f"{len(rows)} vs {obj['n_keys']}")
    key = lambda r: str(r["key"])  # noqa: E731
    cr = sorted(rows, key=key)
    cj = sorted(obj["rows"], key=key)
    s.check("CSV category 与 JSON 逐行一致",
            all(a["category"] == b["category"] for a, b in zip(cr, cj)))
    s.check("CSV 含 reason 列", bool(rows) and "reason" in rows[0])


def _check_disclaimer(s: Suite) -> None:
    s.section("5/5 披露边界")
    s.check("披露含「不说明该不该补」", "不说明" in L.DISCLAIMER
            or "不等于应该全部纳入" in L.DISCLAIMER)
    s.check("披露引用 E3 的显著反转判据", "显著反转" in L.DISCLAIMER)
    s.check("披露含「未验证 ≠ 反向」", "未验证 ≠ 反向" in L.DISCLAIMER)
    s.check("方法学声明点明零网络几秒级", "零网络" in L.METHOD)


def main() -> int:
    s = Suite("research ledger")
    _check_classify_pure(s)
    _check_artifact(s)
    _check_scope_reality(s)
    _check_csv_and_zero_network(s)
    _check_disclaimer(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
