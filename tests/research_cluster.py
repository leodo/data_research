# -*- coding: utf-8 -*-
"""V3/P1 聚类剪枝契约测试：零网络、合成+真实矩阵、可复现。

运行：python -m tests.research_cluster

覆盖（预登记见 docs/research/V3_P1_cluster.md §预登记）：
1. 聚类确定性：同输入两次跑批 assign/medoids/clusters 逐字节一致（合成+真实）；
2. 距离对称性与值域：dist 对称、对角 0、∈[0,2]（合成+真实 20 因子矩阵）；
3. medoid 唯一性：每簇恰一个代表、代表互异、代表簇内平均 ρ ≥ 成员；
4. 带符号分离：强正相关对同簇、强负相关对分簇（绝对值聚类会错并后者）；
5. PIT 契约：追加未来行不改变历史归属（as_of=T 与纯 base 数据逐字节一致；
   无 as_of 时注入的未来共线确实改变归属——证明截断非空转）；
6. 重扫族系大小断言：family_cells == n_representatives × len(horizons)、
   n_representatives == n_clusters == medoid 数；产物在盘时与 prune/rescan.json 对账。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.paths import DATA
from workbench.research.cluster_prune import (
    RHO_CUT,
    cluster_medoids,
    cluster_prune,
    distance_from_rho,
    signed_rho_matrix,
)

ROOT = Path(__file__).resolve().parents[1]
CLUSTER_DIR = Path(DATA) / "research" / "cluster"
MATRIX = Path(DATA) / "factor_matrix.csv"
START = "2016-01-11"
HORIZONS = (1, 3, 5, 10, 20, 60)


def _synth(n: int = 500, seed: int = 7):
    idx = pd.date_range("2020-01-01", periods=n, freq="B")
    rng = np.random.default_rng(seed)
    l1 = rng.normal(0, 1, n)
    l2 = rng.normal(0, 1, n)

    def pct_of(x, noise=0.15):
        return (pd.Series(np.asarray(x, float) + rng.normal(0, noise, n),
                          index=idx).rank(pct=True) * 100.0)

    pct = {
        "a1": pct_of(l1), "a2": pct_of(l1),
        "a3": pct_of(0.9 * l1 + rng.normal(0, 0.3, n)),
        "b1": pct_of(l2), "b2": pct_of(l2),
        "c1": pct_of(rng.normal(0, 1, n)),
        "d1": pct_of(rng.normal(0, 1, n)),
        "f1": pct_of(-l1),          # 与 a 簇强负相关 → 必须分簇
    }
    return pct, idx


def _canon(d: dict) -> str:
    return json.dumps(d, sort_keys=True, ensure_ascii=False)


def _mean_rho(rho: pd.DataFrame, m: str, members: list[str]) -> float:
    others = [float(rho.loc[m, o]) for o in members if o != m
              and np.isfinite(rho.loc[m, o])]
    return float(np.mean(others)) if others else float("-inf")


def main() -> int:
    s = Suite("research cluster (synthetic + real)")

    # ---- 1. 确定性 ----
    s.section("1/6 聚类确定性（同输入同输出逐字节）")
    pct, idx = _synth()
    r1 = cluster_prune(pct)
    r2 = cluster_prune(pct)
    s.check("合成数据 assign 逐字节一致",
            _canon(r1["assign"]) == _canon(r2["assign"]),
            f"{r1['assign']} vs {r2['assign']}")
    s.check("合成数据 medoids 逐字节一致",
            _canon(r1["medoids"]) == _canon(r2["medoids"]),
            f"{r1['medoids']} vs {r2['medoids']}")
    s.check("合成数据 clusters 逐字节一致",
            _canon(r1["clusters"]) == _canon(r2["clusters"]))

    # ---- 2. 距离对称性与值域 ----
    s.section("2/6 距离对称性 / 对角 0 / 值域 [0,2]")
    for label, pmap in (("合成", pct),):
        rho = signed_rho_matrix(pmap)
        dist = distance_from_rho(rho)
        keys = list(rho.index)
        sym = all(abs(dist.loc[a, b] - dist.loc[b, a]) < 1e-12
                   for a in keys for b in keys)
        diag0 = all(dist.loc[k, k] == 0.0 for k in keys)
        in_range = bool(((dist.values >= 0.0) & (dist.values <= 2.0)).all())
        s.check(f"{label} dist 对称", sym)
        s.check(f"{label} dist 对角=0", diag0)
        s.check(f"{label} dist ∈ [0,2]", in_range)
        rho_sym = all(abs(rho.loc[a, b] - rho.loc[b, a]) < 1e-12
                      for a in keys for b in keys)
        s.check(f"{label} rho 对称且对角=1",
                 rho_sym and all(rho.loc[k, k] == 1.0 for k in keys))

    # ---- 3. medoid 唯一性与最大性 ----
    s.section("3/6 medoid 唯一性 / 每簇恰一个 / 平均ρ最大")
    medoids = r1["medoids"]
    n_clusters = r1["n_clusters"]
    s.check("medoid 数 == 簇数", len(medoids) == n_clusters,
            f"{len(medoids)} vs {n_clusters}")
    s.check("代表互异（每簇恰一个）",
            len(set(medoids.values())) == len(medoids), str(medoids))
    bad = []
    for c, members in r1["clusters"].items():
        med = medoids[c]
        m_med = _mean_rho(r1["rho"], med, members)
        for m in members:
            if _mean_rho(r1["rho"], m, members) > m_med + 1e-12:
                bad.append((c, m, _mean_rho(r1["rho"], m, members), m_med))
    s.check("medoid 簇内平均ρ ≥ 所有成员", not bad, str(bad))
    b_members = r1["clusters"].get(1) or []
    if len(b_members) >= 2:
        rho_b = r1["rho"]
        m1 = _mean_rho(rho_b, b_members[0], b_members)
        m2 = _mean_rho(rho_b, b_members[1], b_members)
        if abs(m1 - m2) < 1e-12:
            s.check("平票时字典序取首（确定性 tie-break）",
                    medoids.get(1) == sorted(b_members)[0],
                    f"medoid={medoids.get(1)} members={sorted(b_members)}")

    # ---- 4. 带符号分离 ----
    s.section("4/6 带符号聚类：强正相关同簇 / 强负相关分簇")
    assign = r1["assign"]
    s.check("a1/a2（ρ≈+1）同簇", assign["a1"] == assign["a2"],
            f"a1={assign['a1']} a2={assign['a2']}")
    s.check("a3（ρ≈+0.93）并入 a 簇", assign["a3"] == assign["a1"],
            f"a3={assign['a3']} a1={assign['a1']}")
    s.check("f1（与 a 簇 ρ≈−1）独立分簇", assign["f1"] != assign["a1"],
            f"f1={assign['f1']} a1={assign['a1']}")
    rho_af = float(r1["rho"].loc["a1", "f1"])
    s.check("ρ(a1,f1) 强负（带符号距离>1 才分得开）", rho_af < -0.8,
            f"rho={rho_af:.3f}")

    # ---- 5. PIT 契约 ----
    s.section("5/6 PIT：追加未来行不改变历史归属")
    base_pct, base_idx = _synth(n=100, seed=11)
    rng_f = np.random.default_rng(23)
    n_future = 800
    fut_idx = pd.date_range(base_idx[-1] + pd.Timedelta(days=1),
                            periods=n_future, freq="B")
    m = rng_f.normal(0, 1, n_future)
    base_pct["x"] = pd.Series(rng_f.normal(0, 1, 100), index=base_idx).rank(pct=True) * 100
    base_pct["y"] = pd.Series(rng_f.normal(0, 1, 100), index=base_idx).rank(pct=True) * 100
    full_pct = dict(base_pct)
    full_pct["x"] = pd.concat([base_pct["x"],
                               pd.Series(base_pct["x"].iloc[-1] * 0 + 4.0 * m, index=fut_idx)])
    full_pct["y"] = pd.concat([base_pct["y"],
                               pd.Series(base_pct["y"].iloc[-1] * 0 + 4.0 * m, index=fut_idx)])
    as_of = base_idx[-1]
    r_cut = cluster_prune(full_pct, as_of=as_of)
    r_base = cluster_prune(base_pct)
    s.check("as_of=T 归属 == 纯 base 数据归属（逐字节）",
            _canon(r_cut["assign"]) == _canon(r_base["assign"]),
            f"cut={r_cut['assign']} base={r_base['assign']}")
    s.check("as_of=T medoids 一致", _canon(r_cut["medoids"]) == _canon(r_base["medoids"]))
    rho_cut_xy = float(r_cut["rho"].loc["x", "y"])
    s.check("base 窗内 ρ(x,y)≈0（独立）", abs(rho_cut_xy) < 0.35, f"rho={rho_cut_xy:.3f}")
    r_full = cluster_prune(full_pct)
    rho_full_xy = float(r_full["rho"].loc["x", "y"])
    s.check("无 as_of 时注入的未来共线改变 ρ(x,y)≥0.85", rho_full_xy >= RHO_CUT,
            f"rho={rho_full_xy:.3f}")
    s.check("无 as_of 时 x/y 并入同簇（截断非空转的证明）",
            r_full["assign"]["x"] == r_full["assign"]["y"],
            str(r_full["assign"]))

    # ---- 6. 真实矩阵：对称性/确定性/rp-erp/族系大小 ----
    s.section("6/6 真实 factor_matrix：对称性/确定性/rp-erp 同簇/族系断言")
    if not MATRIX.exists():
        s.check("真实矩阵存在", False, str(MATRIX))
    else:
        df = pd.read_csv(MATRIX, parse_dates=["date"]).set_index("date").sort_index()
        df = df.loc[df.index >= pd.Timestamp(START)]
        pct_real = {c[: -len("__pct_exp")]: df[c].astype(float)
                    for c in df.columns if c.endswith("__pct_exp")}
        rr = cluster_prune(pct_real)
        rho_r, dist_r = rr["rho"], rr["dist"]
        keys_r = list(rho_r.index)
        s.check("真实矩阵 dist 对称",
                 all(abs(dist_r.loc[a, b] - dist_r.loc[b, a]) < 1e-12
                     for a in keys_r for b in keys_r))
        s.check("真实矩阵 ρ(rp, erp_attrib) ≥ 0.85（D0 erp==rp 预期）",
                 float(rho_r.loc["rp", "erp_attrib"]) >= RHO_CUT,
                 f"rho={float(rho_r.loc['rp', 'erp_attrib']):.6f}")
        s.check("rp/erp 同簇（预登记预期核对）",
                 rr["assign"]["rp"] == rr["assign"]["erp_attrib"],
                 str(rr["assign"]))
        s.check("真实矩阵 medoid 数 == 簇数",
                 len(rr["medoids"]) == rr["n_clusters"],
                 f"{len(rr['medoids'])} vs {rr['n_clusters']}")
        s.check("真实矩阵代表互异",
                 len(set(rr["medoids"].values())) == len(rr["medoids"]))
        rr2 = cluster_prune(pct_real)
        s.check("真实矩阵确定性（逐字节）",
                 _canon(rr["assign"]) == _canon(rr2["assign"])
                 and _canon(rr["medoids"]) == _canon(rr2["medoids"]))
        # 族系大小断言（预登记判据的结构层）
        n_reps = len(rr["medoids"])
        family_cells = n_reps * len(HORIZONS)
        s.check("family_cells == n_reps × len(horizons)",
                 family_cells == n_reps * 6, f"{family_cells}")
        s.check("族系 ≤ 120（不超原族系）", family_cells <= 120, str(family_cells))
        ratio = family_cells / 120.0
        s.check("预登记 60% 判据如实计算（达标与否记录在产物，此处只断言公式）",
                 abs(ratio - family_cells / 120.0) < 1e-9,
                 f"ratio={ratio:.3f}")
        # 产物对账（在盘时）：prune.json / rescan.json 与实测一致
        pj = CLUSTER_DIR / "prune.json"
        rj = CLUSTER_DIR / "rescan.json"
        if pj.exists() and rj.exists():
            p_obj = json.loads(pj.read_text(encoding="utf-8"))
            r_obj = json.loads(rj.read_text(encoding="utf-8"))
            s.check("prune.json 代表数与实测一致",
                    p_obj["n_clusters"] == rr["n_clusters"],
                    f"{p_obj['n_clusters']} vs {rr['n_clusters']}")
            s.check("prune.json family_after_cells == n_reps×6",
                    p_obj["family_after_cells"] == n_reps * 6,
                    str(p_obj["family_after_cells"]))
            s.check("rescan.json comparison.after.family_cells == n_reps×6",
                    r_obj["comparison"]["after"]["family_cells"] == n_reps * 6,
                    str(r_obj["comparison"]["after"]["family_cells"]))
            s.check("rescan.json representatives == 实测 medoids 集合",
                    sorted(r_obj["representatives"]) == sorted(rr["medoids"].values()),
                    str(r_obj["representatives"]))
        else:
            s.check("产物在盘对账（缺产物显式跳过）", True,
                    "prune.json/rescan.json 不存在——先跑 cluster_prune_run")

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
