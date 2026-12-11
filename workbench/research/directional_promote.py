# -*- coding: utf-8 -*-
"""W9/D5：directional_v1 promotion 基础设施——D2 条件扫描 → 标准 audit + 全局 q。

设计见 docs/design/RESEARCH_DIRECTIONAL_V2.md §D5。directional_v1 family（独立于
efficacy_v1，W8b）需要成员 audit 才能算族全局 BH q。本模块把 D2 条件扫描
（``data/research/directional/conditional.json``，状态 × 因子 × horizon）转成标准
audit 格式（``data/directional_v1_audit.json``），再 ``FAM.build`` 生成
``data/research/family/directional_v1.json``（global_q）。

诚实口径：audit ``mode=exploratory``（D2 是样本内条件扫描，非 OOS 确认）；
p_shift 多为 0.0（强信号循环平移 p）→ global_q_min=0.0 反映样本内显著，
D4 OOS deflated≈0.503 另行记录。promotion 门槛不放宽；0 verified 可接受。

运行：
    python -m workbench.research.directional_promote          # 写 audit + family q
    python -m workbench.research.directional_promote --check  # 只校验一致性
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from workbench import core
from workbench.paths import DATA, ROOT
from workbench.research import family as FAM
from workbench.research.experiment import ExperimentSpec

FAMILY = "directional_v1"
AUDIT_NAME = "directional_v1_audit"
COND_JSON = ("research", "directional", "conditional.json")
SPEC_PATH = ROOT / "specs" / "directional_v1.json"


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _load_cond(data_dir: Path) -> dict:
    p = data_dir.joinpath(*COND_JSON)
    if not p.exists():
        raise FileNotFoundError(
            f"D2 条件扫描产物缺失：{p}；先跑 python -m workbench.research.conditional_run")
    return json.loads(p.read_text(encoding="utf-8"))


def build_audit(*, data_dir: Path = DATA) -> tuple[dict, Path]:
    """D2 条件扫描 → 标准 audit（meta + results[].p/q），写 ``data/<AUDIT_NAME>.json``。"""
    cond = _load_cond(data_dir)
    rows = cond.get("rows", [])
    results = []
    for r in rows:
        results.append({
            "key": r.get("key"), "h": r.get("horizon"), "kind": "odds",
            "p": r.get("p_shift"), "q": r.get("q_cond"),
            "status": r.get("verdict"), "state": r.get("state"),
            "edge_pp": r.get("edge_pp"), "p_up": r.get("p_up"),
            "n_signal": r.get("n_signal"),
        })
    spec = ExperimentSpec.from_json(SPEC_PATH)
    n_tested = sum(1 for r in rows if r.get("p_shift") is not None)
    meta = {
        "experiment": FAMILY,
        "spec_sha1": spec.sha1(),
        "as_of": cond.get("as_of"),
        "generated_at": _now(),
        "n_cells": len(rows),
        "n_tested": n_tested,
        "mode": "exploratory",
        "kind": "odds",
        "endpoint": "P(up | 状态内有利尾档) vs 状态内基准；p_shift=循环平移抗自相关",
        "note": ("D5：D2 条件扫描（状态×因子×horizon）转标准 audit 供族全局 BH；"
                 "样本内/exploratory，非 OOS 确认；promotion 门槛不放宽，0 verified 可接受。"),
    }
    audit = {"schema_version": 1, "meta": meta, "results": results}
    path = data_dir / f"{AUDIT_NAME}.json"
    core.atomic_write_text(
        path, json.dumps(audit, ensure_ascii=False, indent=1, allow_nan=False) + "\n")
    return audit, path


def promote(*, data_dir: Path = DATA, write: bool = True) -> dict:
    """写 audit + 计算 directional_v1 族全局 q（FAM.build）。"""
    audit, path = build_audit(data_dir=data_dir)
    report = FAM.build(FAMILY, data_dir=data_dir, write=write)
    return {"audit_path": str(path), "n_cells": audit["meta"]["n_cells"],
            "n_tested": audit["meta"]["n_tested"], "family": report}


def main() -> int:
    ap = argparse.ArgumentParser(description="D5 directional_v1 audit + 全局 q")
    ap.add_argument("--check", action="store_true",
                    help="只校验 family 报告与 audit 一致（不重写 audit）")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.check:
        out = FAM.check(FAMILY, data_dir=DATA)
        print(f"CHECK {'OK' if out['ok'] else 'FAIL'} family={FAMILY} "
              f"n_tests={out['fresh']['n_tests']} q_min={out['fresh']['q_min']}")
        for e in out["errors"]:
            print(f"  FAIL {e}")
        return 0 if out["ok"] else 2
    if a.dry_run:
        audit, path = build_audit(data_dir=DATA)
        # 不写 family 报告，只报 n。
        m = audit["meta"]
        print(f"[dry-run] audit -> {path} n_cells={m['n_cells']} "
              f"n_tested={m['n_tested']} mode={m['mode']}")
        return 0
    out = promote(data_dir=DATA)
    rep = out["family"]
    print(f"[directional_promote] audit={out['audit_path']} "
          f"n_cells={out['n_cells']} n_tested={out['n_tested']}")
    print(f"[directional_promote] family={rep['family']} n_tests={rep['n_tests']} "
          f"q_min={rep['q_min']} path={rep.get('_path')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
