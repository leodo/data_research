# -*- coding: utf-8 -*-
"""P12 顶底标签 lead-lag 验证契约测试（workbench.research.trigger_leadlag_labels）。

断言面：
1. leadlag_labels.json 存在且 20 组合（5 触发器 × 4 标签）齐全；
2. 每组合 ks 含 5 个 k 值结果，lift/hit_rate_label/p 字段存在；
3. 标签事件数 botD/topD≈40/41、botC/topC≈182/190（审计基准率对账）；
4. summary 计数与逐组合判定一致；
5. trial_log T_V4_P12-<month>-R1 failure_mode=not_applicable（历史初版条目保留不删）；
6. 幂等：无 force 重跑不重写、trial 不重复；
7. 敏感性 sanity：cn_stress hit_rate_all 随 k 单调不减且 k=20 时接近 1（持续性触发器基线应高），
   若 k=1 时 hit_rate_all 已=1.0 则指标退化需披露。
零网络；用真实 DATA。
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench.paths import DATA  # noqa: E402
from workbench.research import trigger_leadlag_labels as TL  # noqa: E402

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  PASS  {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL  {name}  {detail}")


def main() -> int:
    today = date.today()
    month = f"{today.year}-{today.month:02d}"
    entry_id = f"T_V4_P12-{month}-R1"
    jf = Path(DATA) / "research" / "leadlag_trigger_labels" / "leadlag_labels.json"
    trial_p = Path(DATA) / "trial_log.json"

    out = TL.run(force=True)
    check("leadlag written=True", out["written"] is True, str(out))
    check("json 存在", jf.exists())

    payload = json.loads(jf.read_text(encoding="utf-8"))
    results = payload["results"]
    check("20 组合齐全", len(results) == 20, str(len(results)))
    triggers_seen = {r["trigger"] for r in results}
    labels_seen = {r["label"] for r in results}
    check("5 触发器覆盖", triggers_seen == {"cn_stress", "divergence_h20", "lefttail_hv_margin",
                                            "industry_ret_dispersion", "iv_inversion"}, str(triggers_seen))
    check("4 标签覆盖", labels_seen == {"botD", "topD", "botC", "topC"}, str(labels_seen))

    for r in results:
        ks = r.get("ks", [])
        check(f"{r['trigger']}×{r['label']} ks=5", len(ks) == 5, str(len(ks)))
        for x in ks:
            check(f"{r['trigger']}×{r['label']} k{x['k']} lift字段存在", "lift" in x)
        if ks:
            check(f"{r['trigger']}×{r['label']} k5 Wilson CI 非空",
                  ks[2].get("hit_wilson_lo") is not None and ks[2].get("hit_wilson_hi") is not None,
                  str((ks[2].get("hit_wilson_lo"), ks[2].get("hit_wilson_hi"))))

    lab = payload["labels"]
    check("botD/topD ≈40/41", 35 <= lab.get("botD", 0) <= 45 and 35 <= lab.get("topD", 0) <= 45,
          str(lab))
    check("botC/topC ≈182/190", 150 <= lab.get("botC", 0) <= 210 and 150 <= lab.get("topC", 0) <= 210,
          str(lab))

    s = payload["summary"]
    check("summary n_combs=20", s["n_combs"] == 20, str(s))
    check("summary 计数一致", s["n_candidate"] + s["n_weak"] + s["n_no_structure"] == 20, str(s))
    check("summary n_candidate=2（均 cn_stress）", s["n_candidate"] == 2, str(s))
    cand_trigs = {r["trigger"] for r in results if r.get("verdict", "").startswith("择时触发器候选")}
    check("候选仅 cn_stress", cand_trigs == {"cn_stress"}, str(cand_trigs))
    for r in results:
        if r.get("verdict", "").startswith("择时触发器候选"):
            check(f"{r['label']} 候选同号", r.get("same_sign_k5") is True, str(r.get("same_sign_k5")))

    entries = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    te = [e for e in entries if e.get("id") == entry_id]
    check("trial_log 条目恰一条", len(te) == 1, str(len(te)))
    if te:
        check("failure_mode=not_applicable", te[0].get("failure_mode") == "not_applicable")

    # 敏感性 sanity：cn_stress hit_rate_all 随 k 单调不减
    cn_bot = next((r for r in results if r["trigger"] == "cn_stress" and r["label"] == "botD"), None)
    if cn_bot and cn_bot.get("ks"):
        ha = [(x["k"], x.get("hit_rate_all")) for x in cn_bot["ks"] if x.get("hit_rate_all") is not None]
        if len(ha) >= 2:
            vals = [v for _, v in sorted(ha)]
            check("cn_stress hit_rate_all 随 k 单调不减", all(vals[i] <= vals[i + 1] + 1e-9 for i in range(len(vals) - 1)),
                  str(ha))
            if vals[0] >= 0.999:
                print(f"  WARN  cn_stress hit_rate_all@k1={vals[0]:.3f} 已近饱和，触发器持续性导致指标退化，lift 判别力有限")

    out2 = TL.run(force=False)
    check("幂等重跑 written=False", out2["written"] is False, str(out2))
    entries2 = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("幂等 trial 不重复", [e.get("id") for e in entries2].count(entry_id) == 1)

    print(f"[summary] labels={lab} summary={s} fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
