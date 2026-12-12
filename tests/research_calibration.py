# -*- coding: utf-8 -*-
"""C3 概率校准契约测试：纯函数 + 合成数据 + 产物对账，零网络。

运行：python -m tests.research_calibration
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from tests._harness import Suite
from workbench.research import calibration as C

ROOT = Path(__file__).resolve().parents[1]


def _check_mapping_pure(s: Suite) -> None:
    s.section("1/5 映射与校准纯函数")
    rng = np.random.default_rng(11)
    n = 400
    # 造「系统性高估」的预测：pred 偏高、act 偏低。
    act = rng.random(n) < 0.5
    pred = np.clip(rng.random(n) * 0.5 + 0.5, 0.0, 1.0)
    mp = C._fit_mapping(pred, act.astype(float))
    s.check("映射表箱数=常数", len(mp["bins"]) == C.N_BINS, str(len(mp["bins"])))
    s.check("每箱含 lo/hi/n/actual/usable",
            all({"lo", "hi", "n", "actual", "usable"} <= set(b) for b in mp["bins"]))
    s.check("箱边界单调且覆盖 [0,1]",
            mp["bins"][0]["lo"] == 0.0 and mp["bins"][-1]["hi"] == 1.0
            and all(mp["bins"][i]["hi"] == mp["bins"][i + 1]["lo"]
                    for i in range(len(mp["bins"]) - 1)))
    s.check("箱样本合计=n", sum(b["n"] for b in mp["bins"]) == n,
            str(sum(b["n"] for b in mp["bins"])))
    cal = C._apply_mapping(pred, mp)
    s.check("校准值落在 [0,1]", bool((cal >= 0).all() and (cal <= 1).all()))
    s.check("校准后均值贴近实际均值",
            abs(float(cal.mean()) - float(act.mean())) < 0.02,
            f'{cal.mean():.4f} vs {act.mean():.4f}')
    s.check("校准后 brier 低于校准前",
            C.brier_score(cal, act.astype(float))
            < C.brier_score(pred, act.astype(float)))


def _check_ece_regression(s: Suite) -> None:
    s.section("2/5 ECE 回归锁定（第一版的坏点）")
    # 第一版 _ece 从映射表读 b["mean_pred"]（原预测的箱均值、不随传入 p 变），
    # 于是 _ece(cal) 恒等于 _ece(pred)，判据形同虚设。此处锁定修好的行为。
    rng = np.random.default_rng(13)
    n = 500
    act = (rng.random(n) < 0.45).astype(float)
    pred = np.clip(rng.random(n) * 0.4 + 0.55, 0.0, 1.0)
    mp = C._fit_mapping(pred, act)
    cal = C._apply_mapping(pred, mp)
    e_before, e_after = C._ece(pred, act), C._ece(cal, act)
    s.check("ECE 随传入预测变化（不再恒等）", e_before != e_after,
            f"before={e_before} after={e_after}")
    s.check("校准后 ECE 严格下降", e_after < e_before,
            f"{e_before} → {e_after}")
    s.check("完美校准的 ECE≈0",
            C._ece(act, act) < 1e-9, str(C._ece(act, act)))
    s.check("全猜 0.5 而实际有偏时 ECE>0",
            C._ece(np.full(n, 0.5), act) > 0.0, str(C._ece(np.full(n, 0.5), act)))
    s.check("签名不含 mp（不再接受映射表参数）",
            C._ece.__code__.co_varnames[:2] == ("pred", "act"),
            str(C._ece.__code__.co_varnames[:3]))


def _check_judgement_rules(s: Suite) -> None:
    s.section("3/5 判据常量与预登记")
    s.check("均值容差 0.02", C.MEAN_TOL == 0.02)
    s.check("箱数 5 且最小箱样本 5",
            (C.N_BINS, C.MIN_BIN_N) == (5, 5))
    s.check("OOF 披露非空且点明样本内", "样本内" in C.OOF_NOTE)
    s.check("免责声明点明 ECE≈0 是构造出来的",
            "构造出来的" in C.DISCLAIMER and "不能当作" in C.DISCLAIMER)
    s.check("方法学声明含等频分箱与箱内回退",
            "等频" in C.METHOD and "回退" in C.METHOD)


def _check_artifact(s: Suite) -> None:
    s.section("4/5 产物结构（有 data/ 才跑）")
    p = ROOT / "data" / "research" / "directional" / "calibration.json"
    if not p.exists():
        print("  SKIP  无 calibration.json（CI 正常）")
        return
    obj = json.loads(p.read_text(encoding="utf-8"))
    if not obj.get("available"):
        print("  SKIP  calibration 不可用（样本不足）")
        return
    s.check("_schema=1", obj.get("_schema") == 1, str(obj.get("_schema")))
    for k in ("as_of", "n", "n_bins", "min_bin_n", "before", "after",
              "mapping", "judgement", "method", "disclaimer", "oof_note"):
        s.check(f"产物含 {k}", k in obj)
    for side in ("before", "after"):
        s.check(f"{side} 含 brier/mean_pred/mean_actual/ece",
                {"brier", "mean_pred", "mean_actual", "ece"}
                <= set(obj[side]))
    j = obj["judgement"]
    s.check("judgement 四项齐备",
            {"brier_improved", "mean_aligned", "ece_improved",
             "mean_tolerance", "all_pass"} <= set(j))
    s.check("all_pass 与三项一致",
            j["all_pass"] == all(j[k] for k in
                                 ("brier_improved", "mean_aligned", "ece_improved")))
    s.check("after.brier < before.brier",
            obj["after"]["brier"] < obj["before"]["brier"],
            f'{obj["before"]["brier"]} → {obj["after"]["brier"]}')
    s.check("after 均值对齐在容差内",
            abs(obj["after"]["mean_pred"] - obj["after"]["mean_actual"])
            <= j["mean_tolerance"])
    s.check("ECE 下降", obj["after"]["ece"] < obj["before"]["ece"],
            f'{obj["before"]["ece"]} → {obj["after"]["ece"]}')
    s.check("before 与 D4 walkforward.json 的 calibration 对账",
            _wf_agrees(obj), str(_wf_diff(obj)))
    s.check("映射表箱样本合计=n",
            sum(b["n"] for b in obj["mapping"]["bins"]) == obj["n"],
            str(sum(b["n"] for b in obj["mapping"]["bins"])))


def _wf_agrees(obj: dict) -> bool:
    p = ROOT / "data" / "research" / "directional" / "walkforward.json"
    if not p.exists():
        return True
    wf = json.loads(p.read_text(encoding="utf-8")).get("calibration") or {}
    if not wf:
        return True
    return (obj["n"] == wf.get("n")
            and obj["before"]["brier"] == wf.get("brier")
            and obj["before"]["mean_pred"] == wf.get("mean_pred")
            and obj["before"]["mean_actual"] == wf.get("mean_actual"))


def _wf_diff(obj: dict) -> dict:
    p = ROOT / "data" / "research" / "directional" / "walkforward.json"
    if not p.exists():
        return {}
    wf = json.loads(p.read_text(encoding="utf-8")).get("calibration") or {}
    return {"cal_n": wf.get("n"), "cal_n_c3": obj["n"],
            "cal_brier": wf.get("brier"), "cal_brier_c3": obj["before"]["brier"]}


def _check_cards_and_ui(s: Suite) -> None:
    s.section("5/5 校准结论上卡片、前端、叙事")
    pj = ROOT / "data" / "research_cards.json"
    if not pj.exists():
        print("  SKIP  无 research_cards.json（CI 正常）")
        return
    rc = json.loads(pj.read_text(encoding="utf-8"))
    cals = [(k, v["conditional"]["calibration"])
            for k, v in (rc.get("by_key") or {}).items()
            if (v.get("conditional") or {}).get("calibration")]
    s.check("卡片挂上 calibration 摘要", bool(cals), str(len(cals)))
    if not cals:
        return
    k, c = cals[0]
    s.check("overestimate_pp 单位为百分点（>10）",
            c.get("overestimate_pp") is not None
            and c["overestimate_pp"] > 10,
            str(c.get("overestimate_pp")))
    s.check("overestimate_pp = (mean_pred − mean_actual)×100",
            abs(c["overestimate_pp"]
                - round((c["mean_pred_before"] - c["mean_actual"]) * 100, 1)) < 1e-6,
            f'{c["overestimate_pp"]} vs '
            f'{round((c["mean_pred_before"] - c["mean_actual"]) * 100, 1)}')
    s.check("含 oof_note 与 disclaimer",
            bool(c.get("oof_note")) and bool(c.get("disclaimer")))
    moodjs = (ROOT / "web" / "mood.js").read_text(encoding="utf-8")
    s.check("mood.js 渲染概率高估", "概率高估" in moodjs and "overestimate_pp" in moodjs)
    nar = (ROOT / "workbench" / "review" / "sections" / "narrative.py").read_text(
        encoding="utf-8")
    s.check("narrative 渲染概率校准", "概率校准" in nar and "overestimate_pp" in nar)
    s.check("narrative 缺字段时降级", 'calib.get("overestimate_pp") is not None' in nar)


def main() -> int:
    s = Suite("research calibration")
    _check_mapping_pure(s)
    _check_ece_regression(s)
    _check_judgement_rules(s)
    _check_artifact(s)
    _check_cards_and_ui(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
