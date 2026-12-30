# -*- coding: utf-8 -*-
"""时窗文件：读 refresh_obs.jsonl 学习每步数据到达时窗，写
data/refresh_windows.js + .json（零网络）。调度每轮收尾顺手重算，
更新说明页据此展示「已学习时窗」表。
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def build() -> dict:
    from workbench.entry import refresh_obs as _ro

    obs = _ro.load_obs()
    windows = _ro.learn_windows(obs, use_runs=True)
    try:
        from workbench.entry.start_site import STEPS
        labels = {s["key"]: s["label"] for s in STEPS}
    except Exception:
        labels = {}
    steps_out = []
    for key in sorted(windows):
        w = windows[key]
        steps_out.append({
            "key": key,
            "label": labels.get(key, key),
            "window": f"{_hhmm(w['start_min'])}–{_hhmm(w['end_min'])}",
            "samples": w["samples"],
            "n_days": w["n_days"],
            "drift": bool(w.get("drift")),
            "median": _hhmm(w["median_min"]),
            "p10": _hhmm(w["p10_min"]),
            "p90": _hhmm(w["p90_min"]),
            "last_hit": w["last_hit"],
        })
    payload = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "steps": steps_out}
    os.makedirs(DATA, exist_ok=True)
    (DATA / "refresh_windows.js").write_text(
        "window.REFRESH_WINDOWS=" + json.dumps(payload, ensure_ascii=False) + ";\n",
        encoding="utf-8")
    (DATA / "refresh_windows.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[refresh_windows] {len(steps_out)} 步有样本时窗（obs {len(obs)} 行）",
          flush=True)
    return payload


def main():
    build()


if __name__ == "__main__":
    main()
