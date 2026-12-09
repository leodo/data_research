# -*- coding: utf-8 -*-
"""R1 面板契约：取数 / as_of 截断 / 对齐 ffill / PIT 变换 / 稳定 hash / 基准日历。

运行：python -m tests.research_panel
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite, temp_dir, write_json
from workbench.research import registry as R
from workbench.research import universe
from workbench.research.panel import Panel


def _csv(path, dates, values, col):
    pd.DataFrame({"date": [d.strftime("%Y-%m-%d") for d in dates], col: values}).to_csv(
        path, index=False, encoding="utf-8")


def main() -> int:
    s = Suite("research panel")
    dates = pd.bdate_range("2025-01-01", periods=120)
    as_of = dates[-1]
    gap = [20, 21, 22]                       # 连续缺 3 个观测
    bn_dates = dates.delete(gap)
    bn_vals = np.linspace(40.0, 60.0, len(bn_dates))

    with temp_dir() as tmp:
        _csv(tmp / "mood_confirm.csv", dates, np.linspace(3000, 3600, len(dates)), "hs300")
        _csv(tmp / "mood_below_net.csv", bn_dates, bn_vals, "below_net_ratio")
        write_json(tmp / "mood_data.json", {
            "panels": {"dgz": {"history": [
                {"date": d.strftime("%Y-%m-%d"), "value": float(i % 30)} for i, d in enumerate(dates)]}},
            "macro_panels": {"a_pb": {"history": [
                {"date": "2025-01-31", "value": 1.5},
                {"date": "2025-02-28", "value": 1.6},
                {"date": "2025-03-31", "value": 1.7}]}},
            "composite": {"history": [
                {"date": "2025-01-03", "score": 30.0},
                {"date": "2025-01-10", "score": 31.0},
                {"date": "2025-01-17", "score": 32.0}]},
            "hs300_close": [[d.strftime("%Y-%m-%d"), float(3000 + i)] for i, d in enumerate(dates)],
        })

        s.section("1/4 取数与截断")
        p = Panel.load(["hs300", "below_net_ratio", "dgz"], as_of=as_of, data_dir=tmp)
        s.check("三列都在", set(p.frame.columns) == {"hs300", "below_net_ratio", "dgz"},
                str(set(p.frame.columns)))
        s.check("无 missing", not p.missing, str(p.missing))
        s.check("union 行数 = 120", len(p.frame) == 120, str(len(p.frame)))
        s.check("末期 = as_of", p.frame.index[-1] == as_of, str(p.frame.index[-1]))
        s.check("hash 稳定（两次加载）",
                p.hash() == Panel.load(["hs300", "below_net_ratio", "dgz"],
                                        as_of=as_of, data_dir=tmp).hash())
        s.check("mood_json 周频 composite 可读",
                len(Panel.load(["composite"], as_of=as_of, data_dir=tmp).frame) == 3)
        s.check("mood_json 月频 a_pb 可读",
                len(Panel.load(["a_pb"], as_of=as_of, data_dir=tmp).frame) == 3)

        s.section("2/4 对齐与 ffill 掩码")
        cal = pd.bdate_range("2025-01-01", periods=120)
        al = p.align(cal, ffill_limit=2)
        s.check("对齐索引 = 日历", len(al.frame) == 120)
        filled = int(al.filled["below_net_ratio"].sum()) if al.filled is not None else -1
        s.check("3 日缺口只填 2 日", filled == 2, str(filled))
        s.check("第 3 日仍为 NaN", bool(pd.isna(al.frame["below_net_ratio"].iloc[22])),
                str(al.frame["below_net_ratio"].iloc[22]))
        al0 = p.align(cal, ffill_limit=0)
        s.check("limit=0 不填", int(al0.filled["below_net_ratio"].sum()) == 0)

        s.section("3/4 PIT 变换")
        pct = p.pct_exp()
        v = pct["hs300"].dropna()
        s.check("pct_exp 末值有效", len(v) and 0 <= float(v.iloc[-1]) <= 100,
                str(v.iloc[-1] if len(v) else None))
        tr = p.transform("pct_r250")
        s.check("pct_r250 有值", "hs300" in tr.columns and tr["hs300"].notna().any(),
                str(list(tr.columns)))
        # 未来值不改变 as_of 前的 hash（只追加一行，不改历史值）
        h_before = p.hash()
        future = dates[-1] + pd.Timedelta(days=1)
        dates2 = pd.DatetimeIndex(list(dates) + [future])
        vals2 = np.concatenate([np.linspace(3000, 3600, len(dates)), [3601.0]])
        _csv(tmp / "mood_confirm.csv", dates2, vals2, "hs300")
        p_after = Panel.load(["hs300", "below_net_ratio", "dgz"], as_of=as_of, data_dir=tmp)
        s.check("未来行不改变 as_of 前 hash", p_after.hash() == h_before)
        p_future = Panel.load(["hs300"], as_of=future + pd.Timedelta(days=4), data_dir=tmp)
        s.check("as_of 推进后 hash 改变", p_future.hash() != h_before)

        s.section("4/4 基准与日历")
        bench = universe.load_benchmark("hs300", data_dir=tmp, as_of=as_of)
        s.check("基准 120 行", len(bench) == 120, str(len(bench)))
        s.check("日历与基准同索引",
                universe.load_calendar("hs300", data_dir=tmp, as_of=as_of).equals(pd.DatetimeIndex(bench.index)))
        s.check("可用基准含 hs300", "hs300" in universe.available(data_dir=tmp, as_of=as_of))
        try:
            Panel.load(["__no_such_key__"], as_of=as_of, data_dir=tmp)
            ok, detail = False, "未抛错"
        except KeyError:
            ok, detail = True, ""
        s.check("未知 key 抛 KeyError", ok, detail)

    s.section("5/5 生产全量冒烟（有 data/ 才跑）")
    root = Path(__file__).resolve().parents[1]
    if (root / "data" / "mood_data.json").exists():
        today = pd.Timestamp.today().normalize()
        p_all = Panel.load(R.keys(), as_of=today)
        s.check(f"生产 {len(R.keys())} 序列全部可加载", not p_all.missing,
                str(p_all.missing))
        s.check("生产面板 hash 稳定",
                p_all.hash() == Panel.load(R.keys(), as_of=today).hash())
    else:
        print("  SKIP  无 data/mood_data.json（CI 正常）")

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
