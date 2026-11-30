# -*- coding: utf-8 -*-
"""R3-02 非阻塞单实例：try_lock + start_site 第二个实例 exit 2。

运行：python -m tests.lock_check
"""
from __future__ import annotations

import os
import subprocess
import sys

from tests._harness import Suite, patched, temp_dir
from workbench import core

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHILD = ("import sys\n"
         "from workbench.core import try_lock\n"
         "h = try_lock(sys.argv[1])\n"
         "print('free' if h else 'locked')\n"
         "if h: h.release()\n")


def _child(lockpath: str, tmp: str):
    env = dict(os.environ)
    env["WORKBENCH_DATA"] = tmp
    env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run([sys.executable, "-c", CHILD, lockpath], cwd=ROOT, env=env,
                          capture_output=True, text=True, encoding="utf-8")


def main() -> int:
    s = Suite("lock check")
    with temp_dir("wb_lock_") as tmp:
        path = os.path.join(str(tmp), "_run.lock")
        h = core.try_lock(path)
        s.check("首个实例拿到锁", h is not None)
        r = _child(path, str(tmp))
        s.check("第二个进程拿不到锁", r.returncode == 0 and r.stdout.strip() == "locked",
                f"{r.returncode} {r.stdout} {r.stderr[-100:]}")
        if h:
            h.release()
        r2 = _child(path, str(tmp))
        s.check("释放后可拿锁", r2.returncode == 0 and r2.stdout.strip() == "free",
                f"{r2.returncode} {r2.stdout}")

        # start_site 的 second-instance 分支：不实际起服务，直接注入拿不到锁。
        from workbench.entry import start_site as ss
        with patched(ss, try_lock=lambda p: None):
            s.check("start_site 拿不到锁返回 2", ss.main() == 2)
        h2 = core.try_lock(path)
        try:
            env = dict(os.environ)
            env["WORKBENCH_DATA"] = str(tmp)
            env["PYTHONPATH"] = ROOT + os.pathsep + env.get("PYTHONPATH", "")
            p = subprocess.run([sys.executable, "-m", "workbench.entry.serve", "--help"],
                               cwd=ROOT, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=10)
            s.check("serve -m 第二实例 exit 2", p.returncode == 2,
                    f"{p.returncode} {str(p.stdout or '')[-100:]}")
        finally:
            if h2:
                h2.release()
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
