# -*- coding: utf-8 -*-
"""E1 检验台账：71 条序列各自被检验到什么程度、为什么没有更多。

运行：
    python -m workbench.research.ledger              # 台账 + 落盘
    python -m workbench.research.ledger --dry-run

问题（docs/RESEARCH_VALIDITY_PLAN_V1.md §3 E1）：
71 条序列里只有 6 条有条件格、10 条有 IC、6 条有 odds。覆盖率是短板，
但**短板不等于「都该补」**——得先说清每条序列没被检验的**原因**，
否则 E2 扩容会 indiscriminately 铺开，把弱证据堆成一堆。

台账三类原因（预登记，逐条给证据）：
  A 已检验       —— 有 odds / ic / conditional 任一格
  B 结构性不可检验 —— unbalanced（尾部样本失衡）/ low_power（功效不足）/
                     缺方向锚 / 频率不匹配（周频或月频序列对 h=20 无意义）
  C 可检验但漏了  —— testable 且无任何格 → **这才是 E2 扩容的候选池**

判据（预登记）：C 类非空才做 E2；C 类为空说明覆盖率已到结构性上限，
E2 应改为「换维度」而非「加序列」。

产出 ledger.{json,md,csv}；只登记不检验（不调用任何扫描函数），
因此可与 P0 并行、且跑一次几秒钟。
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from workbench.paths import DATA
from workbench.research.cv_run import OUT_DIR

LEDGER_JSON = OUT_DIR / "ledger.json"
LEDGER_MD = OUT_DIR / "ledger.md"
LEDGER_CSV = OUT_DIR / "ledger.csv"

REASON_TEXT = {
    "tested": "已有检验格（odds / ic / conditional 任一）",
    "unbalanced": "尾部样本失衡：有利尾档样本太小，检验功效不足",
    "low_power": "功效不足：MDE 大于有意义的效应量",
    "not_in_odds_scope": "未登记进 catalog.ODDS_SCOPE（scope=none）——"
                         "状态量下属正确分级（逐条判断见 docs/ODDS_SCOPE_ADMISSION.md），"
                         "故不进 odds/条件格族",
    "no_direction_anchor": "缺方向锚（efficacy_audit 无 h=60 IC 符号）",
    "no_ic": "已在 odds_scope 内但无 IC 检验行",
    "not_testable": "可检验性判定为 testable 但无任何检验格且无其他说明",
}

METHOD = (
    "只读 data/research_cards.json 的 by_key（71 条序列的检验产物索引），"
    "逐条判定它属于 A 已检验 / B 结构性不可检验 / C 可检验但漏了，"
    "并给出判定依据（status / scope / power_reason / 各检验块是否存在）。"
    "不调用任何扫描函数——本模块是登记而非检验，故跑一次几秒、零网络。"
)
DISCLAIMER = (
    "台账只说明「没被检验的原因」，不说明「该不该补」：B 类里 unbalanced/"
    "low_power 的序列即便强行检验，得到的也是弱证据（尾部样本太小）；"
    "C 类是 E2 扩容的候选，但候选不等于应该全部纳入——"
    "E2 的判据以「显著反转计数」为准而非「复现计数」（见 E3 归因：三指数"
    "复现全为弱证据）。未验证 ≠ 反向。"
)


def _classify(row: dict) -> tuple[str, str]:
    """返回 (类别, 依据文本)。

    2026-12-12 修：第一版把「未登记进 ODDS_SCOPE」误归为 no_ic。
    实测 19 条 no_ic 里 18 条 scope=none——真正的结构性原因是
    **catalog.ODDS_SCOPE 未登记**（状态量下属正确分级，逐条判断见
    docs/ODDS_SCOPE_ADMISSION.md），与 IC 无关：
    scope=none 时 catalog.odds_scope() 返回 "none"，该序列根本不进
    odds/条件格族。判定顺序改为 unbalanced/low_power → scope → IC。
    """
    has_odds = bool(row.get("odds"))
    has_ic = bool(row.get("ic"))
    has_cond = bool((row.get("conditional") or {}).get("entries"))
    if has_odds or has_ic or has_cond:
        parts = []
        if has_odds:
            parts.append("odds")
        if has_ic:
            parts.append("ic")
        if has_cond:
            parts.append("conditional")
        return "tested", "已有 " + "/".join(parts)
    status = str(row.get("status") or "")
    reason = str(row.get("power_reason") or "")
    scope = str(row.get("scope") or "none")
    if status == "unbalanced":
        return "unbalanced", f"status=unbalanced；{reason}".strip("；")
    if status == "low_power":
        return "low_power", f"status=low_power；{reason}".strip("；")
    if scope == "none":
        return ("not_in_odds_scope",
                f"scope=none（ODDS_SCOPE 未登记）；status={status or '未知'}"
                + (f"；{reason}" if reason else ""))
    return "no_ic", (f"scope={scope} 且 status={status}，但无 IC 行"
                     + (f"；{reason}" if reason else ""))


def run(*, dry_run: bool = False) -> dict:
    rc_path = Path(DATA) / "research_cards.json"
    rc = json.loads(rc_path.read_text(encoding="utf-8"))
    by_key = rc.get("by_key") or {}
    meta = rc.get("meta") or {}
    rows = []
    for k in sorted(by_key):
        row = by_key[k] or {}
        cat, why = _classify(row)
        rows.append({
            "key": k,
            "name": row.get("name") or k,
            "group": row.get("group") or "",
            "status": row.get("status") or "",
            "scope": row.get("scope") or "",
            "n": row.get("n"),
            "n_eff": row.get("n_eff"),
            "mde_pp": row.get("mde_pp"),
            "power_reason": row.get("power_reason") or "",
            "has_odds": bool(row.get("odds")),
            "has_ic": bool(row.get("ic")),
            "has_conditional": bool((row.get("conditional") or {}).get("entries")),
            "category": cat,
            "reason": why,
        })
    counts = Counter(r["category"] for r in rows)
    # C 类 = not_testable（testable 却无任何格）。
    c_pool = [r for r in rows if r["category"] == "not_testable"]
    if not c_pool:
        verdict = ("**C 类为空**：覆盖率已到结构性上限，E2 应改为「换维度」"
                   "（M1 Granger / M2 体制分层）而非「加序列」。")
    else:
        verdict = (f"**C 类 {len(c_pool)} 条**：这是 E2 扩容的候选池。"
                   f"但按 E3 归因（三指数复现全为弱证据、显著反转 0），"
                   f"扩容判据应以「显著反转计数」为准，不以复现计数为准；"
                   f"建议优先纳入 C 类中 n_eff 最大者（功效最高）。")
    payload = {
        "_schema": 1, "as_of": str(meta.get("as_of") or ""),
        "n_keys": len(rows),
        "counts": dict(counts),
        "category_text": REASON_TEXT,
        "c_pool": [r["key"] for r in c_pool],
        "c_pool_top": sorted(c_pool, key=lambda r: -(r["n_eff"] or 0))[:10],
        "verdict": verdict,
        "method": METHOD, "disclaimer": DISCLAIMER,
        "rows": rows,
    }
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        LEDGER_JSON.write_text(json.dumps(payload, ensure_ascii=False,
                                          indent=1, default=str), encoding="utf-8")
        _write_markdown(payload)
        _write_csv(payload)
    return payload


def _write_markdown(p: dict) -> None:
    c = p["counts"]
    lines = [
        f"# E1 检验台账（as_of {p['as_of']}）",
        "",
        f"> {p['n_keys']} 条序列的检验覆盖登记。只登记不检验。",
        "",
        "## 结论",
        "",
        "| 类别 | 条数 | 含义 |",
        "|---|---|---|",
    ]
    for cat in ("tested", "unbalanced", "low_power", "not_in_odds_scope",
                "no_ic", "not_testable"):
        lines.append(f"| {cat} | {c.get(cat, 0)} | {REASON_TEXT.get(cat, cat)} |")
    lines += ["", p["verdict"], ""]
    if p["c_pool_top"]:
        lines += ["## C 类候选池（按 n_eff 降序前 10）", "",
                  "| 序列 | 名称 | n | n_eff | MDE(pp) | 分组 |",
                  "|---|---|---|---|---|---|"]
        for r in p["c_pool_top"]:
            row = next(x for x in p["rows"] if x["key"] == r)
            lines.append(f"| {r} | {row['name']} | {row['n']} | "
                         f"{row['n_eff']} | {row['mde_pp']} | {row['group']} |")
    lines += ["", p["method"], "", p["disclaimer"], ""]
    LEDGER_MD.write_text("\n".join(lines), encoding="utf-8")


def _write_csv(p: dict) -> None:
    import csv
    with LEDGER_CSV.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["key", "name", "group", "status", "scope", "n", "n_eff",
                    "mde_pp", "has_odds", "has_ic", "has_conditional",
                    "category", "reason"])
        for r in p["rows"]:
            w.writerow([r["key"], r["name"], r["group"], r["status"], r["scope"],
                        r["n"], r["n_eff"], r["mde_pp"], r["has_odds"],
                        r["has_ic"], r["has_conditional"], r["category"],
                        r["reason"]])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    p = run(dry_run=a.dry_run)
    print(f"[e1] keys={p['n_keys']} counts={p['counts']}")
    print(f"[e1] {p['verdict']}")
    if not a.dry_run:
        print(f"[e1] written -> {LEDGER_JSON}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
