# -*- coding: utf-8 -*-
"""V3 P2 横截面行业面板测试：零网络、合成数据为主 + 真实点时历史抽查。

运行：python -m tests.research_cross_section

覆盖（docs/research/V3_P2_cross_section.md §预登记对应断言）：
1. 点时归属无前视：真实 hist 行业变更日抽查（变更日前/当日/后），build_attribution
   与 IndustryAt.at 双实现一致 + 手工「≤t 最后一条记录」对账；
2. 相对收益定义：rel_fwd = 行业未来 h 日收益 − hs300 未来 h 日收益，hs300 同日对齐；
3. bootstrap 确定性：同 seed 同结果；random_seed 派生稳定；cell_bootstrap 复现；
4. 严格切分无重叠：train ≤2023-12-31 / holdout ≥2024-01-02，边界日归属正确；
5. 因子恒定日横截面 IC 返回 NaN 不报错；
6. expanding 分位 PIT：截断不变性（追加未来行不改历史值）+ min_periods 前置 NaN；
7. breadth 手算对账 + crowding 份额有界性；
8. P2b breadth_divergence 定义：行业分位−市场分位手算对账、市场口径=全 A 等权、
   expanding 截断不变无前视、NaN 传播、FACTOR_ORDER 7 因子结构；
9. P2b 产物对账：主族 14 格完整性、旧 12 格与 panel.json 逐格相等（10 字段）、
    BH q 重算一致、严格切分无重叠复用断言、方向对账/共线性披露节存在、
    trial_entry_p2b 独立条目（id=T_V3_P2B）且 P2 原 trial_entry 未被覆盖。
10. P2c 产物对账：主族 16 格完整性（8 因子×2h）、旧 14 格×10 字段 140 项逐格不变、
    运行时守卫 meta、BH q16 重算、old_q 对照列、industry_pe_pct_exp 两格 holdout 非空、
    方向对账节（预期负号）、共线性披露节（2 peer×2h）、市场对照节（不进 BH）、
    PE 正值率/审计摘要登记、trial_entry_p2c 独立条目（id=T_V3_P2C）、
    ic_daily_v3 双 h 行数、真实缓存 shift(1) 发布对齐手算对账。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.factor_utils import spearman
from workbench.pipeline.build_sector_hist import IndustryAt
from workbench.research import cross_section as cs
from workbench.research.stats import block_boot, bh_fdr, random_seed

DATA = "data"
CS_DIR = Path(DATA) / "research" / "cross_section"


def main() -> int:
    s = Suite("research cross_section (V3 P2)")

    # ---- 1/7 点时归属无前视（真实 hist 变更日抽查）----
    s.section("1/9 点时归属无前视（真实 hist 变更日）")
    hist = cs.load_hist(DATA)
    industries_real = sorted({v for recs in hist["hist"].values()
                              for _, v in recs if v})
    changes = []
    for code, recs in hist["hist"].items():
        for a, b in zip(recs, recs[1:]):
            if a[1] != b[1] and b[1] is not None:
                changes.append((code, a, b))
                break
    s.check("真实 hist 存在行业变更股", len(changes) > 100, f"n={len(changes)}")
    ia = IndustryAt(hist)
    probe_codes = [c for c, _, b in changes[:40] if b[1] in industries_real][:8]
    s.check("抽查股票集非空", len(probe_codes) >= 3, f"n={len(probe_codes)}")
    probe_dates = []
    for code, a, b in changes:
        if code not in probe_codes:
            continue
        d2 = pd.Timestamp(b[0])
        probe_dates += [d2 - pd.Timedelta(days=1), d2, d2 + pd.Timedelta(days=1)]
    cal = pd.DatetimeIndex(sorted(set(probe_dates)))
    mat = cs.build_attribution(hist, cal, probe_codes, industries_real)
    ind_index = {c: i for i, c in enumerate(industries_real)}
    ok_manual = ok_dual = True
    for j, code in enumerate(probe_codes):
        recs = hist["hist"][code]
        for di, d in enumerate(cal):
            ds = d.strftime("%Y-%m-%d")
            # 手工：最后一条 start_date ≤ t 的记录
            exp_ind = None
            for r in recs:
                if r[0] <= ds:
                    exp_ind = r[1]
            exp = ind_index.get(exp_ind, -1) if exp_ind else -1
            got = int(mat[di, j])
            dual = ind_index.get(ia.at(code, ds), -1) if ia.at(code, ds) else -1
            if got != exp:
                ok_manual = False
                s.check(f"{code}@{ds} 手工对账", False, f"got={got} exp={exp}")
            if got != dual:
                ok_dual = False
                s.check(f"{code}@{ds} 双实现对账", False, f"got={got} dual={dual}")
    s.check("build_attribution == 手工「≤t 最后记录」语义（变更日前后抽查）", ok_manual)
    s.check("build_attribution == IndustryAt.at（双实现一致）", ok_dual)
    # 变更日当日生效断言：变更日当天归属已是新行业（start_date ≤ t 含当日）
    ok_day = True
    for code, a, b in changes[:200]:
        if b[1] not in industries_real:
            continue
        d2 = pd.Timestamp(b[0])
        one = pd.DatetimeIndex([d2])
        m1 = cs.build_attribution(hist, one, [code], industries_real)
        if int(m1[0, 0]) != ind_index[b[1]]:
            ok_day = False
            break
    s.check("变更生效日当日归属=新行业（≤t 含当日）", ok_day)

    # ---- 2/7 相对收益定义与 hs300 同日对齐 ----
    s.section("2/9 相对收益定义（rel_fwd = ind_fwd − hs_fwd，同日对齐）")
    idx = pd.bdate_range("2020-01-01", periods=120)
    rng = np.random.default_rng(7)
    ind_close = pd.DataFrame({"801010": 100.0 * np.cumprod(1 + rng.normal(0, 0.01, 120))}, index=idx)
    hs = pd.Series(3000.0 * np.cumprod(1 + rng.normal(0, 0.008, 120)), index=idx)
    rel = cs.forward_relative(ind_close, hs, 5)
    h = 5
    t_mid, t_plus = idx[60], idx[60 + h]
    manual = (ind_close.loc[t_plus, "801010"] / ind_close.loc[t_mid, "801010"] - 1.0) \
        - (hs.loc[t_plus] / hs.loc[t_mid] - 1.0)
    s.check("rel_fwd 手算对账（t+h 同日历同日）", abs(rel.loc[t_mid, "801010"] - manual) < 1e-12,
            f"{rel.loc[t_mid, '801010']} vs {manual}")
    s.check("rel 索引=行业日历", rel.index.equals(idx))
    # hs 错位日历（+1 工作日）：sub(axis=0) 必须按标签对齐、hs 用自身日历 shift(-h)
    idx2 = idx + pd.Timedelta(days=1)
    hs2 = pd.Series(2000.0 * np.cumprod(1 + rng.normal(0, 0.006, 120)), index=idx2)
    rel2 = cs.forward_relative(ind_close, hs2, 5)
    rel2d = rel2[~rel2.index.duplicated(keep="last")]  # 并集日历去重后取标量
    t_chk = idx[10]
    hs_fwd_manual = hs2.shift(-5).reindex(idx).loc[t_chk] / hs2.reindex(idx).loc[t_chk] - 1.0
    expect2 = (ind_close.shift(-5).loc[t_chk, "801010"] / ind_close.loc[t_chk, "801010"] - 1.0) - hs_fwd_manual
    got2 = rel2d.loc[t_chk, "801010"]
    s.check("hs 错位日历：标签对齐 + hs 自身日历 shift(-h)",
            abs(got2 - expect2) < 1e-12, f"{got2} vs {expect2}")
    # 非重合标签日 rel2 应含 NaN（标签对齐而非位置对齐的证据）
    only_ind = [d for d in idx if d not in set(idx2)]
    if only_ind:
        d0 = only_ind[0]
        s.check("仅行业日历存在日 rel2=hs 缺失传播 NaN", np.isnan(rel2d.loc[d0, "801010"]))

    # ---- 3/7 bootstrap 确定性 ----
    s.section("3/9 bootstrap 确定性（同 seed 同结果）")
    x = rng.normal(0, 0.02, 800)
    y = x + rng.normal(0, 0.05, 800)
    seed = 12345
    r1 = block_boot(x, y, statistic=lambda a, _b: float(np.mean(a)), block=20, n_boot=200, seed=seed)
    r2 = block_boot(x, y, statistic=lambda a, _b: float(np.mean(a)), block=20, n_boot=200, seed=seed)
    s.check("同 seed 两次 block_boot 完全一致", r1 == r2, f"{r1['p']} vs {r2['p']}")
    r3 = block_boot(x, y, statistic=lambda a, _b: float(np.mean(a)), block=20, n_boot=200, seed=seed + 1)
    s.check("不同 seed 允许不同结果（无断言失败即通过）", isinstance(r3["p"], float))
    s.check("random_seed 派生稳定", random_seed("V3_P2", "mean", "mom60", 20)
            == random_seed("V3_P2", "mean", "mom60", 20))
    s.check("random_seed 参数敏感", random_seed("V3_P2", "mean", "mom60", 20)
            != random_seed("V3_P2", "mean", "mom60", 60))
    ic_s = pd.Series(rng.normal(0, 0.03, 500), index=pd.date_range("2020-01-01", periods=500))
    c1 = cs.cell_bootstrap(ic_s, "mom60", 20, tag="mean")
    c2 = cs.cell_bootstrap(ic_s, "mom60", 20, tag="mean")
    s.check("cell_bootstrap 同 seed 复现", c1["p"] == c2["p"] and c1["seed"] == c2["seed"])

    # ---- 4/7 严格切分无重叠 ----
    s.section("4/9 严格切分无重叠")
    cal_full = pd.bdate_range("2016-01-01", "2026-12-31")
    train, holdout = cs.strict_split(cal_full)
    s.check("train/holdout 无交集", len(set(train) & set(holdout)) == 0)
    s.check("train.max < holdout.min", train.max() < holdout.min(),
            f"{train.max()} vs {holdout.min()}")
    s.check("train 全 ≤2023-12-31", (train <= pd.Timestamp(cs.TRAIN_END)).all())
    s.check("holdout 全 ≥2024-01-02", (holdout >= pd.Timestamp(cs.HOLDOUT_START)).all())
    # 边界日归属：2023-12-29(周五)∈train、2024-01-02(周二)∈holdout
    s.check("边界日 2023-12-29 ∈ train", pd.Timestamp("2023-12-29") in set(train))
    s.check("边界日 2024-01-02 ∈ holdout", pd.Timestamp("2024-01-02") in set(holdout))
    # 2024-01-01 落在切分间隙（train≤12-31、holdout≥01-02）：日历有、两集均无
    s.check("间隙日 2024-01-01 在日历但不在 train/holdout",
            pd.Timestamp("2024-01-01") in set(cal_full)
            and pd.Timestamp("2024-01-01") not in set(train)
            and pd.Timestamp("2024-01-01") not in set(holdout))

    # ---- 5/7 因子恒定日 IC 返回 NaN 不报错 ----
    s.section("5/9 因子恒定日横截面 IC")
    days = pd.date_range("2021-01-01", periods=40)
    cols = [f"801{i:03d}" for i in range(31)]
    pct_f = pd.DataFrame(rng.normal(0, 1, (40, 31)), index=days, columns=cols)
    rel_f = pd.DataFrame(rng.normal(0, 0.05, (40, 31)), index=days, columns=cols)
    const_day = days[10]
    pct_f.loc[const_day, :] = 0.5  # 全行业同值
    ic = cs.daily_ic(pct_f, rel_f, min_n=20)
    s.check("恒定日 IC=NaN", np.isnan(ic.loc[const_day]))
    s.check("恒定日不报错且其余日有值", ic.notna().sum() >= 38, f"non-null={ic.notna().sum()}")
    s.check("spearman 常数列直接返回 nan", np.isnan(spearman(np.ones(31), rng.normal(0, 1, 31))))
    # rel 整日缺失也不报错
    rel_f.loc[days[20], :] = np.nan
    ic2 = cs.daily_ic(pct_f, rel_f, min_n=20)
    s.check("rel 缺失日 IC=NaN 不报错", np.isnan(ic2.loc[days[20]]))

    # ---- 6/7 expanding 分位 PIT 截断不变性 ----
    s.section("6/9 expanding 分位 PIT（截断不变性 + min_periods）")
    ser = pd.Series(rng.normal(0, 1, 400))
    full = ser.expanding(min_periods=250).rank(pct=True)
    trunc = ser.iloc[:300].expanding(min_periods=250).rank(pct=True)
    s.check("截断到 300 与全序列前 300 值一致",
            np.allclose(full.iloc[:300].fillna(-9), trunc.fillna(-9)))
    s.check("前 249 行 NaN（min_periods=250）", full.iloc[:249].isna().all())
    s.check("第 250 行起有值", full.iloc[249:].notna().all())
    # 追加未来行不改变历史值
    full2 = ser.iloc[:300].expanding(min_periods=250).rank(pct=True)
    full3 = ser.expanding(min_periods=250).rank(pct=True)
    s.check("追加未来行历史值不变", np.allclose(full2.fillna(-9), full3.iloc[:300].fillna(-9)))

    # ---- 7/7 breadth 手算对账 + crowding 份额有界 ----
    s.section("7/9 breadth 手算对账 + crowding 份额")
    cal2 = pd.bdate_range("2019-01-01", periods=260)
    close_a = pd.Series(10.0 + np.cumsum(rng.normal(0, 0.05, 260)), index=cal2)
    close_b = pd.Series(50.0 - np.cumsum(rng.normal(0, 0.05, 260)), index=cal2)
    adj = pd.DataFrame({"600001": close_a, "600002": close_b})
    ind_mat2 = np.zeros((len(cal2), 2), dtype=np.int16)  # 两只都归 801010（索引 0）
    br, bst = cs.compute_breadth(adj, ind_mat2, cal2, ["801010"], min_constituents=1)
    ma200 = adj.rolling(200).mean()
    above_a = (close_a > ma200["600001"]).iloc[250:].mean()
    above_b = (close_b > ma200["600002"]).iloc[250:].mean()
    manual_b = (above_a + above_b) / 2.0
    got_b = br["801010"].iloc[250:].mean()
    s.check("breadth 手算对账（两只成分均值）", abs(got_b - manual_b) < 1e-9,
            f"got={got_b} manual={manual_b}")
    s.check("breadth min 成分阈值生效计数", bst["ind_days_valid"] > 0)
    # crowding：份额 ∈ [0,1] 且逐日合计 ≤1（归属缺失进分母不进分子）
    amt = pd.DataFrame({"600001": rng.uniform(1e8, 1e9, 260),
                        "600002": rng.uniform(1e8, 1e9, 260)}, index=cal2)
    sh, cstat = cs.compute_crowding(amt, ind_mat2, cal2, ["801010"])
    s.check("crowding 份额非负", (sh["801010"].dropna() >= 0).all())
    s.check("crowding 份额 ≤1（全归一个行业时=1）",
            bool((sh["801010"].dropna() <= 1.0 + 1e-12).all()))
    s.check("全行业归一时份额=1", abs(sh["801010"].iloc[-1] - 1.0) < 1e-12)
    s.check("crowding 无缺失日", cstat["market_amount_missing_days"] == 0)

    # ---- 8/9 P2b breadth_divergence 定义（合成数据手算对账，§P2b 预登记口径）----
    s.section("8/9 breadth_divergence 定义（行业分位−市场分位、expanding 无前视）")
    cal3 = pd.bdate_range("2019-01-01", periods=420)
    px3 = {code: 10.0 * np.exp(np.cumsum(rng.normal(0, 0.02, len(cal3))) + k * 0.3)
           for k, code in enumerate(["600001", "600002", "600003", "600004"])}
    adj3 = pd.DataFrame(px3, index=cal3)
    ind_mat3 = np.zeros((len(cal3), 4), dtype=np.int16)
    ind_mat3[:, 2:] = 1          # 600001/600002→行业 A(下标0)；600003/600004→行业 B(下标1)
    above3 = cs.breadth_above_matrix(adj3)
    br3, _ = cs.compute_breadth(adj3, ind_mat3, cal3, ["801010", "801020"],
                                min_constituents=1, above_v=above3)
    mkt3, mst3 = cs.compute_market_breadth(above3, cal3)
    t_chk = 419                  # 末日：MA200 全就绪、价格无 NaN → 手工对账干净
    row_ok = np.isfinite(above3[t_chk])
    manual_mkt = above3[t_chk][row_ok].mean()
    s.check("市场 breadth=全 A 成分等权 close>MA200 占比（手算对账）",
            abs(float(mkt3.iloc[t_chk]) - float(manual_mkt)) < 1e-12,
            f"{mkt3.iloc[t_chk]} vs {manual_mkt}")
    ab3 = adj3 > adj3.rolling(200).mean()
    s.check("行业 A breadth 手算对账（600001/600002 均值）",
            abs(float(br3.iloc[t_chk]["801010"]) - float(ab3.iloc[t_chk][["600001", "600002"]].mean())) < 1e-12)
    s.check("行业 B breadth 手算对账（600003/600004 均值）",
            abs(float(br3.iloc[t_chk]["801020"]) - float(ab3.iloc[t_chk][["600003", "600004"]].mean())) < 1e-12)
    ind_pct3 = cs.expanding_pct(br3)
    mkt_pct3 = cs.expanding_pct(mkt3.to_frame("mkt"))["mkt"]
    div3 = cs.divergence_raw(ind_pct3, mkt_pct3)
    ok_div = True
    for t in (300, 380, 419):
        for ind in ("801010", "801020"):
            exp = ind_pct3.iloc[t][ind] - mkt_pct3.iloc[t]
            if abs(float(div3.iloc[t][ind]) - float(exp)) >= 1e-12:
                ok_div = False
    s.check("divergence 原始值=行业 expanding 分位−市场 expanding 分位（逐日手算对账）", ok_div)
    div_pct3 = cs.expanding_pct(div3["801010"].to_frame("x"))["x"]
    div_pct_trunc = cs.expanding_pct(div3["801010"].iloc[:300].to_frame("x"))["x"]
    s.check("divergence expanding 分位截断不变性（追加未来行不改历史值=无前视）",
            np.allclose(div_pct3.iloc[:300].fillna(-9), div_pct_trunc.fillna(-9)))
    s.check("divergence 分位前 249 行 NaN（min_periods=250 同主族）", div_pct3.iloc[:249].isna().all())
    adj3n = adj3.copy()
    adj3n.iloc[410, :] = np.nan
    above3n = cs.breadth_above_matrix(adj3n)
    mkt3n, _ = cs.compute_market_breadth(above3n, cal3)
    s.check("全 NaN 日市场 breadth=NaN（divergence 传播源头）", np.isnan(mkt3n.iloc[410]))
    s.check("FACTOR_ORDER=7 因子且 breadth_divergence 在列",
            len(cs.FACTOR_ORDER) == 7 and "breadth_divergence" in cs.FACTOR_ORDER)
    s.check("旧 6 因子顺序不变（LEGACY 前缀=p2 原 FACTOR_ORDER）",
            cs.FACTOR_ORDER[:6] == cs.LEGACY_FACTOR_ORDER)
    s.check("市场 breadth 统计口径自洽（valid≤总天数、均值成分数>0）",
            mst3["n_days_valid"] <= mst3["n_days"] and (mst3["mean_n_stocks_valid"] or 0) > 0)

    # ---- 9/9 P2b 产物对账（panel_v2 vs panel 旧 12 格 + 14 格完整性 + 切分 + 披露节）----
    s.section("9/9 P2b 产物对账（14 格完整/旧 12 格逐格相等/切分无重叠/披露节）")
    cells2 = []
    p2_path = CS_DIR / "panel.json"
    p2b_path = CS_DIR / "panel_v2.json"
    if not p2b_path.exists():
        s.check("panel_v2.json 存在", False,
                "先跑 python -m workbench.research.cross_section_run --v2")
    else:
        pv2 = json.loads(p2b_path.read_text(encoding="utf-8"))
        cold = json.loads(p2_path.read_text(encoding="utf-8"))
        cells2 = pv2["cells"]
        s.check("主族 14 格完整性（7 因子×2h=14）", len(cells2) == 14, str(len(cells2)))
        want = {(f, h) for f in cs.FACTOR_ORDER for h in cs.HORIZONS}
        got = {(c["factor"], c["h"]) for c in cells2}
        s.check("14 格因子×h 集合完整无重复", got == want and len(got) == 14, str(got ^ want))
        s.check("meta.trial_id = T_V3_P2B", pv2["meta"].get("trial_id") == "T_V3_P2B")
        ocold = {(c["factor"], c["h"]): c for c in cold["cells"]}
        fields = ("mean_ic", "p", "ci_lo", "ci_hi", "seed", "n_days",
                  "train_mean_ic", "train_p", "holdout_mean_ic", "holdout_p")
        bad = []
        for c in cells2:
            o = ocold.get((c["factor"], c["h"]))
            if o is None:
                continue
            for k in fields:
                if c.get(k) != o.get(k):
                    bad.append((c["factor"], c["h"], k))
        s.check("旧 12 格与 panel.json 逐格相等（10 字段×12 格=120 项）", not bad, str(bad[:5]))
        s.check("运行时守卫 12 格 checked 且 0 mismatch",
                pv2["meta"]["legacy_guard"]["checked_cells"] == 12
                and pv2["meta"]["legacy_guard"]["mismatches"] == 0)
        ps14 = [c["p"] if c["p"] is not None else 1.0 for c in cells2]
        q14 = bh_fdr(ps14)
        s.check("14 格存储 q == bh_fdr(14 p) 重算一致",
                all(abs(c["q"] - float(q)) < 1e-12 for c, q in zip(cells2, q14)))
        ps12 = [ocold[k]["p"] if ocold[k]["p"] is not None else 1.0
                for k in [(f, h) for f in cs.LEGACY_FACTOR_ORDER for h in cs.HORIZONS]]
        q12 = bh_fdr(ps12)
        s.check("旧 12 格存储 q == bh_fdr(12 p) 重算一致",
                all(abs(ocold[k]["q"] - float(q)) < 1e-12
                    for k, q in zip([(f, h) for f in cs.LEGACY_FACTOR_ORDER for h in cs.HORIZONS], q12)))
        sp = pv2["meta"]["split"]
        s.check("切分常量同 P2（train_end=2023-12-31 / holdout_start=2024-01-02）",
                sp["train_end"] == cs.TRAIN_END and sp["holdout_start"] == cs.HOLDOUT_START)
        s.check("切分无重叠 + 两侧非空（strict_split 复用口径）",
                sp["no_overlap"] is True and sp["train_n_days"] > 0 and sp["holdout_n_days"] > 0)
        s.check("train_end < holdout_start", sp["train_end"] < sp["holdout_start"])
        divc = [c for c in cells2 if c["factor"] == "breadth_divergence"]
        s.check("breadth_divergence 两格存在且 holdout 非空",
                len(divc) == 2 and all(c["holdout_n_days"] > 0 for c in divc))
        dr = pv2["direction_reconciliation"]
        s.check("方向对账节存在（2 horizon、预期负号登记）",
                len(dr["rows"]) == 2 and all(r["expected_sign"] == -1 for r in dr["rows"])
                and bool(dr.get("verdict")))
        col = pv2["collinearity_vs_crowding_share"]
        s.check("共线性披露节存在（2 horizon、r 非空、判级合法）",
                len(col) == 2 and all(r["ic_pearson_r"] is not None
                                      and r["grade"] in ("共线", "中度共线", "低", "无级（天数不足）")
                                      for r in col))
        te = json.loads((CS_DIR / "trial_entry_p2b.json").read_text(encoding="utf-8"))
        te_old = json.loads((CS_DIR / "trial_entry.json").read_text(encoding="utf-8"))
        s.check("trial_entry_p2b 独立条目 id=T_V3_P2B、n_tests=14",
                te.get("id") == "T_V3_P2B" and te.get("n_tests") == 14)
        s.check("P2 原 trial_entry.json 未被覆盖（id=T_V3_P2）", te_old.get("id") == "T_V3_P2")
        icp2b = pd.read_csv(CS_DIR / "ic_daily_p2b.csv")
        div_rows = icp2b[icp2b["factor"] == "breadth_divergence"]
        s.check("ic_daily_p2b.csv breadth_divergence 双 h 行存在且行数充足",
                set(div_rows["h"]) == {20, 60} and len(div_rows) > 1000,
                f"n={len(div_rows)}")

    # ---- 10/10 P2c：行业估值分位因子入主族（panel_v3.json 对账）----
    s.section("10/10 P2c industry_pe_pct_exp 主族 16 格 + 发布对齐 + 独立条目")
    pv3_path = CS_DIR / "panel_v3.json"
    if pv3_path.exists():
        pv3 = json.loads(pv3_path.read_text(encoding="utf-8"))
        cells3 = pv3["cells"]
        s.check("P2c 主族 16 格完整（8 因子 × 2h）",
                len(cells3) == 16
                and {(c["factor"], c["h"]) for c in cells3}
                == {(f, h) for f in cs.FACTOR_ORDER_V3 for h in cs.HORIZONS})
        s.check("meta.trial_id=T_V3_P2C 且 spec_lock_ts 登记",
                pv3["meta"].get("trial_id") == "T_V3_P2C"
                and bool(pv3["meta"].get("spec_lock_ts")))
        s.check("FACTOR_ORDER_V3 == FACTOR_ORDER + industry_pe_pct_exp（8 因子）",
                tuple(cs.FACTOR_ORDER_V3) == tuple(cs.FACTOR_ORDER) + (cs.P2C_FACTOR,)
                and len(cs.FACTOR_ORDER_V3) == 8)
        guard_fields = ("mean_ic", "p", "ci_lo", "ci_hi", "seed", "n_days",
                        "train_mean_ic", "train_p", "holdout_mean_ic", "holdout_p")
        old_by = {(c["factor"], c["h"]): c for c in cells2}
        mism, n_checked = [], 0
        for c in cells3:
            oc = old_by.get((c["factor"], c["h"]))
            if oc is None:
                continue
            n_checked += 1
            for k in guard_fields:
                if c.get(k) != oc.get(k):
                    mism.append((c["factor"], c["h"], k))
        s.check("旧 14 格 × 10 字段逐格不变（140 项）",
                n_checked == 14 and not mism, str(mism[:5]))
        s.check("运行时守卫 meta：checked=14 mismatch=0",
                pv3["meta"]["legacy_guard"]["checked_cells"] == 14
                and pv3["meta"]["legacy_guard"]["mismatches"] == 0)
        ps16 = [c["p"] if c["p"] is not None else 1.0 for c in cells3]
        q16 = bh_fdr(ps16)
        s.check("16 格存储 q == bh_fdr(16 p) 重算一致",
                all(abs(c["q"] - float(q)) < 1e-12 for c, q in zip(cells3, q16)))
        s.check("old_q 对照列登记（panel_v2 q14）", all("old_q" in c for c in cells3))
        pec = [c for c in cells3 if c["factor"] == cs.P2C_FACTOR]
        s.check("industry_pe_pct_exp 两格存在且 holdout 非空",
                len(pec) == 2 and all(c["holdout_n_days"] > 0 for c in pec))
        dr3 = pv3["direction_reconciliation"]
        s.check("P2c 方向对账节（2 horizon、预期负号登记、verdict 非空）",
                len(dr3["rows"]) == 2 and all(r["expected_sign"] == -1 for r in dr3["rows"])
                and bool(dr3.get("verdict")))
        col3 = pv3["collinearity_vs_pe"]
        s.check("P2c 共线性披露节（2 peer × 2h = 4 行、判级合法）",
                len(col3) == 4
                and {r["peer"] for r in col3} == {"breadth_divergence", "crowding_share"}
                and all(r["grade"] in ("共线", "中度共线", "低", "无级（天数不足）")
                        for r in col3))
        mc = pv3["market_contrast"]
        s.check("市场对照节（不进 BH、双 horizon rho/p 非空）",
                mc.get("in_bh_family") is False and len(mc["rows"]) == 2
                and all(r["rho"] is not None and r["p"] is not None for r in mc["rows"]))
        cov3 = pv3["coverage"]
        s.check("PE 窗内正值率登记 ∈(0,1]",
                cov3.get("pe_positive_rate_window") is not None
                and 0 < float(cov3["pe_positive_rate_window"]) <= 1)
        s.check("PE 审计摘要登记（industry_pe_sw_audit.json 链）",
                cov3.get("pe_audit_summary") is not None)
        te3 = json.loads((CS_DIR / "trial_entry_p2c.json").read_text(encoding="utf-8"))
        s.check("trial_entry_p2c 独立条目 id=T_V3_P2C、n_tests=16",
                te3.get("id") == "T_V3_P2C" and te3.get("n_tests") == 16)
        icv3 = pd.read_csv(CS_DIR / "ic_daily_v3.csv")
        pe_rows = icv3[icv3["factor"] == cs.P2C_FACTOR]
        s.check("ic_daily_v3.csv industry_pe_pct_exp 双 h 行存在且行数充足",
                set(pe_rows["h"]) == {20, 60} and len(pe_rows) > 1000,
                f"n={len(pe_rows)}")
        p801 = Path(DATA) / "mood_industry_pe_sw_801010.csv"
        if p801.exists():
            dfp = pd.read_csv(p801, encoding="utf-8")
            sr = pd.to_numeric(dfp["pe"], errors="coerce")
            sr.index = pd.to_datetime(dfp["date"], errors="coerce")
            sr = sr[~sr.index.isna()].sort_index().tail(600)
            win = sr.index
            pct_real = cs.pe_factor_pct(sr.to_frame("801010"), win, lag=1)
            exp_real = cs.expanding_pct(sr.to_frame("801010"))["801010"]
            ok_align = True
            for t in range(260, len(win), 53):
                g, w = pct_real["801010"].iloc[t], exp_real.iloc[t - 1]
                if not (np.isnan(g) and np.isnan(w)) and abs(g - w) > 1e-12:
                    ok_align = False
            s.check("真实缓存 shift(1) 发布对齐手算一致", ok_align)
    else:
        s.check("panel_v3.json 存在（先跑 cross_section_run --v3）", False, "missing")

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
