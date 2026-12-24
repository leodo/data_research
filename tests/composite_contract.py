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
from workbench.pipeline.mood_core import weekly_view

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

    # as_of 所在周没有综合分点：已完结周仍用周五标签，不把最后数据日当“当前周”
    gap = _series([("2026-11-24", 1.0), ("2026-11-25", 2.0), ("2026-11-26", 3.0)])
    cal3 = pd.to_datetime(["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27", "2026-11-30"])
    gp = weekly_view(gap, date(2026, 11, 30), cal3)
    s.check("as_of 周无点时用上一周五 11-27",
            gp and gp[-1]["date"] == "2026-11-27" and gp[-1]["partial"] is False, str(gp))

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
        s.check("facts.as_of == data_date",
                (m.get("facts") or {}).get("as_of") == data_date,
                f"{(m.get('facts') or {}).get('as_of')} vs {data_date}")
        if dp.exists():
            d = json.loads(dp.read_text(encoding="utf-8"))
            snap = d.get("snapshot") or {}
            s.check("daily.snapshot.date == mood.composite.date",
                    snap.get("date") == (comp.get("date") or data_date),
                    f"{snap.get('date')} vs {comp.get('date')}")
            s.check("daily.snapshot.data_date == mood.data_date",
                    snap.get("data_date") == data_date, f"{snap.get('data_date')} vs {data_date}")
            s.check("daily.snapshot.composite == mood.composite.score",
                    snap.get("composite") is not None
                    and abs(float(snap["composite"]) - float(comp.get("score"))) < 1e-9,
                    f"{snap.get('composite')} vs {comp.get('score')}")
            rows = [r for r in (d.get("overview") or []) if r.get("key") == "composite"]
            s.check("overview 综合分 data_date == composite.date",
                    bool(rows) and rows[0].get("data_date") == (comp.get("date") or data_date),
                    str(rows[:1]))
        else:
            print("  SKIP  data/daily_report.json 不存在")

        # 基线快照存在时，锁定“只允许最后一点变化”；CI/无快照时跳过。
        # 2026-12-01 修：旧实现把末点日期硬编码成 removed==["2026-12-04"] /
        # added==["2026-11-30"]，只在快照生成当天成立，每过一个交易日必红。
        # 现改为从快照自身推导末点，断言「消失/新增的日期只能是各自末点」，
        # 语义不变（只允许最后一点变）而不再随日期腐烂。
        # 2026-12-08 基线刷新：12-03 bd7f89c 修复 dgz「无分位行业伪记为不低估」
        # 后历史分位整体重算，旧基线（12-01 冻结）1193/1194 点漂移、最大 5.49，
        # 属有意口径修复而非新回归。旧快照留 mood_data.pre_dgz_fix.json.gz，
        # 新基线 SHA256 c348a4c8…；容差仍是 0.02 / 5%，没有放宽。
        # 2026-12-09 再刷新：fx_fe（新基金发行）源端历史重算，226 个 value、
        # 422 个 pct 点变化；其余 7 个 composite 组件零差异、权重未变，
        # composite 106/1194 点漂移 max 0.58，属数据修订而非口径回归。
        # 旧基线留 mood_data.pre_fxfe_20261209.json.gz；新增权重/指标数断言，防止刷新掩盖口径变化。
        # 2026-12-11 再刷新：fx_fe（新基金发行）源端历史再次修订，359 个 value、
        # 358 个 pct 点变化（max|Δpct|=16.98，范围 2023-03→2026-11）；其余 7 个
        # composite 组件历史零漂移、权重未变，composite 87/1194 点漂移 max 2.36，
        # 属数据修订而非口径回归。旧基线留 mood_data.pre_fxfe_20261211.json.gz；
        # 新基线 SHA256 4a9348f5…（generated_at 2026-12-11 20:10:50）。
        # 2026-12-11 深夜再刷新：mood_data 于 22:10 重建时补录 pcr（_put/call_）
        # 12-11 当日数据（value 0.7067 / pct 20.49，EOD 迟到）；基线冻结于 20:10，
        # 当时 pcr 当日缺席（可用组件 7 → 末点 34.36），补录后可用组件 8 → 33.36；
        # 其余 7 个组件共享日零漂移、权重/指标数未变，1/1195 点漂移 max 1.0，
        # 属数据补录而非口径回归。旧基线留 mood_data.pre_pcr_late_20261211.json.gz；
        # 新基线 SHA256 fc5db30b…（generated 2026-12-11 22:10:44）。
        # 2026-12-21 刷新：板块浓度 v2 重建当日修订 crowding_panel 12-18 单点
        # （value 43.4015→43.3829、pct 80.8→80.6），expanding 分位传播使 composite
        # 65/1264 点漂移 max 0.53（散点、非成片）；权重/指标数断言通过未变，
        # 属数据修订而非口径回归。旧基线留 mood_data.pre_crowd1218_20261221.json.gz；
        # 新基线 SHA256 ce81c664…（generated 2026-12-21 21:11:00）。
        # 2026-12-22 刷新：现货 px 自愈链（em 12-21 错值经腾讯/新浪仲裁覆盖、期权 eod
        # 最新日 px 自愈 6259.0→6132.673 等）后 own_iv/fg/vix_panel/mood 全链重跑
        # （generated 2026-12-22 23:39:31）；composite 共享日 37/1264 点漂移 max 0.23
        # （散点最小刻度级、2.9%，与 12-21 单点修订同量级），权重/指标数未变，属数据
        # 修订传播而非口径回归。旧基线留 mood_data.pre_pxheal20261222.json.gz；
        # 新基线 SHA256 450915ef…（generated 2026-12-22 23:39:31）。
        # 2026-12-25 刷新：宽基净买卖当日断链修复批（b28f14f）连带数据修订——当晚采集
        # 重跑全量重写 etf_price_daily（74778 行 sina 值覆盖历史）+ 宽表深市整列改由
        # TDX cnfebd 历史重填（SZSE xlsx 当晚发布值优先时序修正），etf_share_total/index
        # 历史多日修订传入资金面板；mood 全链重跑（generated 2026-12-25 00:38:26）后
        # composite 共享日 177/1264 点漂移 max 3.72（14%、散点传播，权重/指标数断言
        # 通过未变、末点移除/新增仅末点），属数据修订传播而非口径回归。旧基线留
        # mood_data.pre_etfwide_20261225.json.gz；新基线 SHA256 560cf8f0…
        # （generated 2026-12-25 00:38:26，data_date 2026-12-24）。
        base = DATA / "_snapshots/P2_BASE_FINAL/canonical/mood_data.json.gz"
        if base.exists():
            import gzip
            old = json.loads(gzip.open(base, "rt", encoding="utf-8").read())
            oh = old["composite"]["history"]
            old_by = {x["date"]: x["score"] for x in oh}
            new_by = {x["date"]: x["score"] for x in hist}
            old_meta = (old.get("composite") or {}).get("meta") or {}
            new_meta = comp.get("meta") or {}
            s.check("基线对比：composite 权重未变",
                    old_meta.get("weights") == new_meta.get("weights"),
                    f'{old_meta.get("weights")} vs {new_meta.get("weights")}')
            s.check("基线对比：composite 指标数未变",
                    old_meta.get("n_metrics") == new_meta.get("n_metrics"),
                    f'{old_meta.get("n_metrics")} vs {new_meta.get("n_metrics")}')
            removed = sorted(set(old_by) - set(new_by))
            added = sorted(set(new_by) - set(old_by))
            old_last = max(old_by) if old_by else None
            new_last = hist[-1]["date"] if hist else None
            s.check("基线对比：只移除旧末点/新增新末点",
                    set(removed) <= {old_last} and set(added) <= {new_last},
                    f"old_last={old_last} new_last={new_last} "
                    f"removed={removed} added={added}")
            # 综合分是 0.01 精度的加权分位均值，面板分位又是 expanding 排名：
            # 新增一天会让历史点的分位分母变大，个别周点可整体挪一个最小刻度。
            # 故容差取 0.02、漂移点 ≤5%，仍能抓住口径/权重级（成片、显著）的漂移。
            drift = {d: abs(old_by[d] - new_by[d]) for d in set(old_by) & set(new_by)}
            max_d = max(drift.values()) if drift else 0.0
            n_shift = sum(1 for v in drift.values() if v > 1e-9)
            s.check("基线对比：共享日期分数不变（容差 0.02 / 漂移点 ≤5%）",
                    max_d <= 0.02 and n_shift <= max(1, len(drift) // 20),
                    f"max_drift={max_d:.4f} n_shift={n_shift}/{len(drift)}")
        else:
            print("  SKIP  基线快照不存在")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
