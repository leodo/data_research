# -*- coding: utf-8 -*-
"""V3-P2c 申万行业估值日频六步准入契约测试（零网络）。

运行：python -m tests.research_industry_val

覆盖（docs/research/V3_P2_cross_section.md §P2c 预登记六步清单对应断言）：
1. REGISTRY：industry_pe_sw_* ×31 + market_pe_sw_a 登记完备（freq=D/lag=1/step=industry_val/
   value=pe/文件命名与 key 对齐）；refetch 函数模块级可导入可调用；
2. start_site STEPS：industry_val 步存在、probe 可调用且返回日期、audit json 已登记；
3. 缓存契约：31 行业文件 + 市场文件存在；date 可解析/无重复/单调；行数下界；最新日期新鲜度；
   pe 数值化与正值率阈值；
4. 审计契约：industry_pe_sw_audit.json per_industry 覆盖 31 行业且含必备键；顶层 hard_gaps
   为列表；market_pe_sw_a_audit.json 平面结构含 hard_gaps；
5. manifest 出处章：全序列 collector 含 build_industry_pe；
6. verify L1/L2：这些键零 FAIL（run_verify --no-network write=False）；
7. expanding 分位无前视：真实 801010 序列截断不变性；
8. pe_factor_pct 发布对齐：shift(1) 手算对账 + 首个就绪日 ≥ min_periods+lag；
9. load_industry_pe_wide 列集 == data/sw_industries/ 行业集（精确同码）。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from tests._harness import Suite
from workbench.paths import DATA
from workbench.research import cross_section as cs

INDUSTRY_CODES = (
    "801010", "801030", "801040", "801050", "801080", "801110", "801120",
    "801130", "801140", "801150", "801160", "801170", "801180", "801200",
    "801210", "801230", "801710", "801720", "801730", "801740", "801750",
    "801760", "801770", "801780", "801790", "801880", "801890", "801950",
    "801960", "801970", "801980",
)
MARKET_KEY = "market_pe_sw_a"
MIN_ROWS = 300            # era 行业（801960/970/980 起点 2021-07-30）行数下界
FRESH_MIN = "2026-12-10"  # 最新日期新鲜度下界（源 T+1 早晨发布）
PE_POS_MIN = 0.70         # PE 正值率阈值（实测回填后收紧）


def main() -> int:
    s = Suite("research industry_val (V3-P2c 六步准入)")

    # ---- 1/9 REGISTRY + refetch 可导入 ----
    s.section("1/9 REGISTRY 登记与 refetch 可导入")
    from workbench.registry import REGISTRY
    by_key = {e["key"]: e for e in REGISTRY}
    missing = [c for c in INDUSTRY_CODES if f"industry_pe_sw_{c}" not in by_key]
    s.check("31 行业条目全部登记", not missing, str(missing))
    s.check("market_pe_sw_a 已登记", MARKET_KEY in by_key)
    bad = []
    for k, e in by_key.items():
        if k.startswith("industry_pe_sw_") or k == MARKET_KEY:
            if e.get("freq") != "D" or e.get("lag") != 1 or e.get("step") != "industry_val" \
                    or e.get("value") != "pe":
                bad.append(k)
            if k.startswith("industry_pe_sw_") and e.get("file") != f"mood_{k}.csv":
                bad.append(k + ":file")
    s.check("freq=D/lag=1/step=industry_val/value=pe/文件命名一致", not bad, str(bad))
    from workbench.pipeline import build_industry_pe as bip
    fn_bad = []
    for c in INDUSTRY_CODES:
        fn = getattr(bip, f"fetch_industry_pe_sw_{c}", None)
        if not callable(fn):
            fn_bad.append(c)
    if not callable(getattr(bip, "fetch_market_pe_sw_a", None)):
        fn_bad.append("market")
    s.check("refetch 函数模块级可调用（31+mkt）", not fn_bad, str(fn_bad))
    s.check("INDUSTRY_CODES 与模块常量一致", tuple(bip.INDUSTRY_CODES) == INDUSTRY_CODES)

    # ---- 2/9 start_site STEPS ----
    s.section("2/9 DAG 步登记（industry_val）")
    from workbench.entry.start_site import BY_KEY as STEP_BY_KEY
    st = STEP_BY_KEY.get("industry_val")
    s.check("industry_val 步存在", st is not None)
    if st is not None:
        s.check("模块归属 build_industry_pe", st.module == "workbench.pipeline.build_industry_pe")
        s.check("lag=1（T+1 发布口径）", int(st.lag) == 1)
        probe_val = st.probe()
        s.check("probe 可调用且返回日期", isinstance(probe_val, str) and len(probe_val) == 10,
                str(probe_val))
        audit = st.audit
        s.check("audit json 已登记", audit == "industry_pe_sw_audit.json")
        s.check("审计文件存在", (DATA / audit).exists() if audit else False)

    # ---- 3/9 缓存契约 ----
    s.section("3/9 缓存行数/日期范围/新鲜度/PE 正值率")
    all_pe = []
    bad_files = []
    for c in INDUSTRY_CODES:
        p = DATA / f"mood_industry_pe_sw_{c}.csv"
        if not p.exists():
            bad_files.append(f"{c}:missing")
            continue
        df = pd.read_csv(p, encoding="utf-8")
        if "date" not in df.columns or "pe" not in df.columns:
            bad_files.append(f"{c}:cols")
            continue
        d = pd.to_datetime(df["date"], errors="coerce")
        if d.isna().any():
            bad_files.append(f"{c}:date_na")
        if d.duplicated().any():
            bad_files.append(f"{c}:dup")
        if not d.sort_values().equals(d):
            bad_files.append(f"{c}:unsorted")
        if len(df) < MIN_ROWS:
            bad_files.append(f"{c}:rows={len(df)}")
        if d.max() < pd.Timestamp(FRESH_MIN):
            bad_files.append(f"{c}:stale={d.max()}")
        pe = pd.to_numeric(df["pe"], errors="coerce")
        all_pe.append(pe.dropna())
    s.check("31 行业缓存文件契约全过", not bad_files, str(bad_files[:8]))
    pm = DATA / f"mood_{MARKET_KEY}.csv"
    s.check("市场缓存文件存在", pm.exists())
    if pm.exists():
        mdf = pd.read_csv(pm, encoding="utf-8")
        md = pd.to_datetime(mdf["date"], errors="coerce")
        s.check("市场序列最新日期新鲜", md.max() >= pd.Timestamp(FRESH_MIN), str(md.max()))
        all_pe.append(pd.to_numeric(mdf["pe"], errors="coerce").dropna())
    pe_all = pd.concat(all_pe) if all_pe else pd.Series(dtype=float)
    pos_rate = float((pe_all > 0).mean()) if len(pe_all) else 0.0
    s.check(f"PE 正值率 ≥ {PE_POS_MIN:.0%}", pos_rate >= PE_POS_MIN, f"实测={pos_rate:.4f}")
    s.check("PE 全序列非空样本量充足", len(pe_all) >= 30000, f"n={len(pe_all)}")

    # ---- 4/9 审计契约 ----
    s.section("4/9 审计 json 登记（bond10 惯例）")
    ap = DATA / "industry_pe_sw_audit.json"
    s.check("industry_pe_sw_audit.json 存在", ap.exists())
    if ap.exists():
        aud = json.loads(ap.read_text(encoding="utf-8"))
        pi = aud.get("per_industry") or {}
        miss_ind = [c for c in INDUSTRY_CODES if c not in pi]
        s.check("per_industry 覆盖 31 行业", not miss_ind, str(miss_ind))
        key_bad = [c for c, r in pi.items()
                   if not all(k in r for k in ("n_calendar", "n_present", "interpolated", "hard_gaps"))]
        s.check("逐行业报告含必备键", not key_bad, str(key_bad[:5]))
        s.check("顶层 hard_gaps 为列表", isinstance(aud.get("hard_gaps"), list))
        s.check("插值总天数已登记", isinstance(aud.get("interpolated_total_days"), int),
                str(aud.get("interpolated_total_days")))
    mp = DATA / "market_pe_sw_a_audit.json"
    s.check("market_pe_sw_a_audit.json 存在", mp.exists())
    if mp.exists():
        maud = json.loads(mp.read_text(encoding="utf-8"))
        s.check("市场审计平面结构含 hard_gaps", isinstance(maud.get("hard_gaps"), list))
        s.check("市场审计无硬缺口（bond10 惯例 raise_on_hard=True 已过）",
                len(maud.get("hard_gaps") or []) == 0, str(maud.get("hard_gaps")))

    # ---- 5/9 manifest 出处章 ----
    s.section("5/9 manifest 出处章（stamp_collected）")
    man_p = DATA / "_manifest.json"
    s.check("_manifest.json 存在", man_p.exists())
    if man_p.exists():
        man = json.loads(man_p.read_text(encoding="utf-8"))
        keys = set(man.keys())
        miss = [f"industry_pe_sw_{c}" for c in INDUSTRY_CODES if f"industry_pe_sw_{c}" not in keys]
        s.check("31 行业序列均有出处章", not miss, str(miss[:5]))
        s.check("市场序列有出处章", MARKET_KEY in keys)
        coll = (man.get(f"industry_pe_sw_{INDUSTRY_CODES[0]}") or {}).get("collector", "")
        s.check("collector 归属 build_industry_pe", "build_industry_pe" in str(coll), str(coll))

    # ---- 6/9 verify L1/L2 零 FAIL（源侧登记硬缺口豁免）----
    s.section("6/9 verify --no-network 这些键零 FAIL（源侧登记硬缺口豁免）")
    from workbench.verify import run_verify
    keys = [f"industry_pe_sw_{c}" for c in INDUSTRY_CODES] + [MARKET_KEY]
    rep = run_verify(keys=keys, no_network=True, write=False)
    entries = rep["entries"]
    fails = [(k, e.get("verdict"), e.get("reasons")) for k, e in entries.items()
             if e.get("verdict") == "FAIL"]
    # 源侧硬缺口豁免：swsresearch 对 801950 存在 2017-01-23~2021-12-10（1188 日）整段缺失
    # （源端无数据，非采集缺陷），已在 industry_pe_sw_audit.json 顶层 hard_gaps 登记；
    # 豁免集合 = audit per_industry hard_gaps 非空者，且必须恰为 {801950}（披露源侧缺失）。
    aud6 = json.loads((DATA / "industry_pe_sw_audit.json").read_text(encoding="utf-8"))
    exempt = {f"industry_pe_sw_{c}" for c, r in (aud6.get("per_industry") or {}).items()
              if r.get("hard_gaps")}
    fail_keys = {k for k, _, _ in fails}
    s.check("verify FAIL 集合 == audit 登记硬缺口集合", fail_keys == exempt,
           f"fails={sorted(fail_keys)} exempt={sorted(exempt)}")
    s.check("豁免集合恰为 {801950}（源侧整段缺失披露）", exempt == {"industry_pe_sw_801950"},
           str(sorted(exempt)))
    s.check("除登记豁免外零 FAIL", all(k in exempt for k, _, _ in fails), str(fails[:6]))

    # ---- 7/9 expanding 分位无前视（真实序列截断不变性）----
    s.section("7/9 expanding 分位无前视（真实 801010 截断不变性）")
    p801 = DATA / "mood_industry_pe_sw_801010.csv"
    if p801.exists():
        df = pd.read_csv(p801, encoding="utf-8")
        sr = pd.to_numeric(df["pe"], errors="coerce")
        sr.index = pd.to_datetime(df["date"], errors="coerce")
        sr = sr[~sr.index.isna()].sort_index()
        full = cs.expanding_pct(sr.to_frame("x"))["x"]
        trunc = cs.expanding_pct(sr.head(600).to_frame("x"))["x"]
        same = np.allclose(full.head(600).to_numpy(dtype=float),
                           trunc.to_numpy(dtype=float), equal_nan=True)
        s.check("截断前 600 日分位与全史分位逐点相等（无前视）", bool(same))
        s.check("分位首个就绪日 ≥ 第 250 观测日",
                full.first_valid_index() is not None
                and full.first_valid_index() >= sr.index[249])
    else:
        s.check("801010 缓存存在（前置）", False, "missing")

    # ---- 8/9 pe_factor_pct 发布对齐 shift(1) 手算对账 ----
    s.section("8/9 pe_factor_pct 发布对齐（T+1 shift(1)）手算对账")
    n = 400
    idx = pd.bdate_range("2024-01-01", periods=n)
    pe_syn = pd.DataFrame({"801010": np.arange(100.0, 100.0 + n)}, index=idx)
    pct = cs.pe_factor_pct(pe_syn, idx, lag=1)
    exp_pct = cs.expanding_pct(pe_syn)["801010"]
    ok_align = True
    for t in range(260, n, 37):
        got = pct.iloc[t, 0]
        want = exp_pct.iloc[t - 1]
        if not (np.isnan(got) and np.isnan(want)) and abs(got - want) > 1e-12:
            ok_align = False
    s.check("t 日因子值 == t−1 日 expanding 分位（shift(1) 发布对齐）", ok_align)
    first_ok = pct["801010"].first_valid_index()
    s.check("首个就绪日 ≥ min_periods+lag（第 251 观测日起）",
            first_ok is not None and first_ok >= idx[250], str(first_ok))

    # ---- 9/9 行业集精确同码 ----
    s.section("9/9 load_industry_pe_wide 列集 == sw_industries 行业集")
    wide = cs.load_industry_pe_wide(DATA)
    ind_files = {p.stem for p in cs.industry_files(DATA)}
    s.check("PE 宽表列集 == sw_industries 文件集", set(wide.columns) == ind_files,
            f"pe={len(wide.columns)} sw={len(ind_files)} diff={set(wide.columns) ^ ind_files}")
    s.check("PE 宽表非空", not wide.empty and wide.notna().any().any())

    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
