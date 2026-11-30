# -*- coding: utf-8 -*-
"""跨进程节流：Pool(2) 内 10 次请求的聚合间隔应 >= 0.8*(N-1)*interval。

运行：python -m tests.throttle_check
"""
from __future__ import annotations

import multiprocessing as mp
import time

from tests._harness import Suite
from workbench import core


def _worker(args):
    interval, n = args
    out = []
    for _ in range(n):
        core.throttle(interval)
        out.append(time.monotonic())
    return out


def main() -> int:
    s = Suite("throttle check")

    def run(interval, n, workers=2):
        lock, last = core.make_throttle_state()
        with mp.Pool(workers, initializer=core.init_throttle, initargs=(lock, last)) as p:
            res = p.map(_worker, [(interval, n)] * workers)
        return sorted(t for part in res for t in part)

    times = run(0.05, 5)
    span = times[-1] - times[0]
    expect = 0.05 * (len(times) - 1) * 0.8
    s.check(f"10 次跨进程 span {span:.2f}s >= {expect:.2f}s", span >= expect, f"{span:.3f}")
    s.check("时间戳单调", all(b >= a for a, b in zip(times, times[1:])))

    s.section("验收口径：20 次 × 0.35s")
    times = run(0.35, 10)
    span = times[-1] - times[0]
    expect = 0.35 * (len(times) - 1) * 0.8
    s.check(f"20 次 span {span:.2f}s >= {expect:.2f}s", span >= expect, f"{span:.3f}")
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
