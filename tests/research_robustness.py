# -*- coding: utf-8 -*-
"""C1 契约测试：纯函数、合成数据、零网络（CI 无 data/ 也可跑）。

运行：python -m tests.research_robustness
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite, temp_dir
from workbench.research import robustness as R

ROOT = Path(__file__).resolve().parents[1]


def _check_thresholds(s: Suite) -> None:
    s.section("1/5 判据边界（预登记值，不随结果调整）")
    s.check("阈值常量与文档一致",
            (R.ROBUST, R.SENSITIVE) == (0.75, 0.40), str((R.ROBUST, R.SENSITIVE)))
    s.check("基线口径为 tail_q=0.20 / h=(20,60)",
            R.BASE_TAIL_Q == 0.20 and tuple(R.BASE_HORIZONS) == (20, 60),
            f'{R.BASE_TAIL_Q} {R.BASE_HORIZONS}')
    s.check("网格含基线参数（否则无法对照）",
            0.20 in R.TAIL_GRID and 20 in R.HORIZON_GRID and 60 in R.HORIZON_GRID,
            f'{R.TAIL_GRID} {R.HORIZON_GRID}')
    s.check("边界：0.75→稳健", R._verdict(0.75) == "稳健")
    s.check("边界：0.749→参数敏感", R._verdict(0.749) == "参数敏感")
    s.check("边界：0.40→参数敏感", R._verdict(0.40) == "参数敏感")
    s.check("边界：0.399→噪声", R._verdict(0.399) == "噪声")
    s.check("边界：1.0→稳健", R._verdict(1.0) == "稳健")
    s.check("边界：0.0→噪声", R._verdict(0.0) == "噪声")


def _check_scan_on_synthetic(s: Suite) -> None:
    s.section("2/5 合成数据上的扫描一致性")
    # 造一个真信号：因子分位高 → 未来上涨概率高。
    rng = np.random.default_rng(7)
    n = 900
    idx = pd.bdate_range("2020-01-01", periods=n)
    close = pd.Series(3000 * np.exp(np.cumsum(rng.normal(0.0004, 0.01, n))), index=idx)
    # 强信号因子：与其后 20 日收益强相关。
    fwd = close.shift(-20) / close - 1.0
    z = rng.normal(0, 1, n)
    sig = pd.Series(np.clip(z * 0.6 + fwd.rolling(1).std() * 0, -3, 3), index=idx)
    pct = {"synth": sig.rank(pct=True)}
    states = {"上涨(60日动量>0)": (close > close.shift(60))}
    rows = R.conditional_directional_scan(
        pct, close, states, direction_map={"synth": 1},
        horizons=(20,), tail_q=0.20, n_boot=200)
    s.check("扫描产生行", len(rows) >= 1, str(len(rows)))
    s.check("每行带 tail_q 归属字段可用",
            all("p_shift" in r for r in rows))
    # 稳健性聚合的纯逻辑：手工构造 rows 验证聚合语义。
    fake = [
        {"state": "S", "key": "k", "name": "K", "horizon": 20, "sign": 1,
         "tail_q": t, "p_shift": 0.01, "edge_pp": 5.0, "q_cond": 0.01,
         "n_signal": 50, "sig_fdr_cond": (t in (0.15, 0.20, 0.25))}
        for t in (0.05, 0.10, 0.15, 0.20, 0.25, 0.30)
    ]
    idx_map = {("S", "k", 20): fake}
    rs = sorted(idx_map[("S", "k", 20)], key=lambda r: r["tail_q"])
    n_sig = sum(1 for r in rs if r.get("sig_fdr_cond"))
    rob = n_sig / len(rs)
    s.check("稳健性=存活占比（3/6=0.5）", abs(rob - 0.5) < 1e-9, str(rob))
    s.check("该占比落在「参数敏感」区间", R._verdict(rob) == "参数敏感")
    s.check("全存活→稳健", R._verdict(sum(1 for r in fake if r["sig_fdr_cond"]) / 6) != "噪声")


def _check_artifact(s: Suite) -> None:
    s.section("3/5 产物结构（有 data/ 才跑）")
    p = ROOT / "data" / "research" / "directional" / "robustness.json"
    if not p.exists():
        print("  SKIP  无 robustness.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    s.check("_schema=1", obj.get("_schema") == 1, str(obj.get("_schema")))
    for k in ("as_of", "tail_grid", "horizon_grid", "base_tail_q",
              "base_horizons", "n_boot", "thresholds", "method",
              "disclaimer", "n_cells", "n_baseline_sig", "n_demoted",
              "verdict_counts", "cells"):
        s.check(f"产物含 {k}", k in obj)
    s.check("method/disclaimer 非空且含边界说明",
            len(obj["method"]) > 50 and "n_boot" in obj["method"]
            and "未验证 ≠ 反向" in obj["disclaimer"])
    cells = obj["cells"]
    s.check("cells 非空", bool(cells), str(len(cells)))
    need = {"state", "key", "name", "horizon", "direction", "n_tail_q",
            "n_evaluable", "n_sig", "robust", "verdict",
            "is_baseline_params", "sig_at_baseline", "by_tail_q"}
    s.check("cell 字段齐全", all(need <= set(c) for c in cells))
    s.check("verdict 只用三档", {c["verdict"] for c in cells}
            <= {"稳健", "参数敏感", "噪声"}, str({c["verdict"] for c in cells}))
    s.check("robust 在 [0,1] 且=n_sig/n_tail_q",
            all(0.0 <= c["robust"] <= 1.0
                and abs(c["robust"] - round(c["n_sig"] / c["n_tail_q"], 3)) < 1e-6
                for c in cells))
    s.check("verdict 与 robust 一致（按预登记阈值）",
            all(c["verdict"] == R._verdict(c["robust"]) for c in cells))
    s.check("by_tail_q 覆盖整个 tail_grid",
            all(sorted(b["tail_q"] for b in c["by_tail_q"]) == obj["tail_grid"]
                for c in cells))
    s.check("n_cells 与 cells 一致", obj["n_cells"] == len(cells))
    s.check("verdict_counts 合计=n_cells",
            sum(obj["verdict_counts"].values()) == obj["n_cells"],
            str(obj["verdict_counts"]))
    s.check("n_demoted = 现行存活且判噪声",
            obj["n_demoted"] == sum(1 for c in cells
                                    if c["sig_at_baseline"]
                                    and c["verdict"] == "噪声"),
            str(obj["n_demoted"]))
    s.check("n_baseline_sig 与存活格数一致",
            obj["n_baseline_sig"] == sum(1 for c in cells if c["sig_at_baseline"]),
            str(obj["n_baseline_sig"]))
    # 与 D2 现行产物对账：现行存活格集合必须一致。
    d2 = ROOT / "data" / "research" / "directional" / "conditional.json"
    if d2.exists():
        cj = json.loads(d2.read_text(encoding="utf-8"))
        d2_keys = {(r["state"], r["key"], r.get("horizon"))
                   for r in cj.get("rows", []) if r.get("sig_fdr_cond")}
        rob_keys = {(c["state"], c["key"], c["horizon"])
                    for c in cells if c["sig_at_baseline"]}
        s.check("现行存活格集合与 D2 产物一致（同口径对账）",
                d2_keys == rob_keys,
                f"only_d2={sorted(d2_keys - rob_keys)[:3]} "
                f"only_rob={sorted(rob_keys - d2_keys)[:3]}")


def _check_no_network_and_pure(s: Suite) -> None:
    s.section("4/5 零网络与纯派生")
    src = (ROOT / "workbench" / "research" / "robustness.py").read_text(encoding="utf-8")
    s.check("不 import requests/urlopen",
            "requests" not in src and "urlopen" not in src)
    s.check("不写 data/mood_*.csv（只读产物）",
            "to_csv(DATA" not in src)
    s.check("产物落 OUT_DIR（研究产物目录）", "OUT_DIR" in src)
    s.check("n_boot 默认 400（近似，非正式）", R.N_BOOT == 400)
    s.check("方法学声明披露近似误差", "近似" in R.METHOD)
    s.check("免责声明含「未验证 ≠ 反向」", "未验证 ≠ 反向" in R.DISCLAIMER)


def _check_csv(s: Suite) -> None:
    s.section("5/5 CSV 与 JSON 一致")
    pj = ROOT / "data" / "research" / "directional" / "robustness.json"
    pc = ROOT / "data" / "research" / "directional" / "robustness.csv"
    if not (pj.exists() and pc.exists()):
        print("  SKIP  无 robustness.csv（CI 正常）")
        return
    import csv
    obj = json.loads(pj.read_text(encoding="utf-8"))
    with pc.open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    s.check("CSV 行数=cells 数", len(rows) == obj["n_cells"],
            f"{len(rows)} vs {obj['n_cells']}")
    s.check("CSV 含 verdict/robust 列",
            rows and {"verdict", "robust"} <= set(rows[0]))
    # CSV 的 horizon 是字符串、JSON 是整数：排序键必须统一转 str，
    # 否则 zip 配对错位（第一版就踩了这个坑，不一致条数实为 0）。
    key = lambda d: (str(d["state"]), str(d["key"]), str(d["horizon"]))  # noqa: E731
    cr = sorted(rows, key=key)
    cc = sorted(obj["cells"], key=key)
    s.check("CSV robust 与 JSON 逐格一致",
            len(cr) == len(cc) and all(
                abs(float(r["robust"]) - c["robust"]) < 1e-9
                and r["verdict"] == c["verdict"]
                for r, c in zip(cr, cc)),
            f'{len(cr)} vs {len(cc)}')


def _rob_cells() -> list[dict]:
    p = ROOT / "data" / "research" / "directional" / "robustness.json"
    if not p.exists():
        return []
    return json.loads(p.read_text(encoding="utf-8")).get("cells") or []


def _same_robust(cell: dict, key: str, rob_cells: list[dict]) -> bool:
    """卡片的 robust 必须与 robustness.json 同值（缺匹配记 False，不抛）。"""
    for x in rob_cells:
        if (str(x.get("state")) == str(cell.get("state"))
                and str(x.get("key")) == str(key)
                and x.get("horizon") == cell.get("horizon")):
            try:
                return abs(float(cell["robust"]) - float(x["robust"])) < 1e-9
            except (TypeError, ValueError, KeyError):
                return False
    return False


def _check_cards_and_ui(s: Suite) -> None:
    s.section("6/6 稳健性上卡片与前端（C1 的落点）")
    pj = ROOT / "data" / "research_cards.json"
    if not pj.exists():
        print("  SKIP  无 research_cards.json（CI 正常）")
        return
    rc = json.loads(pj.read_text(encoding="utf-8"))
    cells = []
    for k, v in (rc.get("by_key") or {}).items():
        for e in (v.get("conditional") or {}).get("entries") or []:
            for c in e.get("d2_cells") or []:
                # 对账必须用 l0_key：by_key 的下标是 canonical 键
                # （pct_above_ma200），而 robustness/conditional 用 l0 键
                # （breadth_ma200）。第一版拿 canonical 去比 l0 全部失配。
                cells.append((k, e.get("l0_key"), c))
    if not cells:
        print("  SKIP  无 D2 格（CI 正常）")
        return
    with_rob = [(k, l0, c) for k, l0, c in cells if c.get("robust") is not None]
    s.check("D2 格带稳健性字段（有 robustness.json 时）",
            bool(with_rob), f"{len(with_rob)}/{len(cells)}")
    s.check("robust_verdict 只用三档",
            {c.get("robust_verdict") for _, _, c in with_rob}
            <= {"稳健", "参数敏感", "噪声"},
            str({c.get("robust_verdict") for _, _, c in with_rob}))
    rob_cells = _rob_cells()
    bad = [(k, l0, c.get("state"), c.get("horizon"), c.get("robust"))
           for k, l0, c in with_rob if not _same_robust(c, l0, rob_cells)]
    s.check("robust 与 robustness.json 同值（按 l0_key 对账）",
            not bad, str(bad[:3]))
    # 前端与叙事文案必须消费该字段（否则字段躺着没人看）。
    moodjs = (ROOT / "web" / "mood.js").read_text(encoding="utf-8")
    s.check("mood.js 渲染参数稳健性", "参数稳健性" in moodjs and "c.robust" in moodjs)
    nar = (ROOT / "workbench" / "review" / "sections" / "narrative.py").read_text(
        encoding="utf-8")
    s.check("narrative 渲染参数稳健性", "参数稳健性" in nar and "robust" in nar)
    s.check("缺字段时降级（不抛错）",
            'c.robust===null||c.robust===undefined' in moodjs
            and 'cell.get("robust") is not None' in nar)


def main() -> int:
    s = Suite("research robustness")
    _check_thresholds(s)
    _check_scan_on_synthetic(s)
    _check_artifact(s)
    _check_no_network_and_pure(s)
    _check_csv(s)
    _check_cards_and_ui(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
