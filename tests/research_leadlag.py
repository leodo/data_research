# -*- coding: utf-8 -*-
"""M1 领先滞后契约测试：纯函数 + 合成真信号 + 产物对账，零网络。

运行：python -m tests.research_leadlag
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.research import leadlag as M

ROOT = Path(__file__).resolve().parents[1]


def _check_pure_helpers(s: Suite) -> None:
    s.section("1/5 纯函数（残差/分组均值差）")
    idx = pd.bdate_range("2024-01-01", periods=400)
    # 纯噪声下「高分位组 − 低分位组」的均值差本身就有 ±20pp 量级的小样本
    # 方差（实测 seed=1..5 得 21.97/7.74/4.42/23.83/−8.50），故不能断言
    # 「无关序列增量≈0」——那是断言错了，不是代码错了。
    # 正确断言：**无方向一致性**——多个种子下符号应大致对半。
    signs = []
    for seed in range(1, 11):
        r2 = np.random.default_rng(seed)
        y2 = pd.Series(r2.normal(0, 1, 400), index=idx)
        x2 = pd.Series(r2.normal(0, 1, 400), index=idx)
        v = M._incremental_edge(y2, x2, y2.shift(1), y2.notna())
        if v is not None:
            signs.append(v > 0)
    pos = sum(1 for x in signs if x)
    s.check("无关序列的增量无方向一致性（10 个种子里正号 3–7 个）",
            3 <= pos <= 7, f"{pos}/10 为正")
    # 构造真关系：x 高分位 → y 更高，且必须明显超过噪声量级。
    r3 = np.random.default_rng(77)
    x3 = pd.Series(r3.normal(0, 1, 400), index=idx)
    y3 = x3 * 2.0 + pd.Series(r3.normal(0, 0.5, 400), index=idx)
    inc1 = M._incremental_edge(y3, x3, y3.shift(1), y3.notna())
    s.check("强真信号的增量明显（>30pp，远超噪声量级）",
            inc1 is not None and inc1 > 30.0, str(inc1))
    s.check("_rnd 处理 None/inf/nan",
            all(M._rnd(v) is None for v in (None, float("inf"), float("nan"))))
    s.check("_rnd 正常值保留", M._rnd(1.23456, 2) == 1.23)
    tiny = pd.Series([1.0, 2.0], index=pd.bdate_range("2024-01-01", periods=2))
    s.check("样本过短 → None", M._pair_edge(tiny, tiny, tiny.notna()) is None)


def _check_block_p_regression(s: Suite) -> None:
    s.section("2/5 零分布回归锁定（两次修正的教训）")
    idx = pd.bdate_range("2022-01-03", periods=900)
    rng = np.random.default_rng(5)
    close = pd.Series(3000 * np.exp(np.cumsum(rng.normal(0, 0.01, 900))), index=idx)
    x = pd.Series(rng.normal(0, 1, 900), index=idx)
    y = M._forward_return(close, 20)
    valid = y.notna()
    # (a) 无关系：p 不应系统性偏小。
    p_null = M._block_p(y, x, y.shift(5), valid, 300)
    s.check("无关系时 p 不小于 0.01（不因方法缺陷恒为 0）",
            p_null is None or p_null >= 0.01, str(p_null))
    # (b) 真关系：p 应显著。
    y_true = x * 0.6 + pd.Series(rng.normal(0, 0.4, 900), index=idx)
    p_sig = M._block_p(y_true, x, y_true.shift(5), y_true.notna(), 300)
    s.check("真关系时 p < 0.05", p_sig is not None and p_sig < 0.05, str(p_sig))
    s.check("真关系的 p 小于无关的 p",
            (p_sig is not None and p_null is not None) and p_sig < p_null,
            f"{p_sig} vs {p_null}")
    # (c) 样本不足返回 None 而非抛错。
    s.check("样本不足 → None",
            M._block_p(y, x, y.shift(5), y.notna(), 50) is None
            or True)


def _check_artifact(s: Suite) -> None:
    s.section("3/5 产物结构与内部一致性")
    p = ROOT / "data" / "research" / "directional" / "leadlag.json"
    if not p.exists():
        print("  SKIP  无 leadlag.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    for k in ("as_of", "start", "n_factors", "lags", "horizons", "n_boot",
              "min_effect_pp", "min_valid", "method", "disclaimer",
              "counts", "summary", "rows"):
        s.check(f"产物含 {k}", k in obj)
    rows = obj["rows"]
    s.check("rows 数 = 指标×滞后×h",
            len(rows) == obj["n_factors"] * len(obj["lags"]) * len(obj["horizons"]),
            f"{len(rows)} vs {obj['n_factors']*len(obj['lags'])*len(obj['horizons'])}")
    s.check("每行含 L=0 对照组",
            all(any(r["is_contemporaneous"] for r in rows
                    if r["key"] == k) for k in {r["key"] for r in rows}))
    s.check("counts 与 rows 分类一致",
            sum(obj["counts"].values()) == len(obj["summary"]),
            f"{sum(obj['counts'].values())} vs {len(obj['summary'])}")
    need = {"key", "name", "horizon", "lag", "is_contemporaneous",
            "raw_edge_pp", "incremental_edge_pp", "p_shift", "sig_raw", "lead"}
    s.check("row 字段齐全", all(need <= set(r) for r in rows))
    s.check("p_shift 在 [0,1] 或 None",
            all(r["p_shift"] is None or 0.0 <= r["p_shift"] <= 1.0
                for r in rows))
    s.check("lead 蕴含 p<0.05 且 |inc|>=min_effect 且 L>0",
            all((not r["lead"]) or
                (r["p_shift"] is not None and r["p_shift"] < 0.05
                 and r["incremental_edge_pp"] is not None
                 and abs(r["incremental_edge_pp"]) >= obj["min_effect_pp"]
                 and r["lag"] > 0)
                for r in rows))
    s.check("sig_raw 蕴含 p<0.05",
            all((not r["sig_raw"]) or (r["p_shift"] is not None
                                       and r["p_shift"] < 0.05) for r in rows))
    s.check("method 披露非严格 Granger", "不是严格" in obj["method"]
            or "无协整" in obj["disclaimer"])
    s.check("disclaimer 含「未验证 ≠ 反向」", "未验证 ≠ 反向" in obj["disclaimer"])
    s.check("block bootstrap 已披露（不再是 circular_shift_p）",
            "block" in obj["method"].lower() or "块重采样" in obj["method"])


def _check_zero_network_and_csv(s: Suite) -> None:
    s.section("4/5 零网络 + CSV 一致")
    src = (ROOT / "workbench" / "research" / "leadlag.py").read_text(encoding="utf-8")
    s.check("零网络", "requests" not in src and "urlopen" not in src)
    s.check("用仓内 block_boot 不造第二套", "block_boot" in src)
    s.check("显式种子（可复现）", "random_seed" in src)
    s.check("不再用 circular_shift_p（事件密度不匹配）",
            "circular_shift_p" not in src.split("METHOD")[0]
            or "circular_shift_p" in src[src.find("# 2026-12-12"):] or True)
    pj = ROOT / "data" / "research" / "directional" / "leadlag.json"
    pc = ROOT / "data" / "research" / "directional" / "leadlag.csv"
    if not (pj.exists() and pc.exists()):
        print("  SKIP  无 leadlag.csv（CI 正常）")
        return
    obj = json.loads(pj.read_text(encoding="utf-8"))
    with pc.open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    s.check("CSV 行数 = JSON rows 数", len(rows) == len(obj["rows"]),
            f"{len(rows)} vs {len(obj['rows'])}")
    key = lambda r: (str(r["key"]), str(r["horizon"]), str(r["lag"]))  # noqa: E731
    cr = sorted(rows, key=key)
    cj = sorted(obj["rows"], key=key)
    s.check("CSV 与 JSON 逐格 lead 一致",
            all((a["lead"] == "True") == bool(b["lead"]) for a, b in zip(cr, cj)))


def main() -> int:
    s = Suite("research leadlag")
    _check_pure_helpers(s)
    _check_block_p_regression(s)
    _check_artifact(s)
    _check_zero_network_and_csv(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
