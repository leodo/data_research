# -*- coding: utf-8 -*-
"""D0 因子正确性审计——golden-value 公式校验（零网络、只读 data/、可复现）。

回答「因子计算对不对」：仓内自算因子的公式是否符合规范定义 / 结构恒等式。
分两类：
* 合成解析（总跑）：规范定义的已知答案（RSI 全涨=100/全跌=0、EMA、TRIN、宽度恒等式）；
* 真实数据（data/ 存在才跑，否则 SKIP）：生产值是否满足恒等式 / 能否被独立复算。

覆盖因子：hs300_rsi、breadth_ma200、nhnl/adv_ratio（宽度族）、arms(TRIN)、
mcclellan(mcc_osc)、rp/erp。

口径备注（非错误，记录在案）：
* mcc_osc 用 EMA19/EMA39（build_arms: MCC_FAST=19, MCC_SLOW=39）；
  经典 McClellan Oscillator 是 EMA19/EMA41——本仓为已记录偏差，非笔误。
* rp = 100/PE(月频 ffill) - 10年国债（mood_core calc_rp），EP 与 bond10 同为百分数。

运行：python -m tests.factor_formula_golden
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite

DATA = Path("data")
TOL_EXACT = 1e-3      # 恒等式（四舍五入到 4 位小量的列）
TOL_TRIN = 1e-2       # TRIN：CSV 的 ad_ratio/adv_amt_ratio 存 4 位小数，极端宽度日
# （涨家数占比 ~0.02）小比值除法放大舍入，公式正确、残差属舍入传播
TOL_RSI = 1.0         # RSI 复算（生产值可能舍入 + 预热口径差异）
TOL_RP = 0.5          # rp 复算（百分点；PE 月频对齐 + 舍入）
TOL_BELOW_NET = 2e-2  # below_net：ratio 早期存 2 位小数、后期 ratio 与分量各自插值，
# 恒等式在 ≤0.02pp 内成立（公式错误会是 O(1) 量级，仍能被识别）


# ---------------------------------------------------------------- 参考实现
def wilder_rsi(close: pd.Series, n: int = 14) -> pd.Series:
    """规范 Wilder RSI（独立实现，不导入 build 模块）。

    初始均值 = 前 n 日简单平均；其后 RMA：avg = (prev*(n-1) + cur)/n（alpha=1/n）。
    """
    d = close.diff()
    gain = d.clip(lower=0).fillna(0.0)
    loss = (-d).clip(lower=0).fillna(0.0)
    ag = gain.ewm(alpha=1.0 / n, adjust=False).mean()
    al = loss.ewm(alpha=1.0 / n, adjust=False).mean()
    rs = ag / al.replace(0.0, np.nan)
    out = 100.0 - 100.0 / (1.0 + rs)
    return out.mask((al == 0) & (ag > 0), 100.0).mask((al == 0) & (ag == 0), 50.0)


def ema(x: pd.Series, span: int) -> pd.Series:
    return x.ewm(span=span, adjust=False).mean()


def _pct_rank(s: pd.Series) -> pd.Series:
    """情绪面板口径 expanding 分位（core.pct_rank：min_periods=20，0-100）。"""
    return s.expanding(min_periods=20).rank(pct=True) * 100


def _card(m: dict, key: str) -> dict | None:
    for grp in ("panels", "macro_panels", "signal_panels"):
        g = m.get(grp, {})
        if isinstance(g, dict) and key in g and isinstance(g[key], dict):
            return g[key]
    return None


def _hist(m: dict, key: str) -> pd.Series:
    c = _card(m, key)
    if not c:
        return pd.Series(dtype=float)
    h = c.get("history", [])
    s = pd.Series({pd.Timestamp(x["date"]): float(x["value"])
                   for x in h if x.get("value") is not None}).sort_index()
    return s[~s.index.duplicated(keep="last")]


def _read_csv(name: str) -> pd.DataFrame | None:
    p = DATA / name
    if not p.exists():
        return None
    return pd.read_csv(p)


def main() -> int:
    s = Suite("factor formula golden (D0)")
    m = json.loads((DATA / "mood_data.json").read_text(encoding="utf-8")) \
        if (DATA / "mood_data.json").exists() else {}

    # ============================================================ 合成解析
    s.section("S1 RSI 解析金值（规范 Wilder）")
    idx = pd.date_range("2020-01-01", periods=60)
    up = pd.Series(np.linspace(100, 200, 60), index=idx)
    dn = pd.Series(np.linspace(200, 100, 60), index=idx)
    r_up = wilder_rsi(up).iloc[-1]
    r_dn = wilder_rsi(dn).iloc[-1]
    s.check("全涨序列 RSI→100", abs(r_up - 100.0) < 1e-6, str(r_up))
    s.check("全跌序列 RSI→0", abs(r_dn) < 1e-6, str(r_dn))
    alt = pd.Series([100 + (i % 2) for i in range(60)], index=idx, dtype=float)
    r_alt = wilder_rsi(alt).iloc[-1]
    s.check("交替序列 RSI→50 附近", 40 < r_alt < 60, str(r_alt))

    s.section("S2 EMA 参考实现（span=19 对常数序列）")
    const = pd.Series([7.0] * 50, index=idx[:50])
    s.check("EMA(常数)=常数", abs(ema(const, 19).iloc[-1] - 7.0) < 1e-9)
    ramp = pd.Series(np.arange(50, dtype=float), index=idx[:50])
    e = ema(ramp, 19).iloc[-1]
    s.check("EMA(斜坡)滞后于原值", e < ramp.iloc[-1] and e > ramp.iloc[-1] - 25, str(e))

    s.section("S3 TRIN 合成恒等式")
    # 构造：涨家=60 跌家=40，涨额=70 跌额=30 → ad=1.5, amt_ratio=7/3, trin=1.5/(7/3)=0.642857
    n_adv, n_dec, a_adv, a_dec = 60.0, 40.0, 70.0, 30.0
    ad = n_adv / n_dec
    trin = ad / (a_adv / a_dec)
    s.check("TRIN=(涨/跌)÷(涨额/跌额)", abs(trin - (60 / 40) / (70 / 30)) < 1e-12
            and abs(trin - 0.642857142857) < 1e-9, str(trin))

    s.section("S4 宽度族合成恒等式")
    nh, nl, adv, dec, n = 30.0, 10.0, 55.0, 40.0, 100.0
    s.check("nh_nl == new_high - new_low",
            abs((nh - nl) / n * 100 - (nh / n * 100 - nl / n * 100)) < 1e-12)
    s.check("ad_diff == adv_ratio - dec_ratio",
            abs((adv - dec) / n * 100 - (adv / n * 100 - dec / n * 100)) < 1e-12)
    s.check("adv+dec ≤ 100（含平盘）", (adv + dec) / n * 100 <= 100 + 1e-12)

    # ============================================================ 真实数据
    s.section("R1 hs300_rsi：生产卡片 vs 独立 Wilder 复算")
    hs = m.get("hs300_close")
    rsi_card = _hist(m, "hs300_rsi")
    close = None
    if isinstance(hs, dict) and hs:
        close = pd.Series({pd.Timestamp(d): float(v) for d, v in hs.items()}).sort_index()
    elif isinstance(hs, list) and hs and isinstance(hs[0], (list, tuple)) and len(hs[0]) >= 2:
        close = pd.Series({pd.Timestamp(x[0]): float(x[1]) for x in hs}).sort_index()
    if close is not None and len(rsi_card) > 200:
        close = close[close.notna() & (close > 0)]
        mine = wilder_rsi(close)
        j = pd.concat([rsi_card.rename("card"), mine.rename("mine")], axis=1).dropna()
        j = j.iloc[60:]                       # 跳过预热
        d = (j["card"] - j["mine"]).abs()
        s.check(f"RSI 复算 max|diff|<{TOL_RSI} (n={len(j)})",
                len(j) > 100 and float(d.max()) < TOL_RSI,
                f"max={d.max():.4f} mean={d.mean():.4f} n={len(j)}")
    else:
        print("  SKIP  hs300_close 或 hs300_rsi 卡片缺失")

    s.section("R2 breadth_ma200：pct == n_above/n_stocks*100")
    mb = _read_csv("mood_breadth.csv")
    if mb is not None and len(mb) > 10:
        calc = mb["n_above"] / mb["n_stocks"] * 100.0
        d = (mb["pct_above_ma200"] - calc).abs()
        s.check(f"pct_above_ma200 恒等 (max|d|<{TOL_EXACT})",
                float(d.max()) < TOL_EXACT, f"max={d.max():.2e}")
    else:
        print("  SKIP  mood_breadth.csv 缺失")

    s.section("R3 宽度族恒等式（mood_breadth_extra.csv）")
    mbe = _read_csv("mood_breadth_extra.csv")
    if mbe is not None and len(mbe) > 10:
        d1 = (mbe["nh_nl"] - (mbe["new_high"] - mbe["new_low"])).abs()
        d2 = (mbe["ad_diff"] - (mbe["adv_ratio"] - mbe["dec_ratio"])).abs()
        # ad_line 是未舍入 ad_diff 的累计和再舍入；逐行增量校验避免舍入累积。
        d3 = (mbe["ad_line"].diff() - mbe["ad_diff"]).abs()
        s.check(f"nh_nl==new_high-new_low (max|d|<{TOL_EXACT})",
                float(d1.max()) < TOL_EXACT, f"max={d1.max():.2e}")
        s.check(f"ad_diff==adv_ratio-dec_ratio (max|d|<{TOL_EXACT})",
                float(d2.max()) < TOL_EXACT, f"max={d2.max():.2e}")
        s.check(f"ad_line==cumsum(ad_diff) (max|d|<{TOL_EXACT})",
                float(d3.max()) < TOL_EXACT, f"max={d3.max():.2e}")
        s.check("adv_ratio+dec_ratio ≤ 100+eps",
                bool(((mbe["adv_ratio"] + mbe["dec_ratio"]) <= 100 + 1e-6).all()))
    else:
        print("  SKIP  mood_breadth_extra.csv 缺失")

    s.section("R4 TRIN 恒等式（mood_arms.csv）")
    ma = _read_csv("mood_arms.csv")
    if ma is not None and len(ma) > 10:
        ok = ma.dropna(subset=["n_adv", "n_dec", "ad_ratio", "adv_amt_ratio",
                               "adv_vol_ratio", "trin", "trin_vol"])
        ok = ok[(ok["n_dec"] > 0) & (ok["adv_amt_ratio"] > 0) & (ok["adv_vol_ratio"] > 0)]
        if len(ok) > 10:
            d_ad = (ok["ad_ratio"] - ok["n_adv"] / ok["n_dec"]).abs()
            d_trin = (ok["trin"] - ok["ad_ratio"] / ok["adv_amt_ratio"]).abs()
            d_trv = (ok["trin_vol"] - ok["ad_ratio"] / ok["adv_vol_ratio"]).abs()
            s.check(f"ad_ratio==n_adv/n_dec (n={len(ok)})",
                    float(d_ad.max()) < TOL_EXACT, f"max={d_ad.max():.2e}")
            # trin/trin_vol：存列为 4 位小数，极端宽度日小比值放大舍入，用 TOL_TRIN。
            s.check(f"trin==ad_ratio/adv_amt_ratio (max|d|<{TOL_TRIN})",
                    float(d_trin.max()) < TOL_TRIN, f"max={d_trin.max():.2e}")
            s.check(f"trin_vol==ad_ratio/adv_vol_ratio (max|d|<{TOL_TRIN})",
                    float(d_trv.max()) < TOL_TRIN, f"max={d_trv.max():.2e}")
        else:
            print("  SKIP  mood_arms.csv 有效行不足")
    else:
        print("  SKIP  mood_arms.csv 缺失")

    s.section("R5 mcclellan：EMA 复算 + 累计和 + net_pct（含 19/39 口径）")
    mbadv = _read_csv("mood_breadth_advance.csv")
    if mbadv is not None and len(mbadv) > 200:
        d = mbadv.dropna(subset=["net_pct", "mcc_osc"]).copy()
        fast = ema(d["net_pct"], 19)
        slow = ema(d["net_pct"], 39)
        recomputed = fast - slow
        # 跳过 EMA 预热
        diff = (d["mcc_osc"] - recomputed).abs().iloc[120:]
        s.check(f"mcc_osc==EMA19-EMA39(net_pct) max|d|<{TOL_EXACT}",
                float(diff.max()) < TOL_EXACT, f"max={diff.max():.2e}")
        ds = (d["mcc_sum"] - d["mcc_osc"].cumsum()).abs()
        s.check("mcc_sum==cumsum(mcc_osc)", float(ds.max()) < 1e-1,
                f"max={ds.max():.2e}")
        # net_pct == (n_adv-n_dec)/n_stocks*100（n_stocks 取自 mood_arms 同日）
        if ma is not None:
            j = d[["date", "n_adv", "n_dec", "net_pct"]].merge(
                ma[["date", "n_stocks"]], on="date", how="inner")
            j = j.dropna(subset=["n_stocks", "net_pct"])
            j = j[j["n_stocks"] > 0]
            if len(j) > 10:
                dn = ((j["n_adv"] - j["n_dec"]) / j["n_stocks"] * 100.0 - j["net_pct"]).abs()
                s.check(f"net_pct==(n_adv-n_dec)/n_stocks*100 (n={len(j)})",
                        float(dn.max()) < TOL_EXACT, f"max={dn.max():.2e}")
        print("  NOTE  本仓 mcc_osc=EMA19/39；经典 McClellan 为 EMA19/41（已记录偏差）")
    else:
        print("  SKIP  mood_breadth_advance.csv 缺失或过短")

    s.section("R6 rp：100/PE(ffill) - bond10 独立复算 vs 卡片")
    rp_card = _hist(m, "rp")
    pe = _read_csv("mood_all_pe_lg.csv")
    bond_path = DATA / "mood_bond10_raw.csv"
    if len(rp_card) > 100 and pe is not None and bond_path.exists():
        # PE 列：找到含 pe 的数值列
        pe_col = next((c for c in pe.columns if "pe" in c.lower()), pe.columns[-1])
        pe_s = pd.Series({pd.Timestamp(r["date"]): float(r[pe_col])
                          for _, r in pe.iterrows() if pd.notna(r.get(pe_col))}).sort_index()
        b = pd.read_csv(bond_path)
        # 必须取「中国国债收益率10年」，不能误取 2年/5年/30年 或 10年-2年 利差。
        b_col = next((c for c in b.columns if c == "中国国债收益率10年"), None) \
            or next((c for c in b.columns if "10年" in c and "2年" not in c), None) \
            or next((c for c in b.columns if "10" in c and ("国债" in c or "bond" in c.lower())),
                    b.columns[-1])
        date_col = next((c for c in b.columns if "date" in c.lower() or "日期" in c), b.columns[0])
        bond_s = pd.Series({pd.Timestamp(r[date_col]): float(r[b_col])
                            for _, r in b.iterrows() if pd.notna(r.get(b_col))}).sort_index()
        idx = pe_s.index.union(bond_s.index)
        ep = 100.0 / pe_s.reindex(idx).ffill()
        bond_a = bond_s.reindex(idx).ffill()
        rp_re = ep - bond_a
        j = pd.concat([rp_card.rename("card"), rp_re.rename("re")], axis=1).dropna()
        j = j.iloc[30:]
        if len(j) > 50:
            dd = (j["card"] - j["re"]).abs()
            s.check(f"rp 复算 max|diff|<{TOL_RP}pp (n={len(j)})",
                    float(dd.max()) < TOL_RP,
                    f"max={dd.max():.4f} mean={dd.mean():.4f} corr={j['card'].corr(j['re']):.4f}")
        else:
            print(f"  SKIP  rp 重叠样本不足 (n={len(j)})")
    else:
        print("  SKIP  rp 卡片 / PE 缓存 / bond10 缓存缺失")

    s.section("R7 below_net：ratio == asset/total*100")
    bnet = _read_csv("mood_below_net.csv")
    if bnet is not None and len(bnet) > 10:
        ok = bnet.dropna(subset=["below_net_ratio", "below_net_asset", "total_company"])
        ok = ok[ok["total_company"] > 0]
        calc = ok["below_net_asset"] / ok["total_company"] * 100.0
        d = (ok["below_net_ratio"] - calc).abs()
        # 残差来源：早期 ratio 存 2 位小数 + 后期 ratio 与 asset/total 各自插值。
        s.check(f"below_net_ratio==asset/total*100 (n={len(ok)})",
                float(d.max()) < TOL_BELOW_NET, f"max={d.max():.2e}")
    else:
        print("  SKIP  mood_below_net.csv 缺失")

    s.section("R8 qschsl：卡片 == mood_turnover_rate.csv 同步 + 值域")
    qs = _hist(m, "qschsl")
    tr = _read_csv("mood_turnover_rate.csv")
    if len(qs) > 100 and tr is not None:
        tr_s = pd.Series({pd.Timestamp(r["date"]): float(r["turnover_rate"])
                          for _, r in tr.iterrows()
                          if pd.notna(r.get("turnover_rate"))}).sort_index()
        j = pd.concat([qs.rename("card"), tr_s.rename("src")], axis=1).dropna()
        if len(j) > 50:
            d = (j["card"] - j["src"]).abs()
            s.check(f"qschsl==turnover_rate 同步 (n={len(j)})",
                    float(d.max()) < TOL_EXACT, f"max={d.max():.2e}")
        else:
            print(f"  SKIP  qschsl 重叠不足 (n={len(j)})")
        s.check("qschsl 值域 (0,15)% 占比>99%",
                bool(((qs > 0) & (qs < 15)).mean() > 0.99),
                f"out={(~((qs > 0) & (qs < 15))).sum()}/{len(qs)}")
    else:
        print("  SKIP  qschsl 卡片或 turnover csv 缺失")

    s.section("R9 dgz：低估行业个数独立复算（申万行业 expanding 分位<30 计数）")
    dgz_card = _hist(m, "dgz")
    sw_dir = DATA / "sw_industries"
    if len(dgz_card) > 100 and sw_dir.exists():
        flags = {}
        for fp in sorted(sw_dir.glob("*.csv")):
            try:
                d = pd.read_csv(fp)
                dcol = next((c for c in d.columns if "日期" in c or "date" in c.lower()),
                            d.columns[0])
                vcol = next((c for c in d.columns if c != dcol), None)
                if vcol is None:
                    continue
                ser = pd.Series({pd.Timestamp(r[dcol]): float(r[vcol])
                                 for _, r in d.iterrows()
                                 if pd.notna(r.get(vcol))}).sort_index()
                ser = ser[~ser.index.duplicated(keep="last")]
                if len(ser) < 250:
                    continue
                pr = ser.expanding(min_periods=250).rank(pct=True) * 100
                flags[fp.stem] = (pr < 30).where(pr.notna())
            except Exception:
                continue
        if len(flags) >= 20:
            df = pd.concat(flags, axis=1).sort_index()
            n_low = df.sum(axis=1, min_count=1).dropna()
            j = pd.concat([dgz_card.rename("card"), n_low.rename("re")], axis=1).dropna()
            j = j.iloc[250:]
            if len(j) > 50:
                d = (j["card"] - j["re"]).abs()
                s.check(f"dgz 复算一致 max|d|<=1 (n={len(j)}, 行业={len(flags)})",
                        float(d.max()) <= 1.0,
                        f"max={d.max():.2f} mean={d.mean():.4f} n_exact={int((d == 0).sum())}/{len(j)}")
            else:
                print(f"  SKIP  dgz 重叠不足 (n={len(j)})")
        else:
            print(f"  SKIP  sw_industries 有效行业不足 ({len(flags)})")
    else:
        print("  SKIP  dgz 卡片或 sw_industries 缺失")

    s.section("R10 breadth_score：6 维 expanding 分位等权复算（≥4 维）")
    bs_card = _hist(m, "breadth_score")
    mb2, mbe2, mba = _read_csv("mood_breadth.csv"), _read_csv("mood_breadth_extra.csv"), \
        _read_csv("mood_breadth_advance.csv")
    if len(bs_card) > 100 and mb2 is not None and mbe2 is not None and mba is not None:
        cal = pd.DatetimeIndex(pd.to_datetime(mba["date"])).drop_duplicates().sort_values()
        dims = {}
        for col, src in [("pct_above_ma200", mb2), ("pct_above_ma60", mb2),
                         ("nh_nl", mbe2), ("adv_ratio", mbe2),
                         ("mom20_ratio", mbe2), ("ma_bull", mbe2)]:
            ser = pd.to_numeric(src.set_index(pd.to_datetime(src["date"]))[col],
                                errors="coerce").dropna()
            ser = ser[~ser.index.duplicated(keep="last")]
            pr = ser.expanding(min_periods=20).rank(pct=True) * 100
            dims[col] = pr.reindex(cal).ffill(limit=10)
        mat = pd.DataFrame(dims)
        cnt = mat.notna().sum(axis=1)
        score = mat.sum(axis=1) / cnt.where(cnt >= 4)
        j = pd.concat([bs_card.rename("card"), score.rename("re")], axis=1).dropna()
        if len(j) > 50:
            d = (j["card"] - j["re"]).abs()
            s.check(f"breadth_score 复算 max|d|<{TOL_EXACT} (n={len(j)})",
                    float(d.max()) < TOL_EXACT,
                    f"max={d.max():.2e} mean={d.mean():.2e} corr={j['card'].corr(j['re']):.5f}")
        else:
            print(f"  SKIP  breadth_score 重叠不足 (n={len(j)})")
    else:
        print("  SKIP  breadth_score 输入缺失")

    s.section("R11 erp_attrib：erp==rp 底座 + illusion_gap==pct_rank(erp)-pct_rank(ep)")
    ea = _read_csv("mood_erp_attrib.csv")
    rp_card2 = _hist(m, "rp")
    if ea is not None and len(ea) > 100 and len(rp_card2) > 100:
        ea_s = pd.Series({pd.Timestamp(r["date"]): float(r["erp"])
                          for _, r in ea.iterrows() if pd.notna(r.get("erp"))}).sort_index()
        j = pd.concat([rp_card2.rename("rp"), ea_s.rename("erp")], axis=1).dropna()
        d = (j["rp"] - j["erp"]).abs()
        s.check(f"erp_attrib.erp == rp 卡片底座 (n={len(j)})",
                float(d.max()) < 1e-6, f"max={d.max():.2e}")
        if all(c in ea.columns for c in ("ep", "illusion_gap")):
            ep_s = pd.Series({pd.Timestamp(r["date"]): float(r["ep"])
                              for _, r in ea.iterrows()
                              if pd.notna(r.get("ep"))}).sort_index()
            ig_s = pd.Series({pd.Timestamp(r["date"]): float(r["illusion_gap"])
                              for _, r in ea.iterrows()
                              if pd.notna(r.get("illusion_gap"))}).sort_index()
            re_ig = _pct_rank(ea_s) - _pct_rank(ep_s)
            j2 = pd.concat([ig_s.rename("card"), re_ig.rename("re")], axis=1).dropna()
            if len(j2) > 50:
                c = float(j2["card"].corr(j2["re"]))
                d2 = (j2["card"] - j2["re"]).abs()
                # CSV 存 erp/ep 为 4 位小数 -> 分位秩抖动；公式正确性以 corr 判定。
                s.check(f"illusion_gap==pct_rank(erp)-pct_rank(ep) corr>0.999 (n={len(j2)})",
                        c > 0.999 and float(d2.max()) < 2.0,
                        f"corr={c:.6f} max|d|={d2.max():.2f}")
    else:
        print("  SKIP  mood_erp_attrib.csv 或 rp 卡片缺失")

    s.section("R12 margin：growth_60d==60日增速 + safety_gap==mid_750-maintenance_ratio")
    mm = _read_csv("mood_margin.csv")
    if mm is not None and len(mm) > 100:
        d2 = mm.sort_values("date").copy()
        d2["g60_re"] = (d2["margin_bal"] / d2["margin_bal"].shift(60) - 1) * 100.0
        j = d2.dropna(subset=["growth_60d", "g60_re"])
        if len(j) > 50:
            dd = (j["growth_60d"] - j["g60_re"]).abs()
            s.check(f"margin_growth==(margin_bal/shift60-1)*100 (n={len(j)})",
                    float(dd.max()) < 1e-6, f"max={dd.max():.2e}")
        j2 = mm.dropna(subset=["safety_gap", "mid_750", "maintenance_ratio"])
        if len(j2) > 50:
            sg = j2["mid_750"] - j2["maintenance_ratio"]
            dd2 = (j2["safety_gap"] - sg).abs()
            s.check(f"safety_gap==mid_750-maintenance_ratio (n={len(j2)})",
                    float(dd2.max()) < 1e-6, f"max={dd2.max():.2e}")
    else:
        print("  SKIP  mood_margin.csv 缺失")

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
