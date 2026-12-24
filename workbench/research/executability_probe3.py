# -*- coding: utf-8 -*-
"""P3 探针 3：缩水归因——名义 edge 按进场后持有窗分解，核对 t+1 进场塌缩是否真实。

对 margin|低波动|h60、rp|高波动|h20、rp|底部共振>=60|h60 三格：
* 名义窗 [t, t+h]、t+1 进场窗 [t+1, t+1+h] 的 p_up/baseline/edge 手算对照；
* 边际窗分解：day1 (t→t+1)、day2..h (t+1→t+h)、day h+1 (t+h→t+h+1)；
* 尾档阈值在 ok 子集上分位（与 signal_up_rate 同口径）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from workbench.paths import DATA
from workbench.research.directional import favorable_mask
from workbench.research.directional_run import MATRIX, _load_matrix
from workbench.research.states import compute_states

MOOD = DATA / "mood_data.json"


def main() -> int:
    df = pd.read_csv(MATRIX, parse_dates=["date"]).set_index("date").sort_index()
    pct, close = _load_matrix(MATRIX)
    m = json.loads(MOOD.read_text(encoding="utf-8"))
    hs = pd.Series({pd.Timestamp(d): float(v) for d, v in m["hs300_close"]}).sort_index()
    turn = pd.DataFrame(m["turning_panel"]["history"])
    states = {k: v.reindex(close.index).fillna(False).astype(bool)
              for k, v in compute_states(hs, turn).items()}

    cases = [
        ("margin_participation", "低波动(RV20分位<30)", 60, -1),
        ("rp", "高波动(RV20分位>=70)", 20, 1),
        ("rp", "底部共振>=60", 60, 1),
        ("qschsl", "上涨(60日动量>0)", 60, -1),
    ]
    for key, state, h, d in cases:
        mask = states[state]
        pct_c = pct[key].reindex(close.index)
        up = close.shift(-h) / close - 1.0
        ok = mask & pct_c.notna() & up.notna()
        thr = float(pct_c[ok].quantile(1 - 0.2) if d > 0 else pct_c[ok].quantile(0.2))
        tail = ok & (pct_c >= thr if d > 0 else pct_c <= thr)
        p_up = float((up[tail] > 0).mean())
        base = float((up[ok] > 0).mean())
        # t+1 进场窗
        up1 = close.shift(-(h + 1)) / close.shift(-1) - 1.0
        ok1 = mask & pct_c.notna() & up1.notna()
        thr1 = float(pct_c[ok1].quantile(1 - 0.2) if d > 0 else pct_c[ok1].quantile(0.2))
        tail1 = ok1 & (pct_c >= thr1 if d > 0 else pct_c <= thr1)
        p_up1 = float((up1[tail1] > 0).mean())
        base1 = float((up1[ok1] > 0).mean())
        # 边际窗分解（名义尾档日上）
        r_day1 = (close.shift(-1) / close - 1.0)[tail]
        r_mid = (close.shift(-h) / close.shift(-1) - 1.0)[tail]  # t+1→t+h 累计
        r_last = (close.shift(-(h + 1)) / close.shift(-h) - 1.0)[tail]  # t+h→t+h+1
        print(f"== {key} | {state} | h={h} dir={d} ==")
        print(f"  名义窗[t,t+h]:   p_up={p_up:.3f} base={base:.3f} edge={(p_up-base)*100:+.2f}pp n={int(tail.sum())}")
        print(f"  t+1进场窗[t+1,t+1+h]: p_up={p_up1:.3f} base={base1:.3f} edge={(p_up1-base1)*100:+.2f}pp")
        print(f"  尾档日边际分解: day1(t→t+1) mean ret={r_day1.mean()*100:+.3f}% P(>0)={(r_day1>0).mean():.3f}")
        print(f"                  day2..h(t+1→t+h) mean={r_mid.mean()*100:+.3f}% P(>0)={(r_mid>0).mean():.3f}")
        print(f"                  day h+1(t+h→t+h+1) mean={r_last.mean()*100:+.3f}% P(>0)={(r_last>0).mean():.3f}")
        # 对照：全状态日同窗基线分解
        b_day1 = (close.shift(-1) / close - 1.0)[ok]
        b_mid = (close.shift(-h) / close.shift(-1) - 1.0)[ok]
        print(f"  状态日基线: day1 P(>0)={(b_day1>0).mean():.3f} day2..h P(>0)={(b_mid>0).mean():.3f}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
