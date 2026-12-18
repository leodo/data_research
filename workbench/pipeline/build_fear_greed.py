# -*- coding: utf-8 -*-
"""
恐贪指数构建引擎（多指数版）
============================
7 个指数各自独立计算恐贪指数：
  allmarket  全市场      : 行情=上证综指(代理全市场) ; 隐波=50/300/500ETF QVIX 等权合成
  hs300      沪深300     : 行情=sh000300             ; 隐波=300ETF QVIX
  zz500      中证500     : 行情=sh000905             ; 隐波=500ETF QVIX(专属)+IC升贴水
  zz1000     中证1000    : 行情=sh000852             ; 隐波=专属1000股指QVIX(至2026-03)+500ETF QVIX校准衔接
  zz2000     中证2000    : 行情=512220中证2000ETF(代理); 隐波=100ETF QVIX(代理)
  cyb        创业板指    : 行情=sz399006             ; 隐波=创业板QVIX
  kcb        科创50      : 行情=sh000688             ; 隐波=科创板QVIX

每个指数通用因子：
  volatility 隐含波动率(QVIX)         : 权重30%，反向(高隐波=恐惧)
  bias       150日乖离率(价格/MA150-1): 权重30%，正向(深跌=恐惧)
  bx         股债回报差(指数20日收益-国债20日收益): 正向
  premium    股指期货年化升贴水10日均 : 仅沪深300(IF)/中证1000(IM)有，正向
  wz         两市成交量偏离20日均线    : 正向，市场共用
  strength   成分股创250日新高占比     : 正向

权重：隐波45% + 150日乖离45%（核心恐慌指标合计90%），其余因子平分剩余10%。
     取90%是因为实测要让"隐波极值+价格新低"行情正确反映为历史极低，核心权重须>85%。
沪深300 同时保留官方 API 快照(hs300_official)作为对照，页面默认展示复刻版并标注。

打分：因子原始值在全历史 expanding 窗口内的分位(0-100)，方向统一"高分=贪婪"。
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import numpy as np
import pandas as pd
import akshare as ak

from workbench.config import (START_FEAR_GREED as START, FG_WINDOW as WIN,
                    STRENGTH_MAX_LAG_DAYS, QVIX_1000_CUT)
from workbench.core import (BASE, DATA, TODAY_TAG, atomic_write_text, log, pct_score,
                            retry, stamp_manifest, throttle, write_json_js)

END = TODAY_TAG  # 动态：抓取当日为止的最新可得数据

STATES = [
    (0, 10, "极度恐惧", "#00b070"),
    (10, 30, "恐惧", "#5fb87a"),
    (30, 70, "中立", "#f4c430"),
    (70, 90, "贪婪", "#f97316"),
    (90, 100.0001, "极度贪婪", "#ef4444"),
]


def state_of(v: float):
    for lo, hi, name, color in STATES:
        if lo <= v < hi:
            return name, color
    return "中立", "#f4c430"


# ---------------------------------------------------------------- 指数配置
INDEX_CFG = {
    "allmarket": {
        "name": "全市场", "code": "上证综指(代理)", "spot": "sh000001", "spot_type": "index",
        "qvix": "market", "fut": None, "cons": None,
        "note": "全市场无单一隐波，隐波由50/300/500ETF期权波指等权合成；行情以上证综指代理全市场。",
    },
    "hs300": {
        "name": "沪深300", "code": "000300", "spot": "sh000300", "spot_type": "index",
        "qvix": "300etf", "fut": "IF0", "cons": "000300",
        "note": "隐波取300ETF期权波指；升贴水取IF股指期货。",
    },
    "zz500": {
        "name": "中证500", "code": "000905", "spot": "sh000905", "spot_type": "index",
        "qvix": "500etf", "fut": "IC0", "cons": "000905",
        "note": "隐波取500ETF期权波指（与中证500成分高度重合，为专属代理）；升贴水取IC股指期货。",
    },
    "zz1000": {
        "name": "中证1000", "code": "000852", "spot": "sh000852", "spot_type": "index",
        "qvix": "1000hybrid", "fut": "IM0", "cons": "000852",
        "note": "隐波优先用中证1000股指期权波指（专属，数据至2026-03），停更后以500ETF期权波指按重叠期比例校准衔接；A股无中证1000ETF期权，故无ETF波指。升贴水取IM股指期货。",
    },
    "zz2000": {
        "name": "中证2000", "code": "932000", "spot": "sh512220", "spot_type": "etf",
        "qvix": "100etf", "fut": None, "cons": "932000",
        "note": "中证2000股指行情接口不稳定，价格以512220中证2000ETF收盘价代理，并对份额折算/拆分跳变做检测与历史价格回溯缩放（2026-11-06 曾发生约 68% 折算跳变）；无专属隐波，以100ETF期权波指代理；无对应股指期货。",
    },
    "cyb": {
        "name": "创业板指", "code": "399006", "spot": "sz399006", "spot_type": "index",
        "qvix": "cyb", "fut": None, "cons": "399006",
        "note": "隐波取创业板ETF期权波指(已做异常值清洗)；创业板无对应股指期货。",
    },
    "kcb": {
        "name": "科创50", "code": "000688", "spot": "sh000688", "spot_type": "index",
        "qvix": "kcb", "fut": None, "cons": "000688",
        "note": "隐波取科创50ETF期权波指(已做异常值清洗)；科创50无对应股指期货。",
    },
}

# 因子方向：True=原始值越高越贪婪；False=越高越恐惧
FACTOR_DIRECTION = {
    "volatility": False,  # 隐波越高=恐惧
    "bias": True,         # 乖离率越高=贪婪(深度负乖离=恐惧)
    "bx": True,
    "premium": True,
    "wz": True,
    "strength": True,
}
FACTOR_NAME = {
    "volatility": "隐含波动率：期权波指(QVIX)",
    "bias": "中期趋势乖离：价格相对150日均线",
    "bx": "避险天堂：股债回报差",
    "premium": "升贴水率：股指期货升贴水",
    "wz": "两市成交量偏离20日均线",
    "strength": "股价强度：创新高个股数量占比",
}
FACTOR_UNIT = {k: "%" for k in FACTOR_NAME}


# ---------------------------------------------------------------- 数据获取
def fetch_index(code: str) -> pd.DataFrame:
    throttle(0.35)  # 2026-12-18 节流补全：fetch_turnover 连发与主流程循环均经此函数
    df = ak.index_zh_daily_sina(symbol=code)
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    return df.set_index("date").sort_index()


# 新浪 ETF 日线只有未复权价（无 adj_close）。份额折算/拆分会在单日造成价格断崖，
# 150 日乖离、20 日收益等相对指标会被整段污染，必须先把断崖前的价格回溯缩放到同一尺度。
ETF_SPLIT_JUMP = 0.30


def _align_split(df: pd.DataFrame) -> pd.Series:
    """检测份额折算/拆分跳变，把跳变日之前的价格按折算比例统一缩放。

    折算比例用「跳变日开盘 / 前一日收盘」估计，这样能保留跳变日当天的真实涨跌；
    缩放只作用于历史价格，序列在跳变处连续。相对指标（乖离率、N 日收益、波动率）
    对整体乘常数不敏感，因此不需要知道精确的折算份额，也不会改变历史分位口径。
    """
    orig = df["close"].astype(float).reset_index(drop=True)
    opn = (df["open"].astype(float).reset_index(drop=True)
           if "open" in df.columns else orig)
    ret = orig / orig.shift(1) - 1
    scales = np.ones(len(orig))
    hits = []
    for i in np.flatnonzero((ret.abs() > ETF_SPLIT_JUMP).to_numpy()):
        if i == 0 or not np.isfinite(orig.iloc[i - 1]) or orig.iloc[i - 1] <= 0:
            continue
        ratio = float(opn.iloc[i] / orig.iloc[i - 1])
        if not np.isfinite(ratio) or not (0 < ratio < 2):
            continue
        scales[:i] *= ratio
        hits.append((str(df["date"].iloc[i]), round(ratio, 4)))
    if hits:
        label = str(df["symbol"].iloc[0]) if "symbol" in df.columns else "ETF"
        print(f"  [复权] {label} 检测到份额折算/拆分跳变 {hits}，已回溯缩放跳变前价格", flush=True)
    out = orig * scales
    out.index = df["date"].values
    out.name = "close"
    return out


def fetch_etf(code: str) -> pd.DataFrame:
    df = ak.fund_etf_hist_sina(symbol=code)
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    df = df.sort_values("date").reset_index(drop=True)
    # 优先用现成的复权列；新浪没有 adj_close，则自己做跳变对齐
    if "adj_close" in df.columns:
        s = df["adj_close"].astype(float)
        s.index = df["date"].values
    else:
        df["symbol"] = code
        s = _align_split(df)
    out = pd.DataFrame(index=s.index)
    out["close"] = s.values
    return out.sort_index()


def fetch_zz2000_index() -> pd.Series:
    """中证2000 指数（932000）收盘；用于 RV20 代理。

    512220 ETF 的 Sina 不复权序列在 2026-11-06 有约 +68% 的份额折算跳变，
    直接算 RV 会得到 397% 的荒谬值；中证2000 指数本身可由东财日线接口取到，
    优先用它，并把结果缓存到 data/zz2000_index_cache.csv。

    2026-11-30 修复：缓存 TTL 20 小时；过期后重抓全历史并与旧缓存合并，
    不再“文件存在就永远返回”。源失败时优先沿用旧缓存，而不是回落到 ETF。
    """
    from workbench.core import force_refresh

    cache = os.path.join(DATA, "zz2000_index_cache.csv")
    old = None
    if os.path.exists(cache):
        try:
            old = pd.read_csv(cache, index_col=0, parse_dates=True).iloc[:, 0].dropna()
            old.index = pd.to_datetime(old.index).strftime("%Y-%m-%d")
            old.name = "close"
            old = old.sort_index()
            age_h = (time.time() - os.path.getmtime(cache)) / 3600
            if not force_refresh() and age_h < 20:
                return old
        except Exception:
            old = None
    try:
        throttle(0.35)
        d = ak.index_zh_hist_em(symbol="932000", period="daily",
                                start_date="20220101", end_date=END)
        d["日期"] = pd.to_datetime(d["日期"]).dt.strftime("%Y-%m-%d")
        s = pd.to_numeric(d.set_index("日期")["收盘"], errors="coerce").dropna().sort_index()
        s.name = "close"
        if old is not None and len(old):
            s = pd.concat([old, s])
            s = s[~s.index.duplicated(keep="last")].sort_index()
            s.name = "close"
        try:
            # 2026-12-18 agent-1 P2：原子写 + 出处盖章（原裸 to_csv 绕过盖章链）。
            atomic_write_text(cache, s.to_csv())
            stamp_manifest("zz2000_index_cache", source="东财 index_zh_hist_em 932000",
                            collector="workbench.pipeline.build_fear_greed.fetch_zz2000_index")
        except Exception:
            pass
        return s
    except Exception as e:
        if old is not None and len(old):
            print(f"  [警告] 中证2000指数获取失败（{type(e).__name__}: {str(e)[:60]}），使用过期缓存", flush=True)
            return old
        print(f"  [警告] 中证2000指数获取失败（{type(e).__name__}: {str(e)[:60]}），回落 512220 ETF", flush=True)
        return fetch_etf("sh512220")["close"]


def fetch_futures(symbol: str) -> pd.Series:
    throttle(0.35)
    df = ak.futures_main_sina(symbol=symbol, start_date=START, end_date=END)
    df["日期"] = pd.to_datetime(df["日期"]).dt.strftime("%Y-%m-%d")
    s = df.set_index("日期")["收盘价"]
    s.name = "fut"
    return s


def fetch_bond() -> pd.Series:
    throttle(0.35)
    df = ak.bond_treasury_index_cbond()
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    s = df.set_index("date")["value"]
    s.name = "bond"
    return s


def fetch_turnover() -> pd.Series:
    sh = fetch_index("sh000001")["volume"]
    sz = fetch_index("sz399001")["volume"]
    s = (sh + sz).dropna()
    s.name = "turnover"
    return s


def clean_qvix(s: pd.Series) -> pd.Series:
    """3日中值滤波：去除期权流动性差时出现的孤立异常值(如创业板18.2夹在36/56之间)"""
    med = s.rolling(3, center=True, min_periods=1).median()
    return s.where((s / med - 1).abs() < 0.35, med)


# ---------------- QVIX 抓取：重试 + 多级降级 ----------------
# 2026-11-22 实测 optbbs 全站 502（1/2/0.optbbs.com 与 www 均不可用），
# akshare 的 4 个 QVIX 接口共用同一份 k.csv，单点故障会让整条恐贪链中断。
# 因此按「重试 → 本地缓存 → mood_qvix.csv → 上一版 index_data.json 的隐波序列」
# 逐级降级，并在卡片 source_note 与 JSON 里写明降级来源，不静默造数。
QVIX_KIND_TO_INDEX = {
    "market": "allmarket", "300etf": "hs300", "500etf": "zz500",
    "1000hybrid": "zz1000", "100etf": "zz2000", "cyb": "cyb", "kcb": "kcb",
}
QVIX_FALLBACK = {}   # kind -> (来源说明, 数据截止日)
QVIX_LIVE = True     # main() 里用 5 秒探测；源不可达时直接走缓存/RV，避免每 kind 3 次重试
IV_SOURCE = {}       # kind -> "own"/"qvix"/"rv"
OWN_KIND = {"market": "allmarket", "300etf": "hs300", "500etf": "zz500",
            "1000hybrid": "zz1000", "cyb": None, "100etf": None, "kcb": "kcb"}


def load_own_iv():
    """读 data/own_iv.json，返回 target -> Series（只含有效日期）。"""
    p = os.path.join(DATA, "own_iv.json")
    if not os.path.exists(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return {}
    out = {}
    for target, rows in (d.get("series") or {}).items():
        s = pd.Series({r["date"]: r["iv"] for r in rows if r.get("iv") is not None})
        if len(s):
            s.index = pd.to_datetime(s.index).strftime("%Y-%m-%d")
            s.name = "qvix"
            out[target] = s.sort_index()
    return out


_QVIX_PROBE = {"at": 0.0, "ok": False}
_QVIX_PROBE_TTL = 300.0


def qvix_source_ok(timeout=5) -> bool:
    """快速探测 optbbs k.csv；同一进程 5 分钟内复用结果，避免 verify/repair 重复打。"""
    now = time.monotonic()
    if _QVIX_PROBE["at"] and now - _QVIX_PROBE["at"] < _QVIX_PROBE_TTL:
        return _QVIX_PROBE["ok"]
    url = "http://1.optbbs.com/d/csv/d/k.csv"
    ok = False
    try:
        throttle()
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ok = getattr(r, "status", 200) == 200
    except Exception:
        ok = False
    _QVIX_PROBE.update(at=now, ok=ok)
    return ok


def _qvix_cache_path(kind: str) -> str:
    return os.path.join(DATA, f"fear_greed_qvix_{kind}.csv")


def _write_qvix_cache(kind: str, s: pd.Series):
    # 缓存只增不减：源站若只回部分窗口，保留历史段；同日以新值覆盖（上游回填修正）。
    try:
        new = s.copy()
        new.index = pd.to_datetime(new.index).strftime("%Y-%m-%d")
        old = _read_qvix_cache(kind)
        if old is not None and len(old):
            old.index = old.index.strftime("%Y-%m-%d")
            merged = pd.concat([old[~old.index.isin(new.index)], new])
        else:
            merged = new
        atomic_write_text(_qvix_cache_path(kind), merged.sort_index().to_csv())
    except Exception as e:  # noqa: BLE001
        print(f"  [警告] QVIX 缓存写入失败（{kind}）：{type(e).__name__}", flush=True)


def _read_qvix_cache(kind: str):
    p = _qvix_cache_path(kind)
    if not os.path.exists(p):
        return None
    try:
        s = pd.read_csv(p, index_col=0, parse_dates=True).iloc[:, 0].dropna()
        s.index = pd.to_datetime(s.index)
        s.name = "qvix"
        return s.sort_index()
    except Exception as e:  # noqa: BLE001
        raise RuntimeError(f"QVIX 缓存不可读: {p}") from e


def _qvix_from_mood(kind: str):
    """mood_qvix.csv 由 build_confirm.py --qvix-full 生成，含 50/300/500ETF 三个序列。"""
    p = os.path.join(DATA, "mood_qvix.csv")
    if not os.path.exists(p):
        return None
    try:
        d = pd.read_csv(p, index_col=0, parse_dates=True)
    except Exception:
        return None
    if kind == "market":
        cols = [c for c in ("qvix_50etf", "qvix_300etf", "qvix_500etf") if c in d.columns]
        if len(cols) != 3:
            return None
        sub = d[cols].dropna()
        if sub.empty:
            return None
        s = sub.mean(axis=1)
    else:
        col = {"300etf": "qvix_300etf", "500etf": "qvix_500etf"}.get(kind)
        if not col or col not in d.columns:
            return None
        s = d[col].dropna()
    if s.empty:
        return None
    s.index = pd.to_datetime(s.index)
    s.name = "qvix"
    return s.sort_index()


def _qvix_from_prev_index(kind: str):
    """上一版 index_data.json 里每个指数的 volatility 因子保存了逐日隐波序列。"""
    key = QVIX_KIND_TO_INDEX.get(kind)
    p = os.path.join(DATA, "index_data.json")
    if not key or not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        for fac in (d.get("indices", {}).get(key, {}) or {}).get("factors", []) or []:
            if fac.get("key") != "volatility":
                continue
            # 2026-11-29：上一版可能已经写入 RV20 代理（name 含“已实现波动率”），
            # 它不是 QVIX，不能再被当作“上一版隐波”读回来，否则会把 RV 标成 QVIX。
            if "已实现波动率" in str(fac.get("name", "")) or "RV20" in str(fac.get("name", "")):
                return None
            rows = fac.get("series") or []
            s = pd.Series({r["date"]: r["value"] for r in rows if r.get("value") is not None})
            if s.empty:
                return None
            s.index = pd.to_datetime(s.index)
            s = s.sort_index()
            s.name = "qvix"
            return s
    except Exception:
        return None
    return None


def _qvix_live(n: str) -> pd.Series:
    """取单一 QVIX 序列并做中值滤波清洗；3 次重试应对源站偶发 502。"""
    if not QVIX_LIVE:
        raise RuntimeError("QVIX 源快速探测不可达")
    def pull():
        d = getattr(ak, "index_option_" + n + "_qvix")()
        d["date"] = pd.to_datetime(d["date"]).dt.strftime("%Y-%m-%d")
        d = d[d["close"].fillna(0) > 0].drop_duplicates("date", keep="last")
        return clean_qvix(d.set_index("date")["close"].sort_index())
    return retry(pull, attempts=3, base=1.2, factor=1.0, max_sleep=1.2,
                 on_retry=lambda i, e: log(f"    [QVIX] {n} 第{i+1}次失败 {type(e).__name__}"))


def fetch_qvix_1000hybrid() -> pd.Series:
    """中证1000混合隐波。

    专属中证1000股指期权波指(index_option_1000index_qvix) 2022-07~2026-03 有真实数据，
    但数据源 2026-03-13 后停更（之后全是重复死值），且 2025-12 起稀疏失真。
    因此：专属真实段用至 2025-12-31；此后用 500ETF QVIX 按重叠期回归系数校准衔接，
    使量纲与专属序列一致，同时保留 2026 年隐波飙升的信息。
    """
    own = _qvix_live("1000index")   # 专属中证1000股指期权波指
    proxy = _qvix_live("500etf")    # 500ETF 期权波指代理
    # 用 2022-07-22 起的重叠期拟合 own = a * proxy + b
    idx = own.index.intersection(proxy.index)
    idx = idx[idx >= "2022-07-22"]
    a, b = np.polyfit(proxy.loc[idx].values.astype(float), own.loc[idx].values.astype(float), 1)
    print(f"  1000hybrid 校准: own={a:.4f}*500etf+{b:.3f} (n={len(idx)}, R²={np.corrcoef(proxy.loc[idx], own.loc[idx])[0,1]**2:.3f})", flush=True)
    CUT = QVIX_1000_CUT
    own_part = own[own.index <= CUT]
    proxy_part = (proxy * a + b)
    proxy_part = proxy_part[proxy_part.index > CUT]
    s = pd.concat([own_part, proxy_part]).sort_index()
    s.name = "qvix"
    return s


def _fetch_qvix_live(kind: str) -> pd.Series:
    """按配置实时获取隐波。kind=market 用50/300/500ETF等权合成；1000hybrid 为专属+校准拼接。"""
    if kind == "1000hybrid":
        return fetch_qvix_1000hybrid()
    if kind == "market":
        q50, q300, q500 = _qvix_live("50etf"), _qvix_live("300etf"), _qvix_live("500etf")
        idx = q300.index.intersection(q500.index).intersection(q50.index)
        s = (q50.loc[idx] + q300.loc[idx] + q500.loc[idx]) / 3
        s.name = "qvix"
        return s
    s = _qvix_live(kind)
    s.name = "qvix"
    return s


def _norm_qvix(s: pd.Series) -> pd.Series:
    """统一成 YYYY-MM-DD 字符串索引：实时接口与本地 CSV/JSON 降级源索引类型不同，
    不统一会让 df.join 静默落空，最终 dropna 后得到空结果。"""
    s = s.copy()
    s.index = pd.to_datetime(s.index).strftime("%Y-%m-%d")
    return s


def fetch_qvix(kind: str) -> pd.Series:
    """先实时抓取并写缓存；源站不可用时按本地缓存 → mood_qvix.csv → 上一版指数数据逐级降级。"""
    try:
        s = _norm_qvix(_fetch_qvix_live(kind))
        _write_qvix_cache(kind, s)
        return s
    except Exception as e:  # noqa: BLE001
        print(f"  [警告] 隐波源不可用（{kind}）：{type(e).__name__} {str(e)[:80]}", flush=True)
        # 多个降级源可能截止日不同：取截止日最新的那个，而不是固定顺序取第一个
        candidates = []
        for label, loader in (("本地缓存", _read_qvix_cache),
                              ("mood_qvix.csv", _qvix_from_mood),
                              ("上一版 index_data.json", _qvix_from_prev_index)):
            try:
                s = loader(kind)
            except Exception as le:  # noqa: BLE001
                print(f"  [警告] 降级源 {label} 不可用：{type(le).__name__} {str(le)[:60]}",
                      flush=True)
                continue
            if s is not None and len(s):
                s = _norm_qvix(s)
                candidates.append((str(s.index.max()), label, s))
        if candidates:
            candidates.sort(key=lambda x: x[0], reverse=True)
            as_of, label, s = candidates[0]
            QVIX_FALLBACK[kind] = (label, as_of)
            _write_qvix_cache(kind, s)   # 把降级序列固化，避免旧数据文件被覆盖后彻底丢失
            print(f"  [降级] 使用{label}，隐波截至 {as_of}", flush=True)
            return s
        raise RuntimeError(f"隐波 {kind} 无可用数据（源不可用且无本地缓存）") from e


def fetch_constituents(index_code: str) -> list[str]:
    if index_code == "399006":  # 创业板指用深证接口
        throttle(0.35)
        df = ak.index_stock_cons(symbol=index_code)
        codes = []
        for c in df["品种代码"].astype(str).str.zfill(6).tolist():
            prefix = "sh" if c.startswith(("5", "6", "9")) else "sz"
            codes.append(prefix + c)
        return sorted(set(codes))
    throttle(0.35)
    df = ak.index_stock_cons_csindex(symbol=index_code)
    codes = []
    for c in df["成分券代码"].astype(str).tolist():
        c = c.zfill(6)
        prefix = "sh" if c.startswith(("5", "6", "9")) else "sz"
        codes.append(prefix + c)
    return sorted(set(codes))


def fetch_one_stock(args):
    code, start = args

    def pull():
        throttle()
        df = ak.stock_zh_a_hist_sina(symbol=code)
        df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
        df = df[df["date"] >= start]
        if df.empty:
            return code, None
        hi = df["high"].astype(float)
        roll_max = hi.shift(1).rolling(250, min_periods=120).max()
        newhigh = (hi >= roll_max) & roll_max.notna()
        out = pd.DataFrame({"code": code, "date": df["date"].astype(str), "nh": newhigh.astype(int)})
        return code, out

    try:
        return retry(pull, attempts=3, base=0.5, factor=1.0, sleep=time.sleep)
    except Exception:
        return code, None


def _fetch_strength_full(index_code: str, cache_path: str):
    """全量抓取成分股历史行情并计算创新高标记，返回明细表。"""
    codes = fetch_constituents(index_code)
    print(f"  成分股 {len(codes)} 只，开始并发抓取历史行情 ...", flush=True)
    frames, done = [], 0
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=10) as ex:
        futs = {ex.submit(fetch_one_stock, (c, "2021-01-01")): c for c in codes}
        for fu in as_completed(futs):
            try:
                _, out = fu.result()
                if out is not None:
                    frames.append(out)
            except Exception:
                pass
            done += 1
            if done % 300 == 0:
                print(f"    {done}/{len(codes)} ({time.time()-t0:.0f}s)", flush=True)
    if not frames:
        # 抓取失败时降级：用中证1000缓存(全市场近似)或返回空
        fallback = os.path.join(DATA, "zz1000_newhigh_cache.csv")
        if os.path.exists(fallback) and fallback != cache_path:
            print(f"  {index_code} 成分股抓取失败，降级使用全市场近似缓存", flush=True)
            return pd.read_csv(fallback)
        raise RuntimeError("成分股历史抓取全部失败")
    df = pd.concat(frames, ignore_index=True)
    # 2026-12-18 agent-1 P2：原子写 + 出处盖章（原裸 to_csv 绕过盖章链）。
    atomic_write_text(cache_path, df.to_csv(index=False))
    stamp_manifest(f"strength_{index_code}_cache", source="东财/新浪成分股逐股日线",
                    collector="workbench.pipeline.build_fear_greed")
    print(f"  成分股缓存完成：{len(df)} 行，成功 {df['code'].nunique()} 只 ({time.time()-t0:.0f}s)", flush=True)
    return df


def strength_lag_days(cache_last, target_date):
    """缓存末日与主数据末日之间相差多少个交易日。"""
    from workbench.core import trade_dates
    lo, hi = pd.Timestamp(cache_last), pd.Timestamp(target_date)
    try:
        cal = [pd.Timestamp(x) for x in trade_dates("20240101", hi.strftime("%Y%m%d"))]
        return sum(1 for x in cal if lo < x <= hi)
    except Exception:
        return (hi - lo).days


def fetch_strength(index_code: str, cache_path: str, target_date=None) -> pd.Series:
    """成分股创新高占比。

    nh 依赖 250 日滚动窗口，且成分股列表会变动、部分个股近段数据不足，
    实测「只抓近段再拼接」会与全量口径产生偏差，故不做增量，保持全量重抓
    以保证 100% 口径一致。为控制成本（全量约13分钟），仅在缓存落后超过
    STRENGTH_MAX_LAG_DAYS 个交易日时才刷新，并限制同一自然日最多一次。
    该指标为慢变量、权重低，允许最多滞后 3 个交易日。
    """
    stamp_path = cache_path.replace(".csv", "_stamp.txt")
    cache_df = None
    cache_last = None
    if os.path.exists(cache_path):
        try:
            cache_df = pd.read_csv(cache_path)
            if len(cache_df):
                cache_last = pd.to_datetime(cache_df["date"]).max()
        except Exception:
            cache_df = None

    need_refresh = cache_df is None
    if cache_df is not None and target_date is not None and cache_last is not None:
        tgt = pd.Timestamp(target_date)
        if cache_last < tgt:
            lag = strength_lag_days(cache_last, tgt)
            if lag <= STRENGTH_MAX_LAG_DAYS:
                print(f"  成分股缓存末日 {cache_last.date()}，落后{lag}个交易日（≤{STRENGTH_MAX_LAG_DAYS}，容忍）", flush=True)
            else:
                try:
                    with open(stamp_path, encoding="utf-8") as f:
                        stamped = f.read().strip()
                except Exception:
                    stamped = ""
                if stamped == TODAY_TAG:
                    print(f"  成分股缓存落后{lag}个交易日，但今日已全量刷新过，暂沿用", flush=True)
                else:
                    print(f"  成分股缓存落后{lag}个交易日，触发全量刷新", flush=True)
                    need_refresh = True

    if need_refresh:
        try:
            df = _fetch_strength_full(index_code, cache_path)
        except Exception as e:
            if cache_df is not None and len(cache_df):
                print(f"  全量刷新失败({str(e)[:50]})，降级沿用旧缓存", flush=True)
                df = cache_df
            else:
                raise
        try:
            with open(stamp_path, "w", encoding="utf-8") as f:
                f.write(TODAY_TAG)
        except Exception:
            pass
    else:
        df = cache_df

    g = df.groupby("date")["nh"].agg(["sum", "count"])
    g = g[g["count"] >= 30]
    s = g["sum"] / g["count"] * 100
    s.name = "strength"
    return s


# ---------------------------------------------------------------- 打分
# pct_score 已迁至 core（口径一致：min_periods=60，滚动窗口 win=250）


def analysis_text(key: str, v: float, pct: float) -> str:
    window = "极低" if pct < 15 else ("偏低" if pct < 35 else ("偏高" if pct > 70 else "中性"))
    mapping = {
        "volatility": f"期权隐含波动率目前为 {v:.2f}%，情绪分 {pct:.1f}（高分=平静、低分=恐慌）。隐波飙升代表恐慌加剧。",
        "bias": f"价格相对150日均线乖离率为 {v:.2f}%，情绪分 {pct:.1f}（{window}）。深度负乖离代表杀跌惨烈。",
        "bx": f"指数20日收益 − 国债净价20日收益 = {v:.2f}%，情绪分 {pct:.1f}（{window}）。差值越低越避险。",
        "premium": f"股指期货年化升贴水(10日均)为 {v:.2f}%，情绪分 {pct:.1f}（{window}）。深度贴水代表谨慎看空。",
        "wz": f"两市成交量偏离20日均线 {v:.2f}%，情绪分 {pct:.1f}（{window}）。交投萎缩说明情绪低迷。",
        "strength": f"成分股创250日新高占比 {v:.2f}%，情绪分 {pct:.1f}（{window}）。占比越低越弱势。",
    }
    return mapping.get(key, "")


# ---------------------------------------------------------------- 通用构建
def build_index(key: str, cfg: dict, shared: dict) -> dict:
    print(f"\n--- 构建 {cfg['name']} ({key}) ---", flush=True)
    spot = shared["spot"][cfg["spot"]] if cfg["spot"] in shared["spot"] else fetch_etf(cfg["spot"])["close"]
    df = pd.DataFrame({"spot": spot}).sort_index()
    df = df.join(shared["bond"], how="left").join(shared["turnover"], how="left")

    # 隐波
    qv = shared["qvix"][cfg["qvix"]]
    df = df.join(qv, how="left")
    # 源中断后的旧隐波只在其数据末日之前填充；末日之后保持缺失，
    # 由下面的动态权重归一化处理，不把几天前的极值伪装成"今天的隐波"。
    qv_last = df["qvix"].dropna().index.max() if df["qvix"].notna().any() else None
    df["qvix"] = df["qvix"].ffill()
    if qv_last is not None:
        df.loc[df.index > qv_last, "qvix"] = np.nan

    # 升贴水(仅部分指数)
    if cfg["fut"]:
        fut = fetch_futures(cfg["fut"]) if cfg["fut"] not in shared["fut"] else shared["fut"][cfg["fut"]]
        df = df.join(fut, how="left")

    # 股价强度：有成分股配置则抓取，失败则降级为共享的全市场近似；无配置直接用共享近似
    cache = os.path.join(DATA, f"strength_{key}_cache.csv")
    if cfg["cons"]:
        try:
            strength = fetch_strength(cfg["cons"], cache, target_date=df.index.max())
        except Exception as e:
            print(f"  {cfg['name']} 成分股强度抓取失败({str(e)[:60]})，降级用全市场近似", flush=True)
            strength = shared["strength"]
    else:
        strength = shared["strength"]
    if strength is not None:
        df = df.join(strength, how="left")
    else:
        df["strength"] = np.nan

    df = df[df.index >= "2022-07-22"]
    raw = pd.DataFrame(index=df.index)
    raw["volatility"] = df["qvix"]
    raw["bias"] = (df["spot"] / df["spot"].rolling(150).mean() - 1) * 100
    r20s = df["spot"] / df["spot"].shift(20) - 1
    r20b = df["bond"] / df["bond"].shift(20) - 1
    raw["bx"] = (r20s - r20b) * 100
    if cfg["fut"]:
        basis = (df["fut"] / df["spot"] - 1) * (365 / 30) * 100
        raw["premium"] = basis.rolling(10, min_periods=5).mean()
    raw["wz"] = (df["turnover"] / df["turnover"].rolling(20).mean() - 1) * 100
    raw["strength"] = df["strength"]

    # 权重：隐波45% + 150日乖离45% 为核心(合计90%)，其余因子平分剩余10%。
    # 依据：隐波与深跌乖离是恐慌的直接度量；实测要让"隐波极值+价格新低"的行情
    # 正确压过"多因子全面踩踏"的历史低点，核心权重须>85%，故取90%。
    W = {"volatility": 0.45, "bias": 0.45}
    rest = [k for k in ["bx", "premium", "wz", "strength"] if k in raw.columns]
    for k in rest:
        W[k] = round(0.10 / len(rest), 4)

    fb = QVIX_FALLBACK.get(cfg["qvix"])
    rv_mode = bool(fb and str(fb[0]).startswith("RV"))
    own_mode = IV_SOURCE.get(cfg["qvix"]) == "own"
    factors, score_cols = [], []
    for k in list(W.keys()):
        if k not in raw.columns:
            continue
        sc_all, sc_year = pct_score(raw[k], direction=FACTOR_DIRECTION[k])
        # 这里保留未加权分位；权重只在下面汇总时统一乘一次，
        # 否则会出现 W² 的重复加权，把综合分整体压低一个量级。
        score_cols.append(sc_all)
        series = []
        for dt, val in raw[k].dropna().items():
            if dt in sc_all.index:
                series.append({
                    "date": dt,
                    "value": round(float(val), 4),
                    "pct_year": round(float(sc_year.loc[dt]), 2) if dt in sc_year.index else None,
                    "pct_all": round(float(sc_all.loc[dt]), 2),
                })
        if series:
            last = series[-1]
            if own_mode and k == "volatility":
                nm = "自建IV：30日期权波动率"
            elif rv_mode and k == "volatility":
                nm = "已实现波动率：RV20（QVIX代理）"
            else:
                nm = FACTOR_NAME[k]
            ana = analysis_text(k, last["value"], last["pct_all"])
            if own_mode and k == "volatility":
                ana = ana.replace("期权隐含波动率目前为", "自建30日期权隐含波动率目前为")
            elif rv_mode and k == "volatility":
                ana = ana.replace("期权隐含波动率目前为", "20日已实现波动率目前为")
            factors.append({
                "key": k, "name": nm, "unit": FACTOR_UNIT[k],
                "weight": round(W[k] * 100, 1),
                "analysis": ana,
                "series": series,
            })

    # 逐日按当日可用因子重新归一化权重：某个慢变量（如成分股强度）缓存落后时，
    # 不再把整行 dropna 掉导致综合分停留在旧日期；权重不足的日期按剩余权重折算。
    # 各因子起点不同（隐波/强度缓存更短），concat 的 union 索引不保证有序；
    # 不排序会让 final.index[-1] 指向最早被追加的旧日期，把"最新值"错读成 2022 年。
    scores = pd.concat(score_cols, axis=1).sort_index()
    wvec = pd.Series({k: W[k] for k in scores.columns})
    eff_w = scores.notna().mul(wvec, axis=1)
    den = eff_w.sum(axis=1).replace(0, np.nan)
    final = (scores.fillna(0) * wvec).sum(axis=1) / den
    final = final.dropna().sort_index()
    if final.empty:
        raise RuntimeError("没有任何日期具备可用因子")
    last_row = eff_w.loc[final.index[-1]]
    used = [k for k, wt in last_row.items() if wt > 0]
    missing = [k for k in scores.columns if k not in used]
    print(f"  {cfg['name']}: {final.index.min()} ~ {final.index.max()}, {len(final)} 日, "
          f"最新 {final.iloc[-1]:.2f}, 当日有效权重 {den.loc[final.index[-1]]:.3f}, "
          f"缺失因子 {','.join(missing) or '无'}", flush=True)

    history = [{"date": d, "value": round(float(v), 2)} for d, v in final.items()]
    last = history[-1]
    state, color = state_of(last["value"])
    fb = QVIX_FALLBACK.get(cfg["qvix"])
    if own_mode:
        fb_note = (" 本次隐波为自建IV（CFFEX/SSE 官方期权日线；近月/次近月 ATM±5%、"
                   "虚值 5 档、方差插值 30 天，r=2%、q=0）。")
    elif fb and str(fb[0]).startswith("RV"):
        fb_note = (f" 本次隐波源不可用，隐波改用 {fb[0]}（截至 {fb[1]}）；"
                   f"RV20 与 QVIX 口径不同，不可与历史 QVIX 直接比较，历史分位按 RV 自身序列计算。")
    elif fb:
        fb_note = (f" 本次隐波源不可用，隐波沿用 {fb[0]}（截至 {fb[1]}）；该日之后的隐波按缺失处理，"
                   f"综合分由其余可用因子按剩余权重归一化得出。")
    else:
        fb_note = ""
    eff_w = float(den.loc[final.index[-1]])
    degraded = eff_w < 0.80
    cov_note = (f" 本次有效权重仅 {eff_w:.1%}，属降级分数，不宜与其他指数直接比较。"
                if degraded else "")
    return {
        "value": last["value"], "date": last["date"], "desc": state, "color": color,
        "has_data": True, "source": "transparent-reimplementation",
        "iv_source": "own" if own_mode else ("rv" if rv_mode else "qvix"),
        "degraded": degraded,
        "source_note": f"{cfg['name']}恐贪指数为透明复刻实现(非官方数值)：以隐波45%+150日乖离45%为核心(合计90%)，其余因子分摊10%，以便敏锐捕捉隐波飙升与价格深跌。{cfg['note']} 数据源 akshare。缺失因子按当日剩余权重归一化，不向前填充过期极值。{fb_note}{cov_note}",
        "latest_coverage": {
            "used": used, "missing": missing,
            "effective_weight": round(eff_w, 4),
        },
        "history": history, "factors": factors,
    }


def rv20_proxy(kind: str, spot: dict):
    """QVIX 完全无缓存时的兜底：20 日已实现波动率（年化 %）。

    注意：RV 与期权隐含波动率不是同一口径，只用于「源长期不可用但指数仍想更新」的
    显式降级；build_index 会在因子名与 source_note 标注为 RV20 代理。
    """
    code = {"market": "sh000001", "300etf": "sh000300", "500etf": "sh000905",
            "1000hybrid": "sh000852", "100etf": "sh932000",
            "cyb": "sz399006", "kcb": "sh000688"}.get(kind)
    if not code:
        return None
    s = None
    if kind == "100etf":
        s = fetch_zz2000_index()
    if s is None:
        s = spot.get(code)
    if s is None:
        try:
            s = fetch_etf(code)["close"]
        except Exception:
            return None
    s = pd.to_numeric(s, errors="coerce").dropna()
    if len(s) < 25:
        return None
    # 指数单日涨幅上限约 10%；把个别数据跳变/份额折算裁掉，避免 RV 被单点炸飞
    ret = np.log(s.astype(float)).diff().clip(-0.10, 0.10)
    rv = ret.rolling(20, min_periods=20).std(ddof=0) * np.sqrt(244) * 100
    rv = rv.dropna()
    if rv.empty:
        return None
    rv.name = "qvix"
    return rv


def main():
    global QVIX_LIVE
    if "--force" in sys.argv:
        from workbench import core as _core
        _core.FORCE_REFRESH = True
    QVIX_FALLBACK.clear()
    IV_SOURCE.clear()
    print("=" * 64)
    print("恐贪指数：7 指数独立计算（全市场/沪深300/中证500/中证1000/中证2000/创业板/科创50）")
    print("=" * 64)

    t0 = time.time()
    QVIX_LIVE = qvix_source_ok()
    print(f"[隐波源] optbbs {'可用' if QVIX_LIVE else '不可达，直接走缓存/RV20 降级'}", flush=True)
    print("[1/4] 抓取公共数据（指数行情、隐波、国债、成交额）...", flush=True)
    spot = {}
    for key, cfg in INDEX_CFG.items():
        if cfg["spot_type"] == "index" and cfg["spot"] not in spot:
            spot[cfg["spot"]] = fetch_index(cfg["spot"])["close"]
    qvix, qvix_missing = {}, {}
    own = load_own_iv()
    for kind in sorted(set(c["qvix"] for c in INDEX_CFG.values())):
        target = OWN_KIND.get(kind)
        s = own.get(target)
        if s is not None and len(s) >= 100:
            last = pd.to_datetime(s.index.max())
            if (pd.Timestamp(datetime.strptime(END, "%Y%m%d")) - last).days <= 7:
                qvix[kind] = s
                IV_SOURCE[kind] = "own"
                print(f"  [自建IV] {kind} 使用 {target}（{len(s)} 天，截至 {s.index.max()}）", flush=True)
                continue
        try:
            qvix[kind] = fetch_qvix(kind)
            IV_SOURCE[kind] = "qvix"
        except Exception as e:  # noqa: BLE001
            qvix_missing[kind] = str(e)[:120]
            print(f"  [跳过] 隐波 {kind} 无可用数据：{e}", flush=True)
    # 完全没有 QVIX 历史的指数（如 cyb/kcb/1000/2000）用 RV20 兜底，保证指数仍能更新
    for kind in sorted(qvix_missing):
        s = rv20_proxy(kind, spot)
        if s is None or s.empty:
            continue
        s = _norm_qvix(s)
        qvix[kind] = s
        QVIX_FALLBACK[kind] = ("RV20代理（非真实隐波）", str(s.index.max()))
        IV_SOURCE[kind] = "rv"
        qvix_missing.pop(kind, None)
        print(f"  [降级] 隐波 {kind} 改用 RV20 代理，截至 {s.index.max()}", flush=True)
    if not qvix:
        # 隐波是核心因子(45%)，一条都没有时绝不写入半成品；保留上一版 index_data.json
        print("[跳过] 所有隐波序列均不可用，保留上一版 index_data.json，本次不重建恐贪指数。", flush=True)
        return
    bond = fetch_bond()
    turnover = fetch_turnover()
    # 全市场近似 strength（用于全市场指数/抓取失败时的降级）
    fb_path = os.path.join(DATA, "zz1000_newhigh_cache.csv")
    strength_fallback = None
    if os.path.exists(fb_path):
        _df = pd.read_csv(fb_path)
        _g = _df.groupby("date")["nh"].agg(["sum", "count"])
        _g = _g[_g["count"] >= 30]
        strength_fallback = (_g["sum"] / _g["count"] * 100)
        strength_fallback.name = "strength"
    shared = {"spot": spot, "qvix": qvix, "bond": bond, "turnover": turnover, "fut": {}, "strength": strength_fallback}
    print(f"  公共数据就绪 ({time.time()-t0:.0f}s)", flush=True)

    print("[2/4] 抓取股指期货(IF/IC/IM)...", flush=True)
    for f in ["IF0", "IC0", "IM0"]:
        shared["fut"][f] = fetch_futures(f)

    print("[3/4] 逐指数计算 ...", flush=True)
    indices = {}
    for key, cfg in INDEX_CFG.items():
        if cfg["qvix"] not in qvix:
            print(f"  [跳过] {cfg['name']}：隐波 {cfg['qvix']} 暂缺", flush=True)
            continue
        try:
            indices[key] = build_index(key, cfg, shared)
        except Exception as e:
            print(f"  [ERROR] {key} 构建失败: {type(e).__name__} {str(e)[:100]}", flush=True)

    if not indices:
        print("[跳过] 没有任何指数构建成功，保留上一版 index_data.json。", flush=True)
        return

    unavailable = [{"key": k, "name": c["name"], "qvix": c["qvix"],
                    "reason": qvix_missing.get(c["qvix"], "构建失败")}
                   for k, c in INDEX_CFG.items() if k not in indices]

    out = {
        "schema_version": 1,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "indices": indices,
        "meta": {k: {"name": c["name"], "code": c["code"], "note": c["note"]} for k, c in INDEX_CFG.items()},
        # 隐波降级记录：页面 source_note 同步写明，便于事后核对哪几天用的是旧隐波
        "qvix_fallback": {k: {"source": v[0], "as_of": v[1]} for k, v in QVIX_FALLBACK.items()},
        # 本次未能重算的指数（隐波源故障 / 构建失败），页面会提示，不静默消失
        "unavailable": unavailable,
    }
    path = os.path.join(DATA, "index_data.json")
    write_json_js("index_data", out, "FG_DATA")

    print(f"[4/4] 已输出 {path} ({os.path.getsize(path)/1024:.0f} KB), 总耗时 {time.time()-t0:.0f}s", flush=True)
    print("=" * 64)
    for k, v in indices.items():
        print(f"  {INDEX_CFG[k]['name']:8s}: {v['value']:6.2f}  {v['desc']:6s}  ({len(v['history'])} 日)", flush=True)


if __name__ == "__main__":
    main()
