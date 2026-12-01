# -*- coding: utf-8 -*-
"""R8-01 CI 可跑的 verify --no-network 夹具子集：用 tests/fixtures 的 hs300 序列走真实 run_verify。

运行：python -m tests.verify_fixture
"""
from __future__ import annotations

import json
import shutil

from tests._harness import Suite, temp_dir
from workbench import verify as V

FIXTURE = __import__("pathlib").Path(__file__).resolve().parent / "fixtures/series/mood_hs300.csv"


def main() -> int:
    s = Suite("verify fixture")
    with temp_dir("wb_verify_fixture_") as tmp:
        shutil.copy(FIXTURE, tmp / "mood_hs300.csv")
        (tmp / "_manifest.json").write_text(json.dumps({
            "hs300": {"collector": "fixture", "source": "fixture", "freq": "D",
                      "start": "2025-01-02"}
        }), encoding="utf-8")
        entry = dict(next(e for e in V.REGISTRY if e["key"] == "hs300"))
        entry["start"] = "2025-01-02"
        entry["max_gap"] = 30
        entry["tail_exempt"] = "2025-06-18"
        import csv
        cal = [r["date"].replace("-", "")
               for r in csv.DictReader((tmp / "mood_hs300.csv").open(encoding="utf-8"))]
        with __import__("contextlib").ExitStack() as stack:
            from unittest.mock import patch
            stack.enter_context(patch.object(V, "DATA", tmp))
            stack.enter_context(patch.object(V, "MANIFEST", tmp / "_manifest.json"))
            stack.enter_context(patch.object(V, "REGISTRY", [entry]))
            stack.enter_context(patch.object(V, "trade_dates", lambda *a, **k: cal))
            out = V.run_verify(keys=["hs300"], sample=0, no_network=True, write=False)
        rec = out["entries"]["hs300"]
        s.check("verify 夹具 L1/L2 可跑", rec["verdict"] in ("PASS", "WARN"), rec["verdict"])
        s.check("verify 夹具无 FAIL", out.get("n_fail", 0) == 0, str(out.get("n_fail")))

        # 判别性：重复日期必须 FAIL（证明不是空跑）
        lines = (tmp / "mood_hs300.csv").read_text(encoding="utf-8").splitlines()
        (tmp / "mood_hs300.csv").write_text("\n".join(lines + [lines[-1]]) + "\n",
                                            encoding="utf-8")
        with __import__("contextlib").ExitStack() as stack:
            from unittest.mock import patch
            stack.enter_context(patch.object(V, "DATA", tmp))
            stack.enter_context(patch.object(V, "MANIFEST", tmp / "_manifest.json"))
            stack.enter_context(patch.object(V, "REGISTRY", [entry]))
            stack.enter_context(patch.object(V, "trade_dates", lambda *a, **k: cal))
            bad = V.run_verify(keys=["hs300"], sample=0, no_network=True, write=False)
        s.check("verify 夹具可判 FAIL", bad.get("n_fail", 0) >= 1, str(bad.get("n_fail")))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
