# -*- coding: utf-8 -*-
"""R1 注册表契约：canonical key、别名、原生频率、L0 覆盖。

运行：python -m tests.research_registry
"""
from __future__ import annotations

import json
from pathlib import Path

from tests._harness import Suite
from workbench.research import registry as R
from workbench.review.catalog import SPECS as REVIEW_SPECS

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    s = Suite("research registry")

    s.section("1/3 canonical 与覆盖")
    review_keys = {x.key for x in REVIEW_SPECS}
    s.check("review 序列全部是 canonical", review_keys <= set(R.BY_KEY),
            str(sorted(review_keys - set(R.BY_KEY))))
    s.check("L0 28 个 key 全部可解析", len(R.L0_KEYS) == 28, str(len(R.L0_KEYS)))
    unresolved = [k for k in R.L0_KEYS if k not in R.BY_KEY and k not in R.ALIASES]
    s.check("L0 key 无遗漏", not unresolved, str(unresolved))
    s.check("canonical 数量 = 63 + 8", len(R.SPECS) == 71, str(len(R.SPECS)))
    s.check("BY_KEY 与 SPECS 一致", len(R.BY_KEY) == len(R.SPECS))

    s.section("2/3 别名与解析")
    s.check("alias 不撞 canonical", not (set(R.ALIASES) & set(R.BY_KEY)),
            str(sorted(set(R.ALIASES) & set(R.BY_KEY))))
    s.check("alias 唯一", len(R.ALIASES) == len(set(R.ALIASES)))
    s.check("below_net -> below_net_ratio",
            R.resolve("below_net").key == "below_net_ratio")
    s.check("rp -> erp", R.resolve("rp").key == "erp")
    s.check("mcclellan -> mcc_osc", R.resolve("mcclellan").key == "mcc_osc")
    s.check("canonical 幂等", R.resolve("hs300").key == "hs300"
            and R.canonical_key("hs300") == "hs300")
    try:
        R.resolve("__no_such_key__")
        ok, detail = False, "未抛错"
    except KeyError:
        ok, detail = True, ""
    s.check("未知 key 抛 KeyError", ok, detail)
    s.check("freq 合法", all(x.freq in ("D", "W", "M") for x in R.SPECS))
    s.check("lag 非负", all(x.lag >= 0 for x in R.SPECS))
    s.check("field 非空", all(x.file and x.field for x in R.SPECS))

    s.section("3/3 与生产矩阵对账（有 data/ 才跑）")
    fm = ROOT / "data" / "factor_matrix.json"
    if fm.exists():
        obj = json.loads(fm.read_text(encoding="utf-8"))
        keys = [f["key"] for f in obj["factors"]]
        bad = [k for k in keys if k not in R.BY_KEY and k not in R.ALIASES]
        s.check(f"factor_matrix {len(keys)} 个 key 可解析", not bad, str(bad))
    else:
        print("  SKIP  无 data/factor_matrix.json（CI 正常）")

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
