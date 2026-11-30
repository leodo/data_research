# -*- coding: utf-8 -*-
"""R3-03 跨进程节流：两个进程各 10 次，总 span ≥ 19×interval×0.9。

运行：python -m tests.global_throttle_check
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

from tests._harness import Suite, temp_dir

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODE = ("import time\n"
        "from workbench.core import global_throttle\n"
        "for _ in range(10):\n"
        "    global_throttle(0.35)\n")


def main() -> int:
    s = Suite("global throttle check")
    with temp_dir("wb_thr_") as tmp:
        env = dict(os.environ)
        env["WORKBENCH_DATA"] = str(tmp)
        env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "")
        t0 = time.monotonic()
        procs = [subprocess.Popen([sys.executable, "-c", CODE], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                 for _ in range(2)]
        errs = [p.communicate()[1] for p in procs]
        span = time.monotonic() - t0
        codes = [p.returncode for p in procs]
        s.check("两个进程都成功", codes == [0, 0], f"{codes} {errs}")
        s.check("跨进程 span ≥ 19×0.35×0.9", span >= 19 * 0.35 * 0.9, f"{span:.2f}s")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
