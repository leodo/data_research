# -*- coding: utf-8 -*-
"""WORKBENCH_DATA 开关自检：默认路径、临时目录、非法路径三种情况。

运行：python -m tests.paths_check
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests._harness import Suite, temp_dir

ROOT = Path(__file__).resolve().parents[1]
CODE = "from workbench.paths import DATA; print(DATA)"


def run(env_data: str | None):
    env = dict(os.environ)
    env.pop("WORKBENCH_DATA", None)
    env["PYTHONIOENCODING"] = "utf-8"
    if env_data is not None:
        env["WORKBENCH_DATA"] = env_data
    return subprocess.run([sys.executable, "-c", CODE], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace")


def main() -> int:
    s = Suite("WORKBENCH_DATA check")

    r = run(None)
    s.check("默认路径可用", r.returncode == 0, r.stderr[-300:])
    s.check("默认指向 ROOT/data",
            r.stdout.strip().lower() == str(ROOT / "data").lower(), r.stdout.strip())

    with temp_dir("wb_paths_") as tmp:
        r = run(str(tmp))
        s.check("临时目录可用", r.returncode == 0, r.stderr[-300:])
        s.check("临时目录生效",
                r.stdout.strip().lower() == str(tmp.resolve()).lower(), r.stdout.strip())

    r = run(str(ROOT))
    s.check("拒绝项目根", r.returncode != 0 and "WORKBENCH_DATA" in r.stderr, r.stderr[-200:])

    with temp_dir("wb_paths_") as tmp:
        missing = tmp / "not_created"
        r = run(str(missing))
        s.check("拒绝不存在目录", r.returncode != 0 and "不存在" in r.stderr, r.stderr[-200:])

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
