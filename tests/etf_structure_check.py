"""宽基 ETF 份额结构产物校验（零网络）。

检查 data/etf_structure.js / .json：36 只逐只留存比、stack 走势非空、
flow ≤21 日且 net_yi 数值、index_total 含 7 个命名分组且留存比合法、
meta.date == etf_share_wide.csv 最大日期、.js 与 .json payload 一致。
"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

NAMED = {"hs300", "sz50", "zz500", "zz1000", "kcb", "cyb", "a500"}


def _strip_prefix(text, prefix):
    if text.startswith(prefix):
        text = text[len(prefix):].rstrip(";\n")
    return json.loads(text)


def main() -> int:
    js = _strip_prefix((DATA / "etf_structure.js").read_text(encoding="utf-8"),
                       "window.ETF_STRUCTURE=")
    jsn = json.loads((DATA / "etf_structure.json").read_text(encoding="utf-8"))
    assert js == jsn, ".js 与 .json payload 不一致"

    funds = js.get("fund_retention") or []
    assert len(funds) == 36, f"fund_retention 应为 36 只，实际 {len(funds)}"
    for r in funds:
        assert r.get("code") and r.get("name"), f"逐只行缺 code/name: {r}"
        if r.get("retention_pct") is not None:
            assert 0 < r["retention_pct"] <= 100, f"日频留存比越界: {r}"
        if r.get("quarter_retention") is not None:
            assert 0 < r["quarter_retention"] <= 100, f"季末留存比越界: {r}"

    stack = js.get("stack") or []
    assert stack, "stack 走势为空"
    assert isinstance(stack[0].get("date"), str) and stack[0]["date"], "stack 首点缺日期"
    assert any(isinstance(v, (int, float)) for pt in stack[:10] for k, v in pt.items()
               if k != "date"), "stack 前 10 点无数值"

    flow = js.get("flow") or {}
    days = flow.get("days") or []
    assert 0 < len(days) <= 21, f"flow.days 应为 1..21，实际 {len(days)}"
    for d in days:
        assert isinstance(d.get("date"), str) and d["date"], f"flow 日缺日期: {d}"
        assert isinstance(d.get("net_yi"), (int, float)), f"flow.net_yi 非数值: {d}"
        nf = d.get("n_funds")
        assert isinstance(nf, int) and 1 <= nf <= 36, f"flow.n_funds 越界: {d}"
        assert bool(d.get("partial")) == (nf < 36), f"flow.partial 与 n_funds 不一致: {d}"
    assert [d["date"] for d in days] == sorted(d["date"] for d in days), "flow.days 未按日期升序"

    it = js.get("index_total") or {}
    for g in NAMED:
        r = it.get(g)
        assert r, f"index_total 缺分组 {g}"
        assert isinstance(r.get("retention_pct"), (int, float)) and 0 < r["retention_pct"] <= 100, \
            f"{g} 留存比非法: {r}"

    wide = DATA / "etf_share_wide.csv"
    maxd = None
    with wide.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            d = str(row.get("date") or "").replace("-", "")[:8]
            if len(d) == 8 and d.isdigit() and (maxd is None or d > maxd):
                maxd = d
    meta = js.get("meta") or {}
    assert meta.get("date") == f"{maxd[:4]}-{maxd[4:6]}-{maxd[6:]}", \
        f"meta.date {meta.get('date')} != 宽表最大日期 {maxd}"
    print(f"[etf_structure_check] date={meta.get('date')} stack={len(stack)} "
          f"flow_days={len(days)} funds={len(funds)} ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
