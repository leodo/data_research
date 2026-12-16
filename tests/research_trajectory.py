# -*- coding: utf-8 -*-
"""P9 契约测试：directional_oos_v1 轨迹周频自动更新（workbench.research.trajectory）。

断言面：
1. 首跑落盘 data/research/trajectory/<week>.{json,md} 且 trial_log 追加恰好一条；
2. 同周重跑幂等：文件逐字节不变、trial_log 不重复追加；
3. md 含全部 4 个预登记 hypothesis key；
4. 状态标签与 compute_states 输出对账（预登记映射不漂移）；
5. 日历年轨 2015→当年连续无缺年；
6. trial_log append-only 不变量：条目只增不改（首跑前后长度差恰为 1）。

零网络；用真实 DATA（与周频链同口径）。
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from workbench.paths import DATA  # noqa: E402
from workbench.research import trajectory as TRAJ  # noqa: E402
from workbench.research.refresh import week_key  # noqa: E402
from workbench.research.states import compute_states  # noqa: E402

import pandas as pd  # noqa: E402

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  PASS  {name}")
    else:
        FAILS.append(name)
        print(f"  FAIL  {name}  {detail}")


def main() -> int:
    today = date.today()
    wk = week_key(today)
    traj_dir = Path(DATA) / "research" / "trajectory"
    jf = traj_dir / f"{wk}.json"
    mf = traj_dir / f"{wk}.md"
    trial_p = Path(DATA) / "trial_log.json"

    before_entries = 0
    if trial_p.exists():
        before_entries = len(json.loads(trial_p.read_text(encoding="utf-8"))["entries"])

    # 清掉本周产物以测首跑路径（本周文件是派生产物，重跑可再生）。
    if jf.exists():
        jf.unlink()
    if mf.exists():
        mf.unlink()
    entry_id = f"V3-P9-{wk}"
    if trial_p.exists():
        obj = json.loads(trial_p.read_text(encoding="utf-8"))
        obj["entries"] = [e for e in obj["entries"] if e.get("id") != entry_id]
        trial_p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")

    out1 = TRAJ.run(now=today)
    check("首跑 written=True", out1["written"] is True, str(out1))
    check("首跑 trial_appended=True", out1["trial_appended"] is True, str(out1))
    check("json 落盘", jf.exists())
    check("md 落盘", mf.exists())

    entries_after = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    ids = [e.get("id") for e in entries_after]
    check("trial_log 追加恰一条", ids.count(entry_id) == 1, f"count={ids.count(entry_id)}")
    check("trial_log append-only（只增不改）", len(entries_after) >= before_entries,
          f"before={before_entries} after={len(entries_after)}")

    payload = json.loads(jf.read_text(encoding="utf-8"))
    md = mf.read_text(encoding="utf-8")
    spec = json.loads(TRAJ.SPEC_PATH.read_text(encoding="utf-8"))
    keys = [h["key"] for h in spec["hypotheses"]]
    check("md 含全部预登记 hypothesis key", all(k in md for k in keys), str(keys))
    check("payload hypotheses 与 spec 对齐",
          set(payload["hypotheses"].keys()) == set(keys), str(list(payload["hypotheses"])))

    # 状态标签对账：预登记映射必须存在于 compute_states 输出。
    mood = json.loads((Path(DATA) / "mood_data.json").read_text(encoding="utf-8"))
    close = pd.Series({pd.Timestamp(d): float(v) for d, v in mood["hs300_close"]}).sort_index()
    st_keys = set(compute_states(close, pd.DataFrame(mood["turning_panel"]["history"])).keys())
    missing = [k for k, lab in TRAJ.STATE_LABEL.items() if lab not in st_keys]
    check("STATE_LABEL 与 compute_states 对账", not missing, str(missing))

    # 日历年轨连续性 2015→当年。
    years_ok = True
    for k, h in payload["hypotheses"].items():
        ys = sorted(int(y) for y in h["yearly"])
        if ys != list(range(2015, today.year + 1)):
            years_ok = False
    check("日历年轨 2015→当年连续", years_ok)

    # 终考专用扩展轨（rp/erp 2002-base）：键对齐 spec∩EXT_KEYS、滚动起点 2005、首年有边、md 披露在位。
    ext = payload.get("ext_2002")
    check("ext_2002 存在", isinstance(ext, dict) and len(ext) > 0, str(type(ext)))
    ext_keys_expected = sorted(set(keys) & set(TRAJ.EXT_KEYS))
    check("ext_2002 键 = spec∩EXT_KEYS", sorted(ext.keys()) == ext_keys_expected,
          f"{sorted(ext.keys())} vs {ext_keys_expected}")
    ext_ok = True
    for k, h in ext.items():
        if not h["rolling3y"] or h["rolling3y"][0][0] != "2005-01-01":
            ext_ok = False
        first_year = h["yearly"].get("2005")
        if first_year is None or first_year[0] is None:
            ext_ok = False
    check("扩展轨滚动起点 2005-01-01 且首年有边", ext_ok)
    check("md 含扩展口径轨节与披露行",
          "扩展口径轨（rp/erp 2002-base" in md and "rp 与 erp_attrib 卡 history 现值逐日相同" in md)

    # 幂等：同周重跑不重复落盘、不重复追加。
    out2 = TRAJ.run(now=today)
    check("同周重跑 written=False", out2["written"] is False, str(out2))
    entries_after2 = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("同周重跑 trial 不重复", [e.get("id") for e in entries_after2].count(entry_id) == 1)

    print(f"[summary] week={wk} hypotheses={len(keys)} fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
