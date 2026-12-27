# -*- coding: utf-8 -*-
"""宽基 ETF 份额数据层契约：代码清单 / 单位 / 只增不减 / 快照日期 / 日历审计 / 同源一致性。

零网络、不依赖生产 data/（同源一致性一段仅在缓存存在时执行）。
运行：python -m tests.etf_share_contract
"""
from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite, patched, temp_dir

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("etf share contract")
    from workbench import core
    from workbench.pipeline import build_etf_share as M

    s.section("1/8 清单与分组")
    s.check("36 只齐全且代码唯一", len(M.FUNDS) == 36 and len(set(M.CODES)) == 36, str(len(M.CODES)))
    s.check("沪市 22 / 深市 14", len(M.SSE_CODES) == 22 and len(M.SZSE_CODES) == 14,
            f"{len(M.SSE_CODES)}/{len(M.SZSE_CODES)}")
    grouped = [f[0] for f in M.FUNDS for _ in (0,)]
    s.check("分组无重复覆盖", sorted(grouped) == sorted(M.CODES))
    s.check("七组齐全", set(M.GROUPS) == {f[2] for f in M.FUNDS}, str(M.GROUPS))
    s.check("深市组内有沪深300/500/1000/创业板/A500/创业板50/深证100",
            {f[2] for f in M.FUNDS if f[3] == "SZSE"}
            == {"hs300", "zz500", "zz1000", "cyb", "a500", "cyb50", "sz100"})

    s.section("2/8 单位换算与源解析（合成帧，零网络）")
    import requests as rq

    class FakeSseResp:
        # SSE commonQuery.do 原始响应：TOT_VOL 单位万份
        def raise_for_status(self):
            pass  # f059bd1 给 fetch_sse_day._get 加了 raise_for_status，合成帧必须补齐

        def json(self):
            return {"result": [
                {"SEC_CODE": "510300", "TOT_VOL": 5.793439e6},
                {"SEC_CODE": "510310", "TOT_VOL": 3.3678644e6},
                {"SEC_CODE": "159919", "TOT_VOL": 2.1330216676e6},
            ]}

    with patched(core, throttle=lambda: None, retry=lambda fn, **kw: fn()):
        with patched(rq, get=lambda url, params=None, headers=None, timeout=None: FakeSseResp()):
            got = M.fetch_sse_day("20261204")
    s.check("SSE 万份→份换算（TOT_VOL×1e4）",
            abs(got["510300"] - 5.793439e10) < 1 and "159919" not in got,
            str({k: v / 1e8 for k, v in got.items()}))
    s.check("亿份换算量级", abs(got["510300"] / 1e8 - 579.3439) < 0.001)

    s.section("3/8 通达信 F10 cnfebd 日频份额（合成响应，零网络）")

    class FakeTable:
        def __init__(self, rows):
            self.rows = rows

    class FakeResp:
        def __init__(self, tables):
            self.tables = tables

    class FakeF10:
        def params(self, entry, sub, code, *args):
            assert entry == M.TDX_ENTRY and sub == M.TDX_SUB
            if code != "159915":
                return FakeResp([FakeTable([{"N001": "普通基金"}]), FakeTable([])])
            return FakeResp([
                FakeTable([{"N001": "交易所基金"}]),
                FakeTable([{"JYRQ": 20261209, "JZRFE": 5993745.49,
                            "FEBD": -100, "FEBHL": 0},
                           {"JYRQ": 20261208, "JZRFE": 5993845.49,
                            "FEBD": -5100, "FEBHL": -0.09}]),
            ])

    with patched(core, throttle=lambda: None, retry=lambda fn, **kw: fn()):
        tdx = M.fetch_tdx_cnfebd("159915", client=FakeF10())
        empty = M.fetch_tdx_cnfebd("000001", client=FakeF10())
    s.check("cnfebd 只收交易所基金门控", len(tdx) == 2 and empty.empty,
            f"{len(tdx)}/{len(empty)}")
    s.check("万份→份且日期归一", abs(tdx.iloc[1]["shares"] - 59938454900.0) < 1
            and tdx.iloc[1]["date"] == "2026-12-08", str(tdx.iloc[1].to_dict()))
    s.check("份额变动/变化率原样保留", tdx.iloc[1]["change_wan"] == -5100
            and tdx.iloc[1]["change_pct"] == -0.09)

    old_tdx = pd.DataFrame([
        {"code": "159915", "date": "2026-12-08", "shares": 1.0,
         "change_wan": 0.0, "change_pct": 0.0},          # 同键旧值，应被新值覆盖
        {"code": "159915", "date": "2026-12-07", "shares": 2.0,
         "change_wan": 0.0, "change_pct": 0.0},          # 本轮未返回的历史行，应保留
    ])
    merged = M.merge_tdx(old_tdx, tdx)
    s.check("TDX 原表只增不减且同键新值优先",
            len(merged) == 3
            and abs(float(merged.loc[merged.date == "2026-12-08", "shares"].iloc[0])
                    - 59938454900.0) < 1
            and "2026-12-07" in set(merged["date"]), str(merged.to_dict()))

    wide = pd.DataFrame({c: [np.nan, np.nan, np.nan] for c in M.CODES},
                        index=["2026-12-04", "2026-12-08", "2026-12-09"])
    wide.loc["2026-12-08", "510300"] = 5.94535877e10   # 沪市官方值不可被 TDX 覆盖
    wide.loc["2026-12-09", "159915"] = 59938454900.0   # 旧快照晚标一天的错值
    tdx["code"] = "159915"
    # 另一只深市 ETF 的 TDX 段止于 12-08，12-09 残留的官网快照实为 12-08 错位值。
    late_snap = pd.DataFrame([{"code": "159919", "date": "2026-12-08",
                               "shares": 2.1330216676e10, "change_wan": 0.0,
                               "change_pct": 0.0}])
    wide.loc["2026-12-09", "159919"] = 2.1330216676e10
    wide2, info = M.apply_tdx(wide.copy(), pd.concat([tdx, late_snap], ignore_index=True))
    s.check("TDX 覆盖段深市整段纠正（错标日换成真实截止日值）",
            abs(wide2.loc["2026-12-09", "159915"] - 59937454900.0) < 1
            and abs(wide2.loc["2026-12-08", "159915"] - 59938454900.0) < 1,
            str(wide2[["159915"]].to_dict()))
    s.check("TDX 段外错位快照被清除（不只是段内）",
            pd.isna(wide2.loc["2026-12-09", "159919"])
            and abs(wide2.loc["2026-12-08", "159919"] - 2.1330216676e10) < 1,
            str(wide2[["159919"]].to_dict()))
    many = pd.DataFrame([
        {"code": c, "date": f"2026-11-{d:02d}", "shares": 1e10,
         "change_wan": 0.0, "change_pct": 0.0}
        for c in ("159915", "159338") for d in range(10, 20)
    ])
    sparse_wide, sparse_info = M.apply_tdx(
        wide.copy(), pd.concat([many, late_snap], ignore_index=True))
    s.check("残缺 TDX 源不抹掉已有缓存",
            pd.notna(sparse_wide.loc["2026-12-09", "159919"])
            and "159919" not in sparse_info, str(sparse_info))
    s.check("沪市官方值不被 TDX 覆盖",
            wide2.loc["2026-12-08", "510300"] == 5.94535877e10)
    s.check("回填元数据进审计", info.get("159915", ("", "", 0))[2] == 2, str(info))

    s.section("4/8 深市快照日期标记（降级源，按最近收盘交易日）")
    class FakeClock:
        def __init__(self, cal):
            self.cal = tuple(cal)

        def last_closed(self):
            return date(2026, 12, 7)

    sz = pd.DataFrame({"基金代码": list(M.SZSE_CODES),
                       "基金份额": [2.1e10] * len(M.SZSE_CODES)})
    import akshare as ak
    with patched(core, throttle=lambda: None, retry=lambda fn, **kw: fn(),
                 trade_dates=lambda start: ["20261201", "20261204", "20261207"]):
        with patched(ak, fund_etf_scale_szse=lambda: sz):
            with patched(M, Clock=FakeClock):
                snap, vals = M.fetch_szse_snapshot()
    s.check("快照标记最近收盘交易日", snap == "20261207", snap)
    s.check("深市快照齐全", len(vals) == len(M.SZSE_CODES) and set(vals) == set(M.SZSE_CODES))

    s.section("5/8 只增不减合并与派生口径")
    old = pd.DataFrame({c: [1e10 + i * 1e8] for i, c in enumerate(M.CODES)},
                       index=["2026-12-04"])
    fresh = {"2026-12-07": {"510300": 2e10}, "2026-12-04": {"510300": 1.5e10}}
    merged = M._merge_wide(old, fresh)
    s.check("旧日期不丢", "2026-12-04" in merged.index and "2026-12-07" in merged.index)
    s.check("同日新值覆盖", merged.loc["2026-12-04", "510300"] == 1.5e10)
    s.check("新行未提供的列留空而非造数", np.isnan(merged.loc["2026-12-07", "510310"]))
    idx, tot = M._derive(merged)
    hs_codes = [f[0] for f in M.FUNDS if f[2] == "hs300"]
    exp_hs = float(merged.loc["2026-12-04", hs_codes].sum()) / 1e8
    s.check("指数聚合单位亿份", abs(idx.loc["2026-12-04", "hs300"] - exp_hs) < 1e-6
            and abs(tot.loc["2026-12-04"] - idx.loc["2026-12-04"].sum()) < 1e-6,
            str(idx.loc["2026-12-04"].to_dict()))
    pre = merged.copy()
    pre[list(M.SZSE_CODES)] = np.nan
    _, pre_total = M._derive(pre)
    sse_sum = pre[list(M.SSE_CODES)].sum(axis=1).iloc[-1] / 1e8
    s.check("深市接入前只算沪市（口径变化由 catalog 标注）",
            abs(float(pre_total.iloc[-1]) - float(sse_sum)) < 1e-6)

    s.section("6/8 日历审计硬缺口（不静默插值）")
    cal = [d.strftime("%Y%m%d") for d in pd.date_range("2026-11-20", "2026-12-07", freq="B")]
    rep = core.audit_presence(["2026-11-20", "2026-11-23", "2026-12-07"], cal,
                              label="etf_share_test", expected_start=cal[0])
    s.check("中部硬缺口被登记", len(rep["hard_gaps"]) >= 1
            and rep["interpolated"] == [], str(rep["hard_gaps"]))
    full = core.audit_presence(cal[:5], cal[:5], label="etf_share_ok",
                               expected_start=cal[0])
    s.check("齐全序列无硬缺口", full["hard_gaps"] == [], str(full))

    s.section("7/8 生产缓存同源一致（存在才比）")
    wide_file = ROOT / "data" / "etf_share_wide.csv"
    legacy = ROOT / "data" / "mood_etf_shares_raw.csv"
    if wide_file.exists() and legacy.exists():
        w = pd.read_csv(wide_file, dtype={"date": str})
        w["date"] = pd.to_datetime(w["date"]).dt.strftime("%Y%m%d")
        w = w.set_index("date")
        lg = pd.read_csv(legacy, dtype={"date": str}).set_index("date")
        common = sorted(set(w.index) & set(lg.index))
        overlap = ["510300", "510310", "510330"]
        ratios = []
        for d in common:
            for c in overlap:
                a, b = w.loc[d, c], lg.loc[d, c]
                if pd.notna(a) and pd.notna(b) and float(b) > 0:
                    ratios.append(float(a) / float(b))
        # 2026-12-18 单位收敛后：旧缓存 mood_etf_shares_raw.csv（ak.fund_etf_scale_sse
        # 基金份额原样，份）与宽表（TOT_VOL×1e4 修复后，份）同为份单位，比值恒为 1。
        # 单位修复的实质校验改为对公开数值的绝对锚点（CHANGELOG 2026-12-18：
        # 510300 自 2018-01-02 49.5 亿份起、至 2026-12-17 607.2 亿份）。
        s.check("三只重叠份额宽表=旧缓存恒等（同单位份）",
                bool(ratios) and max(abs(r - 1.0) for r in ratios) < 1e-6,
                f"n={len(ratios)} max_dev={max(abs(r - 1.0) for r in ratios) if ratios else None}")
        a1 = w.loc["20180102", "510300"] if "20180102" in w.index else None
        a2 = w.loc["20261217", "510300"] if "20261217" in w.index else None
        s.check("510300 绝对锚点（49.5亿份/607.2亿份，±1%）",
                a1 is not None and a2 is not None
                and abs(a1 / 4.95e9 - 1) < 0.01 and abs(a2 / 6.072e10 - 1) < 0.01,
                f"a1={a1} a2={a2}")
    else:
        print("  SKIP  生产宽表/旧缓存不存在（CI 空数据）")
    q_file = ROOT / "data" / "etf_share_quarterly.csv"
    if q_file.exists():
        q = pd.read_csv(q_file, dtype={"code": str})
        s.check("季末表与日频表分列（口径不混）",
                {"date", "code", "shares_yi", "source"} <= set(q.columns)
                and set(q["code"]) <= set(M.SZSE_CODES))
    else:
        print("  SKIP  季末锚点不存在")

    s.section("8/8 指标层：留存比 / 异常申赎 / 堆积抽样 / 目录注册")
    from workbench.review import analytics as A
    from workbench.review.catalog import BY_KEY as SPEC_BY_KEY
    idx = pd.date_range("2025-01-01", periods=4, freq="B")
    sh = pd.Series([100e8, 300e8, 200e8, 250e8], index=idx)
    ret = A.share_retention(sh)
    s.check("留存比按同序列峰值算", ret["retention_pct"] == 83.3
            and ret["peak"] == 300.0 and ret["peak_date"] == "2025-01-02"
            and ret["gap"] == -50.0, str(ret))
    s.check("留存比 PIT：未来峰值不可见", A.share_retention(A.truncate(
        sh.iloc[:2], "2025-01-02"))["retention_pct"] == 100.0)
    s.check("已聚合亿份序列传 scale=1 不重复缩量",
            A.share_retention(sh / 1e8, scale=1)["peak"] == 300.0)
    noisy = pd.Series([100.0 + float(np.sin(i)) + i * 0.01 for i in range(39)] + [180.0])
    s.check("异常申赎 z 用差分稳健尺度",
            A.share_change_z(pd.Series([100.0] * 40)) is None
            and isinstance(A.share_change_z(noisy), float)
            and A.share_change_z(noisy) > 3.0)
    sidx = pd.date_range("2025-01-01", periods=10, freq="B")
    stack_df = pd.DataFrame({"hs300": np.arange(30.0, 40.0),
                             "a500": np.arange(10.0, 20.0)}, index=sidx)
    stack = A.index_stack(stack_df, max_points=3)
    s.check("堆积图按周抽样且保留日期", len(stack) <= 3
            and all(set(("date", "hs300")) <= set(x) for x in stack)
            and [x["date"] for x in stack] == sorted(x["date"] for x in stack))
    s.check("堆积图空帧不炸", A.index_stack(pd.DataFrame()) == [])
    for k in ("etf_share_total", "etf_share_index"):
        spec = SPEC_BY_KEY[k]
        s.check(f"catalog 注册 {k}（状态量，不编赔率）",
                spec.lag_days == 1 and spec.stance == 0 and spec.odds == 0
                and not spec.evidence and spec.unit == "亿份")

    s.section("9/9 宽表探针「全成分齐」判据（合成 CSV，零网络）")
    from workbench.entry import start_site as ss
    from workbench.etf_universe import CODES

    def _mk_wide(tmp, rows):
        cols = ["date"] + list(CODES)
        lines = [",".join(cols)]
        for d, vals in rows:
            lines.append(",".join([d] + [("" if vals.get(c) is None else str(vals[c]))
                                          for c in CODES]))
        (tmp / "etf_share_wide.csv").write_text("\n".join(lines), encoding="utf-8")

    full = {c: 1e10 for c in CODES}
    partial = dict(full, **{"159915": None})   # 深市缺一只 → 该行不齐（复现周五晚沪市满深市空）
    with temp_dir() as tmp:
        _mk_wide(tmp, [("2026-12-24", full), ("2026-12-25", partial)])
        with patched(ss, DATA=str(tmp)):
            got = ss._p_etf_share_complete()
        s.check("末行深市残缺→探针退回最后完整日（触发 run_backfill 补深市 xlsx）",
                got == "2026-12-24", str(got))

        _mk_wide(tmp, [("2026-12-24", full), ("2026-12-25", full)])
        with patched(ss, DATA=str(tmp)):
            got = ss._p_etf_share_complete()
        s.check("全成分齐→探针返回末行日期（不误触发重跑）", got == "2026-12-25", str(got))

        _mk_wide(tmp, [("2026-12-24", partial), ("2026-12-25", partial)])
        with patched(ss, DATA=str(tmp)):
            got = ss._p_etf_share_complete()
        s.check("无完整日→回退旧探针末行日期（不恒 None 空转）", got == "2026-12-25", str(got))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
