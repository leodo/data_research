# -*- coding: utf-8 -*-
"""R2-01 判别式：L3 抛错仍产出完整报告，其他序列不受影响。

运行：python -m tests.verify_report_contract
"""
from __future__ import annotations

import json
import sys
import types

import pandas as pd

from tests._harness import Suite, patched, temp_dir
from workbench import verify as V


def main() -> int:
    s = Suite("verify report contract")
    with temp_dir("wb_vr_") as tmp:
        dates = pd.bdate_range("2020-01-01", periods=60)
        pd.DataFrame({"date": dates, "v": range(60)}).to_csv(tmp / "good.csv", index=False)
        pd.DataFrame({"date": dates, "v": range(60)}).to_csv(tmp / "bad.csv", index=False)
        (tmp / "_manifest.json").write_text(
            json.dumps({"good": {"source": "t", "collector": "t"},
                        "bad": {"source": "t", "collector": "t"}}), encoding="utf-8")

        mod = types.ModuleType("fake_mod")
        mod.good = lambda: pd.Series(range(60), index=dates)
        def boom():
            raise RuntimeError("source boom")
        mod.bad = boom
        sys.modules["fake_mod"] = mod
        entries = [
            dict(key="good", file="good.csv", value="v", freq="D",
                 start="2020-01-01", refetch=("fake_mod", "good", "full")),
            dict(key="bad", file="bad.csv", value="v", freq="D",
                 start="2020-01-01", refetch=("fake_mod", "bad", "full")),
        ]
        cal = [d.strftime("%Y%m%d") for d in dates]
        try:
            with patched(V, DATA=tmp, REPORT=tmp / "report.json",
                         MANIFEST=tmp / "_manifest.json", REGISTRY=entries,
                         BY_KEY={e["key"]: e for e in entries},
                         throttle=lambda: None,
                         trade_dates=lambda *a, **k: cal,
                         stamp_verified=lambda *a, **k: None):
                rep = V.run_verify(sample=1, no_network=False, write=True)
            report = json.loads((tmp / "report.json").read_text(encoding="utf-8"))
        finally:
            sys.modules.pop("fake_mod", None)
        s.check("报告落盘", (tmp / "report.json").exists())
        s.check("两条序列都在", set(report["entries"]) == {"good", "bad"}, str(report))
        s.check("好序列 PASS", report["entries"]["good"]["verdict"] == "PASS",
                str(report["entries"]["good"]))
        s.check("坏序列 WARN 不中断", report["entries"]["bad"]["verdict"] == "WARN",
                str(report["entries"]["bad"]))
        s.check("坏序列带异常原因",
                any("异常" in x for x in report["entries"]["bad"]["reasons"]),
                str(report["entries"]["bad"]["reasons"]))
        s.check("返回对象与报告一致", rep["n_entries"] == 2, str(rep.get("n_entries")))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
