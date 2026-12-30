# -*- coding: utf-8 -*-
"""时窗学习：own 前进时刻、p10/p90 窗口、样本不足回退、next_probe_at 四态。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from tests._harness import Suite
from workbench.entry import refresh_obs as ro
from workbench.entry.scheduler import next_probe_at


def _probe(step, ts, own, exp="2026-12-30", src="schedule"):
    return {"ts": ts, "step": step, "kind": "probe",
            "exp": exp, "own": own, "src": src}


def main() -> int:
    s = Suite("refresh window check")

    # own 前进才算到达：同日重复探针、startup 探针不计
    obs = [
        _probe("etf_day", "2026-12-30T16:10:00", "2026-12-29"),
        _probe("etf_day", "2026-12-30T16:10:05", "2026-12-29", src="startup"),
        _probe("etf_day", "2026-12-30T19:43:00", "2026-12-30"),
        _probe("etf_day", "2026-12-30T20:10:00", "2026-12-30"),
        _probe("other", "2026-12-30T18:00:00", "2026-12-30"),
    ]
    hits = ro.first_hits(obs, "etf_day")
    s.check("own 前进只记一次（19:43）",
            len(hits) == 1 and hits[0] == datetime(2026, 12, 30, 19, 43), str(hits))

    # 样本不足不给窗口
    obs3 = [_probe("a", f"2026-12-2{i}T18:0{i}:00", "2026-12-29")
            for i in (1, 2, 3)]
    obs3 += [_probe("a", f"2026-12-2{i}T18:1{i}:00", "2026-12-30")
             for i in (1, 2, 3)]
    s.check("样本 <5 不给窗口", ro.learn_windows(obs3) == {})

    # 6 个样本：到达 17:10, 17:40, 18:05, 18:30, 19:00, 19:43
    times = ["17:10", "17:40", "18:05", "18:30", "19:00", "19:43"]
    obs6 = []
    for i, t in enumerate(times):
        d = f"2026-12-{20 + i:02d}"
        obs6.append(_probe("b", f"{d}T16:00:00", "2026-12-29"))
        obs6.append(_probe("b", f"{d}T{t}:00", "2026-12-30"))
    w = ro.learn_windows(obs6).get("b")
    s.check("6 样本给窗口", w is not None and w["samples"] == 6, str(w))
    if w:
        # p10 = 17:10（下 10%）, p90 = 19:00（上 10%）→ 窗口 [16:55, 19:15]
        s.check("窗口 = [p10-15min, p90+15min]",
                w["start_min"] == 17 * 60 + 10 - 15
                and w["end_min"] == 19 * 60 + 15, str(w))
        s.check("median = 18:05", w["median_min"] == 18 * 60 + 5, str(w))

    # next_probe_at 四态
    win = (16 * 60 + 55, 19 * 60 + 58)
    s.check("窗口前 30min 预探",
            next_probe_at(datetime(2026, 12, 30, 16, 20), win)
            == datetime(2026, 12, 30, 16, 25))
    s.check("窗口内 120s",
            next_probe_at(datetime(2026, 12, 30, 18, 0), win)
            == datetime(2026, 12, 30, 18, 2))
    s.check("窗口内 miss 退避上限 600s",
            next_probe_at(datetime(2026, 12, 30, 19, 30), win, misses=5)
            == datetime(2026, 12, 30, 19, 40))
    s.check("窗口内 1 次 miss 退避 180s",
            next_probe_at(datetime(2026, 12, 30, 18, 0), win, misses=1)
            == datetime(2026, 12, 30, 18, 3))
    s.check("窗口后整点兜底",
            next_probe_at(datetime(2026, 12, 30, 20, 5), win)
            == datetime(2026, 12, 30, 20, 10))
    s.check("无窗口回退 next_fire",
            next_probe_at(datetime(2026, 12, 30, 15, 0), None)
            == datetime(2026, 12, 30, 16, 10))

    # record/load 往返 + prune
    with TemporaryDirectory() as td:
        p = str(Path(td) / "obs.jsonl")
        ro.record_probe("x", "2026-12-30", "2026-12-30", path=p)
        ro.record_run("x", True, "产物 2026-12-30", path=p)
        loaded = ro.load_obs(p)
        s.check("record/load 往返", len(loaded) == 2
                and loaded[0]["kind"] == "probe" and loaded[1]["kind"] == "run",
                str(loaded))
        ro.prune_obs(max_lines=1, path=p)
        s.check("prune 只留最近 1 条", len(ro.load_obs(p)) == 1)

    # 历史运行日志冷启动：只认 advanced=true 且有 probe_before 的构建；
    # 到达时刻 = started + duration_s；样本不足 5 天不给窗口
    with TemporaryDirectory() as td:
        runs = Path(td) / "runs"
        runs.mkdir()
        rows = []
        for i in range(1, 7):          # 6 天，均 16:10 开始，60s 完成
            rows.append({"step": "h", "ok": True, "advanced": True,
                         "probe_before": "2026-12-01", "probe_after": "2026-12-02",
                         "started": f"2026-12-{10 + i:02d}T16:10:00",
                         "duration_s": 60.0})
        rows.append({"step": "h", "ok": True, "advanced": False,
                     "probe_before": "2026-12-02", "probe_after": "2026-12-02",
                     "started": "2026-12-17T16:10:00", "duration_s": 60.0})
        rows.append({"step": "h", "ok": True, "advanced": True,
                     "probe_before": None, "probe_after": "2026-12-18",
                     "started": "2026-12-18T16:10:00", "duration_s": 60.0})
        (runs / "20261210-161000.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        # 非 :10 批次（手动启动/重启补数）不参与冷启动学习
        (runs / "20261230-192305-000.jsonl").write_text(
            json.dumps({"step": "h", "ok": True, "advanced": True,
                        "probe_before": "2026-12-02", "probe_after": "2026-12-03",
                        "started": "2026-12-30T19:30:00",
                        "duration_s": 0.0}) + "\n", encoding="utf-8")
        hits = ro.run_history_hits(runs)
        s.check("历史 advanced 才计到达（首次构建/未前进不计）",
                len(hits.get("h", [])) == 6
                and hits["h"][0] == datetime(2026, 12, 11, 16, 11),
                str(hits.get("h")))
        s.check("非整点档批次不参与冷启动学习",
                len(ro.run_history_hits(runs, only_scheduled=False).get("h", [])) == 7)
        w = ro.learn_windows([], use_runs=True, runs_dir=runs).get("h")
        s.check("历史冷启动给窗口（16:11 → 15:56–16:26）",
                w is not None and w["start_min"] == 16 * 60 - 4
                and w["end_min"] == 16 * 60 + 26, str(w))

        # 聚类：主簇 16:10–16:30（4 天，含最近 3 天）+ 早期跨零点 00:20（2 天）+ 23:50（1 天）
        # → 窗口取主簇 15:55–16:45，偶发跨零点样本不把窗口拉成全天
        rows2 = []
        for i, t in enumerate(["00:20", "00:20", "23:50", "16:10",
                               "16:20", "16:20", "16:30"]):
            rows2.append({"step": "k", "ok": True, "advanced": True,
                          "probe_before": "2026-12-01", "probe_after": "2026-12-02",
                          "started": f"2026-12-{10 + i:02d}T{t}:00",
                          "duration_s": 0.0})
        (runs / "20261220-161000-000.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows2) + "\n", encoding="utf-8")
        w2 = ro.learn_windows([], use_runs=True, runs_dir=runs).get("k")
        s.check("跨零点不拉成全天窗（取主簇 15:55–16:45）",
                w2 is not None and w2["start_min"] == 15 * 60 + 55
                and w2["end_min"] == 16 * 60 + 45 and w2["samples"] == 4
                and w2["drift"] is False, str(w2))
        # 探针观察与历史按天去重（历史优先）
        obs_mix = [_probe("h", "2026-12-16T09:00:00", "2026-12-01"),
                   _probe("h", "2026-12-16T19:43:00", "2026-12-02")]
        w3 = ro.learn_windows(obs_mix, use_runs=True, runs_dir=runs).get("h")
        s.check("按天去重后样本不重复累加（仍 6 天）", w3 is not None
                and w3["n_days"] == 6, str(w3))

        # 发布时间永久漂移：前 17 天 16:10 到达，最近 3 天改到 19:00 →
        # 主簇窗口 15:56–16:26 之外，最近 3 天 ≥2 天在外 → 窗口切到近期 18:45–19:15
        rows3 = []
        for i in range(20):
            t = "19:00" if i >= 17 else "16:10"
            rows3.append({"step": "drift", "ok": True, "advanced": True,
                          "probe_before": "2026-12-01", "probe_after": "2026-12-02",
                          "started": f"2026-11-{i + 1:02d}T{t}:00", "duration_s": 0.0})
        (runs / "20261101-161000-000.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows3) + "\n", encoding="utf-8")
        wd = ro.learn_windows([], use_runs=True, runs_dir=runs).get("drift")
        s.check("漂移检测：窗口切到近 3 天样本（18:45–19:15）",
                wd is not None and wd["drift"] is True
                and wd["start_min"] == 18 * 60 + 45 and wd["end_min"] == 19 * 60 + 15
                and wd["base_start_min"] == 15 * 60 + 55
                and wd["base_end_min"] == 16 * 60 + 25, str(wd))
        s.check("漂移窗口仍保留总样本天数与主簇窗口记录",
                wd is not None and wd["n_days"] == 20 and wd["samples"] == 3)
        # 偶发 1 天晚到不算漂移（最近 3 天：11-18 19:00 在外，11-19/20 16:10 在内）
        from tempfile import TemporaryDirectory as _TD
        with _TD() as td2:
            runs2 = Path(td2)
            rows4 = [dict(r) for r in rows3]
            rows4[-1]["started"] = "2026-11-20T16:10:00"
            rows4[-2]["started"] = "2026-11-19T16:10:00"
            (runs2 / "20261101-161000-000.jsonl").write_text(
                "\n".join(json.dumps(r) for r in rows4) + "\n", encoding="utf-8")
            wn = ro.learn_windows([], use_runs=True, runs_dir=runs2).get("drift")
        s.check("偶发晚到（最近 3 天仅 1 天在外）不触发漂移",
                wn is not None and wn["drift"] is False
                and wn["start_min"] == 15 * 60 + 55
                and wn["end_min"] == 16 * 60 + 25, str(wn))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
