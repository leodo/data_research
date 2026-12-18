# -*- coding: utf-8 -*-
"""V4 预登记阶段（P13/P17）trial_log 记账：append-only、幂等。

P13 与 P17 的产物是 specs/*.json（git 跟踪），初版执行时遗漏了对应的 trial_log 条目；
本模块在 review 阶段补齐，并由 tests.research_lefttail_prereg / tests.research_final_exam_prereg
调用以确保盘上 trial_log 与 specs 对齐。已存在的 id 永不修改（append-only）。

用法：python -m workbench.research.v4_ledger
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from workbench import core
from workbench.paths import DATA

P13_ID = "T_V4_P13-2026-12"
P17_ID = "T_V4_P17-2026-12"


def _load_entries(root: Path) -> dict:
    trial_p = root / "trial_log.json"
    obj = {"note": "append-only；改动口径必须新增条目，不得就地修改历史条目", "entries": []}
    if trial_p.exists():
        try:
            old = json.loads(trial_p.read_text(encoding="utf-8"))
            if isinstance(old, dict) and isinstance(old.get("entries"), list):
                obj["entries"] = old["entries"]
        except (OSError, ValueError) as e:
            print(f"[v4_ledger] trial 历史读取跳过（首跑无文件属正常）: {type(e).__name__}")
            pass
    return {"path": trial_p, "obj": obj}


def _append_once(root: Path, entry: dict) -> bool:
    st = _load_entries(root)
    if any(e.get("id") == entry["id"] for e in st["obj"]["entries"]):
        return False
    st["obj"]["entries"].append(entry)
    core.atomic_write_text(st["path"], json.dumps(st["obj"], ensure_ascii=False, indent=1))
    return True


def record_p13(root=DATA) -> bool:
    root = Path(root)
    spec_p = root.parent / "specs" / "lefttail_promotion_prereg.json"
    spec = json.loads(spec_p.read_text(encoding="utf-8")) if spec_p.exists() else {}
    return _append_once(root, {
        "id": P13_ID,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V4",
        "desc": "P13 左尾候选晋升预登记 v1 锁定：specs/lefttail_promotion_prereg.json（补记 trial_log；初版执行遗漏）",
        "spec": {"file": "specs/lefttail_promotion_prereg.json", "spec_id": spec.get("spec_id"),
                 "final_exam_date": spec.get("final_exam_date"),
                 "power_target": spec.get("power_target")},
        "n_tests": 0,
        "result": "asym=4.90 q=0.2189 未显著；power_target n_state=91/500 met=false 功率不足诚实披露；终考 2028-12-31",
        "decision": "维持 power_insufficient，延长累积至 n_state>=500 后终考复评",
        "failure_mode": "power_insufficient",
        "confounder_detail": "左尾候选 n_state(stress+capitulation)=91 << 目标 500，检验功率不足；非数据混杂/方法伪影证据",
    })


def record_p17(root=DATA) -> bool:
    root = Path(root)
    spec_p = root.parent / "specs" / "final_exam_prereg_2028.json"
    spec = json.loads(spec_p.read_text(encoding="utf-8")) if spec_p.exists() else {}
    return _append_once(root, {
        "id": P17_ID,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "round": "V4",
        "desc": "P17 终考预登记整合锁定 v1：specs/final_exam_prereg_2028.json（补记 trial_log；初版执行遗漏）",
        "spec": {"file": "specs/final_exam_prereg_2028.json", "spec_id": spec.get("spec_id"),
                 "exam_date": spec.get("exam_date"),
                 "families": sorted((spec.get("families") or {}).keys()),
                 "backlog": sorted((spec.get("backlog_revival_conditions") or {}).keys())},
        "n_tests": 0,
        "result": "整合 P11-P16 + backlog N14-N21（8 条）failure_mode 特异化复活条件；三族终考判据与 exam_protocol 锁定",
        "decision": "终考 2028-12-31 按锁定 spec 执行干净确证检验",
        "failure_mode": "not_applicable",
        "confounder_detail": "治理层预登记锁定，非信号失败检验",
    })


def ensure(root=DATA) -> dict:
    return {"p13_appended": record_p13(root), "p17_appended": record_p17(root)}


def main() -> int:
    import json as _json
    print(_json.dumps(ensure(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
