# -*- coding: utf-8 -*-
"""V3/P1 共线性聚类剪枝：带符号 Spearman 距离矩阵 → average-linkage 层次聚类 → 簇归属 → medoid 代表。

运行（跑批见 cluster_prune_run）：
    python -m workbench.research.cluster_prune        # 自检入口（无副作用）

预登记（跑数前锁定，见 docs/research/V3_P1_cluster.md §预登记）：
  * 距离 = 1 − 带符号 Spearman ρ（workbench.factor_utils.spearman 两两计算；
    ρ NaN → 距离 1.0，视为远）；带符号保证 rp/erp 类同向高相关必须并簇、
    反相关对必须分开；
  * 层次聚类 average linkage（scipy linkage + precomputed 压缩距离矩阵）；
  * 切割 ρ≥0.85 ⇔ 平均链接距离 ≤ 0.15，固定值不扫描；
  * 代表 = 簇内 medoid：与簇内其他成员平均带符号 ρ 最大者；平票按 key
    字典序取首；每簇恰一个；不用结果变量挑选（hs300 收益不参与）；
  * PIT：聚类只消费 ≤ as_of 的行；追加未来行不改变历史簇归属。

纪律：纯计算、不读写文件、无全局 RNG；确定性由显式计算 + 字典序 tie-break 保证。
"""
from __future__ import annotations

from collections import defaultdict

import numpy as np
import pandas as pd
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform

from workbench.factor_utils import spearman

RHO_CUT: float = 0.85            # 预登记切割阈值：ρ≥0.85 同簇
DIST_CUT: float = 1.0 - RHO_CUT  # = 0.15，平均链接距离阈值（固定不扫描）
NAN_DISTANCE: float = 1.0        # ρ NaN（样本不足/常数列）→ 距离 1.0（无信息=远）


def signed_rho_matrix(pct: dict[str, pd.Series]) -> pd.DataFrame:
    """两两带符号 Spearman ρ 矩阵（对称、对角 1.0）；off-diag 允许 NaN。

    spearman 样本不足（<30）或常数列返回 NaN，这里如实保留，由
    distance_from_rho 统一处理为 NAN_DISTANCE。
    """
    keys = sorted(pct)
    rho = pd.DataFrame(1.0, index=keys, columns=keys)
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            r = spearman(pct[a], pct[b])
            rho.loc[a, b] = r
            rho.loc[b, a] = r
    return rho


def distance_from_rho(rho: pd.DataFrame) -> pd.DataFrame:
    """距离 = 1 − ρ；ρ NaN → NAN_DISTANCE；对角强制 0；clip 到 [0, 2]。"""
    dist = (1.0 - rho).fillna(NAN_DISTANCE)
    np.fill_diagonal(dist.values, 0.0)
    return dist.clip(0.0, 2.0)


def hierarchical_clusters(dist: pd.DataFrame, rho_cut: float = RHO_CUT) -> dict[str, int]:
    """average-linkage 层次聚类 + 距离切割（ρ≥rho_cut 同簇）。同输入同输出。"""
    keys = list(dist.index)
    if len(keys) == 1:
        return {keys[0]: 0}
    if len(keys) == 0:
        return {}
    Z = linkage(squareform(dist.values), method="average")
    labels = fcluster(Z, t=1.0 - rho_cut, criterion="distance")
    return {k: int(c) for k, c in zip(keys, labels)}


def cluster_medoids(rho: pd.DataFrame, assign: dict[str, int]) -> dict[str, str]:
    """簇代表 = medoid：与簇内其他成员平均带符号 ρ 最大者。

    平票按 key 字典序取首（确定性）；每簇恰一个代表。全 NaN ρ 的成员
    记 -inf（仍参与排序，平票走字典序）。
    """
    by_cluster: dict[int, list[str]] = defaultdict(list)
    for k, c in sorted(assign.items()):
        by_cluster[c].append(k)
    out: dict[str, str] = {}
    for c in sorted(by_cluster):
        members = by_cluster[c]
        if len(members) == 1:
            out[c] = members[0]
            continue
        scores: dict[str, float] = {}
        for m in members:
            others = [float(rho.loc[m, o]) for o in members if o != m
                      and np.isfinite(rho.loc[m, o])]
            scores[m] = float(np.mean(others)) if others else float("-inf")
        best = max(scores.values())
        tied = sorted(k for k, v in scores.items() if v == best)
        out[c] = tied[0]
    return out


def cluster_prune(pct: dict[str, pd.Series], *, rho_cut: float = RHO_CUT,
                  start=None, as_of=None) -> dict:
    """完整聚类管线：行窗过滤 → ρ 矩阵 → 距离矩阵 → 层次聚类 → medoid。

    start/as_of：行窗过滤（PIT 契约——聚类只消费 ≤ as_of 的行）。
    返回 dict：rho/dist（DataFrame）、assign（key→簇号）、medoids（簇号→代表 key）、
    clusters（簇号→成员 sorted 清单）、n_clusters、keys、window。
    """
    frame = pd.DataFrame(pct)
    if start is not None:
        frame = frame.loc[frame.index >= pd.Timestamp(start)]
    if as_of is not None:
        frame = frame.loc[frame.index <= pd.Timestamp(as_of)]
    if frame.empty:
        return {"rho": frame, "dist": frame, "assign": {}, "medoids": {},
                "clusters": {}, "n_clusters": 0, "keys": [],
                "window": {"start": None, "end": None, "rows": 0}}
    pct_win = {k: frame[k] for k in frame.columns}
    rho = signed_rho_matrix(pct_win)
    dist = distance_from_rho(rho)
    assign = hierarchical_clusters(dist, rho_cut=rho_cut)
    med = cluster_medoids(rho, assign)
    clusters: dict[int, list[str]] = defaultdict(list)
    for k, c in sorted(assign.items()):
        clusters[c].append(k)
    return {
        "rho": rho, "dist": dist, "assign": assign, "medoids": med,
        "clusters": {c: sorted(v) for c, v in sorted(clusters.items())},
        "n_clusters": len(clusters), "keys": sorted(pct_win),
        "window": {"start": str(frame.index.min().date()),
                   "end": str(frame.index.max().date()),
                   "rows": int(len(frame))},
    }


def main() -> int:
    """自检入口：合成小样本跑一遍管线并打印结构（无文件副作用）。"""
    idx = pd.date_range("2020-01-01", periods=100, freq="B")
    rng = np.random.default_rng(0)
    x = pd.Series(rng.normal(0, 1, len(idx)), index=idx)
    pct = {"a": (x + rng.normal(0, 0.1, len(idx))).rank(pct=True) * 100,
           "b": (x + rng.normal(0, 0.1, len(idx))).rank(pct=True) * 100,
           "c": pd.Series(rng.normal(0, 1, len(idx)), index=idx).rank(pct=True) * 100}
    res = cluster_prune(pct)
    print(f"[cluster_prune selftest] clusters={res['n_clusters']} "
          f"assign={res['assign']} medoids={res['medoids']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
