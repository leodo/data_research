# -*- coding: utf-8 -*-
"""M2 体制分层契约测试：纯函数判据 + 产物对账，零网络。

运行：python -m tests.research_regime
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research import regime as R

ROOT = Path(__file__).resolve().parents[1]


def _cell(edge_t, edge_r, n_t=50, n_r=50):
    return {"edge_pp": edge_t, "n_signal": n_t} if edge_t is not None else None


def _check_compare_criteria(s: Suite) -> None:
    s.section("1/5 判据纯函数（含第一版高估的回归锁定）")
    # 真反转：两侧同号检验都强。
    cat, diff = R._compare({"edge_pp": -31.38}, {"edge_pp": 35.30})
    s.check("两侧强且反号 → 真反转",
            cat == "真反转（两侧同号检验都强）" and diff == 66.68, f"{cat} {diff}")
    # 回归锁定：第一版把「一侧弱」也计为体制依赖，高估了结论。
    cat2, _ = R._compare({"edge_pp": -0.60}, {"edge_pp": 20.07})
    s.check("反号但单侧弱 → 不计真反转（第一版高估的回归锁）",
            cat2 == "符号相反但单侧弱", cat2)
    s.check("反号且单侧弱 → 符号相反但单侧弱（20 vs -1，|−1|<10）",
            R._compare({"edge_pp": 20.0}, {"edge_pp": -1.0})[0]
            == "符号相反但单侧弱")
    s.check("两侧同号且差异 >=10pp → 幅度差异大",
            R._compare({"edge_pp": 25.0}, {"edge_pp": 12.0})[0]
            == "幅度差异大")
    s.check("两侧同号差异小 → 体制稳健",
            R._compare({"edge_pp": 20.0}, {"edge_pp": 18.0})[0] == "体制稳健")
    s.check("单侧 None → 单侧成立",
            R._compare({"edge_pp": 20.0}, None)[0] == "单侧成立（仅趋势）")
    s.check("双侧 None → 双侧样本不足",
            R._compare(None, None)[0] == "双侧样本不足")
    s.check("edge 为 None → 单侧成立",
            R._compare({"edge_pp": None}, {"edge_pp": 5.0})[0]
            == "单侧成立（仅震荡）")
    s.check("BOTH_STRONG 门槛存在且 = 10.0", R.BOTH_STRONG_PP == 10.0)
    s.check("差异门槛存在且 = 10.0", R.DIFF_THRESHOLD_PP == 10.0)


def _check_regime_function(s: Suite) -> None:
    s.section("2/5 体制度量构造")
    idx = pd.bdate_range("2020-01-01", periods=1200)
    rng = np.random.default_rng(11)
    # 强趋势序列：|60 日动量| 大。
    trend = pd.Series(3000 * np.exp(np.cumsum(
        np.where(rng.random(1200) > 0.5, 0.02, -0.02))), index=idx)
    regs = R._trend_regime(trend)
    s.check("返回趋势/震荡两个 mask", set(regs) == {"趋势", "震荡"})
    s.check("mask 是布尔 dtype",
            all(str(v.dtype).startswith("bool") for v in regs.values()))
    s.check("趋势与震荡不重叠",
            int((regs["趋势"] & regs["震荡"]).sum()) == 0)
    # 两端占比：各约 30%（滚动分位下 <=0.3 / >=0.7）。
    n = len(trend)
    for k in ("趋势", "震荡"):
        frac = int(regs[k].sum()) / n
        s.check(f"{k} 占比在 15%–45% 之间", 0.15 <= frac <= 0.45, f"{frac:.1%}")
    # 常量序列：动量为 0，分位应退化但不抛错。
    flat = pd.Series(3000.0, index=idx)
    r2 = R._trend_regime(flat)
    s.check("常量序列不抛错且无 NaN",
            not any(bool(r2[k].isna().any()) for k in r2))


def _check_artifact(s: Suite) -> None:
    s.section("3/5 产物结构与内部一致性")
    p = ROOT / "data" / "research" / "directional" / "regime.json"
    if not p.exists():
        print("  SKIP  无 regime.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    for k in ("as_of", "momentum_window", "roll_year", "hi_q", "lo_q",
              "dropped_band", "min_state_days", "diff_threshold_pp",
              "regime_days", "regime_text", "method", "disclaimer",
              "counts", "summary", "rows"):
        s.check(f"产物含 {k}", k in obj)
    summ = obj["summary"]
    s.check("counts 与 summary 分类一致",
            sum(obj["counts"].values()) == len(summ),
            f"{sum(obj['counts'].values())} vs {len(summ)}")
    s.check("state 维已恢复（不再恒为 regime）",
            len({x["state"] for x in summ}) > 1,
            str({x["state"] for x in summ}))
    s.check("中间带确实被丢弃（hi_q-lo_q=0.4）",
            abs((obj["hi_q"] - obj["lo_q"]) - 0.4) < 1e-9)
    s.check("真反转格两侧 |edge| 都达门槛",
            all(abs(x["edge_trend_pp"]) >= obj["diff_threshold_pp"]
                and abs(x["edge_range_pp"]) >= obj["diff_threshold_pp"]
                for x in summ
                if x["category"] == "真反转（两侧同号检验都强）"))
    s.check("体制稳健格差异 < 门槛",
            all((x["diff_pp"] is not None
                 and x["diff_pp"] < obj["diff_threshold_pp"])
                for x in summ if x["category"] == "体制稳健"))
    s.check("每个 summary 行类别在已登记集合内",
            {x["category"] for x in summ} <= {
                "真反转（两侧同号检验都强）", "符号相反但单侧弱",
                "幅度差异大", "幅度差异大但单侧弱", "体制稳健",
                "单侧成立（仅趋势）", "单侧成立（仅震荡）", "双侧样本不足"},
            str({x["category"] for x in summ}))
    s.check("method 披露中间带丢弃", "中间" in obj["method"])
    s.check("disclaimer 含「未验证 ≠ 反向」",
            "未验证 ≠ 反向" in obj["disclaimer"])
    s.check("disclaimer 点明单一体制度假设", "一种" in obj["disclaimer"])


def _check_zero_network_and_csv(s: Suite) -> None:
    s.section("4/5 零网络 + 复用 D2 机器 + CSV 一致")
    src = (ROOT / "workbench" / "research" / "regime.py").read_text(encoding="utf-8")
    s.check("零网络", "requests" not in src and "urlopen" not in src)
    s.check("复用 conditional_directional_scan 不造第二套",
            "conditional_directional_scan" in src)
    s.check("复用 _load_mood_states（与 D2 同状态定义）",
            "_load_mood_states" in src)
    pj = ROOT / "data" / "research" / "directional" / "regime.json"
    pc = ROOT / "data" / "research" / "directional" / "regime.csv"
    if not (pj.exists() and pc.exists()):
        print("  SKIP  无 regime.csv（CI 正常）")
        return
    obj = json.loads(pj.read_text(encoding="utf-8"))
    with pc.open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    s.check("CSV 行数 = JSON summary 数", len(rows) == len(obj["summary"]),
            f"{len(rows)} vs {len(obj['summary'])}")
    key = lambda r: (str(r["state"]), str(r["key"]), str(r["horizon"]))  # noqa: E731
    cr = sorted(rows, key=key)
    cj = sorted(obj["summary"], key=key)
    s.check("CSV 与 JSON 逐格 category 一致",
            all(a["category"] == b["category"] for a, b in zip(cr, cj)))


def main() -> int:
    s = Suite("research regime")
    _check_compare_criteria(s)
    _check_regime_function(s)
    _check_artifact(s)
    _check_zero_network_and_csv(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
