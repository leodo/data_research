# -*- coding: utf-8 -*-
"""R9：组级 DL 随机效应合并。

运行：python -m tests.research_pooling
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite, temp_dir
from workbench.research import pooling as P


def main() -> int:
    s = Suite("research pooling")

    s.section("1/2 已知答案")
    r = P.pool_effects([2.0, 4.0], [1.0, 1.0], ["a", "b"])
    s.check("两格合并", r is not None and r.k == 2)
    s.check("pooled=3", abs((r.pooled_pp if r else 0) - 3.0) < 1e-9, str(r))
    s.check("DL tau2=1", r is not None and r.tau2 == 1.0, str(r))
    s.check("随机效应 SE=1", r is not None and abs(r.se_pp - 1.0) < 1e-9, str(r))
    s.check("k<2 返回 None", P.pool_effects([1.0], [1.0]) is None)
    r_het = P.pool_effects([-5.0, 5.0], [1.0, 1.0])
    s.check("异质 tau2>0", r_het is not None and r_het.tau2 > 0, str(r_het))
    s.check("CI 含 pooled", r_het is not None and
            r_het.ci_pp[0] <= r_het.pooled_pp <= r_het.ci_pp[1])

    s.section("2/2 审计输入")
    with temp_dir() as tmp:
        p = Path(tmp) / "odds_audit.json"
        p.write_text(json.dumps({"results": [
            {"key": "bottom_score", "h": 20, "sign": 1, "effect_pp": 2.0,
             "ci_pp": [-1.0, 5.0], "p": 0.2},
            {"key": "top_score", "h": 20, "sign": -1, "effect_pp": -4.0,
             "ci_pp": [-7.0, -1.0], "p": 0.01},
        ]}, ensure_ascii=False), encoding="utf-8")
        out = P.pool_audit(p)
        s.check("1 组", out["meta"]["n_groups"] == 1, str(out["meta"]))
        s.check("k=2", out["rows"][0]["k"] == 2, str(out["rows"]))
        s.check("sign 归一后为正", out["rows"][0]["pooled_pp"] > 0, str(out["rows"]))
        s.check("JSON 严格", bool(json.dumps(out, ensure_ascii=False, allow_nan=False)))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
