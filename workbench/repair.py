# -*- coding: utf-8 -*-
"""数据修复器：校验 → 隔离 FAIL 产物 → 标脏归属步骤+下游闭包 → 复用 DAG 重采 → 再校验 + 逐日 diff。

核心原则（docs/VERIFY_REPAIR_DESIGN.md）：本工具一行数值都不自己写，
重采全部走 start_site.run_steps → 各 build_* 的同一套采集函数。
隔离不删除：data/_quarantine/<name>.<UTC时间戳>，保留 30 天。

运行：
  python -m workbench.repair --dry-run     # 只打印计划，零写入
  python -m workbench.repair               # 校验(含L3抽样)+隔离+重采+diff
  python -m workbench.repair --deep        # 隔离全部注册源缓存，全量重采（2–3 小时，强保证）
"""
from __future__ import annotations

import argparse
import json
import shutil
from datetime import datetime, timezone

import pandas as pd

from workbench import verify as V
from workbench.core import DATA, log

QUAR = DATA / "_quarantine"
REPAIR_LOG = DATA / "_repair_log.json"
RETAIN_DAYS = 30


def downstream_closure(keys):
    """沿 STEPS.depends 反向传递：上游重采，下游全部重算。"""
    import workbench.entry.start_site as ss
    closure = set(keys)
    while True:
        added = {s["key"] for s in ss.STEPS
                 if s["key"] not in closure
                 and any(k in closure for k in s.get("depends", ()))}
        if not added:
            return closure
        closure |= added


def quarantine(path):
    QUAR.mkdir(exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dst = QUAR / f"{path.name}.{ts}"
    shutil.move(str(path), str(dst))
    return dst


def prune_quarantine():
    if not QUAR.exists():
        return 0
    cutoff = datetime.now(timezone.utc).timestamp() - RETAIN_DAYS * 86400
    n = 0
    for p in QUAR.iterdir():
        if p.stat().st_mtime < cutoff:
            p.unlink()
            n += 1
    return n


def diff_series(old_path, new_path, value_col):
    """隔离件 vs 重采件逐日 diff：新增/变更/不变行数。"""
    def load(p):
        d = pd.read_csv(p)
        dcol = "date" if "date" in d.columns else d.columns[0]
        d[dcol] = pd.to_datetime(d[dcol], errors="coerce")
        col = value_col if value_col in d.columns else d.select_dtypes("number").columns[0]
        return d.set_index(dcol)[col].sort_index()
    try:
        a, b = load(old_path), load(new_path)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {str(e)[:80]}"}
    ov = a.index.intersection(b.index)
    va, vb = pd.to_numeric(a.loc[ov], errors="coerce"), pd.to_numeric(b.loc[ov], errors="coerce")
    changed = int(((va - vb).abs() > 1e-9 * vb.abs().clip(lower=1.0)).sum())
    return {"added": int(len(b.index.difference(a.index))),
            "removed": int(len(a.index.difference(b.index))),
            "changed": changed, "identical": int(len(ov)) - changed}


def run_repair(deep=False, dry_run=False, sample=10, per_stock=20):
    import workbench.entry.start_site as ss
    pruned = prune_quarantine()
    log(f"[repair] 清理过期隔离件 {pruned} 个；模式 {'deep 全量' if deep else ' targeted 定向'}"
        f"{'（dry-run 零写入）' if dry_run else ''}")
    rep = V.run_verify(sample=sample, per_stock=per_stock)

    targets = []          # (registry_entry, reason)
    if deep:
        targets = [(e, "deep 全量重采") for e in V.REGISTRY if (DATA / e["file"]).exists()]
    else:
        for k, rec in rep["entries"].items():
            if rec["verdict"] == "FAIL" and (DATA / V.BY_KEY[k]["file"]).exists():
                targets.append((V.BY_KEY[k], "；".join(rec["reasons"][:2])))
    bad_stocks = []       # (dirname, code)
    for dirname, res in (rep.get("per_stock") or {}).items():
        for b in res["bad"]:
            bad_stocks.append((dirname, b["code"]))

    step_keys = {e["step"] for e, _ in targets if e.get("step")}
    if bad_stocks:
        step_keys |= {"breadth", "crowding"}
    closure = downstream_closure(step_keys)
    plan = [s for s in ss.STEPS if s["key"] in closure]

    log(f"[repair] 隔离目标 {len(targets)} 个产物 + {len(bad_stocks)} 个逐股文件；"
        f"重采步骤 {len(plan)}：{[s['key'] for s in plan]}")
    if dry_run:
        for e, why in targets:
            log(f"  [计划隔离] {e['file']}  ← {why}")
        for dirname, code in bad_stocks:
            log(f"  [计划隔离] {dirname}/{code}.csv")
        log("[repair] dry-run 结束，未写入任何文件")
        return {"dry_run": True, "targets": [e["key"] for e, _ in targets],
                "bad_stocks": bad_stocks, "plan": [s["key"] for s in plan]}

    records = []
    for e, why in targets:
        src = DATA / e["file"]
        dst = quarantine(src)
        records.append({"key": e["key"], "file": e["file"], "reason": why,
                        "quarantine": dst.name, "value_col": e.get("value")})
        log(f"  [隔离] {e['file']} → _quarantine/{dst.name}")
    for dirname, code in bad_stocks:
        src = DATA / dirname / f"{code}.csv"
        if src.exists():
            dst = quarantine(src)
            records.append({"key": f"{dirname}/{code}", "file": str(src.relative_to(DATA)),
                            "reason": "逐股抽样校验 FAIL", "quarantine": dst.name})
            log(f"  [隔离] {dirname}/{code}.csv → _quarantine/{dst.name}")

    ok = ss.run_steps(plan) if plan else True

    rep2 = V.run_verify(keys=[e["key"] for e, _ in targets] or None, sample=sample)
    for r in records:
        e = V.BY_KEY.get(r["key"])
        if not e:
            continue
        new = DATA / e["file"]
        r["rerun_verdict"] = rep2["entries"].get(r["key"], {}).get("verdict", "MISSING")
        r["diff"] = diff_series(QUAR / r["quarantine"], new, e.get("value")) if new.exists() else {"error": "重采后文件缺失"}
        log(f"  [修复结论] {r['key']}: {r['rerun_verdict']}  diff={r['diff']}")
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "deep": deep, "steps_ok": ok, "plan": [s["key"] for s in plan],
           "records": records, "bad_stocks": bad_stocks}
    REPAIR_LOG.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    n_bad = sum(r["rerun_verdict"] == "FAIL" for r in records)
    log(f"[repair] 完成：{len(records)} 个产物，重采后仍 FAIL {n_bad}；日志 {REPAIR_LOG}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="数据修复（设计见 docs/VERIFY_REPAIR_DESIGN.md）")
    ap.add_argument("--deep", action="store_true", help="隔离全部注册源缓存并全量重采")
    ap.add_argument("--dry-run", action="store_true", help="只打印计划，零写入")
    ap.add_argument("--sample", type=int, default=10, help="L3 抽样日数")
    ap.add_argument("--per-stock", type=int, default=20, help="逐股目录抽样只数")
    a = ap.parse_args()
    out = run_repair(deep=a.deep, dry_run=a.dry_run, sample=a.sample, per_stock=a.per_stock)
    if a.dry_run:
        return 0
    return 0 if out.get("steps_ok") and all(
        r.get("rerun_verdict") != "FAIL" for r in out["records"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())