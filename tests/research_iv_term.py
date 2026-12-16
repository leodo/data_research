# -*- coding: utf-8 -*-
"""V3/P7 IV 期限结构契约测试：覆盖审计计数 / 门槛判定三边界 / 斜率公式验算 / circular_shift 确定性。

运行：python -m tests.research_iv_term
口径锚：docs/research/V3_P7_iv_term.md §预登记；数据锚：data/research/iv_term/audit.json。
降级路径下本测试仍须绿（门槛判定逻辑与公式单测不依赖过门槛结果）。
"""
from __future__ import annotations

import gzip
import json
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite, read_json
from workbench import option_core as oc
from workbench.research import stats as S
from workbench.research.iv_term import (
    HS300_CODES,
    MIN_CONTINUOUS,
    MIN_TIERS,
    OUT_DIR,
    decide_threshold,
    slope_from_rows,
)

AUDIT = OUT_DIR / "audit.json"
TERMSLOPE = OUT_DIR / "termslope.json"
TRIAL = OUT_DIR / "trial_entry.json"


def _independent_day_counts(date_s: str) -> dict:
    """独立于 iv_term 模块的 gz 读取与 distinct expiry 计数（防共享代码自证）。"""
    eod = Path(oc.EOD)
    base = eod / f"{date_s}.json"
    gz = eod / f"{date_s}.json.gz"
    if base.exists():
        obj = json.loads(base.read_text(encoding="utf-8"))
    elif gz.exists():
        with gzip.open(gz, "rt", encoding="utf-8") as f:
            obj = json.load(f)
    else:
        raise FileNotFoundError(date_s)
    rows = obj.get("rows") or []
    out = {}
    for c in HS300_CODES:
        out[c] = len({str(r["expiry"]) for r in rows
                      if r.get("underlying") == c and r.get("expiry")})
    return out


def main() -> int:
    s = Suite("research iv_term (V3/P7)")

    # ---------------------------------------------------------------- 1 覆盖审计计数断言
    s.section("1/4 覆盖审计：抽样 5 日 distinct expiry 数独立复算一致")
    audit = read_json(AUDIT)
    sample = audit["sample_days"]
    s.check("抽样日数=5", len(sample) == 5, str(len(sample)))
    all_ok = True
    for date_s, per_c in sample.items():
        indep = _independent_day_counts(date_s)
        for c in HS300_CODES:
            if indep[c] != per_c.get(c):
                all_ok = False
                s.check(f"{date_s}/{c} 计数一致", False,
                        f"indep={indep[c]} audit={per_c.get(c)}")
    s.check("5 日 × 3 标的 distinct expiry 计数全部一致", all_ok)
    s.check("审计 parse_fail 为空", audit["meta"]["parse_fail"] == [],
            str(audit["meta"]["parse_fail"]))
    files = oc.iter_day_files(oc.EOD)
    s.check("审计日档总数与目录一致", audit["meta"]["n_files"] == len(files),
            f"{audit['meta']['n_files']} vs {len(files)}")
    s.check("审计日期范围与目录一致",
            audit["meta"]["date_range"] == [files[0][0], files[-1][0]])

    # ---------------------------------------------------------------- 2 门槛判定逻辑单测
    s.section("2/4 门槛判定三边界 + 边界值")
    ok, _ = decide_threshold(600, 600)
    s.check("通过：连续 600 ≥ 500", ok)
    bad1, r1 = decide_threshold(200, 200)
    s.check("连续窗不足：200 < 500 → False 且原因含「连续窗不足」",
            not bad1 and "连续窗不足" in r1, r1)
    bad2, r2 = decide_threshold(0, 0)
    s.check("档位不足：ge3 天数=0 → False 且原因含「档位不足」",
            not bad2 and "档位不足" in r2, r2)
    s.check("边界值 499 → False", decide_threshold(499, 499)[0] is False)
    s.check("边界值 500 → True", decide_threshold(500, 500)[0] is True)
    # 审计与判定函数自洽：threshold.passed == decide_threshold(primary 数字)
    prim = audit["threshold"]["primary_underlying"]
    pu = audit["per_underlying"][prim]
    s.check("审计判定与纯函数自洽",
            audit["threshold"]["passed"] == decide_threshold(
                pu["max_consecutive_ge3"], pu["days_ge3"])[0])
    s.check("主标的=最长连续窗最大者",
            prim == max(audit["per_underlying"],
                         key=lambda c: audit["per_underlying"][c]["max_consecutive_ge3"]))
    s.check("门槛常量与预登记一致（≥3 档、≥500 天）",
            MIN_TIERS == 3 and MIN_CONTINUOUS == 500)

    # ---------------------------------------------------------------- 3 斜率公式单测
    s.section("3/4 斜率公式：构造已知 IV 向量验算")
    date_s, S_px = "2020-06-01", 4.0
    rows = [
        {"date": date_s, "underlying": "000300", "expiry": "2020-06-11",
         "cp": "C", "strike": 4.0, "iv": 30.0},   # T=10d → 最近到期
        {"date": date_s, "underlying": "000300", "expiry": "2020-07-01",
         "cp": "C", "strike": 4.0, "iv": 20.0},   # T=30d → 最接近 30 日
        {"date": date_s, "underlying": "000300", "expiry": "2020-08-30",
         "cp": "C", "strike": 4.0, "iv": 25.0},   # T=90d
        {"date": date_s, "underlying": "000300", "expiry": "2020-06-04",
         "cp": "C", "strike": 4.0, "iv": 50.0},   # T=3d < 5/365 → 应被过滤
    ]
    r = slope_from_rows(rows, date_s, "000300", S_px)
    s.check("slope_pp = 30 − 20 = 10.0", r is not None and np.isclose(r["slope_pp"], 10.0),
            str(r))
    s.check("近月档位=2020-06-11（T=3d 档被过滤）", r["expiry_near"] == "2020-06-11")
    s.check("近30日档位=2020-07-01", r["expiry_30"] == "2020-07-01")
    s.check("近月≠近30日", not r["near_is_30"])
    s.check("有效档位数=3（过滤后）", r["n_expiries"] == 3)
    # 单档位退化：近月=近30日 → slope=0
    r1 = slope_from_rows([rows[1]], date_s, "000300", S_px)
    s.check("单档位 near_is_30 且 slope=0",
            r1 is not None and r1["near_is_30"] and np.isclose(r1["slope_pp"], 0.0))
    # 距离加权验算：同档位 C@4.0(iv30, dist0, w=1) + C@4.04(iv20, dist0.01, w=0.5)
    rows_w = [
        {"date": date_s, "underlying": "000300", "expiry": "2020-07-01",
         "cp": "C", "strike": 4.0, "iv": 30.0},
        {"date": date_s, "underlying": "000300", "expiry": "2020-07-01",
         "cp": "C", "strike": 4.04, "iv": 20.0},
    ]
    rw = slope_from_rows(rows_w, date_s, "000300", S_px)
    exp_w = (30.0 * 1.0 + 20.0 * 0.5) / 1.5   # 26.6667%
    s.check("1/(1+(dist/0.01)²) 加权均值=26.667pp",
            rw is not None and np.isclose(rw["iv_near"] * 100, exp_w, atol=1e-6),
            str(rw))
    # OTM 优先验算（3 档虚值满足 len(otm)>=3 不回退）：
    # P@3.95(money 0.9875≤1, dist0.0125) + C@4.08(dist0.02) + C@4.1(dist0.025)
    # C@3.85 money=0.9625<1 非 OTM → 被排除出 otm 集
    rows_otm = [
        {"date": date_s, "underlying": "000300", "expiry": "2020-07-01",
         "cp": "P", "strike": 3.95, "iv": 25.0},
        {"date": date_s, "underlying": "000300", "expiry": "2020-07-01",
         "cp": "C", "strike": 4.08, "iv": 40.0},
        {"date": date_s, "underlying": "000300", "expiry": "2020-07-01",
         "cp": "C", "strike": 4.1, "iv": 35.0},
        {"date": date_s, "underlying": "000300", "expiry": "2020-07-01",
         "cp": "C", "strike": 3.85, "iv": 15.0},
    ]
    ro = slope_from_rows(rows_otm, date_s, "000300", S_px)
    wp = 1.0 / (1.0 + (0.0125 / 0.01) ** 2)
    w408 = 1.0 / (1.0 + (0.02 / 0.01) ** 2)
    wc = 1.0 / (1.0 + (0.025 / 0.01) ** 2)
    exp_otm = (25.0 * wp + 40.0 * w408 + 35.0 * wc) / (wp + w408 + wc)
    s.check("OTM 优先+距离加权=31.01pp（实值侧 C@3.85 被排除）",
            ro is not None and np.isclose(ro["iv_near"] * 100, exp_otm, atol=1e-6),
            f"got={ro['iv_near']*100 if ro else None} exp={exp_otm:.4f}")
    # 标的过滤：510500 的 T=10d 行（iv30）不参与 → 近月变 2020-07-01(iv20)=近30日档，slope=0；
    # 若过滤失效，近月会是 2020-06-11(iv30)、slope=10——断言对过滤敏感。
    r_other = slope_from_rows([{**rows[0], "underlying": "510500"}, rows[1], rows[2]],
                               date_s, "000300", S_px)
    s.check("非目标标的行被过滤（近月=2020-07-01 且 slope=0）",
            r_other is not None and r_other["expiry_near"] == "2020-07-01"
            and r_other["near_is_30"] and np.isclose(r_other["slope_pp"], 0.0),
            str(r_other))

    # ---------------------------------------------------------------- 4 circular_shift 确定性
    s.section("4/4 circular_shift 确定性断言")
    rng = np.random.default_rng(11)
    v = rng.normal(0, 1, 600)
    ev_pos = np.linspace(0, 599, 120).astype(int)
    v[ev_pos] += 1.5
    c1 = S.circular_shift_p(v, ev_pos, n_boot=1200, seed=777)
    c2 = S.circular_shift_p(v, ev_pos, n_boot=1200, seed=777)
    s.check("同 seed 同 p 同 observed",
            c1["p"] == c2["p"] and c1["observed"] == c2["observed"])
    s.check("planted 事件 p<0.05", c1["p"] < 0.05, str(c1["p"]))
    s.check("random_seed 确定性", S.random_seed("iv_term_p7", "slope_pp", "h1", "odds")
            == S.random_seed("iv_term_p7", "slope_pp", "h1", "odds"))
    s.check("random_seed 随格变化",
            S.random_seed("iv_term_p7", "slope_pp", 1, "odds")
            != S.random_seed("iv_term_p7", "slope_pp", 5, "odds"))
    # odds 层接线：shift_null 同 seed 同 p（循环平移口径在 odds_test 内一致）
    from workbench.research.tests import odds as O
    x = rng.uniform(0, 100, 600)
    y = rng.normal(0, 1, 600)
    sn1 = O.shift_null(x, y, 70.0, 30.0, n_boot=800, seed=42)
    sn2 = O.shift_null(x, y, 70.0, 30.0, n_boot=800, seed=42)
    s.check("odds.shift_null 同 seed 同 p", sn1["p"] == sn2["p"])

    # ---------------------------------------------------------------- 5 产物结构轻断言
    s.section("5/5 产物结构（termslope/trial 条目）")
    if TERMSLOPE.exists():
        ts = read_json(TERMSLOPE)
        s.check("族系 8 格完备（2 因子×2 状态×2 horizon）",
                len(ts["cells"]) == 8 and ts["family"]["n_cells"] == 8)
        combo = {(c["factor"], c["state"], c["h"]) for c in ts["cells"]}
        s.check("格子键无重复无缺失", len(combo) == 8)
        cons = ts.get("consistency_own_vs_chain")
        s.check("一致性对照已落盘且重叠日>0",
                cons is not None and cons["n_overlap"] > 0)
        win = ts["meta"]["window"]
        run = audit["per_underlying"][prim]["run_window"]
        s.check("分析窗 ⊆ 主标的连续窗", win[0] >= run[0] and win[1] <= run[1],
                f"{win} vs {run}")
    else:
        s.check("termslope.json 存在", False, "未生成（门槛未过或跑数失败）")
    if TRIAL.exists():
        tr = read_json(TRIAL)
        s.check("trial 条目 id=T_V3_P7", tr.get("id") == "T_V3_P7")
        s.check("trial 门槛判定与审计一致",
                tr.get("audit", {}).get("threshold_passed") == audit["threshold"]["passed"])
    else:
        s.check("trial_entry.json 存在", False)

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
