# -*- coding: utf-8 -*-
"""R2-02 逐股隔离→重采→逐只复检→失败回滚 e2e（临时 DATA，不污染生产）。

运行：python -m tests.verify_repair_e2e
"""
from __future__ import annotations

import json

import pandas as pd

from tests._harness import Suite, patched, temp_dir
from workbench import repair as R
from workbench import verify as V
from workbench.entry import start_site as ss


def main() -> int:
    s = Suite("verify/repair e2e")
    with temp_dir("wb_r2_") as tmp:
        data = tmp
        code = "000001"
        src = data / "stock_daily" / f"{code}.csv"
        src.parent.mkdir(parents=True)
        orig = "date,close,amount,volume\n2026-11-27,10.0,100.0,10.0\n"
        src.write_text(orig, encoding="utf-8")
        qu = data / "_quarantine"
        logp = data / "_repair_log.json"

        def fake_verify(keys=None, sample=0, no_network=False, per_stock=0, **kw):
            return {"entries": {}, "per_stock": {
                "stock_daily": {"sampled": 1, "bad": [{"code": code, "reasons": ["L3"]}]}}}

        def fake_steps(plan, deep=False, **kw):
            # 重采产出“坏文件”；复检必须判 FAIL 并回滚
            src.write_text("date,close,amount,volume\n2026-11-28,-1.0,-1.0,0.0\n",
                           encoding="utf-8")
            return True

        with patched(R, DATA=data, QUAR=qu, REPAIR_LOG=logp), \
                patched(V, run_verify=fake_verify, check_stock=lambda *a, **k: ("FAIL", ["bad"])), \
                patched(ss, run_steps=fake_steps):
            out = R.run_repair(sample=0, per_stock=1)
        rec = out["stock_records"][0]
        s.check("逐股记录存在", len(out["stock_records"]) == 1, str(out["stock_records"]))
        s.check("失败回滚 RESTORED", rec["rerun_verdict"] == "RESTORED", str(rec))
        s.check("旧文件字节恢复", src.read_text(encoding="utf-8") == orig)
        s.check("坏重采件被隔离", (qu / rec["rebuilt_quarantine"]).exists()
                if rec.get("rebuilt_quarantine") else False, str(rec.get("rebuilt_quarantine")))
        s.check("repair 日志记录", json.loads(logp.read_text(encoding="utf-8"))["stock_records"])
        s.check("回滚退出码非 0", R.exit_code(out) == 1, str(R.exit_code(out)))

        # 成功复检：保留重采结果，不触发回滚
        src.write_text(orig, encoding="utf-8")
        with patched(R, DATA=data, QUAR=data / "_quarantine2", REPAIR_LOG=logp), \
                patched(V, run_verify=fake_verify, check_stock=lambda *a, **k: ("PASS", [])), \
                patched(ss, run_steps=fake_steps):
            out2 = R.run_repair(sample=0, per_stock=1)
        s.check("复检 PASS 保留新文件", out2["stock_records"][0]["rerun_verdict"] == "PASS",
                str(out2["stock_records"]))
        s.check("成功退出码 0", R.exit_code(out2) == 0, str(R.exit_code(out2)))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
