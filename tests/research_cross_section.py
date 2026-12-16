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
7. breadth 手算对账 + crowding 份额有界性。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.factor_utils import spearman
from workbench.pipeline.build_sector_hist import IndustryAt
from workbench.research import cross_section as cs
from workbench.research.stats import block_boot, random_seed

DATA = "data"


def main() -> int:
    s = Suite("research cross_section (V3 P2)")

    # ---- 1/7 点时归属无前视（真实 hist 变更日抽查）----
    s.section("1/7 点时归属无前视（真实 hist 变更日）")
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
    s.section("2/7 相对收益定义（rel_fwd = ind_fwd − hs_fwd，同日对齐）")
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
    s.section("3/7 bootstrap 确定性（同 seed 同结果）")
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
    s.section("4/7 严格切分无重叠")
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
    s.section("5/7 因子恒定日横截面 IC")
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
    s.section("6/7 expanding 分位 PIT（截断不变性 + min_periods）")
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
    s.section("7/7 breadth 手算对账 + crowding 份额")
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

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())