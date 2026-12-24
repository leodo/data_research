# -*- coding: utf-8 -*-
"""V3/P8 发布滞后敏感性契约测试：衰减率公式单测 + registry 对账 + 轨道相等断言。

运行：python -m tests.research_lag_sensitivity
零网络；真实数据段在无 factor_matrix.csv 时显式降级跳过（CI 边界）。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.factor_utils import spearman
from workbench.research import lag_sensitivity as LS
from workbench.research.registry import BY_KEY, SPECS, SeriesSpec


# ---------------------------------------------------------------- 1 衰减率公式
def _check_decay_formula(s: Suite) -> None:
    s.section("1/5 衰减率公式单测")
    # 零衰减：IC 不变 → 0。
    s.check("零衰减 → 0.0", LS.decay_rate(0.10, 0.10) == 0.0)
    # 正衰减：滞后后减弱 → 正。
    s.check("正衰减 (0.10→0.06) = 0.4", LS.decay_rate(0.10, 0.06) == 0.4)
    # 负衰减：滞后后增强 → 负。
    s.check("负衰减 (0.10→0.12) = -0.2", LS.decay_rate(0.10, 0.12) == -0.2)
    # 负分母（现状口径为负 IC）：同向减弱 → 正衰减率（幅度口径）。
    s.check("负分母 (-0.10→-0.06) = 0.4", LS.decay_rate(-0.10, -0.06) == 0.4)
    # 近零分母边界：|IC0| < 0.02 → None（n/a，不做除法）。
    s.check("近零分母 0.019 → None", LS.decay_rate(0.019, 0.005) is None)
    s.check("零分母 0.0 → None", LS.decay_rate(0.0, 0.05) is None)
    # 阈值边界：|IC0| == 0.02 不算近零，正常计算。
    s.check("边界 |IC0|=0.02 不触发 n/a", LS.decay_rate(0.02, 0.01) == 0.5)
    # None 输入 → None。
    s.check("None 输入 → None", LS.decay_rate(None, 0.1) is None
            and LS.decay_rate(0.1, None) is None)


# ---------------------------------------------------------------- 2 registry 对账
def _check_registry_reconcile(s: Suite) -> None:
    s.section("2/5 registry lag 声明对账")
    targets = LS.target_specs()
    # 独立重算过滤条件，逐条对账。
    indep = [sp for sp in SPECS if sp.lag > 0 or sp.publish_lag > 0]
    s.check("目标清单 == SPECS 独立过滤（lag>0 或 publish_lag>0）",
            [sp.key for sp in targets] == [sp.key for sp in indep],
            f"{len(targets)} vs {len(indep)}")
    s.check("目标数 == 20（与 pit_audit n_declared_lag_gt0 同口径）",
            len(targets) == 20, str(len(targets)))
    # 三条强制截断与 _PUBLISH_LAG 一致。
    from workbench.research import registry as R
    s.check("_PUBLISH_LAG 三条 publish_lag == 各自声明 lag",
            all(BY_KEY[k].publish_lag == BY_KEY[k].lag
                for k in ("bond10", "shibor_3m", "fund_position")))
    s.check("publish_lag>0 的目标恰为三条",
            sorted(sp.key for sp in targets if sp.publish_lag > 0)
            == ["bond10", "fund_position", "shibor_3m"])
    # 每条测试序列：平移天数 == 声明 lag（位置级断言）。
    rng = np.random.default_rng(7)
    idx = pd.date_range("2024-01-01", periods=120, freq="B")
    sig = pd.Series(rng.normal(size=120), index=idx)
    ok_shift = True
    for sp in targets:
        shifted = LS.shift_track(sig, sp.lag)
        if sp.lag == 0:
            ok_shift &= bool(shifted.equals(sig))
        else:
            ok_shift &= bool(np.allclose(
                shifted.iloc[sp.lag:].to_numpy(float),
                sig.iloc[:-sp.lag].to_numpy(float)))
            ok_shift &= bool(shifted.iloc[:sp.lag].isna().all())
        # registry 侧：spec.lag 与 BY_KEY 解析一致。
        ok_shift &= BY_KEY[sp.key].lag == sp.lag
    s.check("每条目标序列 shift_track(k) == 声明 lag 的位置平移", ok_shift)


# ---------------------------------------------------------------- 3 lag=0 轨道相等
def _check_lag0_equality(s: Suite) -> None:
    s.section("3/5 lag=0 时三轨与 lag=0 轨逐格相等")
    rng = np.random.default_rng(11)
    idx = pd.date_range("2023-01-02", periods=300, freq="B")
    close = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300))), index=idx)
    sig = pd.Series(rng.normal(size=300), index=idx)
    sp0 = SeriesSpec(key="synth0", name="合成0", group="测试", file="f.csv",
                     field="x", lag=0)
    # lag=0 声明 → lag_declared 轨 k=0 → 与 lag0 轨逐格相等（IC 与 n）。
    t0 = LS.track_ic(sig, close, 20)
    td = LS.track_ic(LS.shift_track(sig, sp0.lag), close, 20)
    s.check("lag=0 声明 → lag_declared 轨 == lag0 轨（IC+n 逐格）",
            t0 == td, f"{t0} vs {td}")
    t0_60 = LS.track_ic(sig, close, 60)
    td_60 = LS.track_ic(LS.shift_track(sig, sp0.lag), close, 60)
    s.check("h=60 同样逐格相等", t0_60 == td_60)
    # 衰减率自洽：零衰减声明 → decay_rate == 0。
    s.check("lag=0 声明衰减率 == 0", LS.decay_rate(t0["ic"], td["ic"]) == 0.0)
    # 对照组：lag=1 平移确实改变 IC（非恒等机器）。
    t1 = LS.track_ic(LS.shift_track(sig, 1), close, 20)
    s.check("lag=1 平移后 IC 可区别于 lag=0（机器非恒等）",
            t1["n"] == t0["n"] - 1 or t1["ic"] != t0["ic"])
    # spearman 口径对账：track_ic 的 ic == factor_utils.spearman 直接计算。
    fwd = close.shift(-20) / close - 1.0
    both = pd.concat([sig.rename("s"), fwd.rename("f")], axis=1).dropna()
    direct = spearman(both["s"].to_numpy(float), both["f"].to_numpy(float))
    s.check("track_ic 与 factor_utils.spearman 直接口径一致",
            abs((t0["ic"] or 0) - round(float(direct), 4)) < 1e-9)


# ---------------------------------------------------------------- 4 真实数据烟测
def _check_real_data(s: Suite) -> None:
    s.section("4/5 真实数据烟测（无 factor_matrix.csv 则降级跳过）")
    if not LS.MATRIX.exists():
        print("  SKIP  无 factor_matrix.csv（CI 正常）")
        return
    close = LS.load_close()
    specs = LS.target_specs()
    frame, missing = LS.aligned_frame(specs, close)
    s.check("20 条目标全部加载成功（无 missing）", not missing, str(missing))
    # bond10：lag=1 平移的位置语义 + IC 有限。
    sig = frame["bond10"]
    sh = LS.shift_track(sig, 1)
    pos = sig.index[sig.notna() & sh.notna()]
    s.check("bond10 shift(1)：aligned[t] == 原始[t-1]（位置级）",
            bool(np.allclose(sh.loc[pos].to_numpy(float),
                             sig.shift(1).loc[pos].to_numpy(float))))
    ic = LS.track_ic(sig, close, 20)
    s.check("bond10 h20 lag0 轨 IC 有限且 n>=30",
            ic["ic"] is not None and ic["n"] >= 30, str(ic))
    # m1m2_gap：衰减率与公式自洽（模块输出 vs decay_rate 重算）。
    m = frame["m1m2_gap"]
    ic0 = LS.track_ic(m, close, 20)["ic"]
    icd = LS.track_ic(LS.shift_track(m, BY_KEY["m1m2_gap"].lag), close, 20)["ic"]
    expect = None if (ic0 is None or icd is None or abs(ic0) < LS.NEAR_ZERO_IC) \
        else round((ic0 - icd) / ic0, 4)
    s.check("m1m2_gap h20 衰减率与公式重算一致",
            LS.decay_rate(ic0, icd) == expect, f"{LS.decay_rate(ic0, icd)} vs {expect}")
    s.check("m1m2_gap h20 衰减 > 0.30（阶段文档关键数字复现）",
            (LS.decay_rate(ic0, icd) or 0) > LS.DECAY_FLAG,
            f"decay={LS.decay_rate(ic0, icd)}")


# ---------------------------------------------------------------- 5 落盘对账
def _check_artifacts(s: Suite) -> None:
    s.section("5/5 落盘产物与公式自洽")
    p = LS.OUT_DIR / "decay.json"
    if not p.exists():
        print("  SKIP  decay.json 未生成（先跑 python -m workbench.research.lag_sensitivity）")
        return
    d = json.loads(p.read_text(encoding="utf-8"))
    s.check("decay.json 行数 == 20", len(d["rows"]) == 20, str(len(d["rows"])))
    ok = True
    for r in d["rows"]:
        if r["status"] != "ok":
            continue
        for h in ("20", "60"):
            ic0 = (r["tracks"].get("lag0") or {}).get(h, {}).get("ic")
            icd = (r["tracks"].get("lag_declared") or {}).get(h, {}).get("ic")
            expect = LS.decay_rate(ic0, icd)
            got = r["decay"].get(h) if isinstance(r["decay"], dict) else None
            ok &= (expect == got)
        flag_expect = any(
            (v is not None and v > LS.DECAY_FLAG)
            for v in (r["decay"].get(h) for h in ("20", "60"))
            if isinstance(v, (int, float)))
        ok &= (bool(r["flag"]) == flag_expect)
    s.check("逐行衰减率与 flag 同公式自洽", ok)
    flagged = sorted(r["key"] for r in d["rows"] if r["flag"])
    s.check("标记集合 == {m1m2_gap, repurchase12}（阶段文档对账）",
            flagged == ["m1m2_gap", "repurchase12"], str(flagged))


def main() -> int:
    s = Suite("research lag_sensitivity")
    _check_decay_formula(s)
    _check_registry_reconcile(s)
    _check_lag0_equality(s)
    _check_real_data(s)
    _check_artifacts(s)
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
