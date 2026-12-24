# -*- coding: utf-8 -*-
"""P3 探针 4：追踪 margin|低波动|h60 的 open-entry 路径逐层中间量。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from workbench.paths import DATA  # noqa: E402
from workbench.research.directional import favorable_mask  # noqa: E402
from workbench.research.directional_run import MATRIX, _load_matrix  # noqa: E402
from workbench.research.executability_run import _load_mood_states, _load_open_prices  # noqa: E402
from workbench.research.states import compute_states

df = pd.read_csv(MATRIX, parse_dates=["date"]).set_index("date").sort_index()
pct, close = _load_matrix(MATRIX)
states, _ = _load_mood_states(close.index)
open_s = _load_open_prices()
print("open_s:", None if open_s is None else f"len={len(open_s)} first={open_s.iloc[0]} last={open_s.iloc[-1]}")

key, state, h, d = "margin_participation", "低波动(RV20分位<30)", 60, -1
mask = states[state]
pct_c = pct[key].reindex(close.index)
entry = close.shift(-1) if open_s is None else open_s.reindex(close.index)
up_t1 = close.shift(-(h + 1)) / entry - 1.0
ok_t1 = mask & pct_c.notna() & up_t1.notna()
print("ok_t1 n:", int(ok_t1.sum()))
print("up_t1 notna n:", int(up_t1.notna().sum()))
print("entry notna n:", int(entry.notna().sum()))
print("close notna n:", int(close.notna().sum()))

pct_v = pct_c[ok_t1]
up_v = up_t1[ok_t1]
thr = float(pct_v.quantile(0.2))
tail = favorable_mask(pct_v, d, 0.2)
print(f"thr={thr:.4f} tail n={int(tail.sum())}")
p_up = float(up_v[tail].mean())
base = float(up_v.mean())
print(f"p_up={p_up:.4f} base={base:.4f} edge={(p_up-base)*100:+.2f}pp")

from workbench.research.directional import signal_up_rate  # noqa: E402
rec = signal_up_rate(pct_v, up_v, horizon=h, direction=d, key=key, name=key,
                     tail_q=0.2, n_boot=200)
print(f"signal_up_rate: p_up={rec.p_up:.4f} baseline={rec.baseline:.4f} "
      f"edge={rec.edge_pp:+.2f} n_signal={rec.n_signal} n_valid={rec.n_valid}")

# 对照名义路径
up = close.shift(-h) / close - 1.0
ok = mask & pct_c.notna() & up.notna()
rec_n = signal_up_rate(pct_c[ok], up[ok], horizon=h, direction=d, key=key, name=key,
                       tail_q=0.2, n_boot=200)
print(f"nominal: p_up={rec_n.p_up:.4f} baseline={rec_n.baseline:.4f} "
      f"edge={rec_n.edge_pp:+.2f} n_signal={rec_n.n_signal} n_valid={rec_n.n_valid}")

# up_t1 与 up 的相关/分布
print("up_t1 mean:", float(up_t1[ok_t1].mean()), "up mean:", float(up[ok].mean()))
print("up_t1 P(>0):", float((up_t1[ok_t1] > 0).mean()), "up P(>0):", float((up[ok] > 0).mean()))
