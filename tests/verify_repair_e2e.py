# -*- coding: utf-8 -*-
"""R2-02 逐股隔离→重采→逐只复检→失败回滚 e2e（临时 DATA，不污染生产）。

运行：python -m tests.verify_repair_e2e
"""
from __future__ import annotations

import json

import pandas as pd

from tests._harness import Suite, patched, temp_dir
from workbench import repair as R
from workbench import stockcache
from workbench import verify as V
from workbench.entry import start_site as ss


def _repair(**kw):
    from workbench.entry.start_site import STEPS, run_steps
    return R.run_repair(steps=STEPS, run_steps_fn=run_steps, **kw)


def main() -> int:
    s = Suite("verify/repair e2e")
    with temp_dir("wb_r2_") as tmp:
        data = tmp
        code = "000001"
        src = data / "stock_daily" / f"{code}.csv"
        src.parent.mkdir(parents=True)
        dates = pd.bdate_range("2020-01-01", periods=60)
        orig_df = pd.DataFrame({"date": dates.strftime("%Y-%m-%d"),
                                "close": range(60), "amount": range(60), "volume": 1})
        orig = orig_df.to_csv(index=False).encode("utf-8")
        src.write_bytes(orig)
        qu = data / "_quarantine"
        logp = data / "_repair_log.json"
        calls = {"deep": []}

        def fake_verify(keys=None, sample=0, no_network=False, per_stock=0, **kw):
            return {"entries": {}, "per_stock": {
                "stock_daily": {"sampled": 1, "bad": [{"code": code, "reasons": ["L3"]}]}}}

        def fake_steps(plan, deep=False, **kw):
            calls["deep"].append(deep)
            if len(calls["deep"]) == 1:
                src.write_text("date,close,amount,volume\n2026-11-28,1,1,1\n",
                               encoding="utf-8")
            else:
                src.write_bytes(orig)
            return True

        orig_check = V.check_stock

        def real_check(c, dirname, no_network=False):
            return orig_check(c, dirname, no_network=True)

        with patched(R, DATA=data, QUAR=qu, REPAIR_LOG=logp), \
                patched(V, run_verify=fake_verify, check_stock=real_check, DATA=data), \
                patched(stockcache, STOCK_DIR=data / "stock_daily"), \
                patched(ss, run_steps=fake_steps):
            out = _repair(sample=0, per_stock=1)
        rec = out["stock_records"][0]
        s.check("逐股记录存在", len(out["stock_records"]) == 1, str(out["stock_records"]))
        s.check("1 行半截被覆盖度判 FAIL", "覆盖度" in "；".join(rec["reasons"]), str(rec))
        s.check("失败回滚 RESTORED", rec["rerun_verdict"] == "RESTORED", str(rec))
        s.check("旧文件字节恢复", src.read_bytes() == orig)
        s.check("坏重采件被隔离", bool(rec.get("rebuilt_quarantine"))
                and (qu / rec["rebuilt_quarantine"]).exists(), str(rec.get("rebuilt_quarantine")))
        s.check("repair 日志记录", bool(json.loads(logp.read_text(encoding="utf-8"))["stock_records"]))
        s.check("回滚退出码非 0", R.exit_code(out) == 1, str(R.exit_code(out)))

        # 成功复检 + deep 透传：重采结果覆盖度不缩短
        src.write_bytes(orig)
        with patched(R, DATA=data, QUAR=data / "_quarantine2", REPAIR_LOG=logp), \
                patched(V, run_verify=fake_verify, check_stock=real_check, DATA=data), \
                patched(stockcache, STOCK_DIR=data / "stock_daily"), \
                patched(ss, run_steps=fake_steps):
            out2 = _repair(deep=True, sample=0, per_stock=1)
        s.check("复检 PASS 保留新文件", out2["stock_records"][0]["rerun_verdict"] == "PASS",
                str(out2["stock_records"]))
        s.check("成功退出码 0", R.exit_code(out2) == 0, str(R.exit_code(out2)))
        s.check("deep 透传", calls["deep"][-1] is True, str(calls["deep"]))

        # 真实 check_stock 的 legacy 单列目录
        bp = data / "breadth_prices"
        bp.mkdir(parents=True)
        pd.DataFrame({"date": dates.strftime("%Y-%m-%d"), "close": range(60)}).to_csv(
            bp / "000002.csv", index=False)
        with patched(V, DATA=data):
            v, r = V.check_stock("000002", "breadth_prices", no_network=True)
        s.check("legacy breadth 单列 PASS", v == "PASS", f"{v} {r}")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
