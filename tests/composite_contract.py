# -*- coding: utf-8 -*-
"""R1-02 综合分 as-of 契约：真实最后交易日、日历判 partial、同日同值。

运行：python -m tests.composite_contract
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pandas as pd

from tests._harness import Suite
from workbench.pipeline.build_mood import weekly_view

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def _series(pairs):
    idx = pd.to_datetime([d for d, _ in pairs])
    return pd.Series([v for _, v in pairs], index=idx, dtype=float)


def main() -> int:
    s = Suite("composite contract")

    s.section("1/3 周频视图：真实最后交易日 + 日历判 partial")
    # 2026-06-19 休市，06-18 是本周最后交易日；as_of=06-18 应为完整周
    cal = pd.to_datetime([
        "2026-06-15", "2026-06-16", "2026-06-17", "2026-06-18", "2026-06-22",
    ])
    cur = _series([
        ("2026-06-15", 1.0), ("2026-06-16", 2.0),
        ("2026-06-17", 3.0), ("2026-06-18", 4.0),
    ])
    one = weekly_view(cur, date(2026, 6, 18), cal)
    s.check("06-18 只剩一个周点", len(one) == 1, str(one))
    s.check("06-18 用真实末日", one and one[-1]["date"] == "2026-06-18", str(one))
    s.check("06-18 周五休市但本周已完结", one and one[-1]["partial"] is False, str(one))

    two = weekly_view(cur[cur.index <= pd.Timestamp("2026-06-17")],
                      date(2026, 6, 17), cal)
    s.check("06-17 未到本周最后交易日", two and two[-1]["partial"] is True, str(two))

    cur2 = _series([
        ("2026-06-15", 1.0), ("2026-06-16", 2.0), ("2026-06-17", 3.0),
        ("2026-06-18", 4.0), ("2026-06-22", 5.0),
    ])
    three = weekly_view(cur2, date(2026, 6, 22),
                        list(cal) + [pd.Timestamp("2026-06-23")])
    s.check("06-22 保留上一周完整点", len(three) == 2, str(three))
    s.check("上一周用周五周期标签 06-19",
            len(three) == 2 and three[0]["date"] == "2026-06-19"
            and three[0]["partial"] is False, str(three))
    s.check("当前周 06-22 partial=true",
            len(three) == 2 and three[1]["date"] == "2026-06-22"
            and three[1]["partial"] is True, str(three))

    s.section("2/3 历史点不得晚于 as_of")
    hist = _series([
        ("2024-02-05", 10.0), ("2024-02-06", 11.0), ("2024-02-07", 12.0),
        ("2024-02-08", 13.0), ("2024-02-19", 14.0),
    ])
    cal2 = pd.to_datetime([
        "2024-02-05", "2024-02-06", "2024-02-07", "2024-02-08",
        "2024-02-19", "2024-02-20",
    ])
    pts = weekly_view(hist, date(2024, 2, 8), cal2)
    s.check("当前短周用真实末日 02-08", pts and pts[-1]["date"] == "2024-02-08", str(pts))
    s.check("全部点 <= as_of",
            all(p["date"] <= "2024-02-08" for p in pts), str(pts))

    # 下一周再看：上一短周回填为周五周期标签，保持历史口径
    pts2 = weekly_view(hist[hist.index <= pd.Timestamp("2024-02-19")],
                       date(2024, 2, 19), cal2)
    s.check("历史短周回填周五 02-09",
            len(pts2) >= 1 and pts2[0]["date"] == "2024-02-09", str(pts2))

    s.section("3/3 真实产物同日同值（无产物时跳过）")
    mp = DATA / "mood_data.json"
    dp = DATA / "daily_report.json"
    if not mp.exists():
        print("  SKIP  data/mood_data.json 不存在")
    else:
        m = json.loads(mp.read_text(encoding="utf-8"))
        comp = m.get("composite") or {}
        hist = comp.get("history") or []
        data_date = str(m.get("data_date") or "")
        s.check("history 末日 <= data_date",
                bool(hist) and str(hist[-1]["date"]) <= data_date,
                f"{hist[-1]['date'] if hist else '—'} vs {data_date}")
        s.check("composite.score == history 末点",
                bool(hist) and abs(float(comp.get("score")) - float(hist[-1]["score"])) < 1e-9,
                f"{comp.get('score')} vs {hist[-1]['score'] if hist else '—'}")
        if dp.exists():
            d = json.loads(dp.read_text(encoding="utf-8"))
            snap = d.get("snapshot") or {}
            s.check("daily.snapshot.date == mood.data_date",
                    snap.get("date") == data_date, f"{snap.get('date')} vs {data_date}")
            s.check("daily.snapshot.composite == mood.composite.score",
                    snap.get("composite") is not None
                    and abs(float(snap["composite"]) - float(comp.get("score"))) < 1e-9,
                    f"{snap.get('composite')} vs {comp.get('score')}")
            rows = [r for r in (d.get("overview") or []) if r.get("key") == "composite"]
            s.check("overview 综合分 data_date == data_date",
                    bool(rows) and rows[0].get("data_date") == data_date,
                    str(rows[:1]))
        else:
            print("  SKIP  data/daily_report.json 不存在")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
