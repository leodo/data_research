# -*- coding: utf-8 -*-
"""R2-04：per-test seed 确定性；加序列不扰动已有格子的 p/CI。

运行：python -m tests.research_seed
"""
from __future__ import annotations

import numpy as np

from tests._harness import Suite
from workbench.research.stats import random_seed
from workbench.research.tests.ic import run_ic


def _pair(seed: int, n: int = 400, beta: float = 0.05):
    rng = np.random.default_rng(seed)
    x = rng.normal(0, 1, n)
    y = beta * x + rng.normal(0, 1, n)
    return x, y


def _cell(key: str, seed: int):
    x, y = _pair(seed)
    r = run_ic(x, y, key=key, horizon=60, block=60, n_boot=300,
               seed=random_seed("exp", key, "ic", "fwd", 60))
    return (r.p, r.ci_lo, r.ci_hi)


def main() -> int:
    s = Suite("research seed")

    s.section("1/3 同 seed 确定性")
    x, y = _pair(1)
    seed = random_seed("exp", "a", "ic", "fwd", 60)
    r1 = run_ic(x, y, key="a", horizon=60, n_boot=300, seed=seed)
    r2 = run_ic(x, y, key="a", horizon=60, n_boot=300, seed=seed)
    s.check("同 seed p 相同", r1.p == r2.p, f"{r1.p} vs {r2.p}")
    s.check("同 seed CI 相同", (r1.ci_lo, r1.ci_hi) == (r2.ci_lo, r2.ci_hi))

    s.section("2/3 不同 seed 不应被全局 RNG 串扰")
    other = random_seed("exp", "a", "ic", "fwd", 20)
    r3 = run_ic(x, y, key="a", horizon=60, n_boot=300, seed=other)
    s.check("不同 seed CI 改变", (r3.ci_lo, r3.ci_hi) != (r1.ci_lo, r1.ci_hi),
            f"{r1.ci_lo,r1.ci_hi} vs {r3.ci_lo,r3.ci_hi}")
    s.check("cell seed 唯一",
            len({random_seed("exp", k, "ic", "fwd", 60) for k in ("a", "b", "c")}) == 3)

    s.section("3/3 加序列不扰动已有格子")
    base = {"a": _cell("a", 11), "b": _cell("b", 12)}
    new = {"zzz": _cell("zzz", 13), **base}
    s.check("旧格子 p/CI 完全一致", new["a"] == base["a"] and new["b"] == base["b"],
            f"{base} vs {new}")
    s.check("新格子独立", "zzz" in new and new["zzz"] != base["a"])

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
