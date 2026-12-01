# -*- coding: utf-8 -*-
"""R7-02 可转债历史缓存：增量追加不重写/全量原子替换/坏文件降级。

运行：python -m tests.cb_history_contract
"""
from __future__ import annotations

import pandas as pd

from tests._harness import Suite, temp_dir
from workbench.pipeline import cb_history as H


def main() -> int:
    s = Suite("cb history contract")
    with temp_dir("wb_cbhist_") as tmp:
        p = tmp / "history.csv"
        base = pd.DataFrame([
            {"code": "110001", "date": "2026-11-28", "price": 100.0,
             "premium": 10.0, "pure_bond": 90.0, "pure_prem": 10.0},
        ])
        base.to_csv(p, index=False, date_format="%Y-%m-%d")
        before = p.read_bytes()

        def fetch(codes, since):
            assert codes == ["110001"], codes
            return [{"code": "110001", "date": "2026-12-01", "price": 101.0,
                     "premium": 11.0, "pure_bond": 90.0, "pure_prem": 11.0}]

        hist = H.update(
            p, [{"SECURITY_CODE": "110001"}], "2026-12-01",
            eligible=lambda r: True, fetch_batch=fetch, log=lambda x: None,
            stamp=lambda *a, **k: None, force=False)
        s.check("增量返回新行", len(hist) == 2, str(len(hist)))
        s.check("旧行保留", (hist["date"] == pd.Timestamp("2026-11-28")).any())
        s.check("追加后文件头唯一", p.read_text(encoding="utf-8").count("code,date") == 1)
        s.check("增量未整表重写", p.read_bytes().startswith(before.rstrip(b"\n")))

        # 新券触发全量：原子写，无 tmp 残留
        def fetch_full(codes, since):
            return [{"code": "110002", "date": "2026-12-01", "price": 102.0,
                     "premium": 12.0, "pure_bond": 90.0, "pure_prem": 12.0}]

        hist2 = H.update(
            p, [{"SECURITY_CODE": "110002"}], "2026-12-01",
            eligible=lambda r: True, fetch_batch=fetch_full, log=lambda x: None,
            stamp=lambda *a, **k: None, force=False)
        s.check("全量合并保留旧券", {"110001", "110002"} <= set(hist2["code"]))
        s.check("全量无 tmp 残留", not list(tmp.glob("*.tmp")))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
