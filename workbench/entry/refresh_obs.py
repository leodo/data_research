# -*- coding: utf-8 -*-
"""刷新观察日志：记录每次探针读到的产物日期，学习每步「数据实际到达」的时窗。

设计：
- 追加一行 JSONL（data/refresh_obs.jsonl）：kind=probe 记录探针读到的 own/exp
  与来源 src（schedule 定时 / startup 启动）；kind=run 记录一次构建完成。
- first_hits：同一步的 own 相比上一条探针前进（own > prev own）即视为「数据
  实际到达」时刻——比「第一次 hit」更干净，不受 exp 在 15:30 前后切换的影响。
- learn_windows：每步取最近 20 个到达时刻，窗口 = [p10 - 15min, p90 + 15min]；
  样本 < MIN_SAMPLES 时不给窗口，调度回退固定整点档。只用 schedule 探针学习，
  避免「用户几点双击启动」污染时窗。

调度据此在窗口内 2–10 分钟一探、窗口外整点兜底，数据一到就能第一时间补上。
首批时窗可由 data/_runs/*.jsonl 历史 advanced=true 构建直接冷启动（按天去重，
到达时刻 = started + duration_s），不必等新样本攒满 5 天；之后随新观察滚动更新。
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

OBS_FILE = Path(__file__).resolve().parents[2] / "data" / "refresh_obs.jsonl"
MIN_SAMPLES = 5
MAX_SAMPLES = 20
BUFFER_MIN = 15
CLUSTER_GAP_MIN = 90   # 到达时刻相邻间隔 > 90 分钟即视为不同发布时段，分簇取主簇
DRIFT_RECENT = 3       # 最近 3 天里 ≥2 天落在主簇窗口外 → 视为发布时间漂移，改用近期时窗
DRIFT_OUTSIDE = 2

RUNS_DIR = Path(__file__).resolve().parents[2] / "data" / "_runs"

_LOCK = threading.Lock()


def _now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _append(row: dict, path=None) -> None:
    target = Path(path) if path else OBS_FILE
    try:
        with _LOCK:
            target.parent.mkdir(parents=True, exist_ok=True)
            with open(target, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def record_probe(step: str, own, exp, src="schedule", path=None) -> None:
    """探针一次：own 为产物日期（ISO 或 None），exp 为应到日期。"""
    _append({"ts": _now_iso(), "step": step, "kind": "probe",
             "exp": exp, "own": own, "src": src}, path)


def record_run(step: str, ok: bool, note="", path=None) -> None:
    _append({"ts": _now_iso(), "step": step, "kind": "run",
             "ok": bool(ok), "note": note or ""}, path)


def load_obs(path=None) -> list:
    target = Path(path) if path else OBS_FILE
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except (ValueError, TypeError):
            continue
    return out


def prune_obs(max_lines=5000, path=None) -> None:
    """启动时截断：只保留最近 max_lines 条，防日志无限增长。"""
    target = Path(path) if path else OBS_FILE
    try:
        lines = target.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    if len(lines) <= max_lines:
        return
    try:
        target.write_text("\n".join(lines[-max_lines:]) + "\n", encoding="utf-8")
    except OSError:
        pass


def _parse_ts(s):
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%S")
    except (ValueError, TypeError, AttributeError):
        return None


def first_hits(obs, step: str, src="schedule") -> list:
    """同一步 own 前进的时刻列表（datetime），按时间升序。"""
    prev_own = None
    hits = []
    for row in sorted(obs, key=lambda r: r.get("ts", "")):
        if row.get("step") != step or row.get("kind") != "probe":
            continue
        if src and row.get("src") != src:
            continue
        own = row.get("own")
        if own and prev_own and own > prev_own:
            ts = _parse_ts(row.get("ts"))
            if ts:
                hits.append(ts)
        if own:
            prev_own = own
    return hits


def _percentile(sorted_vals, pct: float):
    if not sorted_vals:
        return None
    idx = int(round(pct * (len(sorted_vals) - 1)))
    return sorted_vals[max(0, min(idx, len(sorted_vals) - 1))]


def _is_scheduled_batch(name: str) -> bool:
    """批次文件名 YYYYMMDD-HHMMSS 是否为整点档批次（:10 触发；周六 10:10）。"""
    try:
        dt = datetime.strptime(name[:15], "%Y%m%d-%H%M%S")
    except (ValueError, TypeError):
        return False
    if dt.minute != 10:
        return False
    return dt.hour == 0 or dt.hour >= 16 or (dt.hour == 10 and dt.weekday() == 5)


def run_history_hits(runs_dir=None, only_scheduled: bool = True) -> dict:
    """从 data/_runs/*.jsonl 提取历史「数据实际到达」时刻（冷启动样本）。

    只取 advanced=true 且 ok 的构建（probe 日期确实前进）；到达时刻按
    构建完成时刻 = started + duration_s 计。首次构建（probe_before 为空）
    不算到达。only_scheduled=True 时只认文件名批次起点为 :10 的整点档批次，
    排除手动启动/中途重启造成的晚到样本（它们的时间不是源的发布时间规律）。
    返回 {step: [datetime, ...]}。零网络、只读。
    """
    from pathlib import Path as _Path
    d = _Path(runs_dir) if runs_dir else RUNS_DIR
    out = {}
    try:
        files = sorted(d.glob("*.jsonl"))
    except OSError:
        return out
    for fp in files:
        if only_scheduled and not _is_scheduled_batch(fp.name):
            continue
        try:
            lines = fp.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for ln in lines:
            try:
                row = json.loads(ln)
            except (ValueError, TypeError):
                continue
            if not (row.get("advanced") and row.get("ok")):
                continue
            if not row.get("probe_before") or not row.get("step"):
                continue
            try:
                ts = datetime.fromisoformat(str(row.get("started")))
                ts += timedelta(seconds=float(row.get("duration_s") or 0))
            except (ValueError, TypeError):
                continue
            out.setdefault(row["step"], []).append(ts)
    return out


def _pick_cluster(mins):
    """把分钟值按 > CLUSTER_GAP_MIN 的间隔分簇，取样本最多的主簇。"""
    if not mins:
        return []
    clusters = [[mins[0]]]
    for m in mins[1:]:
        if m - clusters[-1][-1] > CLUSTER_GAP_MIN:
            clusters.append([m])
        else:
            clusters[-1].append(m)
    mid = _percentile(mins, 0.50)
    return max(clusters, key=lambda c: (len(c), -abs(_percentile(c, 0.50) - mid)))


def learn_windows(obs, min_samples: int = MIN_SAMPLES,
                  max_samples: int = MAX_SAMPLES, use_runs: bool = False,
                  runs_dir=None) -> dict:
    """每步时窗：key -> {start_min, end_min, samples, p10_min, median_min,
    p90_min, last_hit, cluster}；样本不足的步不出现（调度回退固定档）。

    use_runs=True 时并入 data/_runs 历史 advanced 构建（按天去重，历史优先
    于探针观察），用作首批时窗的冷启动样本；到达时刻按天排序后只取最近
    max_samples 天，再按相邻间隔分簇取主簇，避免跨零点或偶发晚到把窗口拉成全天。
    """
    runs = run_history_hits(runs_dir) if use_runs else {}
    probe_steps = {r.get("step") for r in obs if r.get("kind") == "probe"
                   and r.get("step")}
    steps = sorted(probe_steps | set(runs))
    out = {}
    for step in steps:
        by_day = {}
        for h in runs.get(step, []):
            by_day.setdefault(h.strftime("%Y-%m-%d"), h)
        obs_hits = first_hits(obs, step)
        for h in obs_hits:
            by_day.setdefault(h.strftime("%Y-%m-%d"), h)
        hits = sorted(by_day.values())[-max_samples:]
        if len(hits) < min_samples:
            continue
        mins = sorted(h.hour * 60 + h.minute for h in hits)
        cluster = _pick_cluster(mins)
        base_start = max(0, _percentile(cluster, 0.10) - BUFFER_MIN)
        base_end = min(1439, _percentile(cluster, 0.90) + BUFFER_MIN)
        start, end = base_start, base_end
        used = cluster
        drift = False
        # 发布时间漂移：最近 3 天有 ≥2 天落在主簇窗口外 → 窗口切到最近 3 天样本。
        # 旧样本仍在滚动池里，若只是偶发晚到，随后几天回到窗内会自动恢复。
        recent_days = min(max(DRIFT_RECENT, 1), len(hits))
        recent_hits = hits[-recent_days:]
        recent_mins = [h.hour * 60 + h.minute for h in recent_hits]
        if len(recent_hits) >= DRIFT_RECENT:
            outside = sum(1 for m in recent_mins
                          if m < base_start or m > base_end)
            if outside >= DRIFT_OUTSIDE:
                drift = True
                used = _pick_cluster(sorted(recent_mins))
                start = max(0, used[0] - BUFFER_MIN)
                end = min(1439, used[-1] + BUFFER_MIN)
        out[step] = {
            "start_min": start,
            "end_min": end,
            "samples": len(used),
            "n_days": len(mins),
            "cluster": [used[0], used[-1]],
            "base_start_min": base_start,
            "base_end_min": base_end,
            "drift": drift,
            "p10_min": _percentile(used, 0.10),
            "median_min": _percentile(used, 0.50),
            "p90_min": _percentile(used, 0.90),
            "last_hit": hits[-1].strftime("%Y-%m-%dT%H:%M:%S"),
        }
    return out
