# -*- coding: utf-8 -*-
"""stop_rule 修订规则演练契约测试（workbench.research.stoprule_rehearsal）。

断言面：
1. 首跑落盘 data/research/stoprule_rehearsal/<month>.{json,md} 且 trial_log 追加恰一条；
2. 同月重跑幂等：不重复落盘、不重复追加；
3. payload 4 hypotheses × 子格（上涨/下跌）年轨 2015→当年连续；
4. 整格年轨与 trajectory 周频产物逐字一致（同机器同参数不漂移）；
5. flip_trigger 逻辑合成用例：翻转+n≥100 触发、无翻转不触发、剔除年生效；
6. md 含旧规则/修订规则对照行。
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
from workbench.research import stoprule_rehearsal as SR  # noqa: E402
from workbench.research.trajectory import _spec_path  # noqa: E402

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
    rev_dir = Path(DATA) / "research" / "stoprule_rehearsal"
    jf = rev_dir / f"{month}.json"
    mf = rev_dir / f"{month}.md"
    trial_p = Path(DATA) / "trial_log.json"
    entry_id = f"V3-REHEARSAL-{month}"

    if jf.exists():
        jf.unlink()
    if mf.exists():
        mf.unlink()
    if trial_p.exists():
        obj = json.loads(trial_p.read_text(encoding="utf-8"))
        obj["entries"] = [e for e in obj["entries"] if e.get("id") != entry_id]
        trial_p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")

    out1 = SR.run(now=today)
    check("首跑 written=True", out1["written"] is True, str(out1))
    check("首跑 trial_appended=True", out1["trial_appended"] is True, str(out1))
    check("json/md 落盘", jf.exists() and mf.exists())

    entries = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("trial_log 追加恰一条", [e.get("id") for e in entries].count(entry_id) == 1)

    payload = json.loads(jf.read_text(encoding="utf-8"))
    md = mf.read_text(encoding="utf-8")
    spec = json.loads(_spec_path(None).read_text(encoding="utf-8"))
    keys = [h["key"] for h in spec["hypotheses"]]
    check("payload hypotheses == spec 4 键", set(payload["hypotheses"]) == set(keys),
          str(list(payload["hypotheses"])))

    years_ok = True
    for k, h in payload["hypotheses"].items():
        for sub in ("上涨", "下跌"):
            ys = sorted(int(y) for y in h["sub_cells"][sub]["yearly"])
            if ys != list(range(2015, today.year + 1)):
                years_ok = False
    check("子格年轨 2015→当年连续", years_ok)

    # 整格年轨与 trajectory 产物一致
    traj_files = sorted((Path(DATA) / "research" / "trajectory").glob("*.json"))
    tp = json.loads(traj_files[-1].read_text(encoding="utf-8"))
    same = all(payload["hypotheses"][k]["old_rule_whole_cell"]["yearly"] == tp["hypotheses"][k]["yearly"]
               for k in keys)
    check("整格年轨与 trajectory 产物逐字一致", same)

    # flip_trigger 合成用例
    syn = {"2015": [10.0, 250], "2016": [-12.0, 250], "2017": [-11.0, 250]}
    check("合成翻转触发检测", len(SR._flip_trigger(syn)) == 1)
    syn2 = {"2015": [10.0, 250], "2016": [12.0, 250], "2017": [11.0, 250]}
    check("合成无翻转不触发", len(SR._flip_trigger(syn2)) == 0)
    syn3 = {"2018": [10.0, 250], "2019": [-12.0, 250], "2020": [-11.0, 250]}
    check("剔除年生效（2018/2019 翻转被剔）", len(SR._flip_trigger(syn3, exclude=("2018", "2019"))) == 0)
    syn4 = {"2015": [10.0, 50], "2016": [-12.0, 50]}
    check("n<100 不触发", len(SR._flip_trigger(syn4)) == 0)

    check("md 含旧规则/修订规则对照行",
          "旧规则整格触发" in md and "修订规则触发" in md)

    out2 = SR.run(now=today)
    check("同月重跑 written=False", out2["written"] is False, str(out2))
    entries2 = json.loads(trial_p.read_text(encoding="utf-8"))["entries"]
    check("同月重跑 trial 不重复", [e.get("id") for e in entries2].count(entry_id) == 1)

    print(f"[summary] month={month} hypotheses={len(keys)} fails={len(FAILS)}")
    if FAILS:
        print("FAILED:", "; ".join(FAILS))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
