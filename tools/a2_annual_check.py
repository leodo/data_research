#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""A2 年度轨迹核查（specs/directional_oos_v1.json → extra.oos_schedule）。

规格明文要求两件本仓库此前**没有实现**的事：
  * ``annual_trajectory``：每年报滚动 3 年窗 edge 轨迹（B2 方法）；
  * ``stop_rule``：PRIMARY/SECONDARY 格连续 2 个年度轨迹翻转且 n>=100
    → 降级 monitoring 并登记 negative backlog。

本工具只读已落盘产物（mood_data.json 生产口径 + research_cards 条件格块 +
specs），零网络、零新序列、不写任何数值（修数只准工具链）。它**不做正式复考**：
正式确认按 directional_oos_v1 日程（首次复考 ≥24 个月新 OOS，最早 2028-12-31），
本工具只报年度语境与降级预警，判定权在人。

口径与 web 复盘页「条件格轨迹」章一致：滚动 3 年窗 / 6 月步长 / MIN_N=20 /
TAIL_Q=0.20；差别是这里按**自然年**汇总（同年内各窗 edge 的中位数与符号），
并据此判 stop_rule 的「连续 2 个年度翻转」。

用法：
  python tools/a2_annual_check.py                 # 只读报告（stdout）
  python tools/a2_annual_check.py --json          # 机器可读（供定时任务归档）
  python tools/a2_annual_check.py --as-of 2026-12-31
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from workbench.paths import DATA, ROOT  # noqa: E402
from workbench.review.sections import trajectory as T  # noqa: E402

FIRST_EVAL = "2028-12-31"
MIN_N_ANNUAL = 100   # stop_rule 的 n>=100 门槛（规格原文）
# 「轨迹翻转」读作近期趋势：只看最近 N 个年度。规格未给窗口，此为本文档化选择
# （3 年 = 覆盖当期语境），改动需同步 docs/RESEARCH_ENGINE_DESIGN.md R22。
STOP_LOOKBACK_YEARS = 3


def _load(name: str):
    p = DATA / name
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def annual_from_windows(windows: list[dict]) -> list[dict]:
    """把滚动窗按自然年汇总：同年各窗 edge 的中位数 + 符号 + 最大 n。

    符号口径与 B2 一致：edge_pp 的正负即该年该格的条件方向表现；
    n < MIN_N 的窗记样本不足，不参与该年符号判定。
    """
    by_year: dict[int, list[dict]] = {}
    for w in windows or []:
        if w.get("edge_pp") is None:
            continue
        y = int(str(w.get("start"))[:4])
        by_year.setdefault(y, []).append(w)
    out = []
    for y in sorted(by_year):
        ws = by_year[y]
        edges = [float(w["edge_pp"]) for w in ws]
        med = float(pd.Series(edges).median())
        out.append({"year": y, "n_windows": len(ws),
                    "edge_median_pp": round(med, 2),
                    "edge_min_pp": round(min(edges), 2),
                    "edge_max_pp": round(max(edges), 2),
                    "max_n": max(int(w.get("n") or 0) for w in ws),
                    "sign": (1 if med > 0 else (-1 if med < 0 else 0))})
    return out


def stop_rule_flag(annual: list[dict], direction: int,
                   min_n: int = MIN_N_ANNUAL,
                   lookback: int = STOP_LOOKBACK_YEARS) -> dict:
    """规格 stop_rule：连续 2 个年度轨迹翻转（与预登记 direction 反号）且 n>=100。

    「轨迹翻转」读作**近期趋势**而非历史任意时刻：只看最近 ``lookback`` 个年度
    （默认 3，覆盖 2024/2025/2026 这类当期语境）。否则 2015–2019 早期状态定义
    尚不稳时的一对反号年会把每一格都判成「触发」，失去预警意义。

    返回 {"triggered": bool, "years": [...], "reason": str, "window": [...]}；
    years 只记**当前这一段**连续反号的年份，不跨段累积。样本门槛不满足时明确
    记 insufficient（不是「没翻转」）。
    """
    by_year = {a["year"]: a for a in annual or []}
    window = sorted(by_year)[-lookback:]
    flips, insufficient = [], []
    for y in window:
        a = by_year[y]
        if a["max_n"] < min_n:
            insufficient.append(y)
            continue
        flips.append({"year": y,
                      "against": a["sign"] != 0 and a["sign"] != direction})
    run: list[int] = []
    for f in flips:
        if f["against"]:
            run.append(f["year"])
            if len(run) >= 2:
                return {"triggered": True, "years": list(run), "window": window,
                        "reason": f"近 {lookback} 个年度内连续 {len(run)} 年"
                                  f"（{run[0]}–{run[-1]}）与预登记方向反号"
                                  f"且 n>={min_n}"}
        else:
            run = []
    longest, tmp = 0, 0
    for f in flips:
        tmp = tmp + 1 if f["against"] else 0
        longest = max(longest, tmp)
    return {"triggered": False, "years": [], "window": window,
            "reason": ((f"未触发：近 {lookback} 个年度 {window} 内无连续 2 个反号"
                        if window else "未触发：无可用年度")
                       + (f"；其中 {len(insufficient)} 个年度 n<{min_n} 不计入"
                          if insufficient else
                          (f"；最长反号连击 {longest} 年（<2）" if flips else "")))}


def _months_to(target: str, today: date) -> int:
    y, m, d = (int(x) for x in target.split("-"))
    return (y - today.year) * 12 + (m - today.month) + (1 if today.day > d else 0)


def build(as_of: str | None = None) -> dict:
    m = _load("mood_data.json")
    rc = _load("research_cards.json")
    spec_p = ROOT / "specs" / "directional_oos_v1.json"
    spec = json.loads(spec_p.read_text(encoding="utf-8")) if spec_p.exists() else {}
    sched = (spec.get("extra") or {}).get("oos_schedule") or {}
    today = date.today()
    out: dict = {
        "as_of": as_of or (m or {}).get("as_of"),
        "today": today.isoformat(),
        "spec": spec.get("name") or "directional_oos_v1",
        "locked": str(spec.get("preregistered_at") or "")[:10] or None,
        "first_formal_evaluation": sched.get("first_formal_evaluation"),
        "months_to_first_evaluation": _months_to(FIRST_EVAL, today),
        "cells": [],
        "notes": [],
    }
    if not isinstance(m, dict) or not m.get("hs300_close"):
        out["notes"].append("mood_data.json 缺失或无 hs300_close：年度轨迹无法重算。")
        return out
    protocol = ((rc or {}).get("meta") or {}).get("conditional") or {}
    tiers_locked = {v.get("key"): v.get("a2_tier")
                    for v in (protocol.get("tiers") or {}).items()} if isinstance(
                        protocol.get("tiers"), dict) else {}
    for t in T.TARGETS:
        coll = (m.get(t["group"]) or {}).get(t["key"]) or {}
        cell = {"key": t["key"], "name": coll.get("name") or t["key"],
                "state": t["state"], "horizon": t["horizon"],
                "direction": t["direction"],
                "a2_tier_locked": t["a2_tier"],
                "a2_tier_reported": tiers_locked.get(t["key"]) or t["a2_tier"],
                "annual": [], "stop_rule": None, "available": True}
        if coll.get("name") != (coll.get("name") or t["key"]) and not coll:
            cell["available"] = False
            cell["reason"] = "宿主集合缺失（mood_data 分组里没有该卡）"
            out["cells"].append(cell)
            continue
        # 复用复盘页同一套计算：直接跑 trajectory.build 的窗口逻辑。
        class _Ctx:
            def __init__(self, mm, ao):
                self._m, self.as_of = mm, pd.Timestamp(ao) if ao else None

            def payload(self, name):
                return self._m if name == "mood_data" else (rc or {})

        ao = as_of or str(pd.Timestamp(sorted(
            x[0] for x in (m.get("hs300_close") or []) if x[0])[-1]).date())
        try:
            sec = T.build(_Ctx(m, ao))
        except Exception as exc:  # noqa: BLE001 - 降级要显式记录
            cell["available"] = False
            cell["reason"] = f"{type(exc).__name__}: {exc}"
            out["cells"].append(cell)
            continue
        hit = next((c for c in (sec.get("cells") or [])
                    if c.get("key") == t["key"] and c.get("available")), None)
        if hit is None:
            cell["available"] = False
            cell["reason"] = "轨迹章该格不可用（状态或分位序列不全）"
            out["cells"].append(cell)
            continue
        annual = annual_from_windows(hit.get("windows") or [])
        cell["annual"] = annual
        cell["n_windows"] = len(hit.get("windows") or [])
        if annual:
            cell["stop_rule"] = stop_rule_flag(annual, t["direction"])
        else:
            cell["stop_rule"] = {"triggered": False, "years": [],
                                 "reason": "无可用年度（全部窗 n<%d）" % T.MIN_N}
        out["cells"].append(cell)
    return out


def _print_report(o: dict) -> None:
    print(f"[a2-annual] spec={o['spec']} locked={o['locked']} as_of={o['as_of']}")
    fe = o.get("first_formal_evaluation") or "(规格未给)"
    print(f"[a2-annual] 首次正式复考：{fe}")
    print(f"[a2-annual] 距 {FIRST_EVAL} 还有约 {o['months_to_first_evaluation']} 个月")
    for n in o.get("notes") or []:
        print(f"[a2-annual] 注：{n}")
    for c in o["cells"]:
        tier = c.get("a2_tier_reported") or "?"
        head = (f"  {c['key']:<22} tier={tier:<10} h{c['horizon']} "
                f"dir={c['direction']:+d} state={c['state']}")
        if not c.get("available"):
            print(head + f"  -> 不可用：{c.get('reason')}")
            continue
        print(head)
        for a in c.get("annual") or []:
            print(f"      {a['year']}  edge中位 {a['edge_median_pp']:+7.2f}pp "
                  f"[{a['edge_min_pp']:+.2f}, {a['edge_max_pp']:+.2f}] "
                  f"窗数={a['n_windows']} max_n={a['max_n']}")
        sr = c.get("stop_rule") or {}
        mark = "触发" if sr.get("triggered") else "未触发"
        print(f"      stop_rule {mark}：{sr.get('reason')}")
    print("[a2-annual] 轨迹是语境不是复考；判定权在人。未验证 ≠ 反向。")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", default=None)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    o = build(a.as_of)
    if a.json:
        print(json.dumps(o, ensure_ascii=False, indent=1, sort_keys=True))
    else:
        _print_report(o)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
