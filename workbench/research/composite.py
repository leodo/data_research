# -*- coding: utf-8 -*-
"""W9/D3：合成/共振信号正式化——通用合成评分模块。

设计见 docs/design/RESEARCH_DIRECTIONAL_V2.md §4 D3。把「每指标先转年内分位、
再投票/加权合成」正式化为可复用模块，合成信号走同一 P(上涨) 端点（复用
:func:`directional.signal_up_rate`）+ D4 验证 + D5 promotion。

核心思想（与 D2/D4 发现衔接）：
* 单因子弱、组合有效（芦哲实盘合成评分胜率 55–59%）；
* 因子按相关性聚成 5 簇（``efficacy_audit.json`` 的 ``clusters``），**簇内先平均**
  再跨簇加权——避免 rp/erp 等同源因子重复计数（D2/D4 已证其共线）；
* 合成得分的高尾 = 多指标同时有利 = 「共振」；P(上涨 | 共振尾档) vs 基准即合成信号。

合成变体：
* :func:`composite_cluster_equal`——5 簇等权（每簇 1/5）；
* :func:`composite_cluster_funding`——资金/拥挤簇（C2）占 30%、其余均分（芦哲形态）；
* :func:`composite_vote`——全因子方向投票（sign 一致性）；
* :func:`composite_factor_equal`——全因子等权有符号分位。

纪律：纯计算，不读文件；分位/z-score 原语复用年内分位轨（pct_exp）；随机性显式 seed。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from workbench.research.directional import (
    DEFAULT_TAIL_Q,
    row_to_dict,
    signal_up_rate,
)


def signed_favor(pct: pd.Series, direction: int) -> pd.Series:
    """单因子方向调整有利度：``direction * (pct - 50) / 50`` ∈ [-1, 1]。

    direction>0（多）：高分位=有利=正；direction<0（空）：低分位=有利=正。
    """
    return direction * (pct - 50.0) / 50.0


def _mean_skipna(series_list: list) -> pd.Series | None:
    """逐行跨 Series 求均值（skipna）；全 NaN 行→NaN；空列表→None。"""
    if not series_list:
        return None
    df = pd.concat(series_list, axis=1)
    return df.mean(axis=1, skipna=True)


def cluster_scores(factor_pct: dict, directions: dict, clusters: list,
                   name2key: dict) -> dict:
    """簇级合成分：每簇 = 成员有符号分位均值（skipna）。返回 ``{C<i>: Series}``。

    ``clusters`` 为 ``efficacy_audit.json`` 的 ``clusters``（含 members 中文名）；
    ``name2key`` 把中文名映射回因子 key。仅纳入矩阵中且方向锚非零的成员。
    """
    out: dict[str, pd.Series] = {}
    for ci, c in enumerate(clusters):
        members = []
        for m in c.get("members", []):
            k = name2key.get(m)
            if k in factor_pct and directions.get(k):
                members.append(k)
        sfs = [signed_favor(factor_pct[k], directions[k]) for k in members]
        score = _mean_skipna(sfs)
        if score is not None:
            out[f"C{ci}"] = score
    return out


def composite_cluster_equal(cs: dict) -> pd.Series | None:
    """5 簇等权合成（每簇 1/5）。"""
    return _mean_skipna(list(cs.values()))


def composite_cluster_funding(cs: dict, funding_label: str = "C2",
                              funding_w: float = 0.30) -> pd.Series | None:
    """资金/拥挤簇占 ``funding_w``、其余簇均分（芦哲「资金维度占 30%」形态）。"""
    funding = cs.get(funding_label)
    others = [v for k, v in cs.items() if k != funding_label]
    other_mean = _mean_skipna(others)
    if funding is None or other_mean is None:
        return _mean_skipna(list(cs.values()))
    return funding_w * funding + (1.0 - funding_w) * other_mean


def composite_vote(factor_pct: dict, directions: dict) -> pd.Series | None:
    """全因子方向投票：``mean(direction * sign(pct - 50))``（sign 一致性，无幅度）。"""
    votes = []
    for k, pct in factor_pct.items():
        d = directions.get(k, 0)
        if d == 0:
            continue
        votes.append(d * np.sign(pct - 50.0))
    return _mean_skipna(votes)


def composite_factor_equal(factor_pct: dict, directions: dict) -> pd.Series | None:
    """全因子等权有符号分位合成（不聚类，可能重复计数同源因子）。"""
    sfs = [signed_favor(factor_pct[k], directions[k])
           for k in factor_pct if directions.get(k)]
    return _mean_skipna(sfs)


def composite_to_pct(composite: pd.Series) -> pd.Series:
    """合成得分 → 全样本分位（0-100），高分=有利。"""
    return composite.rank(pct=True) * 100.0


def composite_pup(composite: pd.Series, up: pd.Series, *, horizon: int,
                  key: str, tail_q: float = DEFAULT_TAIL_Q, n_boot: int = 1200,
                  seed: int | None = None):
    """合成信号 → P(上涨 | 共振尾档) DirectionalRow（复用 signal_up_rate，方向=+1）。

    合成得分转分位后，有利尾档 = 顶尾（高合成=多指标共振有利）。baseline=全样本
    P(上涨)，edge=共振尾档增量，p_shift=循环平移抗自相关。
    """
    comp_pct = composite_to_pct(composite)
    return signal_up_rate(comp_pct, up, horizon=horizon, direction=+1,
                          key=key, name=key, tail_q=tail_q, n_boot=n_boot,
                          seed=seed)


def build_composites(factor_pct: dict, directions: dict, clusters: list,
                     name2key: dict) -> dict:
    """构建全部合成变体，返回 ``{label: pd.Series}``。"""
    cs = cluster_scores(factor_pct, directions, clusters, name2key)
    out: dict[str, pd.Series] = {}
    ce = composite_cluster_equal(cs)
    if ce is not None:
        out["cluster_equal"] = ce
    cf = composite_cluster_funding(cs)
    if cf is not None:
        out["cluster_funding"] = cf
    cv = composite_vote(factor_pct, directions)
    if cv is not None:
        out["vote"] = cv
    cfe = composite_factor_equal(factor_pct, directions)
    if cfe is not None:
        out["factor_equal"] = cfe
    out["_clusters"] = cs  # 簇得分单独放（非合成信号本身）
    return out


def row_to_dict_safe(r) -> dict:
    return row_to_dict(r)
