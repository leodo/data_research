# -*- coding: utf-8 -*-
"""P2c 跨截面标准化对照实验契约测试（workbench.research.cross_section_xsect_z）。

断言面：
1. panel_v3_xsect_zscore.json 存在且 6 格（3 轨 × h{20,60}）；
2. 每格必备键 mean_ic/p/q/n_days/train_p/holdout_p/holdout_same_sign/seed；
3. method_artifact_confirmed 为布尔；verdict_detail 2 条（h20/h60）；
4. trial_log 含 T_V3_P2C_XSECT_Z-<month> 条目且 failure_mode 在枚举内 + confounder_detail 非空；
5. 幂等：同月重跑不重复追加 trial_log；
6. panel_v3.json 存在时 prod_compare 非空且含 h20/h60 两行；
7. method_artifact_confirmed=True 时 verdict_detail 至少一条含 sign_flip=True；
   =False 时三轨符号一致且均不显著（q>=0.05）。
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
from workbench.research import cross_section_xsect_z as XZ  # noqa: E402

FAILS = []
FM_ENUM = {"true_null", "data_confounded", "method_artifact",
           "power_insufficient", "regime_dependent", "not_applicable"}


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  PASS  {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL  {name}  {detail}")


def main() -> int:
    today = date.today()
    month = f"{today.year}-{today.month:02d}"
    entry_id = f"T_V3_P2C_XSECT_Z-{month}"
    jf = Path(DATA) / "research" / "cross_section" / "panel_v3_xsect_zscore.json"
    trial_p = Path(DATA) / "trial_log.json"

    # 强制重跑保证产物新鲜（幂等由 trial append 层保证）
    # 先清掉同月条目使 trial_appended=True 可测（月域诊断条目，force 重写合规）
    if trial_p.exists():
        _o = json.loads(trial_p.read_text(encoding="utf-8"))
        _o["entries"] = [e for e in _o.get("entries", []) if e.get("id") != entry_id]
        trial_p.write_text(json.dumps(_o, ensure_ascii=False, indent=1), encoding="utf-8")
    out = XZ.run(now=today, force=True)
    check("实验落盘 written=True", out["written"] is True, str(out))
    check("trial_appended=True（首跑）", out["trial_appended"] is True, str(out))
    check("json 存在", jf.exists())

    payload = json.loads(jf.read_text(encoding="utf-8"))
    cells = payload["cells"]
    check("6 格（3 轨 × h{20,60}）", len(cells) == 6, str(len(cells)))
    tracks = {c["track"] for c in cells}
    check("三轨齐全", tracks == {"A_within_industry_pct", "B_xsect_zscore_of_pct",
                                 "C_xsect_zscore_raw"}, str(tracks))
    hs = sorted({c["h"] for c in cells})
    check("horizons == {20,60}", hs == [20, 60], str(hs))

    req_keys = ("mean_ic", "p", "q", "n_days", "train_p", "holdout_p",
                "holdout_same_sign", "seed")
    missing = [c["track"] + f"|h{c['h']}" for c in cells
               if any(k not in c for k in req_keys)]
    check("每格必备键齐全", not missing, str(missing[:5]))

    check("method_artifact_confirmed 为布尔", isinstance(payload["method_artifact_confirmed"], bool))
    vd = payload.get("verdict_detail") or []
    check("verdict_detail 2 条", len(vd) == 2, str(len(vd)))

    if payload["method_artifact_confirmed"]:
        has_flip = any("sign_flip=True" in v for v in vd)
        check("artifact 确认时至少一条 sign_flip=True", has_flip, str(vd))
    else:
        # 三轨符号一致且均不显著
        for h in (20, 60):
            ic_h = [c["mean_ic"] for c in cells if c["h"] == h]
            q_h = [c["q"] for c in cells if c["h"] == h]
            signs = {1 if x > 0 else (-1 if x < 0 else 0) for x in ic_h if x is not None}
            check(f"h{h} 三轨符号一致", len(signs) <= 1, str(signs))
            check(f"h{h} 三轨均不显著 q>=0.05", all(q >= 0.05 for q in q_h), str(q_h))

    # prod_compare
    pv3 = Path(DATA) / "research" / "cross_section" / "panel_v3.json"
    if pv3.exists():
        pc = payload.get("prod_compare")
        check("panel_v3.json 存在时 prod_compare 非空", bool(pc), str(pc))
        if pc:
            check("prod_compare 含 h20/h60", {r["h"] for r in pc} == {20, 60}, str(pc))

    # trial_log 条目
    entries = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    te = [e for e in entries if e.get("id") == entry_id]
    check("trial_log 含实验条目恰一条", len(te) == 1, str(len(te)))
    if te:
        e = te[0]
        check("failure_mode 在枚举内", e.get("failure_mode") in FM_ENUM, str(e.get("failure_mode")))
        check("confounder_detail 非空", bool(str(e.get("confounder_detail", "")).strip()))
        check("failure_mode 与 artifact 判定一致",
              (e.get("failure_mode") == "method_artifact") == payload["method_artifact_confirmed"],
              f"entry={e.get('failure_mode')} payload={payload['method_artifact_confirmed']}")

    # 幂等重跑
    out2 = XZ.run(now=today, force=False)
    check("同月重跑 written=False", out2["written"] is False, str(out2))
    entries2 = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("同月重跑 trial 不重复", [e.get("id") for e in entries2].count(entry_id) == 1)

    print(f"[summary] month={month} cells={len(cells)} artifact={payload['method_artifact_confirmed']} fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
