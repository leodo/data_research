# -*- coding: utf-8 -*-
"""V3 P2 横截面行业面板：点时行业归属 → 行业相对收益 → 因子 expanding 分位 → 逐日横截面 IC。

规格锁定见 docs/research/V3_P2_cross_section.md §预登记（跑数前锁死，此处只实现该口径）。
零网络；全部读现有缓存：

* ``data/sw_industries/<801xxx>.csv``   申万一级行业指数日收盘（表头 ``日期,<code>``）；
* ``data/stock_daily_adj/<sh|sz|bj><code>.csv``  后复权收盘（date,close）→ breadth_ma200；
* ``data/stock_daily/<sh|sz|bj><code>.csv``      成交额 amount → crowding_share；
* ``data/sw_industry_hist.json``        点时行业历史（``build_sector_hist.IndustryAt.at`` 语义：
  每股按 start_date 升序取 ≤t 最后一条记录；null=旧口径不可映射→剔除）。
  注意 ``prefix_to_industry`` 是申万行业码前 2 位→801 一级码映射，已在 hist 构建时
  逐条应用；不存在股票代码前缀兜底，无记录股票当日剔除并计入覆盖率披露。
* hs300 基准经 ``universe.load_benchmark('hs300')``（注册表 mood_confirm.csv，缺失回退
  mood_data.json hs300_close，同源实测同日 max|diff|=0）。

纪律：纯计算函数不读全局 RNG；随机性一律显式 seed（``stats.random_seed`` 派生）。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

from workbench.research.stats import block_boot, random_seed, spearman

WINDOW_START = "2016-01-11"          # 与 D1 对齐
TRAIN_END = "2023-12-31"             # 严格切分训练窗上界
HOLDOUT_START = "2024-01-02"         # holdout 下界
HORIZONS = (20, 60)
MIN_DAILY_INDUSTRIES = 20            # 逐日横截面最少有效行业对（spearman min_n 同值）
MIN_CONSTITUENTS_BREADTH = 10        # breadth 行业-日最少有效成分数
EXPANDING_MIN_PERIODS = 250          # 因子 expanding 分位 min_periods
BOOT_BLOCK = 20                      # 块 bootstrap 块长（交易日）
BOOT_N = 1200                        # 主族/状态轨 bootstrap 次数
EXPLOR_BOOT_N = 400                  # 探索层 bootstrap 次数

LEGACY_FACTOR_ORDER = ("mom60", "mom250", "dist_high250", "rv20",
                       "breadth_ma200", "crowding_share")
# P2b 扩展（§P2b 预登记锁定 2026-12-16 14:53）：只加一个 breadth_divergence，
# 主族 6×2=12 格 → 7×2=14 格 BH；旧 6 因子顺序与 seed 不变。
FACTOR_ORDER = LEGACY_FACTOR_ORDER + ("breadth_divergence",)
# P2c 扩展（§P2c 预登记锁定见 docs/research/V3_P2_cross_section.md）：加行业估值分位
# industry_pe_pct_exp，主族 7×2=14 格 → 8×2=16 格 BH；旧 7 因子顺序与 seed 不变。
# market_pe_pct_exp（申万 A 指 pe 分位）为市场对照列，不进主族 BH。
P2C_FACTOR = "industry_pe_pct_exp"
MARKET_PE_FACTOR = "market_pe_pct_exp"
FACTOR_ORDER_V3 = FACTOR_ORDER + (P2C_FACTOR,)
PE_PUB_LAG = 1                # swsresearch T+1 早晨发布口径（bargaindate 08:00+08:00 实测）


# ---------------------------------------------------------------- 加载层
def industry_files(data_dir: Path) -> list[Path]:
    """data/sw_industries/ 下全部行业指数 csv，按代码排序。"""
    return sorted((Path(data_dir) / "sw_industries").glob("*.csv"))


def load_industry_closes(data_dir: Path) -> pd.DataFrame:
    """行业指数收盘宽表：index=日期(Timestamp)，columns=801 代码。"""
    frames = {}
    for p in industry_files(data_dir):
        df = pd.read_csv(p, encoding="utf-8")
        if df.shape[1] < 2:
            continue
        ser = pd.to_numeric(df[df.columns[1]], errors="coerce")
        ser.index = pd.to_datetime(df[df.columns[0]], errors="coerce")
        ser = ser[~ser.index.isna()]
        ser = ser[~ser.index.duplicated(keep="last")].sort_index()
        frames[p.stem] = ser.rename(p.stem)
    out = pd.concat(frames.values(), axis=1)
    out.columns.name = "industry"
    return out


def load_hs300(data_dir: Path) -> pd.Series:
    """hs300 收盘：universe 同源逻辑（注册表优先、mood_data.json 回退）。"""
    from workbench.research.universe import load_benchmark
    s = load_benchmark("hs300", data_dir=Path(data_dir))
    if s.empty:
        raise RuntimeError("hs300 基准缺失（universe.load_benchmark 两源皆空）")
    return s


def load_hist(data_dir: Path) -> dict:
    p = Path(data_dir) / "sw_industry_hist.json"
    return json.loads(p.read_text(encoding="utf-8"))


def strip_exchange(code: str) -> str:
    """sh600000.csv / sz000001.csv / bj430047.csv → 6 位代码。"""
    c = code.strip()
    return c[2:] if len(c) == 8 and c[:2].lower() in ("sh", "sz", "bj") else c


def load_stock_frame(data_dir: Path, sub: str, column: str):
    """逐股缓存宽表：index=日期(Timestamp)，columns=6 位代码，values=column。

    返回 (宽表, 读取失败文件数)。坏文件跳过并计数（覆盖率披露用）。
    """
    d = Path(data_dir) / sub
    series = {}
    missing = 0
    for p in sorted(d.glob("*.csv")):
        code = strip_exchange(p.stem)
        try:
            df = pd.read_csv(p, encoding="utf-8",
                             usecols=lambda c: c in ("date", column))
        except Exception:  # noqa: BLE001
            missing += 1
            continue
        if column not in df.columns or df.empty:
            missing += 1
            continue
        ser = pd.to_numeric(df[column], errors="coerce")
        ser.index = pd.to_datetime(df["date"], errors="coerce")
        ser = ser[~ser.index.isna()]
        ser = ser[~ser.index.duplicated(keep="last")].sort_index()
        series[code] = ser.rename(code)
    out = pd.concat(series.values(), axis=1) if series else pd.DataFrame()
    out.columns.name = "code"
    return out, missing


# ---------------------------------------------------------------- 点时归属
def build_attribution(hist_obj: dict, calendar: pd.DatetimeIndex,
                       codes: list[str], industries: list[str]) -> np.ndarray:
    """int16 矩阵 (n_days × len(codes))：列序=codes，值=industries 下标，-1=归属缺失。

    语义 = build_sector_hist.IndustryAt.at：每股 records 按 start_date 升序，
    np.searchsorted(side='right')−1 取 ≤t 最后一条；行业码不在 industries 清单
    或记录为 null → -1。零前视：只用 start_date≤t 的记录。
    """
    ind_index = {c: i for i, c in enumerate(industries)}
    cal_str = np.array([d.strftime("%Y-%m-%d") for d in calendar])
    mat = np.full((len(calendar), len(codes)), -1, dtype=np.int16)
    col_of = {c: j for j, c in enumerate(codes)}
    for code, recs in hist_obj["hist"].items():
        j = col_of.get(code)
        if j is None or not recs:
            continue
        dates = np.array([r[0] for r in recs])
        pos = np.searchsorted(dates, cal_str, side="right") - 1
        has = pos >= 0
        vals = np.full(len(calendar), -1, dtype=np.int16)
        if has.any():
            vals[has] = [ind_index.get(recs[p][1], -1) if recs[p][1] else -1
                         for p in pos[has]]
        mat[:, j] = vals
    return mat


def attribution_coverage(mat: np.ndarray, industries: list[str]) -> dict:
    """归属覆盖率统计：逐日缺失比例、全窗平均缺失率。"""
    miss_day = (mat < 0).mean(axis=1)              # 逐日缺失股票比例
    return {
        "mean_missing_ratio": float(miss_day.mean()),
        "max_missing_ratio": float(miss_day.max()),
        "n_days_full_coverage": int((miss_day == 0).sum()),
        "n_days": int(len(miss_day)),
    }


# ---------------------------------------------------------------- 因子原始值
def raw_factors(ind_close: pd.DataFrame, breadth: pd.DataFrame,
                 crowding: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """六因子原始值宽表（index=主日历，columns=行业码）。"""
    return {
        "mom60": ind_close / ind_close.shift(60) - 1.0,
        "mom250": ind_close / ind_close.shift(250) - 1.0,
        "dist_high250": ind_close / ind_close.rolling(250).max() - 1.0,
        "rv20": (ind_close / ind_close.shift(1) - 1.0).rolling(20).std(),
        "breadth_ma200": breadth,
        "crowding_share": crowding,
    }


def expanding_pct(raw: pd.DataFrame) -> pd.DataFrame:
    """逐行业 expanding(min_periods=250).rank(pct=True)：PIT，窗口只含 ≤t。"""
    return raw.expanding(min_periods=EXPANDING_MIN_PERIODS).rank(pct=True)


def compute_breadth(adj_close: pd.DataFrame, ind_mat: np.ndarray,
                     calendar: pd.DatetimeIndex, industries: list[str],
                     min_constituents: int = MIN_CONSTITUENTS_BREADTH,
                     above_v: np.ndarray | None = None):
    """逐日点时归属行业成分中 close>自身 rolling200 MA 的占比（bincount 向量化）。

    adj_close 列序必须与 ind_mat 列序一致。返回 (breadth 宽表, 统计 dict)。
    above_v 给定时复用预计算矩阵（P2b 市场口径共享，不重算逐股 rolling200）。
    """
    if above_v is None:
        above_v = breadth_above_matrix(adj_close)    # NaN=无 MA 或无收盘
    n_ind = len(industries)
    breadth = pd.DataFrame(np.nan, index=calendar, columns=industries)
    cnt_below = 0
    cnt_ind_days = 0
    min_seen = None
    for di in range(len(calendar)):
        row = above_v[di]
        day_ind = ind_mat[di]
        ok = np.isfinite(row) & (day_ind >= 0)
        if not ok.any():
            continue
        counts = np.bincount(day_ind[ok], minlength=n_ind)
        sums = np.bincount(day_ind[ok], weights=row[ok], minlength=n_ind)
        with np.errstate(invalid="ignore", divide="ignore"):
            means = np.where(counts > 0, sums / np.maximum(counts, 1), np.nan)
        valid = counts >= min_constituents
        cnt_ind_days += int(valid.sum())
        cnt_below += int((counts > 0).sum() - valid.sum())
        if valid.any():
            mn = int(counts[valid].min())
            min_seen = mn if min_seen is None else min(min_seen, mn)
        breadth.iloc[di, valid] = means[valid]
    stats = {
        "ind_days_below_min": cnt_below,
        "ind_days_valid": cnt_ind_days,
        "min_valid_constituents_seen": min_seen,
    }
    return breadth, stats


def breadth_above_matrix(adj_close: pd.DataFrame) -> np.ndarray:
    """adj_close → (n_days × n_codes) float 矩阵：1=close>MA200，0=close≤MA200，NaN=无 MA 或无收盘。

    P2b 纪律：行业口径（compute_breadth）与市场口径（compute_market_breadth）共享同一份，只算一次。
    """
    ma200 = adj_close.rolling(200).mean()
    above = (adj_close > ma200).where(ma200.notna() & adj_close.notna())
    return above.to_numpy(dtype=float)


def compute_market_breadth(above_v: np.ndarray,
                            calendar: pd.DatetimeIndex):
    """市场口径 breadth：逐日全 A 成分（adj 宇宙全部股票）中 close>自身 MA200 的等权占比。

    不做行业归属过滤（市场口径=全 A 等权，§P2b 预登记）；above_v 行内有限值（1.0/0.0）
    的均值，当日全 NaN → NaN。返回 (Series index=calendar, stats dict)。
    """
    ok = np.isfinite(above_v)
    cnt = ok.sum(axis=1)
    sums = np.where(ok, above_v, 0.0).sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        mkt = np.where(cnt > 0, sums / np.maximum(cnt, 1), np.nan)
    s = pd.Series(mkt, index=calendar, name="mkt_breadth")
    valid = cnt > 0
    stats = {
        "n_days_valid": int(valid.sum()),
        "n_days": len(calendar),
        "mean_n_stocks_valid": float(cnt[valid].mean()) if valid.any() else None,
    }
    return s, stats


def divergence_raw(ind_breadth_pct: pd.DataFrame,
                    mkt_breadth_pct: pd.Series) -> pd.DataFrame:
    """breadth_divergence 原始值 = 行业 breadth_ma200 expanding 分位 − 市场 breadth_ma200 expanding 分位。

    市场分位为单一序列 expanding(250).rank(pct=True)（PIT 同口径），逐日广播相减；
    任一侧 NaN → 差值 NaN（自然传播，不填补）。
    """
    return ind_breadth_pct.sub(mkt_breadth_pct, axis=0)


def compute_crowding(amount: pd.DataFrame, ind_mat: np.ndarray,
                      calendar: pd.DatetimeIndex, industries: list[str]):
    """逐日行业成交额份额 = 行业合计 / 全市场合计（有限且>0 的 amount）。

    amount 列序与 ind_mat 列序一致。归属缺失股票进分母不进分子（预登记口径）。
    """
    am_v = amount.to_numpy(dtype=float)
    n_ind = len(industries)
    share = pd.DataFrame(np.nan, index=calendar, columns=industries)
    missing_days = 0
    for di in range(len(calendar)):
        row = am_v[di]
        fin = np.isfinite(row) & (row > 0)
        total = float(row[fin].sum()) if fin.any() else np.nan
        if not np.isfinite(total) or total <= 0:
            missing_days += 1
            continue
        day_ind = ind_mat[di]
        ok = fin & (day_ind >= 0)
        counts = np.bincount(day_ind[ok], minlength=n_ind)
        sums = np.bincount(day_ind[ok], weights=row[ok], minlength=n_ind)
        with np.errstate(invalid="ignore", divide="ignore"):
            share.iloc[di, counts > 0] = sums[counts > 0] / total
    stats = {"market_amount_missing_days": missing_days,
             "n_days": len(calendar)}
    return share, stats


# ---------------------------------------------------------------- 收益与 IC
def forward_relative(ind_close: pd.DataFrame, hs: pd.Series, h: int) -> pd.DataFrame:
    """rel_fwd(i,t,h) = 行业未来 h 日收益 − hs300 未来 h 日收益（同主日历对齐）。"""
    ind_fwd = ind_close.shift(-h) / ind_close - 1.0
    hs_fwd = hs.shift(-h) / hs - 1.0
    return ind_fwd.sub(hs_fwd, axis=0)


def daily_ic(pct: pd.DataFrame, rel: pd.DataFrame,
             min_n: int = MIN_DAILY_INDUSTRIES) -> pd.Series:
    """逐日横截面 Spearman（有效行业对 ≥min_n 才计算，否则 NaN）。"""
    rel_r = rel.reindex(pct.index)
    out = {}
    cols = pct.columns
    for d in pct.index:
        x = pct.loc[d].to_numpy(dtype=float)
        y = rel_r.loc[d].to_numpy(dtype=float) if d in rel_r.index \
            else np.full(len(cols), np.nan)
        out[d] = spearman(x, y, min_n=min_n)
    return pd.Series(out, name="ic")


def cell_bootstrap(ic: pd.Series, factor: str, h: int,
                   dates: pd.DatetimeIndex | None = None,
                   tag: str = "mean") -> dict:
    """块 bootstrap（block=20,n_boot=1200）：observed/CI95/se/p；dates 给定时取子窗。"""
    s = ic if dates is None else ic.reindex(dates)
    v = s.to_numpy(dtype=float)
    seed = random_seed("V3_P2", tag, factor, h)
    # block_boot 契约：statistic(x, y) -> float（第二参为配对数组，np.mean 直传会误作 axis）。
    res = block_boot(v, v, statistic=lambda a, _y: float(np.mean(a)),
                     block=BOOT_BLOCK, n_boot=BOOT_N, seed=seed)
    res["seed"] = seed
    return res


def state_diff_boot(ic_state: pd.Series, ic_rest: pd.Series, factor: str, h: int,
                     block: int = BOOT_BLOCK, n_boot: int = BOOT_N) -> dict:
    """状态日 vs 非状态日 均值差块 bootstrap（两子集各自按块重采样，双侧 null=0）。"""
    a = np.asarray(ic_state, float)
    b = np.asarray(ic_rest, float)
    a = a[np.isfinite(a)]
    b = b[np.isfinite(b)]

    def blocks_of(v):
        n = len(v)
        if n < max(2 * block, 20):
            return None
        starts = np.arange(0, n - block + 1, block)
        return v, starts

    ba, bb = blocks_of(a), blocks_of(b)
    obs = float(a.mean() - b.mean()) if ba and bb else np.nan
    floor = 1.0 / (n_boot + 1)
    if ba is None or bb is None:
        return {"n_state": len(a), "n_rest": len(b), "observed": obs,
                "lo": None, "hi": None, "p": 1.0, "p_floor": floor}
    va, sa = ba
    vb, sb = bb
    seed = random_seed("V3_P2", "state", factor, h)
    rng = np.random.default_rng(seed)
    vals = np.empty(n_boot)
    for k in range(n_boot):
        ia = np.concatenate([np.arange(sa[j], sa[j] + block)
                             for j in rng.integers(0, len(sa), len(sa))])
        ib = np.concatenate([np.arange(sb[j], sb[j] + block)
                             for j in rng.integers(0, len(sb), len(sb))])
        vals[k] = va[ia].mean() - vb[ib].mean()
    vals = vals[np.isfinite(vals)]
    if len(vals) < 100:
        return {"n_state": len(a), "n_rest": len(b), "observed": obs,
                "lo": None, "hi": None, "p": 1.0, "p_floor": floor}
    lo, hi = np.percentile(vals, [2.5, 97.5])
    p = 2.0 * min(float((vals <= 0).mean()), float((vals >= 0).mean()))
    return {"n_state": len(a), "n_rest": len(b), "observed": obs,
            "lo": float(lo), "hi": float(hi),
            "p": min(1.0, max(0.0, p)), "p_floor": floor, "seed": seed}


def strict_split(calendar: pd.DatetimeIndex) -> tuple[pd.DatetimeIndex, pd.DatetimeIndex]:
    """训练窗（≤TRAIN_END）与 holdout（≥HOLDOUT_START）日期集；断言无重叠。"""
    train = calendar[calendar <= pd.Timestamp(TRAIN_END)]
    holdout = calendar[calendar >= pd.Timestamp(HOLDOUT_START)]
    assert len(train) and len(holdout), "严格切分一侧为空"
    assert train.max() < holdout.min(), f"切分重叠：{train.max()} vs {holdout.min()}"
    return train, holdout


# ---------------------------------------------------------------- P2c 行业估值分位
def load_industry_pe_wide(data_dir: Path) -> pd.DataFrame:
    """申万官方行业估值宽表：index=日期(Timestamp)，columns=801 代码，values=pe。

    源缓存 data/mood_industry_pe_sw_<code>.csv（date,pe 两列，T+1 早晨发布口径）。
    与 load_industry_closes 的 sw_industries 行业集精确同码（2026-12-16 实测 31=31）。
    """
    d = Path(data_dir)
    frames = {}
    for p in sorted(d.glob("mood_industry_pe_sw_*.csv")):
        code = p.stem.rsplit("_", 1)[-1]
        df = pd.read_csv(p, encoding="utf-8")
        if "date" not in df.columns or "pe" not in df.columns:
            continue
        ser = pd.to_numeric(df["pe"], errors="coerce")
        ser.index = pd.to_datetime(df["date"], errors="coerce")
        ser = ser[~ser.index.isna()]
        ser = ser[~ser.index.duplicated(keep="last")].sort_index()
        frames[code] = ser.rename(code)
    out = pd.concat(frames.values(), axis=1)
    out.columns.name = "industry"
    return out


def load_market_pe_a(data_dir: Path) -> pd.Series:
    """申万 A 指（801003）日频 pe 单序列：data/mood_market_pe_sw_a.csv（date,pe）。"""
    p = Path(data_dir) / "mood_market_pe_sw_a.csv"
    if not p.exists():
        return pd.Series(dtype=float)
    df = pd.read_csv(p, encoding="utf-8")
    if "date" not in df.columns or "pe" not in df.columns:
        return pd.Series(dtype=float)
    s = pd.to_numeric(df["pe"], errors="coerce")
    s.index = pd.to_datetime(df["date"], errors="coerce")
    s = s[~s.index.isna()]
    return s[~s.index.duplicated(keep="last")].sort_index()


def pe_factor_pct(pe_wide: pd.DataFrame, window: pd.DatetimeIndex,
                  lag: int = PE_PUB_LAG) -> pd.DataFrame:
    """industry_pe_pct_exp：行业 PE 窗内 expanding(250) 分位 + 发布对齐 shift(lag)。

    PIT 双保险：① expanding 窗口只含 ≤t 观测（与 P2 六因子同口径，min_periods=250）；
    ② lag=1（T+1 早晨发布实测口径）→ t 日因子值 = t−1 交易日 PE 分位，即 t 日早晨
    已发布的信息；若源改为当日傍晚发布，shift(1) 仅保守一天，无前视风险。
    """
    pe_w = pe_wide.reindex(window)
    pct = pe_w.expanding(min_periods=EXPANDING_MIN_PERIODS).rank(pct=True)
    if lag > 0:
        pct = pct.shift(lag)
    return pct


def market_pe_factor_pct(market_pe: pd.Series, window: pd.DatetimeIndex,
                         lag: int = PE_PUB_LAG) -> pd.Series:
    """market_pe_pct_exp：市场级 PE expanding(250) 分位 + 发布对齐 shift(lag)。"""
    s = market_pe.reindex(window)
    pct = s.expanding(min_periods=EXPANDING_MIN_PERIODS).rank(pct=True)
    if lag > 0:
        pct = pct.shift(lag)
    return pct
