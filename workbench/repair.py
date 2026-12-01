# -*- coding: utf-8 -*-
"""数据修复器：校验 → 隔离 FAIL 产物 → 标脏归属步骤+下游闭包 → 复用 DAG 重采 → 再校验 + 逐日 diff。

核心原则（docs/VERIFY_REPAIR_DESIGN.md）：本工具一行数值都不自己写，
重采全部走 start_site.run_steps → 各 build_* 的同一套采集函数。
隔离不删除：data/_quarantine/<name>.<UTC时间戳>，保留 30 天。
逐日源缓存（REGISTRY day_cache 模板）：L3 逐值不符日只隔离对应日文件，
重跑缓存缺失走网络重抓；重采未治愈则索引+源缓存全部回滚。
死源（optbbs）缓存源不可达时绝不隔离；重采未产出自动回滚隔离件。

运行：
  python -m workbench.repair --dry-run     # 只打印计划，零数据写入
  python -m workbench.repair               # 校验(含L3抽样)+隔离+重采+diff
  python -m workbench.repair --deep        # 隔离全部注册源缓存，全量重采（2–3 小时，强保证）
"""
from __future__ import annotations

import argparse
import json
import os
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


def quarantine(path, alias=None):
    QUAR.mkdir(exist_ok=True)
    # 微秒 + pid：同秒批量隔离/重采不会互相覆盖。
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    dst = QUAR / f"{alias or path.name}.{ts}"
    if dst.exists():
        dst = QUAR / f"{alias or path.name}.{ts}.{os.getpid()}"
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


def _source_alive(e, memo):
    """死源缓存不可重采：源不可达时绝不隔离（历史孤本）。探测结果本次运行内缓存。"""
    if not e.get("dead_source"):
        return True
    if "dead" not in memo:
        import workbench.pipeline.build_fear_greed as fg
        memo["dead"] = bool(fg.qvix_source_ok())
    return memo["dead"]


def run_repair(deep=False, dry_run=False, sample=10, per_stock=20):
    import workbench.entry.start_site as ss
    pruned = 0 if dry_run else prune_quarantine()
    log(f"[repair] 清理过期隔离件 {pruned} 个；模式 {'deep 全量' if deep else ' targeted 定向'}"
        f"{'（dry-run 零数据写入）' if dry_run else ''}")
    if dry_run:
        # dry-run 不跑 L3（会重抓并可能刷新源缓存），也不写校验报告/manifest；
        # 计划只基于 L1/L2 的 FAIL，保证“零数据写入”可验证。
        rep = V.run_verify(sample=0, per_stock=0, write=False)
        log("[repair] dry-run：跳过 L3 重抓与逐股抽样，校验报告/manifest 均不写")
    else:
        rep = V.run_verify(sample=sample, per_stock=per_stock)

    memo = {}
    targets = []          # (registry_entry, reason)
    skipped_dead = []
    if deep:
        cand = [(e, "deep 全量重采") for e in V.REGISTRY if (DATA / e["file"]).exists()]
    else:
        cand = [(V.BY_KEY[k], "；".join(rec["reasons"][:2]))
                for k, rec in rep["entries"].items()
                if rec["verdict"] == "FAIL" and (DATA / V.BY_KEY[k]["file"]).exists()]
    for e, why in cand:
        if _source_alive(e, memo):
            targets.append((e, why))
        else:
            skipped_dead.append(e["key"])
            log(f"  [保留] {e['file']}：死源不可达，隔离后无法重采，保留原缓存")
    # 逐日源缓存隔离（协商②）：索引 FAIL 且 L3 给出逐值不符日 → 隔离对应日源缓存，
    # 重跑时缓存缺失走网络重抓；只隔离不符日，不整目录削历史。
    day_targets = []   # (entry, relpath)
    for e, _why in targets:
        tmpl = e.get("day_cache")
        if not tmpl:
            continue
        l3 = rep["entries"].get(e["key"], {}).get("l3") or {}
        for ds in l3.get("bad_days", []):
            rel = tmpl.format(ymd=ds.replace("-", ""))
            p = DATA / rel
            if not p.exists():
                gz = p.with_name(p.name + ".gz")
                if gz.exists():
                    p = gz
                    rel = p.relative_to(DATA).as_posix()
            if p.exists():
                day_targets.append((e, rel))
    missing_steps = set()   # 文件缺失的 FAIL：标脏归属步骤直接重采（无需隔离）
    for k, rec in rep["entries"].items():
        if rec["verdict"] == "FAIL" and not (DATA / V.BY_KEY[k]["file"]).exists():
            e = V.BY_KEY[k]
            if e.get("step") and _source_alive(e, memo):
                missing_steps.add(e["step"])
                log(f"  [缺失] {e['file']}：标脏 {e['step']} 重采")
    bad_stocks = []       # (dirname, code)
    for dirname, res in (rep.get("per_stock") or {}).items():
        for b in res["bad"]:
            bad_stocks.append((dirname, b["code"]))

    step_keys = {e["step"] for e, _ in targets if e.get("step")} | missing_steps
    if bad_stocks:
        step_keys |= {"breadth", "crowding"}
    closure = downstream_closure(step_keys)
    plan = [s for s in ss.STEPS if s["key"] in closure]

    log(f"[repair] 隔离目标 {len(targets)} 个产物 + {len(day_targets)} 个逐日源缓存 + "
        f"{len(bad_stocks)} 个逐股文件；重采步骤 {len(plan)}：{[s['key'] for s in plan]}")
    if dry_run:
        for e, why in targets:
            log(f"  [计划隔离] {e['file']}  ← {why}")
        for _e, rel in day_targets:
            log(f"  [计划隔离源缓存] {rel}")
        for dirname, code in bad_stocks:
            log(f"  [计划隔离] {dirname}/{code}.csv")
        log("[repair] dry-run 结束，未写入任何数据文件；校验报告/manifest 均不写")
        return {"dry_run": True, "targets": [e["key"] for e, _ in targets],
                "day_targets": [rel for _, rel in day_targets],
                "skipped_dead": skipped_dead, "bad_stocks": bad_stocks,
                "plan": [s["key"] for s in plan]}

    records = []
    stock_records = []
    for e, why in targets:
        src = DATA / e["file"]
        dst = quarantine(src)
        records.append({"key": e["key"], "file": e["file"], "reason": why,
                        "quarantine": dst.name, "value_col": e.get("value")})
        log(f"  [隔离] {e['file']} → _quarantine/{dst.name}")
    for e, rel in day_targets:
        src = DATA / rel
        if not src.exists():
            continue
        dst = quarantine(src, alias=rel.replace("/", "_").replace("\\", "_"))
        rec = next((r for r in records if r["key"] == e["key"]), None)
        if rec is not None:
            rec.setdefault("day_quarantine", []).append({"q": dst.name, "orig": rel})
        log(f"  [隔离源缓存] {rel} → _quarantine/{dst.name}")
    for dirname, code in bad_stocks:
        src = DATA / dirname / f"{code}.csv"
        if src.exists():
            dst = quarantine(src)
            stock_records.append({"key": f"{dirname}/{code}", "dirname": dirname,
                                  "code": code, "file": str(src.relative_to(DATA)),
                                  "reason": "逐股抽样校验 FAIL", "quarantine": dst.name})
            log(f"  [隔离] {dirname}/{code}.csv → _quarantine/{dst.name}")

    ok = ss.run_steps(plan, deep=deep) if plan else True

    rep2 = V.run_verify(keys=[e["key"] for e, _ in targets] or None,
                        sample=sample) if records else {"entries": {}}
    def _restore_days(r):
        for d in r.get("day_quarantine", []):
            q = QUAR / d["q"]
            if q.exists():
                dst = DATA / d["orig"]
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(q), str(dst))

    for r in records:
        e = V.BY_KEY.get(r["key"])
        if not e:
            continue
        new = DATA / e["file"]
        if not new.exists():
            # 重采未产出（源中途死亡等）：回滚隔离件，绝不留下空窗
            q = QUAR / r["quarantine"]
            if q.exists():
                shutil.move(str(q), str(new))
                _restore_days(r)
                r["rerun_verdict"] = "RESTORED"
                r["diff"] = {"error": "重采未产出，已回滚隔离件"}
                log(f"  [回滚] {r['key']}：重采未产出，隔离件已移回原位")
                continue
            r["rerun_verdict"] = "MISSING"
            r["diff"] = {"error": "重采后文件缺失且无隔离件"}
            continue
        r["rerun_verdict"] = rep2["entries"].get(r["key"], {}).get("verdict", "MISSING")
        if r["rerun_verdict"] == "FAIL" and r.get("day_quarantine"):
            # 逐日源缓存隔离后重采仍未治愈：索引与源缓存全部回滚，不留降级态
            _restore_days(r)
            q = QUAR / r["quarantine"]
            if q.exists():
                shutil.move(str(q), str(new))
            r["rerun_verdict"] = "RESTORED"
            r["diff"] = {"error": "重采未治愈，已回滚索引与逐日源缓存"}
            log(f"  [回滚] {r['key']}：重采未治愈，索引与逐日源缓存已移回原位")
            continue
        r["diff"] = diff_series(QUAR / r["quarantine"], new, e.get("value"))
        log(f"  [修复结论] {r['key']}: {r['rerun_verdict']}  diff={r['diff']}")

    # 逐股：重采后逐只复检；未治愈则回滚原文件，绝不留半截/空窗。
    for r in stock_records:
        new = DATA / r["file"]
        verdict, reasons = V.check_stock(r["code"], r["dirname"], no_network=False)
        # 覆盖度防线：重采结果不得比隔离件短（防 1 行半截件被判 PASS）。
        q_old = QUAR / r["quarantine"]
        try:
            old_rows = max(0, sum(1 for _ in q_old.open(encoding="utf-8")) - 1)
            new_rows = max(0, sum(1 for _ in new.open(encoding="utf-8")) - 1)
            if old_rows and new_rows < max(20, int(old_rows * 0.8)):
                verdict = "FAIL"
                reasons.append(f"覆盖度缩短 {new_rows} < {old_rows}")
        except OSError as ex:
            log(f"  [覆盖度] {r['key']} 读取失败：{type(ex).__name__}")
        r["rerun_verdict"] = verdict
        r["reasons"] = reasons[:5]
        if new.exists() and verdict == "PASS":
            log(f"  [修复结论] {r['key']}: PASS")
            continue
        if new.exists():
            rebuilt = quarantine(new, alias=f"{r['code']}.rebuilt")
            r["rebuilt_quarantine"] = rebuilt.name
        q = QUAR / r["quarantine"]
        if q.exists():
            shutil.move(str(q), str(new))
            r["rerun_verdict"] = "RESTORED"
            r["diff"] = {"error": "逐股复检未通过，已回滚隔离件"}
            log(f"  [回滚] {r['key']}：复检未通过，隔离件已移回原位")
        else:
            r["rerun_verdict"] = "MISSING"
            log(f"  [缺失] {r['key']}：重采未产出且无隔离件")
    out = {"generated_at": datetime.now().isoformat(timespec="seconds"),
           "deep": deep, "steps_ok": ok, "plan": [s["key"] for s in plan],
           "skipped_dead": skipped_dead, "records": records,
           "stock_records": stock_records, "bad_stocks": bad_stocks}
    REPAIR_LOG.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    n_bad = sum(r.get("rerun_verdict") not in ("PASS", "WARN")
                for r in records if "rerun_verdict" in r)
    n_bad += sum(r.get("rerun_verdict") != "PASS" for r in stock_records)
    log(f"[repair] 完成：{len(records)} 个产物，重采后未恢复 {n_bad}；日志 {REPAIR_LOG}")
    return out


def exit_code(out) -> int:
    """0 仅当步骤成功且产物/逐股复检全部 PASS/WARN；回滚异常必须非 0。"""
    return 0 if out.get("steps_ok") and all(
        r.get("rerun_verdict") in ("PASS", "WARN")
        for r in out["records"] if "rerun_verdict" in r) and all(
        r.get("rerun_verdict") == "PASS" for r in out.get("stock_records", [])) else 1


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
    return exit_code(out)


if __name__ == "__main__":
    raise SystemExit(main())
