# -*- coding: utf-8 -*-
"""DAG 计划器：逐步骤判断是否要跑。

纯函数式入参（步骤/状态/基准日/探针函数），不读写全局；`start_site` 负责注入。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Callable


@dataclass
class PlanContext:
    steps: tuple
    data_dir: str
    state: dict
    today: str
    base: str
    expected_date: Callable[[int], str]
    audit_hard_gaps: Callable
    max_attempts: int = 2
    obs_sink: Callable | None = None   # (step, own, exp) -> None，记录探针观察


def build_plan(ctx: PlanContext, force_all=False, only=(),
               ignore_attempts=False) -> tuple[list, list, str]:
    rows, plan, ran = [], [], set()
    for s in ctx.steps:
        if only and s["group"] not in only and s["key"] not in only:
            continue
        exp = ctx.expected_date(int(s.get("lag", 0)))
        own = s["probe"]()
        if ctx.obs_sink is not None:
            ctx.obs_sink(s, own, exp)
        rec = ctx.state.get(s["key"]) if isinstance(ctx.state.get(s["key"]), dict) else {}
        if rec.get("date") != ctx.today:
            rec = {}

        stale = own is None or own < exp
        n_hard = ctx.audit_hard_gaps(s)
        if n_hard:
            stale = True
        upstream = [k for k in s.get("depends", ()) if k in ran]
        reasons = []
        if own is None:
            reasons.append("无产物")
        elif stale:
            reasons.append(f"止于 {own}")
        if n_hard:
            reasons.append(f"审计硬缺口 {n_hard} 个")
        if upstream:
            reasons.append("上游已更新")

        run = force_all or stale or bool(upstream)
        note = ""
        if run and not force_all:
            attempts = int(rec.get("attempts", 0))
            if attempts >= ctx.max_attempts and not rec.get("ok", True) and not ignore_attempts:
                run = False
                note = f"今日已试 {attempts} 次未成功，跳过（--force 可重试）"

        # 仅因「上游已更新」被带入本轮（自身探针已到位、无审计硬缺口）：重跑目的
        # 是配合上游重算，自身探针日期不可能前进，runner 据此豁免 require_advance
        # 判据。Step 对象跨轮共享，每次构建都重写该标记，避免残留旧值。
        s["upstream_only"] = bool(upstream) and not stale

        if run:
            plan.append(s)
            ran.add(s["key"])
        rows.append(dict(key=s["key"], label=s["label"], own=own, exp=exp,
                         run=run, why="、".join(reasons) or "已最新", note=note))
    return plan, rows, ctx.base


def audit_hard_gaps(s, data_dir) -> int:
    name = s.get("audit")
    if not name:
        return 0
    try:
        with open(os.path.join(data_dir, name), encoding="utf-8") as f:
            return len(json.load(f).get("hard_gaps") or [])
    except Exception:
        return 0


def print_plan(rows, base, plan, terse=False) -> None:
    """terse=True 供每小时定时档使用：只列落后步骤，已到位的行数不刷屏。"""
    print(f"[检查] 基准交易日 {base}（最近已收盘交易日）；逐步骤核对产物日期", flush=True)
    show = [r for r in rows if r["run"]] if terse else rows
    width = max((len(r["label"]) for r in show), default=10)
    for r in show:
        flag = "更新" if r["run"] else "最新"
        detail = r["why"] if not r["run"] else (r["why"] or "已最新")
        if r["note"]:
            detail += f"；{r['note']}"
        print(f"   [{flag}] {r['label']:<{width}}  产物 {r['own'] or '—':<10} "
              f"应到 {r['exp']}  {detail}", flush=True)
    print(f"[计划] 需更新 {len(plan)} 步，跳过 {len(rows) - len(plan)} 步", flush=True)
