# -*- coding: utf-8 -*-
"""W9/D6 多指标联立测试：零网络、合成数据、可复现。

运行：python -m tests.research_joint

覆盖：
1. resonance_count：共振度手算（方向调整、缺失记不利、无锚全零）；
2. dose_response：真信号趋势可检测（Spearman>0、循环平移 p<0.05、高档
   edge>0、表覆盖全样本）vs 噪声≈0；同种子确定性；
3. fit_ridge_logistic：符号恢复、概率值域、强正则收缩、截距不罚；
4. joint_walkforward：合成 DGP（AR(1) 潜变量驱动收益）OOS AUC/edge 可检测、
   折级 λ 记录、同种子确定性；
5. joint_run._apply_joint_fdr：D6 族 BH 手算（None 不进族、q 单调、q_min）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research.directional import forward_up
from workbench.research.joint import (
    _sigmoid,
    dose_response,
    fit_ridge_logistic,
    joint_walkforward,
    resonance_count,
)
from workbench.research.joint_run import _apply_joint_fdr


def main() -> int:
    s = Suite("research joint (synthetic)")

    # ---- 1. resonance_count ----
    s.section("1/5 resonance_count 共振度手算")
    idx = pd.date_range("2020-01-01", periods=4)
    fp = {"a": pd.Series([60.0, 40.0, 50.0, np.nan], index=idx),
          "b": pd.Series([30.0, 60.0, 50.0, 20.0], index=idx),
          "c": pd.Series([90.0, 10.0, 50.0, 90.0], index=idx)}
    dm = {"a": +1, "b": -1, "c": 0}   # c 无方向锚 → 跳过
    k = resonance_count(fp, dm)
    # day0: a60 多有利(1) + b30 空有利(1) = 2；day1: 均不利 = 0；
    # day2: 50 不算有利（严格 >）= 0；day3: a 缺失记不利 + b20 空有利 = 1。
    s.check("共振度手算", list(k) == [2.0, 0.0, 0.0, 1.0], str(list(k)))
    k_empty = resonance_count(fp, {})
    s.check("无方向锚 → 全零", bool((k_empty == 0).all()))

    # ---- 2. dose_response 信号 vs 噪声 ----
    s.section("2/5 dose_response 趋势检验：信号 vs 噪声")
    n = 400
    idx = pd.date_range("2018-01-01", periods=n)
    rng = np.random.default_rng(7)
    k_sig = rng.integers(0, 7, n).astype(float)
    p_up_k = np.clip(0.30 + 0.08 * k_sig, 0.0, 1.0)
    up_sig = pd.Series((rng.random(n) < p_up_k).astype(float), index=idx)
    dr = dose_response(pd.Series(k_sig, index=idx), up_sig, horizon=20,
                       n_factors=7, n_boot=300, seed=7)
    s.check("信号：趋势 Spearman>0.25", (dr["trend_spearman"] or 0.0) > 0.25,
           str(dr["trend_spearman"]))
    s.check("信号：趋势 p_shift<0.05",
           dr["trend_p_shift"] is not None and dr["trend_p_shift"] < 0.05,
           str(dr["trend_p_shift"]))
    hc = dr.get("high_cell") or {}
    s.check("信号：高共振顶档 edge>0", (hc.get("edge_pp") or -1.0) > 0.0,
           str(hc))
    s.check("表覆盖全样本", sum(t["n"] for t in dr["table"]) == n,
           str(sum(t["n"] for t in dr["table"])))
    k_noise = rng.integers(0, 7, n).astype(float)
    up_noise = pd.Series((rng.random(n) < 0.5).astype(float), index=idx)
    dr_n = dose_response(pd.Series(k_noise, index=idx), up_noise, horizon=20,
                         n_factors=7, n_boot=300, seed=11)
    s.check("噪声：|趋势|<0.2 或 p>0.02",
           abs(dr_n["trend_spearman"] or 0.0) < 0.2
           or (dr_n["trend_p_shift"] or 0.0) > 0.02,
           f"rho={dr_n['trend_spearman']} p={dr_n['trend_p_shift']}")
    dr2 = dose_response(pd.Series(k_sig, index=idx), up_sig, horizon=20,
                        n_factors=7, n_boot=300, seed=7)
    s.check("dose_response 确定性（同种子）", dr == dr2)

    # ---- 3. fit_ridge_logistic ----
    s.section("3/5 fit_ridge_logistic 符号恢复与收缩")
    rng = np.random.default_rng(3)
    m = 400
    z = rng.normal(0, 1, m)
    X = np.column_stack([np.ones(m), z])
    y = ((z + rng.normal(0, 0.5, m)) > 0.3).astype(float)
    b = fit_ridge_logistic(X, y, 1.0)
    s.check("斜率符号恢复>0", bool(b[1] > 0), str(b))
    p = _sigmoid(X @ b)
    s.check("概率在 (0,1)", bool(((p > 0) & (p < 1)).all()))
    b_strong = fit_ridge_logistic(X, y, 1000.0)
    s.check("强正则收缩（|b| 变小）", abs(b_strong[1]) < abs(b[1]),
           f"{b_strong[1]:.4f} vs {b[1]:.4f}")
    s.check("截距有限", bool(np.isfinite(b[0])))

    # ---- 4. joint_walkforward 合成 DGP ----
    s.section("4/5 joint_walkforward 合成 DGP：OOS 可检测 + 确定性")
    n2 = 1500
    idx2 = pd.date_range("2016-01-01", periods=n2)
    rng = np.random.default_rng(42)
    t = np.zeros(n2)
    for i in range(1, n2):
        t[i] = 0.7 * t[i - 1] + rng.normal(0, 1)
    r = 0.0003 + 0.02 * t + 0.01 * rng.normal(0, 1, n2)
    close = pd.Series(100.0 * np.cumprod(1 + r), index=idx2)

    def to_pct(x, noise=0.0):
        v = np.asarray(x, float) + (rng.normal(0, noise, len(x)) if noise else 0.0)
        return pd.Series(v, index=idx2).rank(pct=True) * 100

    pct_map = {"f1": to_pct(t, 0.6),          # 真信号（含噪）
               "f2": to_pct(rng.normal(0, 1, n2)),   # 纯噪声
               "f3": to_pct(-t, 0.6)}         # 反向信号
    dm2 = {"f1": +1, "f2": +1, "f3": -1}
    kw = resonance_count(pct_map, dm2)
    corr_kw = pd.Series(kw).corr(pd.Series(t, index=idx2), method="spearman")
    s.check("共振度与真信号相关>0.3", bool(corr_kw > 0.3), str(corr_kw))
    jr = joint_walkforward(pct_map, close, horizon=10,
                           keys=["f1", "f2", "f3"], n_boot=200,
                           test_size=200, seed=0)
    met = jr.get("metrics") or {}
    s.check("OOS 样本量≥400", (met.get("n_oos") or 0) >= 400,
           str(met.get("n_oos")))
    s.check("OOS AUC>0.55", (met.get("auc") or 0.0) > 0.55, str(met.get("auc")))
    # DGP 为 AR(1) regime（rho=0.7）：train/test 基率有水平漂移，pooled
    # 朴素（OOS 事后基率）会惩罚校准；公平口径=逐折训练基率朴素，
    # 分离「水平漂移」与「条件技巧」。pooled 改进允许为负（漂移伪影）。
    s.check("OOS 公平基线改进>0（逐折训练基率朴素）",
           (met.get("logloss_improve_train") or -1.0) > 0.0, str(met))
    ch = (jr.get("cells") or {}).get("call") or {}
    hh = (jr.get("cells") or {}).get("high") or {}
    s.check("call 或 high 格 edge>0",
           (ch.get("edge_pp") is not None and ch["edge_pp"] > 0)
           or (hh.get("edge_pp") is not None and hh["edge_pp"] > 0),
           f"call={ch} high={hh}")
    s.check("折级 λ 记录为 float",
           len(jr["lams"]) >= 1
           and all(isinstance(x, float) for x in jr["lams"]), str(jr["lams"]))
    jr2 = joint_walkforward(pct_map, close, horizon=10,
                            keys=["f1", "f2", "f3"], n_boot=200,
                            test_size=200, seed=0)
    s.check("walk-forward 确定性（同种子）",
            jr["metrics"] == jr2["metrics"] and jr["lams"] == jr2["lams"])

    # ---- 5. D6 族 BH-FDR 手算 ----
    s.section("5/5 joint_run._apply_joint_fdr 族内 BH")
    rows = [
        {"method": "dose_trend", "horizon": 60, "p_shift": 0.001},
        {"method": "dose_high", "horizon": 60, "p_shift": 0.02},
        {"method": "logit_call", "horizon": 60, "p_shift": 0.30},
        {"method": "logit_high", "horizon": 20, "p_shift": None},
    ]
    fdr = _apply_joint_fdr(rows)
    s.check("族 n=3（None 不进族）", fdr["n_tests"] == 3, str(fdr))
    s.check("raw_sig=2", fdr["raw_sig"] == 2, str(fdr))
    s.check("q 单调递增", rows[0]["q"] < rows[1]["q"] < rows[2]["q"],
           str([r["q"] for r in rows]))
    s.check("None 格 q=None 且不显著",
           rows[3]["q"] is None and not rows[3]["sig_fdr"])
    s.check("q_min 手算（min p=0.001, n=3 → 0.003）",
           abs(rows[0]["q"] - 0.003) < 1e-9, str(rows[0]["q"]))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
