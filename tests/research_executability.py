# -*- coding: utf-8 -*-
"""V3/P3 可执行性审计测试：零网络、生产数据对账 + 合成 known-answer。

运行：python -m tests.research_executability

覆盖（RESEARCH_PLAN_V3.md §P3 测试要求）：
1. 16 格清单与两个来源程序化对账（specs/directional_oos_v1.json hypotheses +
   data/research/directional/conditional.json q_cond<0.05 存活格），防手抄错；
2. 成本公式单测（10bp 往返 = 0.10pp，与 cost_layer 同口径）+ audit.json 逐格核对；
3. 状态掩码与 specs cell_definitions 一致性：独立复算 rv20/mom60 分位边界日
   （抽低波动 margin、高波动 rp、上涨 qschsl 三格）+ spec 口径逐字对照；
4. 流动性门槛公式单测（合成 known-answer）+ audit.json 逐格复算核对；
5. audit.json 内部一致性（fillable=1−高风险、涨跌停分侧可加、缩水公式与标记、
   开盘口径降级模式、名义 edge 复算漂移界）。

依赖生产 data/（factor_matrix.csv + mood_data.json + conditional.json + specs/）；
缺失时 SKIP（与 tests.research_golden 同精神）。产物 data/research/executability/
缺失时判 FAIL（跑批必须先于测试）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from tests._harness import Suite
from workbench.paths import DATA
from workbench.research.directional import DEFAULT_TAIL_Q, favorable_mask
from workbench.research.directional_run import MATRIX, _load_matrix
from workbench.research.executability_run import (
    COST_BP,
    COST_PP,
    HIGH_RISK_RET,
    SHRINK_FLAG,
    _spec_state_name,
    build_cell_list,
)
from workbench.research.states import compute_states

ROOT = Path(__file__).resolve().parents[1]
SPEC_OOS = ROOT / "specs" / "directional_oos_v1.json"
COND_JSON = DATA / "research" / "directional" / "conditional.json"
MOOD_JSON = DATA / "mood_data.json"
OUT_DIR = DATA / "research" / "executability"
AUDIT_JSON = OUT_DIR / "audit.json"


def _norm(s: str) -> str:
    return s.lower().replace(" ", "")


def main() -> int:
    s = Suite("research executability (P3)")
    if not (MATRIX.exists() and MOOD_JSON.exists() and COND_JSON.exists()
            and SPEC_OOS.exists()):
        print("  SKIP  无生产 factor_matrix/mood_data/conditional/specs（CI 正常）")
        return s.finish()
    if not AUDIT_JSON.exists():
        s.check("audit.json 已落盘（先跑 workbench.research.executability_run）",
                False, str(AUDIT_JSON))
        return s.finish()

    audit = json.loads(AUDIT_JSON.read_text(encoding="utf-8"))
    cells = audit["cells"]
    spec = json.loads(SPEC_OOS.read_text(encoding="utf-8"))
    cond = json.loads(COND_JSON.read_text(encoding="utf-8"))

    # ---- 1/5 16 格清单程序化对账 ----
    s.section("1/5 16 格清单与两来源程序化对账")
    survivors = [r for r in cond["rows"]
                 if r.get("q_cond") is not None and float(r["q_cond"]) < 0.05]
    s.check("D2 存活格数 = 12（q_cond<0.05 程序化提取）", len(survivors) == 12,
            str(len(survivors)))
    s.check("spec hypotheses = 4", len(spec["hypotheses"]) == 4)

    cells_list, recon = build_cell_list()
    s.check("build_cell_list 登记 16 行 / 唯一 12",
            len(cells_list) == 16 and recon["n_unique_cells"] == 12,
            f"listed={len(cells_list)} unique={recon['n_unique_cells']}")
    # spec 四格逐字对照 cell_definitions → 状态名唯一匹配存活格。
    ok_match = True
    for h in spec["hypotheses"]:
        sname = _spec_state_name(spec["extra"]["cell_definitions"][h["key"]])
        m = [r for r in survivors
             if r["key"] == h["key"] and int(r["horizon"]) == int(h["horizon"])
             and int(r["direction"]) == int(h["sign"]) and r["state"] == sname]
        if len(m) != 1:
            ok_match = False
    s.check("spec 四格状态口径逐字匹配唯一存活格", ok_match)
    s.check("recon：重叠 spec∩conditional = 4", recon["n_overlap_spec_in_conditional"] == 4,
            str(recon))
    s.check("recon：spec sign 与审计方向锚一致", recon["spec_sign_matches_audit_direction"])

    # audit.json cells 与程序化清单逐元组对账（防手抄）。
    exp_tuples = sorted((c["key"], c["state"], c["horizon"], c["direction"], c["source"])
                        for c in cells_list)
    got_tuples = sorted((c["key"], c["state"], c["horizon"], c["direction"], c["source"])
                        for c in cells)
    s.check("audit.json cells == 程序化清单（逐元组）", exp_tuples == got_tuples,
            f"diff={set(exp_tuples) ^ set(got_tuples)}")
    # 唯一格集合对账。
    exp_uniq = {(c["key"], c["state"], c["horizon"]) for c in cells_list}
    got_uniq = {(c["key"], c["state"], c["horizon"]) for c in cells}
    s.check("唯一格集合一致（12）", exp_uniq == got_uniq and len(got_uniq) == 12,
            str(got_uniq ^ exp_uniq))

    # ---- 2/5 成本公式单测 + audit 逐格核对 ----
    s.section("2/5 成本公式（10bp 往返 = 0.10pp）")
    s.check("COST_PP = COST_BP/100 = 0.10",
            COST_BP == 10 and abs(COST_PP - 0.10) < 1e-12)
    for eg, want in ((28.32, 28.22), (-28.53, -28.63), (0.0, -0.10), (39.22, 39.12)):
        got = round(eg - COST_PP, 2)
        s.check(f"edge_after_cost({eg}) = {want}", abs(got - want) < 1e-9, str(got))
    bad = [c["key"] for c in cells
           if c["nominal_edge_pp"] is not None
           and abs(c["edge_after_cost_pp"] - (c["nominal_edge_pp"] - COST_PP)) > 1e-9]
    s.check("audit.json 逐格 edge_after_cost = nominal − 0.10", not bad, str(bad))

    # ---- 3/5 状态掩码与 specs 定义一致性（边界日独立复算）----
    s.section("3/5 状态掩码一致性 + rv20 分位边界日复算（抽 3 格）")
    df = pd.read_csv(MATRIX, parse_dates=["date"]).set_index("date").sort_index()
    pct, close = _load_matrix(MATRIX)
    m = json.loads(MOOD_JSON.read_text(encoding="utf-8"))
    hs = pd.Series({pd.Timestamp(d): float(v) for d, v in m["hs300_close"]}).sort_index()
    turn = pd.DataFrame(m["turning_panel"]["history"])
    states = {k: v.reindex(close.index).fillna(False).astype(bool)
              for k, v in compute_states(hs, turn).items()}
    # 独立复算（不经 compute_states）：specs 口径逐字。
    rv20 = hs.pct_change().rolling(20).std()
    rvpct = rv20.expanding(min_periods=250).rank(pct=True) * 100.0
    mom60 = hs / hs.shift(60) - 1.0
    rvpct_w = rvpct.reindex(close.index)
    mom60_w = mom60.reindex(close.index)
    lo_w = (rvpct_w < 30) & rvpct_w.notna()
    hi_w = (rvpct_w >= 70) & rvpct_w.notna()
    up_w = mom60_w > 0
    s.check("低波动掩码 == 独立复算 rvpct<30",
            bool((states["低波动(RV20分位<30)"] == lo_w).all()))
    s.check("高波动掩码 == 独立复算 rvpct>=70",
            bool((states["高波动(RV20分位>=70)"] == hi_w).all()))
    s.check("上涨掩码 == 独立复算 mom60>0",
            bool((states["上涨(60日动量>0)"] == up_w).all()))
    # 边界日探针：rvpct 穿越 30/70 与 mom60 变号日，掩码必须恰在边界翻转。
    # 用位置索引取「前一日」，避免日历日与交易日错位。
    rv_valid = rvpct_w.dropna()

    def _boundary_pos(thr: float, above: bool) -> int | None:
        for i in range(1, len(rv_valid)):
            cur, prev = rv_valid.iloc[i], rv_valid.iloc[i - 1]
            if above and cur >= thr and prev < thr:
                return i
            if not above and cur < thr and prev >= thr:
                return i
        return None

    lo_mask_w = states["低波动(RV20分位<30)"]
    hi_mask_w = states["高波动(RV20分位>=70)"]
    pos_lo = _boundary_pos(30.0, above=False)
    if pos_lo is not None:
        b_lo = rv_valid.index[pos_lo]
        prev_lo = rv_valid.index[pos_lo - 1]
        s.check(f"低波动边界日 {b_lo.date()}：rvpct<30 置真、前一日 rvpct>=30 置假",
                bool(rv_valid.iloc[pos_lo] < 30 and lo_mask_w.loc[b_lo]
                     and rv_valid.iloc[pos_lo - 1] >= 30 and not lo_mask_w.loc[prev_lo]))
    pos_hi = _boundary_pos(70.0, above=True)
    if pos_hi is not None:
        b_hi = rv_valid.index[pos_hi]
        prev_hi = rv_valid.index[pos_hi - 1]
        s.check(f"高波动边界日 {b_hi.date()}：rvpct>=70 置真、前一日 rvpct<70 置假",
                bool(rv_valid.iloc[pos_hi] >= 70 and hi_mask_w.loc[b_hi]
                     and rv_valid.iloc[pos_hi - 1] < 70 and not hi_mask_w.loc[prev_hi]))
    else:
        s.check("高波动边界日存在（rvpct 穿越 70）", False, "窗内无穿越日")
    # mom60 变号边界：上涨掩码与 mom60>0 逐日一致已在上面全窗断言；
    # 此处抽一个变号日做显式探针。
    sign_flip = None
    mv = mom60_w.dropna()
    for i in range(1, len(mv)):
        if (mv.iloc[i] > 0) != (mv.iloc[i - 1] > 0):
            sign_flip = mv.index[i]
            break
    if sign_flip is not None:
        s.check(f"mom60 变号日 {sign_flip.date()}：上涨掩码 == (mom60>0)",
                bool(states["上涨(60日动量>0)"].loc[sign_flip] == (mom60_w.loc[sign_flip] > 0)))
    # spec cell_definitions 逐字对照口径关键词。
    defs = spec["extra"]["cell_definitions"]
    s.check("margin 定义含 rv20分位<30 + expanding(min_periods=250)",
            "rv20分位<30" in _norm(defs["margin_participation"])
            and "expanding(min_periods=250)" in _norm(defs["margin_participation"]))
    s.check("rp/erp 定义含 rv20分位>=70",
            all("rv20分位>=70" in _norm(defs[k]) for k in ("rp", "erp_attrib")))
    s.check("qschsl 定义含 mom60>0",
            "mom60" in _norm(defs["qschsl"]) and ">0" in _norm(defs["qschsl"]))
    s.check("spec 状态名映射与 audit cells 状态一致（仅 spec 来源格）",
            all(_spec_state_name(defs[c["key"]]) == c["state"]
                for c in cells if c["key"] in defs and "oos_spec" in c["source"]))

    # ---- 4/5 流动性门槛公式单测 + audit 逐格复算 ----
    s.section("4/5 流动性门槛（中位 50%）公式单测 + 逐格复算")
    syn = pd.Series([1.0, 2.0, 3.0, 4.0, 10.0])
    sig_syn = pd.Series([True, False, True, False, False])
    med = float(syn.median())          # 3.0 → 门槛 1.5
    got = float((syn[sig_syn] < med * 0.5).mean())
    s.check("合成 known-answer：门槛=中位×50%，比例=0.5", abs(got - 0.5) < 1e-12, str(got))
    s.check("合成全集低于门槛比例 = 0.2（仅 1.0<1.5）",
            abs(float((syn < med * 0.5).mean()) - 0.2) < 1e-12)
    # 常数序列不可「全低于自身中位×50%」（中位×0.5 < 中位恒成立）——
    # 用信号日选择构造全低于场景：sig 只选最小值日。
    sig_all_low = pd.Series([True, False, False, False, False])
    s.check("信号日全低于门槛 → 1.0",
            abs(float((syn[sig_all_low] < med * 0.5).mean()) - 1.0) < 1e-12)
    none_low = pd.Series([10.0, 10.0, 10.0, 10.0, 10.0])
    s.check("全高于门槛 → 0.0",
            abs(float((none_low < none_low.median() * 0.5).mean())) < 1e-12)

    qschsl_raw = df["qschsl__raw"].astype(float)
    liq_med = float(qschsl_raw.reindex(close.index).dropna().median())
    liq_thr = liq_med * 0.5
    ret_t1 = close.pct_change().shift(-1)
    bad_liq = []
    for c in cells:
        key, state, h, d = c["key"], c["state"], c["horizon"], c["direction"]
        mask = states[state]
        pct_c = pct[key].reindex(close.index)
        up = close.shift(-h) / close - 1.0
        ok = mask & pct_c.notna() & up.notna()
        tail = ok & favorable_mask(pct_c[ok], d, DEFAULT_TAIL_Q)
        liq = qschsl_raw.reindex(close.index)
        sig_liq = tail & liq.notna()
        if int(sig_liq.sum()) == 0:
            continue
        want = float((liq[sig_liq] < liq_thr).mean())
        got_c = c["liquidity_gate_ratio"]
        if got_c is None or abs(want - got_c) > 2e-3:
            bad_liq.append((key, state, h, want, got_c))
    s.check("audit.json 逐格 liquidity_gate_ratio 复算一致（±2e-3）", not bad_liq,
            str(bad_liq[:4]))
    s.check("流动性门槛 = qschsl__raw 全样本中位 × 50%",
            audit["cells"][0]["liquidity_threshold"] == round(liq_thr, 4)
            and audit["cells"][0]["liquidity_median"] == round(liq_med, 4),
            f"{audit['cells'][0]['liquidity_threshold']} vs {round(liq_thr, 4)}")

    # ---- 5/5 audit.json 内部一致性 ----
    s.section("5/5 audit.json 内部一致性")
    bad_fill = [c["key"] for c in cells
                if c["high_risk_ratio"] is not None
                and abs(c["fillable_ratio"] - (1.0 - c["high_risk_ratio"])) > 1e-9]
    s.check("fillable_ratio = 1 − high_risk_ratio", not bad_fill, str(bad_fill))
    bad_lim = [c["key"] for c in cells
               if c["limit_any_ratio"] is not None
               and c["limit_up_ratio"] is not None and c["limit_dn_ratio"] is not None
               and abs(c["limit_any_ratio"] - (c["limit_up_ratio"] + c["limit_dn_ratio"])) > 1e-9]
    s.check("limit_any = limit_up + limit_dn（分侧可加，事件互斥）", not bad_lim, str(bad_lim))
    bad_shrink = []
    for c in cells:
        nom, opn, sh = c["nominal_edge_pp"], c["edge_open_entry_pp"], c["shrink_open_abs_pct"]
        if nom and opn is not None and sh is not None:
            want = (abs(nom) - abs(opn)) / abs(nom)
            if abs(want - sh) > 2e-3:
                bad_shrink.append((c["key"], want, sh))
        flag_want = sh is not None and sh > SHRINK_FLAG
        if c["power_downgrade_flag"] != flag_want:
            bad_shrink.append((c["key"], "flag", sh))
    s.check("缩水公式 (|nom|−|open|)/|nom| 与标记阈值一致", not bad_shrink, str(bad_shrink))
    modes = {c["open_entry_mode"] for c in cells}
    s.check("开盘口径降级模式 = close_proxy_no_open（index_data 无开盘价）",
            modes == {"close_proxy_no_open"}, str(modes))
    max_drift = max((abs(c["nominal_edge_pp"] - c["nominal_edge_recomputed_pp"])
                     for c in cells
                     if c["nominal_edge_pp"] is not None
                     and c["nominal_edge_recomputed_pp"] is not None), default=0.0)
    s.check(f"名义 edge 复算漂移 ≤ 0.5pp（实测 max {max_drift:.2f}）", max_drift <= 0.5,
            str(max_drift))
    s.check("高风险日阈值 = 2%（降级代理口径入档）", audit["high_risk_ret_threshold"] == HIGH_RISK_RET)
    s.check("summary 缩水标记数与逐格 flag 一致",
            audit["summary"]["n_power_downgrade"] == sum(1 for c in cells if c["power_downgrade_flag"]))

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
