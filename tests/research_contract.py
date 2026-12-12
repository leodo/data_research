# -*- coding: utf-8 -*-
"""R5 契约：catalog 赔率需求分级 ↔ 研究引擎 audit 产物。

运行：python -m tests.research_contract
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research import registry as RB
from workbench.research import verdict as V
from workbench.review import catalog as CAT
from workbench.review.contract import SectionContext
from workbench.review.sections import audit as AU
from workbench.review.sections import evidence

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / "data" / "odds_audit.json"


def main() -> int:
    s = Suite("research contract")

    s.section("1/3 catalog odds_scope")
    s.check("scope 值合法",
            all(v in ("none", "weak", "strong") for v in CAT.ODDS_SCOPE.values()),
            str(set(CAT.ODDS_SCOPE.values())))
    s.check("odds!=0 一律 strong",
            all(CAT.odds_scope(x.key) == "strong" for x in CAT.SPECS if x.odds))
    s.check("strong 都在 catalog",
            all(k in CAT.BY_KEY for k, v in CAT.ODDS_SCOPE.items() if v == "strong"))
    s.check("未知 key -> none", CAT.odds_scope("__none__") == "none")
    s.check("legacy 5 条仍非零",
            all(CAT.BY_KEY[k].odds != 0 for k in CAT.ODDS_VERIFIED_KEYS))

    s.section("2/3 audit 产物（有 data/ 才跑）")
    if not AUDIT.exists():
        print("  SKIP  无 data/odds_audit.json（CI 正常）")
        return s.finish()
    obj = json.loads(AUDIT.read_text(encoding="utf-8"))
    s.check("schema_version=1", obj.get("schema_version") == 1, str(obj.get("schema_version")))
    meta = obj.get("meta") or {}
    for k in ("experiment", "as_of", "spec_sha1", "data_sha1", "n_cells",
              "n_tested", "n_gated", "n_verified"):
        s.check(f"meta 含 {k}", k in meta)
    rows = obj.get("results") or []
    s.check("results 非空", bool(rows), str(len(rows)))
    need = {"key", "h", "sign", "n", "effect_pp", "ci_pp", "p", "q",
            "n_eff", "mde_group_pp", "status", "reason", "balance", "min_effect_pp"}
    s.check("结果字段齐全", all(need <= set(r) for r in rows))
    s.check("status 合法", all(r["status"] in V.VERDICTS for r in rows),
            str({r["status"] for r in rows}))
    bad_keys = [r["key"] for r in rows if r["key"] not in RB.BY_KEY]
    s.check("audit key 可在研究注册表解析", not bad_keys, str(bad_keys))
    strong = {k for k, v in CAT.ODDS_SCOPE.items() if v == "strong"}
    missing = sorted(strong - {r["key"] for r in rows})
    s.check("strong 全部有 audit 覆盖", not missing, str(missing))
    verified = [r for r in rows if r["status"] == "verified"]
    s.check("verified 的 sign 非零", all(r["sign"] in (-1, 1) for r in verified))
    s.check("verified 的 q<0.05",
            all(r["q"] is not None and r["q"] < 0.05 for r in verified))
    s.check("verified 有 n_eff/MDE",
            all(r["n_eff"] and r["mde_group_pp"] is not None for r in verified))
    s.check("verified 的 wf_pass=True", all(r.get("wf_pass") is True for r in verified))
    s.check("verified 的 placebo_ok=True", all(r.get("placebo_ok") is True for r in verified))
    s.check("n_verified 与 results 一致",
            meta.get("n_verified") == len(verified),
            f'{meta.get("n_verified")} vs {len(verified)}')

    # C2（2026-12-12）：walkforward 产物此前把统计结论只埋在内层
    # payload["walkforward"]，读者在顶层找不到 n_folds/oos_hit_rate 而误判
    # 「R7 空转」（连作者本人都读错层）。此处锁定顶层摘要与内层恒等。
    WF = AUDIT.parent / "research" / "directional" / "walkforward.json"
    if not WF.exists():
        print("  SKIP  无 data/research/directional/walkforward.json（CI 正常）")
    else:
        wf = json.loads(WF.read_text(encoding="utf-8"))
        inner = wf.get("walkforward") or {}
        for k in ("n_folds", "n_candidates", "oos_hit_rate",
                  "mean_oos_edge_pp", "mean_train_edge_pp", "decay_pp",
                  "anchor_match_rate"):
            s.check(f"walkforward 顶层摘要 {k} 与内层恒等",
                    k in wf and wf[k] == inner.get(k),
                    f"top={wf.get(k)} inner={inner.get(k)}")
        fs = wf.get("fold_summary") or []
        s.check("walkforward fold_summary 条数=内层 folds",
                len(fs) == len(inner.get("folds") or []),
                f"{len(fs)} vs {len(inner.get('folds') or [])}")
        if fs and inner.get("folds"):
            s.check("fold_summary 逐折与内层一致",
                    all(a["fold"] == b.get("fold")
                        and a["mean_oos_edge_pp"] == b.get("mean_oos_edge_pp")
                        for a, b in zip(fs, inner["folds"])),
                    str([(a.get("fold"), a.get("mean_oos_edge_pp")) for a in fs]))
        s.check("_schema 已升至 2（顶层摘要版）", wf.get("_schema") == 2,
                str(wf.get("_schema")))

    s.section("3/3 evidence 五态映射")
    dates = pd.bdate_range("2025-01-01", periods=80)
    frame = pd.DataFrame({
        "below_net_ratio": np.linspace(1.0, 2.0, 80),
        "adv_share": np.linspace(40.0, 60.0, 80),
    }, index=dates)
    ctx = SectionContext(
        frame=frame, specs=CAT.SPECS, lineage=[], turning=pd.DataFrame(), reports={},
        as_of=dates[-1],
        raw={"odds_audit": {"results": [{
            "key": "below_net_ratio", "h": 20, "status": "insufficient", "sign": 1,
            "effect_pp": -1.7, "q": None, "n_eff": 131.0, "mde_group_pp": 3.1,
            "reason": "尾部分组不平衡",
        }], "meta": {"n_verified": 0, "experiment": "test", "spec_sha1": "x"}}},
    )
    out = evidence.build(ctx)
    rows = {r["key"]: r for r in out["rows"]}
    s.check("audit insufficient 映射",
            rows["below_net_ratio"]["odds_state"] == "insufficient",
            rows["below_net_ratio"]["odds_state"])
    s.check("label 样本不足", rows["below_net_ratio"]["odds_label"] == "样本不足",
            rows["below_net_ratio"]["odds_label"])
    s.check("scope none -> n/a", rows["adv_share"]["odds_state"] == "n/a",
            rows["adv_share"]["odds_state"])
    s.check("n/a 标签", rows["adv_share"]["odds_label"] == "状态量·不适用",
            rows["adv_share"]["odds_label"])
    s.check("state_counts 求和一致",
            sum(out["odds_state_counts"].values()) == len(out["rows"]),
            f'{sum(out["odds_state_counts"].values())} vs {len(out["rows"])}')

    a = AU.build(ctx)
    s.check("audit 章节有行", a["available"] and len(a["rows"]) == 1, str(a.get("meta")))
    s.check("audit counts insufficient", a["counts"]["insufficient"] == 1,
            str(a.get("counts")))
    empty_ctx = SectionContext(
        frame=frame, specs=CAT.SPECS, lineage=[], turning=pd.DataFrame(),
        reports={}, as_of=dates[-1], raw={})
    s.check("缺 audit 时降级不崩", AU.build(empty_ctx)["available"] is False)

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
