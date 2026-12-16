# -*- coding: utf-8 -*-
"""研究校验的周频刷新：verifiability 每周一次；odds/IC 只在 spec 或数据变更时重跑。

纪律（docs/RESEARCH_ENGINE_DESIGN.md §15）：
* 零网络、只读 data/；不改生产产物、不翻 catalog；
* 只在「本周未刷新」时运行；同日重跑由 state 去重；
* 赔率/IC 是否重跑由 ``spec_sha1`` / ``data_sha1`` 与上次产物对比决定，不按日历硬跑；
* 每次重跑由 runner 自己追加 trial_log；刷新后只重新发布 research_cards。

用法：
    python -m workbench.research.refresh            # 本周到期才跑
    python -m workbench.research.refresh --force    # 强制重跑
    python -m workbench.research.refresh --dry-run  # 只看计划
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research import cards as C
from workbench.research import experiment as X
from workbench.research import universe
from workbench.research import verifiability as VF
from workbench.research.panel import Panel

STATE_NAME = "refresh_state.json"
SPECS = (
    # (name, spec path, audit artifact, runner)
    ("odds_2026Q4", "specs/odds_2026Q4.json", "odds_audit.json", "odds"),
    ("ic_2026Q4", "specs/ic_2026Q4.json", "ic_audit.json", "alt"),
    ("event_2026Q4", "specs/event_2026Q4.json", "event_audit.json", "alt"),
)


def week_key(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def due(last_week: str | None, now: date) -> bool:
    return last_week != week_key(now)


def _state_path(data_dir=DATA) -> Path:
    return Path(data_dir) / "research" / STATE_NAME


def load_state(data_dir=DATA) -> dict:
    p = _state_path(data_dir)
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def save_state(state: dict, data_dir=DATA) -> None:
    p = _state_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    core.atomic_write_text(p, json.dumps(state, ensure_ascii=False, allow_nan=False, indent=1))


def _audit_meta(name: str, data_dir=DATA) -> dict:
    p = Path(data_dir) / name
    if not p.exists():
        return {}
    return (json.loads(p.read_text(encoding="utf-8")).get("meta") or {})


def needs_rerun(spec: X.ExperimentSpec, audit_meta: dict, data_sha1: str | None) -> bool:
    """spec 或数据变过才重跑；没有旧产物也重跑。"""
    if not audit_meta:
        return True
    if audit_meta.get("spec_sha1") != spec.sha1():
        return True
    if data_sha1 is not None and audit_meta.get("data_sha1") != data_sha1:
        return True
    return False


def _data_sha1(spec: X.ExperimentSpec) -> str | None:
    """与 runner 同口径：对齐基准日历后的 Panel.hash()。"""
    panel = Panel.load(spec.series, as_of=spec.as_of)
    if panel.missing:
        return None
    hs = universe.load_benchmark(spec.benchmark, as_of=spec.as_of)
    if hs.empty:
        return None
    return panel.align(pd.DatetimeIndex(hs.index)).hash()


def plan(now: date | None = None, data_dir=DATA, force: bool = False) -> dict:
    now = now or date.today()
    state = load_state(data_dir)
    weekly = force or due(state.get("last_week"), now)
    items = []
    if weekly:
        items.append({"task": "verifiability", "reason": "weekly"})
        items.append({"task": "trajectory", "reason": "weekly"})
        for name, spec_path, audit, kind in SPECS:
            sp = Path(spec_path)
            if not sp.exists():
                continue
            spec = X.ExperimentSpec.from_json(sp)
            meta = _audit_meta(audit, data_dir)
            sha = None if not meta else _data_sha1(spec)
            if meta and sha is None:
                items.append({"task": name, "kind": kind, "reason": "缺失数据，跳过"})
                continue
            if force or needs_rerun(spec, meta, sha):
                items.append({"task": name, "kind": kind,
                              "reason": "首跑" if not meta else "spec/数据变更"})
    return {"week": week_key(now), "due": weekly, "items": items,
            "state": state}


def run(now: date | None = None, data_dir=DATA, force: bool = False, dry_run: bool = False) -> dict:
    p = plan(now, data_dir, force)
    if dry_run or not p["due"]:
        return {**p, "ran": False}
    now = now or date.today()
    done = []
    for item in p["items"]:
        if item.get("reason") == "缺失数据，跳过":
            continue
        if item["task"] == "verifiability":
            payload = VF.build_map(as_of=now)
            VF.write(payload)
            done.append({"task": "verifiability", "n": payload["meta"]["n_series"]})
            continue
        if item["task"] == "trajectory":
            from workbench.research import trajectory as TRAJ
            try:
                traj = TRAJ.run(now=now, data_dir=data_dir)
                done.append({"task": "trajectory", "week": traj["week"],
                             "written": traj["written"],
                             **({"reason": traj["reason"]} if traj.get("reason") else {})})
            except (Exception, SystemExit) as e:
                # 派生链降级（同 run_if_due W1 语义）：轨迹失败不拖垮周频刷新其余项。
                done.append({"task": "trajectory", "written": False,
                             "error": f"{type(e).__name__}: {e}"})
            continue
        sp = next(p for name, p, _a, _k in SPECS if name == item["task"])
        spec = X.ExperimentSpec.from_json(sp)
        if item["kind"] == "odds":
            from workbench.research import runner as OD
            OD.run(spec)
        else:
            from workbench.research import runner_alt as ALT
            ALT.run(spec)
        done.append({"task": item["task"], "kind": item["kind"]})
    C.publish(data_dir)
    state = {"last_week": p["week"], "last_run": datetime.now().isoformat(timespec="seconds"),
             "done": done}
    save_state(state, data_dir)
    return {**p, "ran": True, "done": done}


def run_if_due(now: date | None = None, data_dir=DATA) -> dict:
    """构建链调用：非到期周立即返回；数据缺失/失败返回 error，不阻塞日报。"""
    try:
        if not (Path(data_dir) / "mood_data.json").exists():
            return {"ran": False, "reason": "无本地 data"}
        return run(now, data_dir)
    except (Exception, SystemExit) as e:
        # W1：runner 对未锁定/改 hash 的 spec 用 SystemExit 拒绝；周频刷新是派生链，
        # 必须把拒绝降级为 error 返回，不能拖垮日报/复盘。错误写回调用方。
        return {"ran": False, "error": f"{type(e).__name__}: {e}"}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="研究校验周频刷新")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--data-dir", default=str(DATA))
    ap.add_argument("--now", default="", help="覆盖当前日期（测试用）")
    args = ap.parse_args(argv)
    now = date.fromisoformat(args.now) if args.now else None
    out = run(now, args.data_dir, force=args.force, dry_run=args.dry_run)
    print(f"week={out['week']} due={out['due']} ran={out.get('ran')}")
    for it in out["items"]:
        print(f"  - {it['task']}: {it['reason']}")
    if out.get("done"):
        print(f"done={out['done']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
