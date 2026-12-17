# -*- coding: utf-8 -*-
"""P15 短视界扫描契约测试（workbench.research.shorthorizon_scan）。

断言面（修订版 R1，预登记清单补齐）：
1. panel_v4_h1h3h5.json 存在且 15 格（Track A 3 + Track B 12：div20/margin_participation/qschsl/dgz）；
2. Track A crowding_share h=1 BH q<0.05 且 mean IC<0（反转方向）；
3. Track A MDE-pass 全 0（效应量低于实用阈值）；
4. Track B 12 格全 BH q>=0.05（div20 h5 IC 正向但 p=0.13 未过门禁；其余 p>=0.2）；
5. summary 计数与逐格一致；
6. trial_log T_V4_P15-<month>-R1 failure_mode=power_insufficient；历史初版保留不删；
7. 幂等：无 force 重跑不重写、trial 不重复。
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
from workbench.research import shorthorizon_scan as SH  # noqa: E402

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
    entry_id = f"T_V4_P15-{month}-R1"
    jf = Path(DATA) / "research" / "shorthorizon" / "panel_v4_h1h3h5.json"
    trial_p = Path(DATA) / "trial_log.json"

    out = SH.run(force=True)
    check("written=True", out["written"] is True, str(out))
    check("json 存在", jf.exists())

    payload = json.loads(jf.read_text(encoding="utf-8"))
    cells = payload["cells"]
    check("15 格齐全", len(cells) == 15, str(len(cells)))
    track_a = [c for c in cells if c["track"] == "A_xsect"]
    track_b = [c for c in cells if c["track"] == "B_market_ts"]
    check("Track A=3 Track B=12", len(track_a) == 3 and len(track_b) == 12,
          f"A={len(track_a)} B={len(track_b)}")
    tb_factors = {c["factor"] for c in track_b}
    check("Track B 含预登记 4 因子", tb_factors == {"div20", "margin_participation", "qschsl", "dgz"},
          str(tb_factors))

    h1 = next((c for c in track_a if c["h"] == 1), None)
    check("crowding_share h=1 存在", h1 is not None)
    if h1:
        check("h=1 BH q<0.05", h1["q"] < 0.05, str(h1["q"]))
        check("h=1 mean IC<0 反转方向", h1["mean_ic"] < 0, str(h1["mean_ic"]))
        check("h=1 MDE-pass=False", h1["mde_pass"] is False, str(h1["mde_pass"]))
        check("h=1 holdout 同号", h1["holdout_same_sign"] is True)

    mde_pass_a = sum(1 for c in track_a if c["mde_pass"])
    check("Track A MDE-pass 全 0", mde_pass_a == 0, str(mde_pass_a))

    check("Track B 无 BH q<0.05 格", all(c["sig_q05"] is False for c in track_b),
          str([(c["factor"], c["h"], c["q"]) for c in track_b if c["sig_q05"]]))
    for c in track_b:
        if c["factor"] == "div20" and c["h"] == 5:
            check("div20 h5 IC>0 但不显著", c["mean_ic"] > 0 and c["p"] >= 0.05, str((c["mean_ic"], c["p"])))
        else:
            check(f"Track B {c['factor']} h{c['h']} p>0.05", c["p"] > 0.05, str(c["p"]))

    s = payload["summary"]
    check("summary n_cells=15", s["n_cells"] == 15, str(s))
    check("summary n_mde_pass_a=0", s["n_mde_pass_a"] == 0, str(s))
    check("summary n_sig_q05_a=1", s["n_sig_q05_a"] == 1, str(s))
    check("summary n_sig_q05_b=0", s["n_sig_q05_b"] == 0, str(s))
    check("summary any_sig=True", s["any_sig"] is True)

    entries = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    te = [e for e in entries if e.get("id") == entry_id]
    check("trial_log 条目恰一条", len(te) == 1, str(len(te)))
    if te:
        check("failure_mode=power_insufficient", te[0].get("failure_mode") == "power_insufficient",
              str(te[0].get("failure_mode")))
    check("历史初版条目仍在", any(e.get("id") == f"T_V4_P15-{month}" for e in entries))

    out2 = SH.run(force=False)
    check("幂等重跑 written=False", out2["written"] is False, str(out2))
    entries2 = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("幂等 trial 不重复", [e.get("id") for e in entries2].count(entry_id) == 1)

    print(f"[summary] cells={len(cells)} trackA_mde_pass={mde_pass_a} trackA_sig={s['n_sig_q05_a']} "
          f"trackB_sig={s['n_sig_q05_b']} same_sign={s['n_holdout_same_sign']} fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
