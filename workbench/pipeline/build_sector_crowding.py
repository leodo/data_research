# -*- coding: utf-8 -*-
"""
板块韭菜浓度（散户行为代理，纯派生层）
========================================
定位：日频、申万一级行业的「交易拥挤/追涨」代理分，0–100，越高越像散户扎堆追涨。
      **不是真实散户持股比例**（账户级数据不可得），页面必须明示这是行为代理。

数据共享约定（用户 2026-12-09 明确要求）：
  - 逐股行情只读 `workbench.stockcache`（统一缓存 stock_daily 四列），
    不自己抓、不写任何 mood_*.csv、不碰共享目录；
  - 行业归属只读 `build_sector_hist.ensure()` 的 sw_industry_hist.json（点时
    分类历史，消除前视偏差）；当前成分快照 sw_industry_cons 仅用于行业名称；
  - 所有输入都是共享 asset，本脚本是纯消费者；重采由各自生产者负责。

口径（三因子，全部在当日合格股票池内做横截面百分位，越高越"韭菜"）：
  1. chase20  = 20 交易日收益（追涨）
  2. amt_spike= 20 日均成交额 / 120 日均成交额（资金突然涌入）
  3. amt_rank = 个股当日成交额在**所属行业内**的百分位（板块内资金扎堆）
 个股分 = 三者百分位等权平均；行业分 = 行业内个股分的均值（再映射 0–100）。

2026-12-18 P0 增维（纯派生，零网络，口径主体不变）：
  - amt_share  = 行业当日成交额 / 31 行业合计（绝对量级维度；横截面分位
    每天必有高分行业，占比回答"钱到底堆在哪"）；
  - amt_pct / self_pct = 成交额占比、浓度分各自的**自身两年滚动分位**
    （纵向比：相对自己近 OWN_WIN=484 个交易日的位置，参照大波浪板块拥挤度
    预警的口径惯例；样本不足 OWN_MIN=250 日记 NaN）；
  - d5         = 浓度分 5 日变化（加速过热还是高位回落）；
  - 涨停/连板  = 按板块阈值判涨停（科创/创业 20%、北交所 30%、主板 10%；
    ST 5% 无法从代码识别，按 10% 近似会漏部分 ST 涨停，保守处理），
    板块涨停家数 limit_up + 当日最高连板 max_streak（散户追涨最经典信号）；
  - up_share   = 板块上涨股占比（华泰"缩圈"信号：板块涨但上涨占比回落）；
  - disp       = 板块内个股浓度分标准差（龙头带动还是全面扎堆）；
  - f_chase/f_spike/f_amt = 三因子的板块均值（0–100），回答"谁在驱动浓度"。
  涨停/连板基于不复权 close，除权跳空污染与 chase20 同源（约 0.47% 观测）。

局限：不复权价（除权跳空会污染 chase20，抽样 0.47% 观测，看板可接受、
      回测需复权）；无资金流/龙虎榜（拿不到历史）。行业归属已升级为点时
      （按交易日查申万历史分类），但退市股未纳入，回测仍有幸存者偏差。
      因此本指标仅用于描述当下盘面，不作预测信号。

输出：data/sector_crowding.json + .js（window.SECTOR_CROWDING，首屏 summary），
      data/sector_crowding_full.json + .js（完整逐日数据，供页面 ?full=1 回退），
      均经 core.write_json_js。首屏只带抽样序列（最近 250 个交易日逐日 + 更早等距抽点），
      不改变任何数值/口径；完整产物保留以支持回退。
"""
from __future__ import annotations

import json
import sys
import time
from collections import defaultdict
from typing import Any

import numpy as np
import pandas as pd

from workbench.core import DATA, log, write_json_js
from workbench import stockcache
from workbench import duckdb_cache
from workbench.pipeline import build_sector_cons, build_sector_hist

MIN_OBS = 60  # 实际生效门槛≈120日：:173 panel.dropna("p_spike") 长窗滚动剔除 60-119 日历史个股（agent-3 审查披露）          # 个股至少 60 个交易日才纳入
WIN_SHORT = 20
WIN_LONG = 120
OWN_WIN = 484         # 自身滚动分位窗口（约两年交易日，参照大波浪口径）
OWN_MIN = 250         # 自身分位最少样本数，不足记 NaN

OUT_NAME = "sector_crowding"
FULL_NAME = "sector_crowding_full"   # 完整逐日产物（?full=1 回退）
VAR = "SECTOR_CROWDING"

# 首屏 summary（W6 Phase C）：默认页面只加载抽样后的行业序列，控制首屏 JS 载荷。
# 抽点规则：最近 SUMMARY_TAIL_DAILY 个交易日逐日保留（覆盖页面 60/120/250 日窗口），
# 更早历史等距抽点；只改采样密度，不改任何数值/口径/最新横截面。
SUMMARY_SERIES_LIMIT = 600
SUMMARY_TAIL_DAILY = 250


def _stock_factors(code: str, preloaded=None) -> pd.DataFrame | None:
    """读统一缓存算单只股票的三因子原始值；只读，不写。"""
    df = (preloaded.get(code) if preloaded is not None
          else stockcache.read(code))
    if df is None:
        return None
    if len(df) < MIN_OBS:
        return None
    c = pd.to_numeric(df["close"], errors="coerce")
    a = pd.to_numeric(df["amount"], errors="coerce")
    d = pd.to_datetime(df["date"])
    out = pd.DataFrame({"date": d})
    out["chase20"] = c / c.shift(WIN_SHORT) - 1
    out["amt_spike"] = (a.rolling(WIN_SHORT).mean() /
                        a.rolling(WIN_LONG).mean().replace(0, np.nan))
    out["amt"] = a
    out["ret"] = c / c.shift(1) - 1
    thr = _limit_thr(code[-6:])
    out["limit_up"] = (out["ret"] >= thr - 0.005).astype(float)
    return out.dropna(subset=["date"]).set_index("date")


def _limit_thr(code6: str) -> float:
    """板块涨停阈值：科创/创业 20%、北交所 30%、主板 10%。

    ST 的 5% 无法从代码识别，按主板 10% 近似（漏报部分 ST 涨停，保守）。
    """
    p3 = code6[:3]
    if p3 in ("688", "689", "300", "301"):
        return 0.20
    if code6[:2] in ("43", "83", "87", "88") or p3 == "920":
        return 0.30
    return 0.10


def _own_pct(a: np.ndarray) -> np.ndarray:
    """自身滚动分位：t 日值在自身近 OWN_WIN 日窗口中的位置（0–100）。

    纵向比（相对自己），与横截面分位互补；样本不足 OWN_MIN 记 NaN。
    """
    n = len(a)
    out = np.full(n, np.nan)
    starts = np.maximum(np.arange(n) - OWN_WIN + 1, 0)
    for t in range(n):
        v = a[t]
        w = a[starts[t]:t + 1]
        w_ok = w[~np.isnan(w)]
        if np.isnan(v) or len(w_ok) < OWN_MIN:
            continue
        out[t] = float((w_ok <= v).mean()) * 100.0
    return out


def _pct(s: pd.Series) -> pd.Series:
    """横截面百分位 0–1；并列取平均秩。"""
    return s.rank(pct=True, na_option="keep")


def build(*, start: str | None = None, max_days: int | None = None) -> dict[str, Any]:
    """从共享层派生板块浓度序列。纯函数式消费，不写共享数据。"""
    t0 = time.time()
    cons = build_sector_cons.ensure()
    ind_names = {i["code"]: i["name"] for i in cons["industries"]}
    # 点时行业历史：每只股票在每个交易日按当日申万一级归属，消除"用当前
    # 成分回算历史"的前视偏差。历史资产由 sector 步统一维护，此处只读。
    hist = build_sector_hist.ensure(cons)
    q = build_sector_hist.IndustryAt(hist)

    # stockcache 文件名带市场前缀（sh600000/bj920000），历史键是纯 6 位。
    codes = [c for c in stockcache.codes() if c[-6:] in hist["hist"]]
    code_to_key = {c: c[-6:] for c in codes}

    # 逐股因子（列：date, code, industry, chase20, amt_spike, amt）
    frames = []
    preloaded = duckdb_cache.load_all()
    if preloaded is not None:
        log(f"[sector] DuckDB 快路径：{len(preloaded)} 只")
    for code in codes:
        f = _stock_factors(code, preloaded)
        if f is None or f.empty:
            continue
        if start:
            f = f[f.index >= pd.Timestamp(start)]
        if f.empty:
            continue
        f = f.reset_index()
        f["code"] = code
        # 时点查询：把每个交易日的日期映射为当日行业码；None（旧口径/未分类）
        # 记为 NaN，后续 dropna 剔除，绝不用未来成分回填。
        f["industry"] = [q.at(code_to_key[code], str(d.date()))
                         for d in f["date"]]
        frames.append(f)
    if not frames:
        raise ValueError("无有效个股因子")
    panel = pd.concat(frames, ignore_index=True)
    log(f"[sector] 个股因子 {len(panel)} 行 / {panel['code'].nunique()} 只，耗时 {time.time()-t0:.0f}s")

    # 横截面百分位：追涨、额比在全市场；成交额分位在行业内。
    # 用 transform 保留原有 date/industry 列，避免 groupby.apply 丢列。
    panel["p_chase"] = panel.groupby("date")["chase20"].transform(_pct)
    panel["p_spike"] = panel.groupby("date")["amt_spike"].transform(_pct)
    panel["p_amt"] = panel.groupby(["date", "industry"])["amt"].transform(_pct)
    panel = panel.dropna(subset=["p_chase", "p_spike", "p_amt", "industry"])
    panel["score"] = (panel[["p_chase", "p_spike", "p_amt"]]
                      .mean(axis=1) * 100)
    # 连板天数：每只股票内部连续涨停计数（涨停流复位）。
    panel["streak"] = panel.groupby("code")["limit_up"].transform(
        lambda s: s.cumsum() - s.cumsum().where(~s.astype(bool)).ffill().fillna(0))

    # 行业日频聚合：行业内个股分均值 + 覆盖只数 + P0 增维（占比/连板/宽度/离散度/因子分解）。
    daily = panel.groupby(["date", "industry"]).agg(
        score=("score", "mean"), n=("score", "size"),
        amt=("amt", "sum"), up=("ret", lambda s: float((s > 0).mean())),
        disp=("score", "std"), limit_up=("limit_up", "sum"),
        max_streak=("streak", "max"),
        f_chase=("p_chase", "mean"), f_spike=("p_spike", "mean"),
        f_amt=("p_amt", "mean")).reset_index()
    # 行业分再映射为全行业横截面百分位（0–100），便于跨行业比较。
    daily["pct"] = daily.groupby("date")["score"].rank(pct=True) * 100
    # 成交额占比：行业成交额 / 当日行业合计（绝对量级维度）。
    daily["amt_share"] = (daily["amt"] /
                          daily.groupby("date")["amt"].transform("sum")) * 100
    # 分母口径：过滤后成分池（约全市场 98.4%，5512/5584 只），非真全市场成交额；
    # 与页面注「行业当日成交额/31行业合计」内部自洽，相对全市场口径高估约 1.7%。
    # 自身滚动分位与 5 日变化用全历史宽表算，序列循环内按日期对齐。
    score_w = daily.pivot(index="date", columns="industry", values="score")
    share_w = daily.pivot(index="date", columns="industry", values="amt_share")

    # 输出结构：按行业组织的时间序列 + 最新横截面。
    dates = sorted(daily["date"].unique())
    if max_days:
        dates = dates[-max_days:]
    series: dict[str, dict[str, list]] = {}
    for ind, sub in daily[daily["date"].isin(dates)].groupby("industry"):
        sub = sub.sort_values("date")
        name = ind_names.get(ind, ind)
        # 自身滚动分位与 5 日变化在全历史上算，再按截断后的日期对齐。
        sp_full = _own_pct(score_w[ind].to_numpy(dtype=float))
        ap_full = _own_pct(share_w[ind].to_numpy(dtype=float))
        d5_full = (score_w[ind] - score_w[ind].shift(5)).to_numpy()
        pos = {d: i for i, d in enumerate(score_w.index)}
        idx = [pos[d] for d in sub["date"]]
        series[ind] = {
            "name": name,
            "date": [str(d.date()) for d in sub["date"]],
            "score": [round(float(v), 2) for v in sub["score"]],
            "pct": [round(float(v), 2) for v in sub["pct"]],
            "n": [int(v) for v in sub["n"]],
            "amt_share": [round(float(v), 2) for v in sub["amt_share"]],
            "amt_pct": [None if np.isnan(ap_full[i]) else round(float(ap_full[i]), 1)
                        for i in idx],
            "self_pct": [None if np.isnan(sp_full[i]) else round(float(sp_full[i]), 1)
                         for i in idx],
            "d5": [round(float(v), 1) if not np.isnan(v) else None for v in d5_full[idx]],
            "limit_up": [int(v) for v in sub["limit_up"]],
            "max_streak": [int(v) for v in sub["max_streak"]],
            "up_share": [round(float(v) * 100, 1) for v in sub["up"]],
            "disp": [round(float(v) if not np.isnan(v) else 0.0, 1)
                     for v in sub["disp"]],
            "f_chase": [round(float(v) * 100) for v in sub["f_chase"]],
            "f_spike": [round(float(v) * 100) for v in sub["f_spike"]],
            "f_amt": [round(float(v) * 100) for v in sub["f_amt"]],
        }
    latest_date = str(dates[-1].date()) if dates else ""
    latest = []
    for ind, obj in series.items():
        if obj["date"] and obj["date"][-1] == latest_date:
            latest.append({"code": ind, "name": obj["name"],
                           "score": obj["score"][-1], "pct": obj["pct"][-1],
                           "n": obj["n"][-1],
                           "amt_share": obj["amt_share"][-1],
                           "amt_pct": obj["amt_pct"][-1],
                           "self_pct": obj["self_pct"][-1],
                           "d5": obj["d5"][-1],
                           "limit_up": obj["limit_up"][-1],
                           "max_streak": obj["max_streak"][-1],
                           "up_share": obj["up_share"][-1],
                           "disp": obj["disp"][-1],
                           "f_chase": obj["f_chase"][-1],
                           "f_spike": obj["f_spike"][-1],
                           "f_amt": obj["f_amt"][-1]})
    latest.sort(key=lambda x: x["score"], reverse=True)

    return {
        "meta": {
            "as_of": latest_date,
            "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "n_industries": len(series),
            "n_stocks": int(panel["code"].nunique()),
            "n_days": len(dates),
            "start": str(dates[0].date()) if dates else "",
            "source": "workbench.stockcache + sw_industry_hist（点时行业，纯派生零网络）",
            "point_in_time": True,
            "own_pct_window": OWN_WIN,
            "own_pct_min_obs": OWN_MIN,
            "limit_rule": ("涨停阈值：科创/创业 20%、北交所 30%、主板 10%；"
                           "ST 5% 无法从代码识别按 10% 近似（漏报部分 ST 涨停）；"
                           "基于不复权收盘价，除权跳空会小幅污染"),
            "disclaimer": ("散户行为代理，非真实散户持股比例；行业归属按当日申万分类（点时）；"
                           "成交额占比与浓度分的自身两年分位为纵向参照，横截面分位每日必有高低；"
                           "仅供描述盘面，不作预测信号"),
        },
        "latest": latest,
        "series": series,
    }


def _sample_indices(n: int, limit: int = SUMMARY_SERIES_LIMIT,
                    tail_daily: int = SUMMARY_TAIL_DAILY) -> list[int]:
    """抽样下标：最近 tail_daily 个点逐日保留，更早历史等距抽点（不改数值）。"""
    if n <= limit:
        return list(range(n))
    tail_n = min(tail_daily, n)
    head_n = n - tail_n
    step = max(1, (head_n + max(1, limit - tail_n) - 1) // max(1, limit - tail_n))
    return list(range(0, head_n, step)) + list(range(head_n, n))


def build_summary(obj: dict[str, Any]) -> dict[str, Any]:
    """把完整产物压成首屏 summary：只抽点，不改任何数值/口径/最新横截面。"""
    summary: dict[str, Any] = {
        "meta": dict(obj.get("meta") or {}),
        "latest": obj.get("latest") or [],
        "series": {},
    }
    for code, series in (obj.get("series") or {}).items():
        dates = series.get("date") or []
        idx = _sample_indices(len(dates))
        row: dict[str, Any] = {"name": series.get("name", code)}
        # summary 只带图表与排行所需的关键列，控制首屏载荷；完整列在 full 产物。
        for field in ("date", "score", "pct", "n", "amt_pct", "self_pct", "limit_up"):
            vals = series.get(field) or []
            row[field] = [vals[i] for i in idx] if len(vals) == len(dates) else vals
        summary["series"][code] = row
    summary["payload"] = "summary"
    summary["meta"]["summary"] = {
        "series_limit": SUMMARY_SERIES_LIMIT,
        "tail_daily": SUMMARY_TAIL_DAILY,
        "full_file": f"{FULL_NAME}.js",
    }
    return summary


def write_outputs(obj: dict[str, Any]) -> tuple[int, int]:
    """写完整回退产物 + 首屏 summary；返回 (summary 字符数, 完整 字符数)。"""
    # 2026-12-18 agent-6 P2：?full=1 回退产物历史尾部裁剪到最近 FULL_TRIM_DAYS 个交易日。
    # 实测 31 板块×16 数组×2788 日全量 raw 5.68MB/gzip 1.44MB；页面图表默认窗口 ≤500 日、
    # own_pct 窗口仅 484 日，2788 日纯冗余。裁剪不改数值/口径，meta 诚实披露原起点。
    obj = _trim_full(obj)
    n_full, _ = write_json_js(FULL_NAME, obj, VAR)
    n, _ = write_json_js(OUT_NAME, build_summary(obj), VAR)
    return n, n_full


FULL_TRIM_DAYS = 1000


def _trim_full(obj: dict[str, Any]) -> dict[str, Any]:
    series_out: dict[str, Any] = {}
    for code, series in (obj.get("series") or {}).items():
        dates = series.get("date") or []
        if len(dates) > FULL_TRIM_DAYS:
            series = {
                k: (v[-FULL_TRIM_DAYS:] if isinstance(v, list) and len(v) == len(dates) else v)
                for k, v in series.items()
            }
        series_out[code] = series
    trimmed = dict(obj)
    trimmed["series"] = series_out
    meta = dict(obj.get("meta") or {})
    meta["trim_window_days"] = FULL_TRIM_DAYS
    meta["trim_note"] = (f"full 产物裁剪至最近 {FULL_TRIM_DAYS} 个交易日"
                         f"（原起点 {meta.get('start')}）；图表默认窗口 ≤500 日、"
                         "own_pct 窗口 484 日，更早历史仅 meta 保留起点")
    trimmed["meta"] = meta
    return trimmed


def rebuild_outputs() -> dict[str, int]:
    """不重算因子，从已落盘的完整产物重写 full/summary（零网络、纯派生）。

    优先读 sector_crowding_full.json（新布局）；旧布局回退到 sector_crowding.json。
    单独重刷入口：python -m workbench.pipeline.build_sector_crowding --from-existing
    """
    full_path = DATA / f"{FULL_NAME}.json"
    if not full_path.exists():
        full_path = DATA / f"{OUT_NAME}.json"
    obj = json.loads(full_path.read_text(encoding="utf-8"))
    n, n_full = write_outputs(obj)
    log(f"[sector] 重写产物：summary {n / 1024:.0f}KB / full {n_full / 1024:.0f}KB"
        f"（源 {full_path.name}）")
    return {"summary": n, "full": n_full}


def main() -> None:
    obj = build()
    n, n_full = write_outputs(obj)
    # 产物落盘后必须刷新模块清单，否则前端一直认为未建立 → consent 死循环。
    # 刷新失败必须传播（非零退出码），让服务端把状态写成 error 而非 done。
    from workbench.pipeline.build_module_catalog import main as refresh_catalog
    refresh_catalog()
    log(f"[sector] 输出 {OUT_NAME}.json/.js（summary {n} 字符）+ "
        f"{FULL_NAME}.json/.js（{n_full} 字符），"
        f"{obj['meta']['n_industries']} 行业 / {obj['meta']['n_days']} 日 / "
        f"止于 {obj['meta']['as_of']}")


if __name__ == "__main__":
    if "--from-existing" in sys.argv[1:]:
        rebuild_outputs()
    else:
        main()
