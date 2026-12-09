# -*- coding: utf-8 -*-
"""us_dark 遗留 raw 快照合并工具：dry-run 不改，apply 只增不减。

运行：python -m tests.us_dark_cleanup
"""
from __future__ import annotations

import gzip

from tests._harness import Suite, temp_dir
from tools.us_dark_snapshot_cleanup import cleanup


def _gz_lines(p) -> int:
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return sum(1 for _ in f)


def main() -> int:
    s = Suite("us_dark cleanup")
    with temp_dir() as tmp:
        raw = tmp / "20260101.jsonl"
        gz = tmp / "20260101.jsonl.gz"
        raw.write_text('{"a":1}\n{"a":2}\n', encoding="utf-8")
        with gzip.open(gz, "wt", encoding="utf-8") as f:
            f.write('{"a":0}\n')
        r = cleanup(tmp, apply=False)
        s.check("dry-run 找到 raw", len(r) == 1 and r[0]["dry_run"], str(r))
        s.check("dry-run 不删 raw", raw.exists())
        s.check("dry-run 不改 gz", _gz_lines(gz) == 1, str(_gz_lines(gz)))
        r2 = cleanup(tmp, apply=True)
        s.check("apply 合并", r2 and r2[0]["after"] == 3, str(r2))
        s.check("apply 删除 raw", not raw.exists())
        s.check("gz 只增不减", _gz_lines(gz) == 3, str(_gz_lines(gz)))
    with temp_dir() as empty:
        s.check("无 raw 返回空", cleanup(empty, apply=True) == [])
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
