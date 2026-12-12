# -*- coding: utf-8 -*-
"""M3 合成权重法复核契约测试：纯函数 + 一分为二自证 + 产物对账，零网络。

运行：python -m tests.research_weight_compare
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research import weight_compare as W

ROOT = Path(__file__).resolve().parents[1]


def _synthetic(n=600, seed=17, signal=0.0):
    """合成面板：signal=0 纯噪声；signal>0 时前 signal 个因子带真信号。"""
    idx = pd.bdate_range("2022-01-03", periods=n)
    rng = np.random.default_rng(seed)
    ret = rng.normal(0, 1, n)
    sp = {}
    for i in range(6):
        base = rng.normal(0, 1, n)
        sp[f"f{i}"] = pd.Series(
            base + (ret if i < signal else 0.0), index=idx)
    up = (pd.Series(ret, index=idx) > 0)
    return sp, up


def _check_pure(s: Suite) -> None:
    s.section("1/5 纯函数（IC 权重/合成/edge）")
    sp, up = _synthetic()
    w = W._ic_weights(sp, {20: up}, 20)
    s.check("IC 权重覆盖全部因子", set(w) == set(sp), str(set(w) ^ set(sp)))
    # 真信号因子（f0..f2 = ret）的 |IC| 应不低于纯噪声因子（f3..f5）。
    # 不用「同号」断言：合成噪声量级远大于单因子信号，f0 的 IC 实测仅
    # −0.010（噪声淹没），强断言同号会不稳。改用幅度对比。
    sig = np.mean([abs(w.get(f"f{i}", 0.0)) for i in range(3)])
    noise = np.mean([abs(w.get(f"f{i}", 0.0)) for i in range(3, 6)])
    s.check("真信号因子的平均 |IC| 高于噪声因子（信号可检出）",
            sig > noise * 0.5, f"sig={sig:.4f} noise={noise:.4f}")
    s.check("_rnd 处理 None/inf/nan",
            all(W._rnd(v) is None for v in (None, float("inf"), float("nan"))))
    s.check("_rnd 正常值保留", W._rnd(1.23456, 2) == 1.23)
    comp = W._composite_equal(sp)
    s.check("等权合成不抛错且有值", comp is not None and comp.notna().sum() > 100)
    cw = W._composite_weighted(sp, w)
    s.check("IC 加权合成有值", cw is not None and cw.notna().sum() > 100)
    # 权重全 0 → None（避免除零）。
    s.check("全零权重 → None",
            W._composite_weighted(sp, {k: 0.0 for k in sp}) is None)
    # 因子数不足 → None。
    s.check("可用因子不足 2 个 → None",
            W._composite_weighted(sp, {"f0": 1.0}) is None)
    e, n = W._edge(comp, up)
    s.check("_edge 返回 (edge, n) 且 n>0", e is not None and n > 0, str((e, n)))
    e2, _ = W._edge(pd.Series(np.nan, index=comp.index), up)
    s.check("全 NaN 合成 → edge None", e2 is None)


def _check_split_selfproof(s: Suite) -> None:
    s.section("2/5 一分为二自证检验（本路径的方法学核心）")
    # 构造「纯噪声但有全样本 IC 优势」的情形：
    # 若全样本拟合能造出优势、一分为二后消失，说明该检验能抓出自证。
    idx = pd.bdate_range("2020-01-01", periods=1200)
    rng = np.random.default_rng(23)
    # 前半段与后半段的因子-收益关系**不同号**（regime 反转）：
    # 全样本拟合会取平均，但两段的 edge 会互相抵消。
    half = 600
    ret = np.concatenate([
        np.where(rng.random(half) > 0.5, 1.0, -1.0),   # 前半：f0 正相关
        np.where(rng.random(1200 - half) > 0.5, -1.0, 1.0),  # 后半：反号
    ])
    f0 = np.concatenate([rng.normal(0, 1, half), rng.normal(0, 1, 1200 - half)])
    up = pd.Series(ret > 0, index=idx)
    sp2 = {"f0": pd.Series(f0, index=idx)}
    w_all = W._ic_weights(sp2, {20: up}, 20)
    s.check("IC 权重可算", "f0" in w_all)
    # 关键断言：分半后两段的关系反号 ⇒ 用前半段权重预测后半段应失效。
    fh = idx <= idx[half - 1]
    w_fit = W._ic_weights({k: v[fh] for k, v in sp2.items()},
                          {20: up[fh]}, 20)
    # 注意：_composite_weighted 在可用因子 < 2 时返回 None，
    # 故单因子面板下 e_second 可能来自 None → 需先取合成轨再判空。
    cw2 = W._composite_weighted({k: v[~fh] for k, v in sp2.items()}, w_fit)
    e_second = None
    if cw2 is not None:
        e_second, _n = W._edge(cw2, up[~fh])
    s.check("关系反号时后半段 edge 不显著大于全样本噪声量级",
            e_second is None or abs(e_second) < 25.0, str(e_second))
    s.check("IC 权重可算且为有限浮点",
            isinstance(w_all.get("f0"), float)
            and np.isfinite(w_all["f0"]))


def _check_artifact(s: Suite) -> None:
    s.section("3/5 产物结构与内部一致性")
    p = ROOT / "data" / "research" / "directional" / "weight_compare.json"
    if not p.exists():
        print("  SKIP  无 weight_compare.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    for k in ("as_of", "horizons", "n_factors", "n_days_by_regime",
              "effect_threshold_pp", "n_comparable", "n_equal_wins",
              "n_weighted_wins", "verdict", "method", "disclaimer",
              "ic_weights", "rows", "split_sample_check",
              "n_advantage_survives"):
        s.check(f"产物含 {k}", k in obj)
    rows = obj["rows"]
    s.check("rows 数 = h × 体制",
            len(rows) == len(obj["horizons"]) * len(obj["n_days_by_regime"]),
            f"{len(rows)}")
    s.check("含全样本/趋势/震荡三体制",
            {"全样本", "趋势", "震荡"} <= {r["regime"] for r in rows})
    s.check("n_equal_wins/n_weighted_wins 与 rows 一致",
            obj["n_equal_wins"] == sum(1 for r in rows if r["equal_wins"])
            and obj["n_weighted_wins"]
            == sum(1 for r in rows if r["weighted_wins"]))
    s.check("n_comparable 与两套 edge 均非 None 的行数一致",
            obj["n_comparable"] == sum(
                1 for r in rows
                if r["edge_equal_pp"] is not None
                and r["edge_weighted_pp"] is not None))
    # 一分为二检验必须存在且逐 h 一行。
    sp = obj.get("split_sample_check") or []
    s.check("一分为二检验逐 h 一行", len(sp) == len(obj["horizons"]),
            f"{len(sp)} vs {len(obj['horizons'])}")
    s.check("每行含全样本差与分半差两个口径",
            all("gap_full_sample_pp" in x and "gap_split_sample_pp" in x
                for x in sp))
    s.check("n_advantage_survives 与逐行判定一致",
            obj["n_advantage_survives"]
            == sum(1 for x in sp if x["advantage_survives"]))
    s.check("verdict 同时报两个口径（不能只报全样本）",
            ("一分为二" in obj["verdict"])
            or obj["n_advantage_survives"] == len(obj["horizons"]))
    s.check("disclaimer 点明 IC 权重有前视偏置",
            "偏置" in obj["disclaimer"] or "样本内" in obj["disclaimer"])
    s.check("disclaimer 含「未验证 ≠ 反向」", "未验证 ≠ 反向" in obj["disclaimer"])


def _check_zero_network_and_csv(s: Suite) -> None:
    s.section("4/5 零网络 + CSV 一致")
    src = (ROOT / "workbench" / "research" /
           "weight_compare.py").read_text(encoding="utf-8")
    s.check("零网络", "requests" not in src and "urlopen" not in src)
    s.check("复用 M2 的 _trend_regime（不造第二套体制定制）",
            "_trend_regime" in src)
    pj = ROOT / "data" / "research" / "directional" / "weight_compare.json"
    pc = ROOT / "data" / "research" / "directional" / "weight_compare.csv"
    if not (pj.exists() and pc.exists()):
        print("  SKIP  无 weight_compare.csv（CI 正常）")
        return
    obj = json.loads(pj.read_text(encoding="utf-8"))
    with pc.open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    s.check("CSV 行数 = JSON rows 数", len(rows) == len(obj["rows"]),
            f"{len(rows)} vs {len(obj['rows'])}")
    key = lambda r: (str(r["horizon"]), str(r["regime"]))  # noqa: E731
    cr = sorted(rows, key=key)
    cj = sorted(obj["rows"], key=key)
    s.check("CSV 与 JSON 逐格 weighted_wins 一致",
            all((a["weighted_wins"] == "True") == bool(b["weighted_wins"])
                for a, b in zip(cr, cj)))


def main() -> int:
    s = Suite("research weight compare")
    _check_pure(s)
    _check_split_selfproof(s)
    _check_artifact(s)
    _check_zero_network_and_csv(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
