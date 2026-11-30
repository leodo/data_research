# -*- coding: utf-8 -*-
"""出处清单 v2：采集章/校验章分离、并发、v1 兼容、原子写。

运行：python -m tests.manifest_check
"""
from __future__ import annotations

import json
import threading

from tests._harness import Suite, patched, temp_dir
from workbench import core


def main() -> int:
    s = Suite("manifest check")

    with temp_dir("wb_manifest_") as tmp:
        man = tmp / "data" / "_manifest.json"
        with patched(core, _MANIFEST=man, _commit_cache="abc123"):
            s.section("1/4 采集章")
            core.stamp_collected("k", source="src", collector="mod.fn",
                                 freq="D", start="2020-01-01")
            raw = json.loads(man.read_text(encoding="utf-8"))
            rec = raw["k"]
            s.check("_schema=2", raw.get("_schema") == 2, str(raw.get("_schema")))
            s.check("source/collector", rec["source"] == "src" and rec["collector"] == "mod.fn")
            s.check("collected_commit", rec["collected_commit"] == "abc123")
            s.check("start", rec["start"] == "2020-01-01")
            s.check("旧别名兼容", rec["written_at"] == rec["collected_at"] and rec["commit"] == "abc123")
            first = rec["collected_at"]

            s.section("2/4 校验章不覆盖采集时间")
            s.check("未知 key 不新建",
                    core.stamp_verified("nope", verdict="PASS") is False and "nope" not in raw)
            core.stamp_verified("k", verdict="PASS", verified_at="2030-01-01T00:00:00")
            rec = json.loads(man.read_text(encoding="utf-8"))["k"]
            s.check("collected_at 不变", rec["collected_at"] == first, rec.get("collected_at"))
            s.check("verified_at 写入", rec["verified_at"] == "2030-01-01T00:00:00")
            s.check("verdict 写入", rec["verdict"] == "PASS")
            s.check("verified_commit", rec["verified_commit"] == "abc123")

            s.section("3/4 v1 兼容")
            man.write_text(json.dumps({"legacy": {"source": "old", "collector": "x"}}),
                           encoding="utf-8")
            entries = core._read_manifest()
            s.check("v1 可读", entries.get("legacy", {}).get("source") == "old")
            core.stamp_collected("new", source="s2", collector="c2")
            raw = json.loads(man.read_text(encoding="utf-8"))
            s.check("v1 条目保留", "legacy" in raw and "new" in raw and raw["_schema"] == 2)

            s.section("4/5 并发与原子")
            errors: list[str] = []

            def worker(i: int):
                try:
                    for j in range(10):
                        core.stamp_collected(f"t{i}_{j}", source="s", collector="c")
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{type(e).__name__}: {e}")

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            raw = json.loads(man.read_text(encoding="utf-8"))
            s.check("并发无异常", not errors, str(errors[:2]))
            s.check("80 条全部落盘",
                    all(f"t{i}_{j}" in raw for i in range(8) for j in range(10)),
                    str(len(raw)))
            s.check("无残留 tmp", not list(man.parent.glob("*.tmp.*")))

            s.section("5/5 损坏 manifest 不被覆盖")
            man.write_text("{broken", encoding="utf-8")
            s.check("_read_manifest 返回 None", core._read_manifest() is None)
            core.stamp_collected("x", source="s", collector="c")
            s.check("损坏文件保持原样", man.read_text(encoding="utf-8") == "{broken")
            s.check("stamp_verified 拒绝写入", core.stamp_verified("x", verdict="PASS") is False)

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
