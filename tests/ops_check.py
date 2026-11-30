# -*- coding: utf-8 -*-
"""R3-04 运维：失败告警、run log 保留、<10MB 产物备份。

运行：python -m tests.ops_check
"""
from __future__ import annotations

import os
import time

from tests._harness import Suite, patched, temp_dir
from workbench.entry import runner
from workbench.entry import start_site as ss
from tools import backup_small_products as backup


def main() -> int:
    s = Suite("ops check")
    with temp_dir("wb_ops_") as tmp:
        with patched(ss, DATA=str(tmp), UPDATE_STAMP=str(tmp / "last_update.json")):
            ss._write_stamp(False, "step failed")
            alert = tmp / "_alerts.log"
            s.check("失败写 _alerts.log", alert.exists() and "step failed" in
                    alert.read_text(encoding="utf-8"), str(alert))
            before = alert.read_text(encoding="utf-8")
            ss._write_stamp(True, "ok")
            s.check("成功不写告警", alert.read_text(encoding="utf-8") == before)

        run_dir = tmp / "runs"
        run_dir.mkdir()
        old = run_dir / "old.jsonl"
        old.write_text("{}\n", encoding="utf-8")
        old_time = time.time() - 31 * 86400
        os.utime(old, (old_time, old_time))
        ctx = runner.RunnerContext(base=str(tmp), step_state_path=str(tmp / "s.json"),
                                   run_dir=str(run_dir), stamp_outputs=lambda s: None,
                                   record_state=lambda *a: None,
                                   validate_step=lambda k: [])
        runner._run_log_path(ctx)
        s.check("31 天前 run log 被清理", not old.exists())

        data = tmp / "data"
        data.mkdir()
        (data / "mood_data.json").write_text("{}", encoding="utf-8")
        out = data / "_backup"
        copied = backup.backup(data, out, max_mb=10, keep=7)
        s.check("备份小产物", copied == ["mood_data.json"], str(copied))
        s.check("备份目录有文件", any(out.rglob("mood_data.json")))
        for d in ("20000101", "20000102", "20000103"):
            (out / d).mkdir(parents=True, exist_ok=True)
        backup.backup(data, out, max_mb=10, keep=2)
        s.check("备份按 keep 剪枝", len([d for d in out.iterdir() if d.is_dir()]) == 2,
                str([d.name for d in out.iterdir()]))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
