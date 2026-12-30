# -*- coding: utf-8 -*-
"""宽基 ETF 当日一览契约：data/etf_day.js 结构与口径自洽（零网络）。

校验：
- 36 行、按成交额降序；
- 每行 bins 为 8 段数值或 None；有 bins 时 busiest_slot/amount 与 argmax(max) 一致；
- meta.busiest_slot/amount 为 36 行 bins 聚合的 argmax/max；
- meta.date 在索引内且为最新日；索引日期严格降序；
- hs300_pct 若存在则为合理涨跌幅且 hs300_date 不晚于数据日。

运行：python -m tests.etf_day_check
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
SLOT_LABELS = ["09:30-10:00", "10:00-10:30", "10:30-11:00", "11:00-11:30",
               "13:00-13:30", "13:30-14:00", "14:00-14:30", "14:30-15:00"]


def _load_js(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    prefix, _, rest = text.partition("=")
    if not prefix.startswith("window."):
        raise AssertionError(f"{path.name} 缺 window 前缀：{prefix[:40]!r}")
    return json.loads(rest.rstrip(";\n"))


def main() -> int:
    fails: list[str] = []

    def check(cond, msg):
        if not cond:
            fails.append(msg)

    day = _load_js(DATA / "etf_day.js")
    index = _load_js(DATA / "etf_day_index.js")
    meta, rows = day.get("meta") or {}, day.get("rows") or []

    check(len(rows) == 36, f"行数 {len(rows)} != 36")
    check(meta.get("n") == len(rows), "meta.n 与行数不一致")
    # complete：全天口径（收盘表已到当日）时每行 close 必有；盘中档允许 close 为空
    check(isinstance(meta.get("complete"), bool), f"meta.complete 非布尔：{meta.get('complete')!r}")
    if meta.get("complete"):
        check(all(r.get("close") is not None for r in rows), "complete 档有行 close 为空")
    # 指数分组：每行 group 在 13 组内且 13 组齐全（前端按组筛选的数据基础）
    GROUPS = {"hs300", "sz50", "zz500", "zz1000", "kcb", "cyb", "a500",
              "cyb50", "sz100", "zz800", "msci_a50", "sh180", "sh180fin"}
    seen_groups = set()
    for r in rows:
        check(r.get("group") in GROUPS, f"{r.get('code')} group={r.get('group')!r} 不在 13 组内")
        seen_groups.add(r.get("group"))
    check(seen_groups == GROUPS, f"13 组不齐全：缺 {sorted(GROUPS - seen_groups)}")
    turns = [r.get("turnover") or 0 for r in rows]
    check(turns == sorted(turns, reverse=True), "行未按成交额降序")

    agg = [0.0] * 8
    for r in rows:
        bins = r.get("bins")
        if bins is None:
            check(r.get("busiest_slot") in (None, "—"), f"{r.get('code')} 无 bins 却有 busiest_slot")
            continue
        check(isinstance(bins, list) and len(bins) == 8 and
              all(isinstance(v, (int, float)) for v in bins),
              f"{r.get('code')} bins 非 8 段数值")
        bi = max(range(8), key=lambda i: bins[i])
        check(r.get("busiest_slot") == SLOT_LABELS[bi],
              f"{r.get('code')} busiest_slot={r.get('busiest_slot')} != {SLOT_LABELS[bi]}")
        check(r.get("busiest_amount") is not None and
              abs(r["busiest_amount"] - bins[bi]) <= 0.01,
              f"{r.get('code')} busiest_amount={r.get('busiest_amount')} != {bins[bi]}")
        for i in range(8):
            agg[i] += bins[i]

    if any(agg):
        bi = max(range(8), key=lambda i: agg[i])
        check(meta.get("busiest_slot") == SLOT_LABELS[bi],
              f"meta.busiest_slot={meta.get('busiest_slot')} != {SLOT_LABELS[bi]}")
        check(meta.get("busiest_amount") is not None and
              abs(meta["busiest_amount"] - agg[bi]) <= 0.01,
              f"meta.busiest_amount={meta.get('busiest_amount')} != {agg[bi]}")

    dates = index.get("dates") or []
    check(dates == sorted(dates, reverse=True) and len(set(dates)) == len(dates),
          "索引日期未严格降序")
    check(meta.get("date") == (dates[0] if dates else ""),
          f"meta.date={meta.get('date')} != 索引最新日 {dates[:1]}")
    check(index.get("latest") == (dates[0] if dates else ""), "索引 latest 与首日不一致")

    if meta.get("hs300_pct") is not None:
        check(-10 < meta["hs300_pct"] < 10, f"hs300_pct={meta['hs300_pct']} 不合理")
        check((meta.get("hs300_date") or "") <= (meta.get("date") or "99999999"),
              "hs300_date 晚于数据日")

    # 份额部分更新：meta 计数与逐行 share_date 自洽；部分时 caveats 必须注明
    def _dash(s):
        return str(s or "").replace("-", "")
    fresh = [r for r in rows if _dash(r.get("share_date")) == _dash(meta.get("date"))]
    stale = [r for r in rows if r.get("share_date") and _dash(r.get("share_date")) != _dash(meta.get("date"))]
    check(meta.get("share_fresh_count") == len(fresh),
          f"meta.share_fresh_count={meta.get('share_fresh_count')} != 逐行当日份额 {len(fresh)}")
    check(meta.get("share_stale_count") == len(stale),
          f"meta.share_stale_count={meta.get('share_stale_count')} != 逐行上一公布日 {len(stale)}")
    if 0 < len(fresh) < len(rows):
        check(any("部分更新" in c for c in (meta.get("caveats") or [])),
              "部分更新时 caveats 未注明「部分更新」")

    if fails:
        for f in fails:
            print("FAIL:", f)
        return 1
    print(f"ALL PASS: etf_day n={len(rows)} date={meta.get('date')} "
          f"busiest={meta.get('busiest_slot')} amount={meta.get('busiest_amount')} "
          f"hs300_pct={meta.get('hs300_pct')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
