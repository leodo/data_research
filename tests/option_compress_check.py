# -*- coding: utf-8 -*-
"""期权缓存 gzip 兼容：read_json_any / has_day / iter_day_files / write_json_day。

运行：python -m tests.option_compress_check
"""
from __future__ import annotations

import gzip
import json

from tests._harness import Suite, temp_dir
from workbench import option_core as oc


def main() -> int:
    s = Suite("option compress check")
    with temp_dir("wb_optgz_") as tmp:
        p = tmp / "20260101.json"
        p.write_text(json.dumps([{"x": 1}]), encoding="utf-8")
        s.section("1/3 未压缩可读")
        s.check("has_day json", oc.has_day(p))
        s.check("read json", oc.read_json_any(p) == [{"x": 1}])

        s.section("2/3 压缩后可读")
        gz = p.with_name(p.name + ".gz")
        gz.write_bytes(gzip.compress(p.read_bytes(), 9))
        p.unlink()
        s.check("has_day gz", oc.has_day(p))
        s.check("read gz", oc.read_json_any(p) == [{"x": 1}])
        s.check("iter_day_files 返回 stem", [k for k, _ in oc.iter_day_files(tmp)] == ["20260101"])

        s.section("3/3 write_json_day 清理旧 gz")
        oc.write_json_day(p, [{"x": 2}])
        s.check("写回 json", json.loads(p.read_text(encoding="utf-8")) == [{"x": 2}])
        s.check("旧 gz 被删", not gz.exists())
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
