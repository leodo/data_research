# -*- coding: utf-8 -*-
"""
情绪指标面板构建引擎（公开数据自算版）
=====================================
仿 funddb.cn/indicators?tab=mood 的 8 个情绪指标，全部用公开数据源自行计算，
不取用原站任何专有/会员数据。指标口径依据原站公开释义(paraphrase)还原。

8 个指标：
  1. rp         A股风险溢价      = 全A盈利收益率(1/PE) − 10年国债收益率    [月频PE按日对齐]
  2. dgz        低估指数行业      = 申万31个一级行业中处于低估(低分位)的个数 [近似:价格分位代理估值]
  3. fx_fe      新基金发行        = 近90日窗口各发行日平均募集份额(亿份)   [精确自算; 源仅回溯2023-01]
  4. pgjj_zsy   正收益偏股基金占比= 上证基金指数近1年收益率为正占比的代理     [代理]
  5. qschsl     全市场换手率      = 两市成交额 ÷ 全市场总市值 ×100%         [精确自算]
  6. pcr        PCR(认沽/认购持仓)= 上交所ETF期权未平仓认沽/认购比           [精确自算]
  7. zzpgnh     股基滚动年化收益  = 上证基金指数近3年年化收益                [代理:基金指数]
  8. magic      神奇指标          = 沪深300全收益 ÷ 中债综合财富指数 比价     [代理]

每个指标统一输出：
  value  当前原始值
  score  情绪分位(0-100, 越高越"乐观/贪婪"; 反向指标已翻转)
  pct_all / pct_3y / pct_5y / pct_10y  各窗口 expanding 分位
  state  状态(积极/中立/谨慎)
  history [{date, value, pct}] 全历史序列
  source 数据来源说明

方向约定（score 高分=贪婪/亢奋，低分=恐惧/冰点，与恐贪指数一致）：
  rp       风险溢价高=股票便宜=底部区域 => 情绪偏低(恐惧)  [反向]
  dgz      低估行业多=底部区域          => 情绪偏低        [反向]
  fx_fe    新基金发行火=资金亢奋        => 情绪偏高        [正向]
  pgjj_zsy 正收益基金多=市场好          => 情绪偏高        [正向]
  qschsl   换手率高=交易火热            => 情绪偏高        [正向]
  pcr      A股持仓PCR顺周期：低位=市场已在底部 => 情绪偏低(积极) [正向；实测PCR低分位后续收益更好]
  zzpgnh   股基年化高=市场好            => 情绪偏高        [正向]
  magic    股/债比价低=股票便宜=见底    => 情绪偏低        [正向；2026-11-24 修复方向]
"""
from __future__ import annotations

import copy
import gzip
import io
import json
import sys
import time

import akshare as ak
import numpy as np
import pandas as pd

from workbench.config import (ERP_ATTR_WIN, ERP_ILLUSION_SHARE, HOLDER_CHANGE_ROLL,
                    REPURCHASE_ROLL)
from workbench.core import (BASE, DATA, TODAY, audit_daily_continuity, atomic_write_text,
                  get_or_fetch, log, pct_rank, sjoin, stamp_manifest, throttle,
                  trade_dates, window_pct, write_json_js, write_series)
from datetime import datetime
from workbench.clock import clock as market_clock


# 1) 全A平均市盈率（乐咕乐股，月频全历史）
# 2026-11-20 口径修复：ak.stock_market_pe_lg(symbol="全部A股"/"沪深300") 的
# symbol 参数在 akshare 1.20.65 已失效，三个取值都返回同一份科创板日频数据
# (1778行、最新PE 90.51)。以此为分子会把 1/PE 压到 1.1%，ERP 算出负值，
# 占综合分 1/8 权重却严重失真。改用无参接口的全A「平均市盈率」(月频、
# 1997-12 起，数值随数据更新），由 calc_rp 按交易日 ffill 对齐国债。
# 缓存 key 用 all_pe_lg，确保不会复用旧的坏缓存 mood_all_pe.csv。
def fetch_all_pe():
    throttle(0.35)
    d = ak.stock_market_pe_lg()
    d["date"] = pd.to_datetime(d["日期"])
    return sjoin(d.set_index("date")["平均市盈率"], "all_pe_lg")


# 注：data/mood_all_pe.csv 与 data/mood_total_mv.csv 是口径修复前遗留的坏缓存
# (symbol 参数失效误取科创板 PE 90.51)，已无任何消费者，仅为历史留档，勿再读取。


# 1c) 10年国债收益率（每次抓取成功后整段覆盖 raw 缓存；抓取失败才沿用旧缓存）
# 2026-11-24 修复：旧实现是「raw 存在就只读不抓」，该文件一旦生成就永久冻结
# （实测停在 2026-11-18），而 ERP = 1/PE - bond10 是日频序列，月频 PE 一更新就会
# 拿新 PE 配旧利率，产生与行情无关的跳变。现改为每次尝试抓取全历史、校验通过后
# 覆盖缓存；只有接口失败或返回异常短的历史时才降级读旧文件。
def fetch_bond10():
    raw = DATA / "mood_bond10_raw.csv"
    old = None
    if raw.exists():
        try:
            old = pd.read_csv(raw)
            old["日期"] = pd.to_datetime(old["日期"]).dt.strftime("%Y-%m-%d")
        except Exception:
            old = None

    fresh = None
    try:
        # 2026-12-16 V3_P10：源实测有 2002-01-04 起数据，原 start_date="20100101"
        # 是 fetch 参数自截（Tier2 实证扩展段与生产重叠段 max|diff|=0.0000）。
        throttle(0.35)
        fresh = ak.bond_zh_us_yield_em(start_date="20020101")
    except Exception as e:  # noqa: BLE001 - 东财接口异常种类不固定
        log(f"    [bond10] 抓取失败：{type(e).__name__}，沿用本地缓存")

    if fresh is not None and "日期" in fresh.columns and len(fresh) >= 1000:
        fresh = fresh[[c for c in fresh.columns if not str(c).startswith("Unnamed")]].copy()
        fresh["日期"] = pd.to_datetime(fresh["日期"]).dt.strftime("%Y-%m-%d")
        # 返回的历史不能比缓存更短，否则可能是接口降级返回的残缺数据
        if old is None or fresh["日期"].max() >= old["日期"].max():
            old = fresh
            try:
                # 2026-12-18 agent-1 P2：原子写 + 出处盖章（原裸 to_csv 绕过盖章链）。
                atomic_write_text(raw, old.to_csv(index=False))
                stamp_manifest("mood_bond10_raw", source="东财 bond_zh_us_yield_em",
                                collector="workbench.pipeline.mood_core.fetch_bond10")
            except Exception as e:  # noqa: BLE001
                log(f"    [bond10] 缓存写入失败：{type(e).__name__}")

    if old is None or "中国国债收益率10年" not in old.columns:
        raise RuntimeError("10年国债收益率：抓取失败且无可用本地缓存")
    d = old[["日期", "中国国债收益率10年"]].dropna().copy()
    d["日期"] = pd.to_datetime(d["日期"])
    return sjoin(d.set_index("日期")["中国国债收益率10年"], "bond10")


# 1b') bond10 连续性审计（2026-12-16 V3_P10 扩展登记）：对照官方交易日历
# core.audit_daily_continuity（同 below_net 惯例）：内部短缺口线性插值并逐日登记
# data/bond10_audit.json，硬缺口/边界缺口抛错让 mood 步判脏重采，绝不静默填值。
# 源实测仅 8 个孤立缺失日（2002-2004，单段最长 2 日），均走插值登记路径。
def _audit_bond10(s: pd.Series) -> pd.Series:
    cal = trade_dates("19901219")
    if not cal:
        log("    [bond10] 无官方交易日历缓存，跳过连续性审计（不插值）")
        return s
    filled, report = audit_daily_continuity(
        s, cal, max_gap=7, label="bond10",
        expected_start=str(s.index.min().date()), raise_on_hard=True)
    report["generated_at"] = datetime.now().isoformat(timespec="seconds")
    atomic_write_text(DATA / "bond10_audit.json",
                      json.dumps(report, ensure_ascii=False, indent=1))
    interp = report.get("interpolated") or []
    if interp:
        # 只把缺失交易日以插值补进缓存，保留源自带的周末行（生产 rp 并集日历惯例不变）。
        add = filled.loc[filled.index.isin([pd.Timestamp(d) for d in interp])]
        out = pd.concat([s, add])
        out = out[~out.index.duplicated(keep="last")].sort_index()
        write_series(DATA / "mood_bond10.csv", out, value_col="bond10")
        log(f"    [bond10] 日历短缺口插值 {len(interp)} 日已写回缓存并登记 bond10_audit.json")
    else:
        log(f"    [bond10] 连续性审计通过（{report.get('n_present', '?')}/{report.get('n_calendar', '?')} 日无缺口）")
    return out if interp else s


# 5) 全市场换手率（交易所权威口径，由 rebuild_turnover.py 生成）
# 真值 = (沪市成交额+深市成交额)/(沪市总市值+深市总市值)*100；
# 上交所官方仅 2022 起有数据，之前用深市换手率×沪深稳定比例桥接。
def fetch_turnover_rate():
    p = DATA / "mood_turnover_rate.csv"
    if not p.exists():
        return None
    from workbench.core import read_series

    d = read_series(p, "turnover_rate")
    return sjoin(d, "turnover_rate")


# 5b) 对比用：全程上交所官方换手率（2022 起，原始口径，不做沪深桥接/系数换算）
def fetch_turnover_sse():
    p = DATA / "mood_turnover_sse.csv"
    if not p.exists():
        return None
    d = pd.read_csv(p, index_col=0, parse_dates=True).iloc[:, 0]
    return sjoin(d, "turnover_sse")


# 5c) 头部300ETF占沪深300流通市值比例（由 build_etf_ratio.py 生成）
def fetch_etf_ratio():
    p = DATA / "mood_etf_ratio.csv"
    if not p.exists():
        return None
    from workbench.core import read_series

    d = read_series(p, "ratio")
    return sjoin(d, "etf_ratio")


# 5d) 交易拥挤度：前5%个股成交额占比（由 build_crowding.py 生成）
def fetch_crowding():
    p = DATA / "mood_crowding.csv"
    if not p.exists():
        return None
    d = pd.read_csv(p, parse_dates=True)
    d["date"] = pd.to_datetime(d["date"])
    return d.set_index("date")["top5_ratio"]


# 6) PCR：上交所ETF期权未平仓认沽/认购比（真增量：只补缓存最后日期之后的交易日）
def pcr_day(ds):
    """单日 PCR（纯函数，主流程与校验器 L3 共用）：认沽未平仓÷认购未平仓；无效返回 None。"""
    d = ak.option_daily_stats_sse(date=ds)
    if d is None or len(d) == 0:
        return None
    call = pd.to_numeric(d["未平仓认购合约数"], errors="coerce").sum()
    put = pd.to_numeric(d["未平仓认沽合约数"], errors="coerce").sum()
    return put / call if call > 0 and put > 0 else None


def fetch_pcr():
    # 基线：已有缓存则从其最后日期之后继续补；--pcr-full 时丢弃基线做全量重建
    p = DATA / "mood_pcr.csv"
    old = None
    if "--pcr-full" not in sys.argv and p.exists():
        try:
            o = pd.read_csv(p, index_col=0, parse_dates=True).iloc[:, 0]
            o = o.dropna()
            if len(o) >= 20:
                old = o
        except Exception:
            pass

    # 官方完整交易日历（含当日），避免新浪指数日历滞后导致漏补
    from workbench.core import trade_dates as _td
    cal = pd.to_datetime(_td("20210101", TODAY.strftime("%Y%m%d")))
    if old is not None:
        last = old.index.max()
        # 多回溯3天重叠，防止上游数据回填修正
        dates = cal[cal >= last - pd.Timedelta(days=3)]
        log(f"    PCR增量：缓存末日 {last.date()}，待补 {len(dates)} 个交易日")
    else:
        dates = cal
        log(f"    PCR全量：{len(dates)} 个交易日")

    rows = []
    consec_fail = 0
    for i, dt in enumerate(dates):
        ds = dt.strftime("%Y%m%d")
        try:
            v = pcr_day(ds)
            if v is None:
                consec_fail += 1
            else:
                rows.append((dt, v))
                consec_fail = 0
        except Exception:
            consec_fail += 1
        time.sleep(0.35)   # 逐日节流，防 IP 限流（与换手率采集同纪律）
        if i % 250 == 0 and len(dates) > 300:
            log(f"    PCR抓取进度 {i}/{len(dates)} (已获取{len(rows)})")
        # 连续失败30次说明被限流或数据尚未发布，提前退出用已抓数据
        if consec_fail >= 30:
            log(f"    PCR连续失败{consec_fail}次，提前停止")
            break

    s = pd.Series(dict(rows)).sort_index()
    if old is not None and len(s):
        # 新抓数据覆盖同日旧值，其余保持不动
        s = pd.concat([old[old.index < s.index.min()], s])
    elif old is not None:
        s = old
    return sjoin(s, "pcr")


# 6b) PCR 风格分项：中金所 IO(沪深300) / MO(中证1000) 股指期权持仓 PCR。
# 与主线「上交所 ETF 期权 5 标的合计」并列展示，不进综合分，也不改变主线口径。
# 两个品种都在中金所、都按全部未到期合约逐日汇总，适合大/小盘风格直接对照。
PCR_INDEX_KEYS = {
    "hs300": {"underlying": "000300", "product": "IO", "name": "沪深300", "start": "2019-12-23"},
    "zz1000": {"underlying": "000852", "product": "MO", "name": "中证1000", "start": "2022-07-22"},
}


def _pcr_from_oi(call_oi, put_oi):
    call_oi, put_oi = float(call_oi or 0), float(put_oi or 0)
    return put_oi / call_oi if call_oi > 0 and put_oi > 0 else None


def _pcr_index_from_chain(ds, key):
    """优先从已有期权链日缓存取持仓，零网络请求。日期兼容 20261201 / 2026-12-01。"""
    meta = PCR_INDEX_KEYS[key]
    day = pd.Timestamp(str(ds).replace("-", "")[:10]).strftime("%Y-%m-%d")
    p = DATA / "option_chain" / "cache" / "eod" / f"{day}.json"
    if not p.exists():
        p = p.with_suffix(".json.gz")
    if not p.exists():
        return None
    try:
        with (gzip.open if p.suffix == ".gz" else open)(p, "rt", encoding="utf-8") as f:
            d = json.load(f)
        call = put = 0.0
        for r in d.get("rows", []):
            if r.get("src") != "cffex" or r.get("underlying") != meta["underlying"]:
                continue
            oi = float(r.get("oi") or 0)
            if r.get("cp") == "C":
                call += oi
            elif r.get("cp") == "P":
                put += oi
        return _pcr_from_oi(call, put)
    except Exception:
        return None


def _pcr_index_from_cffex(ds, key):
    """链缓存未覆盖当日时，直接读中金所日行情 CSV 补齐（收盘后即可用）。"""
    meta = PCR_INDEX_KEYS[key]
    try:
        from workbench.pipeline.build_futures import _http_get

        url = f"http://www.cffex.com.cn/sj/hqsj/rtj/{ds[:6]}/{ds[6:]}/{ds}_1.csv"
        raw = _http_get(url)
        if not raw:
            return None
        d = pd.read_csv(io.BytesIO(raw), encoding="gbk")
        code = d["合约代码"].astype(str).str.strip()
        d = d[code.str.match(rf"^{meta['product']}\d{{4}}-[CP]-\d+$")].copy()
        if d.empty:
            return None
        oi = pd.to_numeric(d["持仓量"], errors="coerce").fillna(0)
        mask_c = d["合约代码"].astype(str).str.contains("-C-", regex=False)
        return _pcr_from_oi(oi[mask_c].sum(), oi[~mask_c].sum())
    except Exception:
        return None


def _pcr_index_day(ds, key):
    ds = pd.Timestamp(str(ds).replace("-", "")[:10]).strftime("%Y%m%d")
    v = _pcr_index_from_chain(ds, key)
    return v if v is not None else _pcr_index_from_cffex(ds, key)


def pcr_hs300_day(ds):
    """L3 校验与增量共用：单日沪深300股指期权持仓 PCR。"""
    v = _pcr_index_day(ds, "hs300")
    return None if v is None else float(v)


def pcr_zz1000_day(ds):
    """L3 校验与增量共用：单日中证1000股指期权持仓 PCR。"""
    v = _pcr_index_day(ds, "zz1000")
    return None if v is None else float(v)


def _pcr_index_full_from_chain(key):
    meta = PCR_INDEX_KEYS[key]
    root = DATA / "option_chain" / "cache" / "eod"
    rows = {}
    for p in sorted(root.glob("*")):
        ds = p.stem if p.suffix == ".json" else p.name[:-8]
        if ds.replace("-", "") < meta["start"].replace("-", ""):
            continue
        v = _pcr_index_from_chain(ds, key)
        if v is not None:
            rows[pd.Timestamp(ds).date()] = v
    return pd.Series(rows).sort_index()


def fetch_pcr_index(key):
    """读/增量补齐风格 PCR 缓存；链缓存优先，最新日直连中金所日行情。"""
    meta = PCR_INDEX_KEYS[key]
    p = DATA / f"mood_pcr_{key}.csv"
    old = None
    if p.exists():
        try:
            o = pd.read_csv(p, index_col=0, parse_dates=True).iloc[:, 0].dropna()
            if len(o) >= 20:
                old = sjoin(o, key)
                # 起点明显晚于声明起点说明旧缓存是残缺构建，重新从期权链全量补齐
                if old.index.min().date() > pd.Timestamp(meta["start"]).date() + pd.Timedelta(days=5):
                    old = None
        except Exception:
            old = None

    if old is None:
        s = _pcr_index_full_from_chain(key)
        log(f"    PCR[{meta['name']}] 由期权链缓存全量重建 {len(s)} 日")
    else:
        last = old.index.max()
        start = (last - pd.Timedelta(days=3)).strftime("%Y%m%d")
        dates = [pd.Timestamp(d).strftime("%Y%m%d") for d in
                 trade_dates(start, TODAY.strftime("%Y%m%d"))]
        dates = [d for d in dates if d >= meta["start"].replace("-", "")]
        rows = {}
        for ds in dates:
            v = _pcr_index_day(ds, key)
            if v is not None:
                rows[pd.Timestamp(ds).date()] = v
            time.sleep(0.12)   # 直连中金所日行情时保持节流；链缓存命中也不伤
        fresh = pd.Series(rows).sort_index()
        cut = pd.Timestamp(fresh.index.min()) if len(fresh) else None
        s = pd.concat([old[old.index < cut], fresh]) if cut is not None else old
        if len(fresh):
            log(f"    PCR[{meta['name']}] 增量补 {len(fresh)} 日，末日 {pd.Timestamp(fresh.index.max()).date()}")

    s = sjoin(s, key)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".csv.tmp")
    pd.DataFrame({"date": s.index.strftime("%Y-%m-%d"), key: s.values}).to_csv(tmp, index=False)
    tmp.replace(p)
    stamp_manifest(f"pcr_{key}",
                   source=f"cffex {meta['product']} 股指期权持仓（option_chain 缓存/日行情）",
                   collector="workbench.pipeline.mood_core.fetch_pcr_index", freq="D",
                   start=str(s.index.min().date()))
    return s


# 3) 新基金发行：按成立日期聚合募集份额，近90日滚动日均
def fetch_fund_issue():
    throttle(0.35)
    d = ak.fund_new_found_em()
    d["成立日期"] = pd.to_datetime(d["成立日期"], errors="coerce")
    d["募集份额"] = pd.to_numeric(d["募集份额"], errors="coerce")
    g = d.dropna(subset=["成立日期", "募集份额"]).groupby("成立日期")["募集份额"].sum()
    g = g[g > 0].sort_index()
    g = g[g.index <= TODAY]
    return sjoin(g, "fund_issue")


# 基金指数（代理 pgjj_zsy / zzpgnh）
def fetch_fund_index():
    throttle(0.35)
    d = ak.index_zh_daily_sina(symbol="sh000011")  # 上证基金指数
    d["date"] = pd.to_datetime(d["date"])
    return sjoin(d.set_index("date")["close"], "fund_index")


# 神奇指标分子：沪深300全收益（用沪深300价格指数代理）
def fetch_hs300():
    throttle(0.35)
    d = ak.index_zh_daily_sina(symbol="sh000300")
    d["date"] = pd.to_datetime(d["date"])
    return sjoin(d.set_index("date")["close"], "hs300")


# 神奇指标分母：中债综合财富指数
def fetch_bond_idx():
    throttle(0.35)
    d = ak.bond_composite_index_cbond(indicator="财富", period="总值")
    d["date"] = pd.to_datetime(d["date"])
    return sjoin(d.set_index("date")["value"], "bond_idx")


# 2) 申万一级行业历史（用于低估行业个数）
# 缓存目录：每行业一个CSV。index_hist_sw 无日期参数(每次返回全历史)，
# 无法真增量，故采用「抓取成功则更新 / 失败或源回退则用缓存兜底」策略，
# 避免接口偶发少返回若干行业导致低估行业数在 7~9 间跳变。
SW_CACHE = DATA / "sw_industries"


def fetch_sw_industries():
    SW_CACHE.mkdir(exist_ok=True)
    throttle(0.35)
    info = ak.index_first_info_sw()
    codes = info["行业代码"].astype(str).str.replace(".SI", "", regex=False).tolist()
    names = dict(zip(info["行业代码"].astype(str).str.replace(".SI", "", regex=False), info["行业名称"]))
    series = {}
    n_ok = n_fallback = n_reject = 0
    for code in codes:
        fp = SW_CACHE / f"{code}.csv"
        cached = None
        if fp.exists():
            try:
                c = pd.read_csv(fp, index_col=0, parse_dates=True).iloc[:, 0].dropna()
                if len(c) >= 250:
                    cached = c
            except Exception:
                pass
        try:
            throttle()
            d = ak.index_hist_sw(symbol=code, period="day")
            d["日期"] = pd.to_datetime(d["日期"])
            fresh = sjoin(d.set_index("日期")["收盘"], code)
            if len(fresh) < 250:
                raise ValueError("有效行数不足")
            if cached is not None and fresh.index.max() < cached.index.max():
                # 上游数据源回退（如整体停在11-09）：拒绝覆盖，沿用缓存
                series[names.get(code, code)] = cached
                n_reject += 1
                continue
            fresh.to_csv(fp)
            series[names.get(code, code)] = fresh
            n_ok += 1
        except Exception:
            if cached is not None:
                series[names.get(code, code)] = cached
                n_fallback += 1
            continue
    log(f"    申万行业：成功{n_ok} 兜底{n_fallback} 拒绝回退{n_reject} 共{len(series)}个")
    return series


# ---------------- 状态判定（情绪面板三档，语义与恐贪五档不同，保留在此） ----------------
def l3_fetch_day(ds: str):
    """L3 统一接口：单日 PCR 值。"""
    throttle()
    v = pcr_day(ds)
    return None if v is None else float(v)


def state_of(score: float) -> tuple[str, int]:
    if score <= 30:
        return "积极", 1
    if score <= 70:
        return "中立", 2
    return "谨慎", 3


def make_panel(key, name, raw, source, reverse=False, unit="%", desc=""):
    """把原始序列转成标准面板结构。
    raw: pd.Series 原始指标值
    reverse: True=指标值越高越"恐惧/底部"(如风险溢价), score 取反
    """
    raw = raw.dropna().sort_index()
    if len(raw) < 20:
        return None
    pct_all = pct_rank(raw)
    # 情绪分：正向=分位本身；反向=100-分位
    score = (100 - pct_all) if reverse else pct_all
    cur_raw = float(raw.iloc[-1])
    cur_score = float(score.iloc[-1])
    st, lv = state_of(cur_score)
    hist = []
    for dt, v in raw.items():
        p = pct_all.get(dt)
        hist.append({
            "date": dt.strftime("%Y-%m-%d"),
            "value": round(float(v), 4),
            "pct": round(float(p), 2) if pd.notna(p) else None,
        })
    return {
        "key": key, "name": name, "unit": unit,
        "value": round(cur_raw, 4),
        "score": round(cur_score, 2),
        "state": st, "state_level": lv,
        "pct_all": round(float(pct_all.iloc[-1]), 2),
        "pct_3y": round(window_pct(score, 3), 2),
        "pct_5y": round(window_pct(score, 5), 2),
        "pct_10y": round(window_pct(score, 10), 2),
        "source": source, "desc": desc, "reverse": reverse,
        "history": hist,
    }


# ---------------- 扩展指标数据读取（CSV 由独立构建脚本产出）----------------
def _read_frame(name):
    p = DATA / f"mood_{name}.csv"
    if not p.exists():
        log(f"    [{name}] 尚无数据文件，跳过（请先运行对应构建脚本）")
        return None
    try:
        d = pd.read_csv(p, parse_dates=["date"]).set_index("date").sort_index()
        d = d[~d.index.duplicated(keep="last")]   # 上游偶发重复日期，统一去重
        return d[d.index <= TODAY]
    except Exception as e:
        log(f"    [{name}] 读取失败: {e}")
        return None


def fetch_margin():
    return _read_frame("margin")


def fetch_breadth():
    return _read_frame("breadth")


def fetch_pb():
    return _read_frame("a_pb")


# ---------------- 原始数据源加载 ----------------
def load_sources():
    """取全部原始序列。任一源失败置 None，由对应指标自行跳过，不拖垮全局。"""
    src = {}
    log("[src 1/7] 全A PE(月频) / 10年国债 ...")
    src["pe"] = get_or_fetch("all_pe_lg", fetch_all_pe, value_col="all_pe_lg")
    # 10 年国债：东财当天傍晚就出当日值；缓存止于旧交易日时按日期门控重抓
    src["bond10"] = get_or_fetch("bond10", fetch_bond10, value_col="bond10",
                                 expected=market_clock().expected(0))
    if src["bond10"] is not None:
        src["bond10"] = _audit_bond10(src["bond10"])

    log("[src 2/7] 全市场换手率(交易所权威口径) ...")
    try:
        src["turnover"] = fetch_turnover_rate()
        if src["turnover"] is None:
            log("    未找到 mood_turnover_rate.csv，请先运行 python rebuild_turnover.py")
    except Exception as e:
        log(f"    换手率读取失败: {e}")
        src["turnover"] = None

    log("[src 3/7] PCR(上交所ETF期权持仓比，真增量) ...")
    try:
        # 成本门槛 12h；缓存末日落后应到交易日时由日期门控放行（30 分钟冷却）
        src["pcr"] = get_or_fetch("pcr", fetch_pcr, max_age_hours=12, value_col="pcr",
                                  expected=market_clock().expected(0), retry_hours=0.5)
    except Exception as e:
        log(f"    PCR抓取失败: {e}")
        src["pcr"] = None

    log("[src 3b/7] PCR风格分项(中金所IO/MO持仓比) ...")
    for key, meta in PCR_INDEX_KEYS.items():
        try:
            src[f"pcr_{key}"] = fetch_pcr_index(key)
        except Exception as e:
            log(f"    PCR[{meta['name']}]构建失败: {e}")
            src[f"pcr_{key}"] = None

    log("[src 4/7] 新基金发行 ...")
    try:
        src["fi"] = get_or_fetch("fund_issue", fetch_fund_issue, value_col="fund_issue")
    except Exception as e:
        log(f"    新基金发行失败: {e}")
        src["fi"] = None

    log("[src 5/7] 基金指数(股基年化/正收益占比代理) ...")
    try:
        src["fi_idx"] = get_or_fetch("fund_index", fetch_fund_index, value_col="fund_index",
                                     expected=market_clock().expected(0))
    except Exception as e:
        log(f"    基金指数失败: {e}")
        src["fi_idx"] = None

    log("[src 6/7] 沪深300 + 中债综合指数(神奇指标) ...")
    try:
        # 新浪指数当天傍晚发布；抓早了会被 20h TTL 冻住，own_iv 又拿它当日历 →
        # 2026-12-04 实测因此把 fg/confirm/日报整条链 block 了一晚
        src["hs300"] = get_or_fetch("hs300", fetch_hs300, value_col="hs300",
                                    expected=market_clock().expected(0))
        # 中债综合财富指数 T+1：滞后一天是源的口径，用 expected(1) 避免每小时空抓
        src["bidx"] = get_or_fetch("bond_idx", fetch_bond_idx, value_col="bond_idx",
                                   expected=market_clock().expected(1))
    except Exception as e:
        log(f"    神奇指标数据失败: {e}")
        src["hs300"] = src["bidx"] = None

    log("[src 7/7] 申万一级行业价格历史(低估行业) ...")
    try:
        src["sw"] = fetch_sw_industries()
    except Exception as e:
        log(f"    申万行业失败: {e}")
        src["sw"] = {}
    return src


# ---------------- 综合分指标：一个指标一个函数，逻辑与原 main 逐字一致 ----------------
def build_erp_attrib(src):
    """把 rp 变动拆成股票端(1/PE)与债券端(国债收益率)贡献，落盘供归因卡片与 rp 警示复用。

    rp = 盈利收益率 EP − 10年国债。两端都会让 rp 抬升：股票变便宜(EP↑)，
    或者无风险利率下行(bond10↓)。后者不代表权益更划算，只是债券收益率更低，
    此时用 ERP 历史分位判断「股票便宜」会系统性高估性价比（便宜错觉）。
    本函数不新增网络请求，直接复用 load_sources() 已加载的两条源序列。
    """
    try:
        pe, bond10 = src.get("pe"), src.get("bond10")
        if pe is None or bond10 is None:
            log("    [erp_attrib] 缺少 PE / 国债源，跳过")
            return None
        pe, bond10 = sjoin(pe, "pe"), sjoin(bond10, "bond10")
        idx = pe.index.union(bond10.index)
        idx = idx[idx <= TODAY]
        ep = 100.0 / pe.reindex(idx).ffill()
        b = bond10.reindex(idx).ffill()
        d = pd.DataFrame({"erp": ep - b, "ep": ep, "bond10": b}).dropna()
        w = ERP_ATTR_WIN
        d["d_erp"] = d["erp"].diff(w)
        d["d_ep"] = d["ep"].diff(w)
        d["d_bond"] = -d["bond10"].diff(w)      # 利率下行 → 正贡献
        den = d["d_ep"].abs() + d["d_bond"].abs()
        d["bond_share"] = d["d_bond"].abs() / den.where(den > 1e-9) * 100
        # 「便宜错觉」：rp 抬升、债券端主导、且股票端并没有同步变便宜
        d["illusion"] = ((d["d_erp"] > 0) & (d["bond_share"] >= ERP_ILLUSION_SHARE)
                         & (d["d_ep"] <= 0)).astype(int)
        d["illusion_gap"] = pct_rank(d["erp"]) - pct_rank(d["ep"])
        d["bond_pct"] = pct_rank(d["bond10"])
        # 落盘保留完整 erp/ep/bond10 历史：派生列 d_erp 等前 w 行为 NaN 属正常。
        # 2026-11-20 复核修复：此前用 dropna(subset=["d_erp"]) 裁掉前 250 行，
        # 导致「ERP 股债归因」卡与「A股风险溢价」主卡对同一个 rp 值给出
        # 97.05 与 97.23 两个不同分位。裁行只应发生在取最新归因结果时。
        out = d.copy()
        out.to_csv(DATA / "mood_erp_attrib.csv", index_label="date", float_format="%.4f")
        r = out.dropna(subset=["d_erp"]).iloc[-1]
        log(f"    [erp_attrib] rp={r['erp']:.3f}% 近{w}日 Δrp={r['d_erp']:+.3f}pp "
            f"= 股票端{r['d_ep']:+.3f} + 债券端{r['d_bond']:+.3f}；"
            f"债券端占 {r['bond_share']:.1f}%，便宜错觉={'是' if r['illusion'] else '否'}")
        return out
    except Exception as e:
        log(f"    [erp_attrib] 计算失败: {e}")
        return None


def calc_erp_attrib_panel():
    """ERP 股债归因：主序列 erp，同轴叠加 1/PE 与 10年国债，一眼看出谁在动。"""
    try:
        d = _read_frame("erp_attrib")
        if d is None or "erp" not in d.columns:
            return None
        p = make_panel("erp_attrib", "ERP 股债归因（便宜是真便宜吗）",
                       d["erp"].dropna(),
                       "全A平均市盈率(乐咕 stock_market_pe_lg 无参，月频)算盈利收益率1/PE，"
                       "10年国债收益率取自东财 bond_zh_us_yield_em(日频)；两序列按交易日并集 ffill 对齐后，"
                       "把近250交易日 rp 变动分解为股票端与债券端贡献。零额外网络请求。",
                       reverse=True, unit="%",
                       desc="rp = 1/PE − 10年国债。分子端(股票变便宜)与分母端(利率下行)都会让 rp 抬升，"
                       "但后者不代表权益更划算，只是无风险利率更低；此时用 ERP 历史分位判断估值便宜会"
                       "系统性高估性价比。图中三条线同轴：红实线=ERP，橙虚线=盈利收益率，蓝虚线=国债收益率，"
                       "可直接看出抬升由谁贡献。PE 为月频 ffill，股票端贡献呈阶梯状属正常。"
                       "注意本卡显示的是 ERP 原始值历史分位（越高=补偿越充分），与上方「A股风险溢价」"
                       "卡片的方向相反（后者是反向情绪分，越低越接近底部）。")
        if p:
            p["score_label"] = "历史分位"
            p["score_hint"] = "（越高=补偿越充分）"
            p["auxiliary"] = _aux_rows(d, ["ep", "bond10"])
            p["aux_lines"] = [
                {"name": "盈利收益率 1/PE", "field": "ep", "color": "#e8633a"},
                {"name": "10年国债收益率", "field": "bond10", "color": "#5b8ff9"},
            ]
            a = d.dropna(subset=["d_erp"])
            r = a.iloc[-1]
            if r["d_erp"] > 0 and r["illusion"] == 1:
                driver = "利率驱动 · 便宜错觉"
            elif r["d_erp"] > 0 and r["bond_share"] >= ERP_ILLUSION_SHARE:
                driver = "利率主导 · 需警惕"
            elif r["d_erp"] > 0:
                driver = "股票驱动 · 真实便宜"
            elif r["d_erp"] < 0:
                driver = "风险补偿收窄"
            else:
                driver = "基本持平"
            n_ill = int(a["illusion"].sum())
            p["aux_text"] = (
                f"近 {ERP_ATTR_WIN} 交易日：Δrp {r['d_erp']:+.3f}pp = 股票端(1/PE) {r['d_ep']:+.3f}pp "
                f"+ 债券端(利率下行) {r['d_bond']:+.3f}pp；债券端占变动 {r['bond_share']:.1f}% → {driver}。"
                f"10年国债 {r['bond10']:.3f}%（历史 {r['bond_pct']:.1f} 分位）；"
                f"ERP 分位与股票端 EP 分位之差 {r['illusion_gap']:+.1f}（越大越可能是利率造成的错觉）。"
                f"全历史「便宜错觉」触发 {n_ill} 天（占 {n_ill/len(a)*100:.1f}%），当前"
                f"{'已触发' if r['illusion'] == 1 else '未触发'}。")
        return p
    except Exception as e:
        log(f"    [erp_attrib] 面板失败: {e}")
        return None


def calc_rp(src):
    try:
        pe, bond10 = src["pe"], src["bond10"]
        ep = (1.0 / pe) * 100.0  # 盈利收益率%
        # PE 为月频、国债为日频：各自前向填充到并集日历再相减，
        # 避免直接取交集导致每月只剩 1 个点（历史分位样本不足）。
        idx = ep.index.union(bond10.index)
        rp = (ep.reindex(idx).ffill() - bond10.reindex(idx).ffill()).dropna()
        rp = rp[rp.index <= TODAY]
        p = make_panel("rp", "A股风险溢价", rp,
                       "全A平均市盈率(乐咕 stock_market_pe_lg 无参，月频1997-12起)算盈利收益率1/PE，减10年国债收益率(东财 bond_zh_us_yield_em 日频2002-01-04起，2026-12-16 由 2010 扩展)；两序列各自ffill到交易日历并集后相减。2026-11-20 修复此前 symbol 参数失效误用科创板PE(90.51)的失真口径",
                       reverse=True, desc="股票相对债券的预期收益补偿，越高越接近底部区域(反向指标)。PE 为月频数据按日对齐，月内数值不变属正常；分位基于日频填充序列计算")
        # 联动股债归因：低利率可能制造「便宜错觉」，在主卡直接给出警示
        if p is not None:
            try:
                a = _read_frame("erp_attrib")
                if a is not None and len(a):
                    r = a.dropna(subset=["d_erp"]).iloc[-1]
                    ill = int(r["illusion"]) == 1
                    p["erp_warn_level"] = "warn" if ill else "ok"
                    p["erp_warning"] = (
                        f"近 {ERP_ATTR_WIN} 交易日 Δrp {r['d_erp']:+.3f}pp 中，股票端(1/PE)贡献 "
                        f"{r['d_ep']:+.3f}pp、债券端(利率下行)贡献 {r['d_bond']:+.3f}pp（占 {r['bond_share']:.1f}%）。"
                        + ("注意：rp 抬升主要由无风险利率下行造成，股票端并未同步变便宜，"
                           "ERP 的高历史分位可能高估权益性价比，请勿单凭本指标判定底部。"
                           if ill else
                           "当前 rp 抬升主要由股票变便宜驱动，暂不属于低利率造成的「便宜错觉」。"))
            except Exception:
                pass
        return p
    except Exception as e:
        log(f"    [rp] 计算失败: {e}")
        return None


def calc_dgz(src):
    try:
        sw = src["sw"]
        if sw:
            n_low_list = []
            for name, s in sw.items():
                s = s[s.index <= TODAY].dropna()
                if len(s) < 250:
                    continue
                pr = s.expanding(min_periods=250).rank(pct=True) * 100
                # expanding(min_periods=250) 的前 249 期为 NaN：NaN<30 会被算成 0，
                # 等于把「尚无分位」的行业伪记为「不低估」。改为保留 NaN。
                n_low_list.append((pr < 30).where(pr.notna()).rename(name))
            if n_low_list:
                df = pd.concat(n_low_list, axis=1).sort_index()
                n_low = df.sum(axis=1, min_count=1).dropna()
                n_low.name = "n_low"
                return make_panel("dgz", "低估指数行业", n_low,
                                  "申万31个一级行业指数(akshare index_hist_sw)收盘价的全历史expanding分位，统计处于低分位(<30%)的行业个数",
                                  reverse=True, unit="个", desc="处于低估状态的申万一级行业个数越多，市场整体越低估(反向指标)")
        return None
    except Exception as e:
        log(f"    [dgz] 计算失败: {e}")
        return None


def calc_fx_fe(src):
    try:
        fi = src["fi"]
        if fi is not None:
            # 2026-11-20 复核：东财 fund_new_found_em 实际只回溯到 2023-01，
            # 缓存里 2013/2018 两个孤点是接口残留，会让序列「看起来」有 13 年历史。
            # 剔除孤点后如实以 2023-01 为起点，并在来源说明里写明样本限制。
            fi = fi[fi.index >= "2023-01-01"]
            roll = fi.rolling("90D").mean().dropna()
            roll = roll[roll.index <= TODAY]
            return make_panel("fx_fe", "新基金发行", roll,
                              "按成立日期聚合募集份额(akshare fund_new_found_em)，取近90日窗口内"
                              "各发行日募集份额的滚动平均值(亿份)。"
                              "【数据限制】该接口仅回溯至 2023-01，2014-2022 无公开逐日发行份额数据，"
                              "故本卡历史分位仅基于约 3.8 年样本，跨时代可比性有限；"
                              "缓存中 2013/2018 两个孤立残点已剔除。",
                              reverse=False, unit="亿份",
                              desc="近90日窗口内各发行日的平均募集份额，反映单日新基金发行热度"
                              "(越高越亢奋)。注意这不是「日均发行份额」(合计÷90)，也不是窗口合计；"
                              "东财接口仅回溯至 2023-01，历史分位样本短于本页其他指标。"
                              "综合分历史已相应改为按当日可用指标等权，2023-02 前不含本指标。")
        return None
    except Exception as e:
        log(f"    [fx_fe] 计算失败: {e}")
        return None


def calc_pgjj_zsy(src):
    try:
        fi_idx = src["fi_idx"]
        if fi_idx is not None:
            r1y = fi_idx / fi_idx.shift(244) - 1.0  # 近1年收益
            r1y = r1y.dropna()
            pos = (r1y > 0).astype(float)
            ratio = pos.rolling(252, min_periods=60).mean() * 100
            ratio = ratio.dropna()
            ratio.name = "ratio"
            return make_panel("pgjj_zsy", "正收益偏股基金占比", ratio,
                              "代理指标：上证基金指数(sh000011)近1年收益率为正的天数占比(252日滚动)。原站用全市场偏股基金全样本，公开源无法精确复刻",
                              reverse=False, desc="近一年收益为正的偏股基金占比，越低越接近底部(代理指标)")
        return None
    except Exception as e:
        log(f"    [pgjj_zsy] 计算失败: {e}")
        return None


def calc_qschsl(src):
    try:
        turnover = src["turnover"]
        if turnover is not None:
            t = turnover[turnover.index <= TODAY].dropna()
            return make_panel("qschsl", "全市场换手率", t,
                              "交易所权威口径：(沪市成交额+深市成交额)÷(沪市总市值+深市总市值)×100%（数据源：上交所每日股票成交概况、深交所每日证券概况）；2022年前沪市无官方数据，用深市换手率×沪深稳定比例桥接",
                              reverse=False, desc="量价维度情绪指标，换手率越高交易越火热、情绪越亢奋，逼近极值可能预示筑顶或磨底")
        return None
    except Exception as e:
        log(f"    [qschsl] 计算失败: {e}")
        return None


def calc_pcr(src):
    try:
        pcr = src.get("pcr")
        if pcr is None:
            return None
        p = make_panel("pcr", "PCR", pcr,
                       "上交所ETF期权未平仓认沽合约数÷未平仓认购合约数(akshare option_daily_stats_sse，逐交易日抓取)，综合50ETF/300ETF/500ETF/科创50ETF共5个标的",
                       reverse=False, unit="", desc="认沽/认购持仓比。A股实证为顺周期：PCR与指数同向，处于低位时市场往往已在底部区域（后续收益更好），处高位时需谨慎。{@pcr_start} 以来，低 15% 分位未来 60 日平均 {@pcr_low60}%（{@pcr_low_n} 个样本、胜率 {@pcr_low_win}%），高 15% 分位 {@pcr_high60}%（{@pcr_high_n} 个样本、胜率 {@pcr_high_win}%），全历史基准 {@pcr_base60}%；数字随每次数据更新自动重算（重算于 {@as_of}）")
        if not p:
            return None
        # 卡片内切换标签用：默认综合口径与主线一致，两个风格分项只做展示，不进综合分。
        base_fields = {k: p[k] for k in ("name", "unit", "value", "score", "state", "state_level",
                                         "pct_all", "pct_3y", "pct_5y", "pct_10y",
                                         "source", "desc", "reverse")}
        base_fields["name"] = "综合(上交所ETF×5)"
        base_fields["history"] = list(p["history"])
        variants = {"all": base_fields}
        for key, meta in PCR_INDEX_KEYS.items():
            s = src.get(f"pcr_{key}")
            if s is None or len(s) < 20:
                continue
            vp = make_panel(f"pcr_{key}", f"PCR·{meta['name']}", s,
                            f"中金所{meta['name']}股指期权({meta['product']})未平仓认沽合约数÷未平仓认购合约数"
                            "（option_chain 日缓存优先，最新日直连中金所日行情；全部未到期合约逐日汇总）",
                            reverse=False, unit="",
                            desc=f"{meta['name']}股指期权持仓 PCR，与主线同为顺周期口径：低位往往对应底部区域，高位需谨慎。"
                                 "与综合口径的 ETF 期权、标的范围不同，绝对数值不宜跨标签直接比高低，请看各自历史分位。"
                                 "作为风格分项只用于观察，不计入综合情绪分。")
            if vp:
                variants[key] = vp
        p["variants"] = variants
        return p
    except Exception as e:
        log(f"    [pcr] 计算失败: {e}")
        return None


def calc_zzpgnh(src):
    try:
        fi_idx = src["fi_idx"]
        if fi_idx is not None:
            ann = (fi_idx / fi_idx.shift(3 * 244)) ** (1 / 3) - 1.0
            ann = ann.dropna() * 100
            ann.name = "ann"
            return make_panel("zzpgnh", "股基滚动年化收益", ann,
                              "代理指标：上证基金指数(sh000011)相对3年前(3×244=732个交易日)的年化收益率。原站用偏股型基金全样本，此处用基金指数代理",
                              reverse=False, desc="往前3年买入偏股基金并持有的年化收益，向下偏离均值可能是底部")
        return None
    except Exception as e:
        log(f"    [zzpgnh] 计算失败: {e}")
        return None


def calc_magic(src):
    try:
        hs300, bidx = src["hs300"], src["bidx"]
        if hs300 is not None and bidx is not None:
            j = hs300.index.intersection(bidx.index)
            h = hs300.loc[j]
            b = bidx.loc[j]
            ratio = (h / h.iloc[0]) / (b / b.iloc[0])
            ratio = ratio.dropna()
            ratio.name = "magic"
            return make_panel("magic", "神奇指标", ratio,
                              "代理指标：沪深300价格指数 ÷ 中债综合财富指数(财富总值)的归一化比价。原站用沪深300全收益vs偏债基金指数，此处用可公开获取的指数代理",
                              reverse=False, unit="", desc="股票与债券资产回报差：比价越低=股票相对债券越便宜=越接近底部，score 也越低（正向指标）。2026-11-24 修复：此前误设为反向，与风险溢价 rp 原始值相关 -0.90 却同向翻转，导致二者 score 完全对冲、互相抵消。")
        return None
    except Exception as e:
        log(f"    [magic] 计算失败: {e}")
        return None


# 注册表：新增综合分指标只需写一个 calc_* 并在此登记一行
METRIC_BUILDERS = [
    ("rp", calc_rp), ("dgz", calc_dgz), ("fx_fe", calc_fx_fe),
    ("pgjj_zsy", calc_pgjj_zsy), ("qschsl", calc_qschsl), ("pcr", calc_pcr),
    ("zzpgnh", calc_zzpgnh), ("magic", calc_magic),
]
METRIC_ORDER = [k for k, _ in METRIC_BUILDERS]

# 综合分权重（2026-11-24 复核调整）
# rp / magic / zzpgnh 三者原始序列同属「股债性价比」因子：修正 magic 方向后
# 两两相关 0.78~0.91，等权会让这一个因子独占总分的 37.5%，属重复计权。
# 故对该因子三者温和降权，其余指标维持 1.0；回测（底部信号未来60日）
# 胜率持平(60%)、平均收益 +2.51%→+2.55%，不改变底部识别能力。
METRIC_WEIGHTS = {
    "rp": 0.7, "magic": 0.7, "zzpgnh": 0.8,
}

# 研究结论回填到页面的「角色徽章」（2026-11-29 顶底状态标签审计）。
# 只影响展示：不改综合分、不改共振板、不改任何 calc_* 口径。
# level: A=跨周期/多指数较稳；B=候选或位置指标；C=状态依赖/机械/弱；D=观察项/未入审计。
RESEARCH_ROLES = {
    "below_net": {"role": "底部锚", "level": "A",
                  "note": "跨 2005-2026 与沪深300/中证500/1000 同向；2016+ C 0.635/D 0.573，长历史 C 0.663/D 0.584"},
    "margin_index": {"role": "底部候选", "level": "B",
                     "note": "2016+ C 0.683/D 0.708，2022+ 测试 C 0.762/D 0.722；但口径在全样本四选一选出，待独立 OOS"},
    "margin_growth": {"role": "观察项", "level": "D",
                      "note": "全样本分层 AUC 0.681，但 2022+ 测试 D 0.502、事件 D 0/3，未通过 OOS"},
    "margin_turnover": {"role": "同步·非择时", "level": "C",
                        "note": "顶均 82 / 底均 17 分位（滚动3年标尺），7 个大底无一读成顶；"
                                "但高分位组未来60日收益不更差，属状态刻画而非择时因子"},
    "margin_participation": {"role": "散户参与·弱逆向", "level": "C",
                             "note": "顶均 78.2 / 底均 25.5（滚动3年标尺），高分位组未来60日 −4.79%；"
                                     "样本自 2015-04（中证数据披露户数起），仅一轮牛熊；"
                                     "2026-12 方向性体检：低波动态条件 edge +30.8pp（2018H2 emergence、"
                                     "2021 起稳定，B2 滚动），D8 zz500 可转移 0.84×，"
                                     "A2 终考预登记 PRIMARY（~1.7 年可确证、待未来 OOS）"},
    "rp": {"role": "慢变量锚·非触发器", "level": "C",
           "note": "2016+ C 0.594/D 0.487；高十分位事件 33% vs 54%，低利率期高分位不可当底部；"
                   "2026-12 体检：高波动 h20 条件 2019 后 emergence（老数据近零），"
                   "A2 SECONDARY（8-10 年可确证）"},
    "erp_attrib": {"role": "慢变量锚·非触发器", "level": "C",
                   "note": "与 rp 同源（r=1.0），不能当独立证据；"
                           "2026-12 体检：高波动 h20 条件 2019 后 emergence，A2 SECONDARY；"
                           "条件格证据与 rp 共享（同源），不能加倍计"},
    "magic": {"role": "中段参考·极端尾失效", "level": "C",
              "note": "2016+ C 0.352/D 0.416；长历史 AUC 0.66 但极端十分位事件 12.5% vs 29.2%"},
    "hs300_rsi": {"role": "价格类·非独立", "level": "C",
                  "note": "2016+ C 0.125/D 0.092（低分位偏底）；价格动量变换，不能当独立确认"},
    "nhnl": {"role": "宽度类·状态依赖", "level": "C",
             "note": "低分位偏底；牛熊方向会反转，仅状态内可用"},
    "breadth_ma200": {"role": "宽度类·状态依赖", "level": "C",
                      "note": "顶部 C 0.646/分层 0.562；底部 0.354/分层 0.502（底部信号主要是价格）；"
                              "2026-12 体检：高波动态负格跨指数可转移且更强（zz500 −47.4/cyb −40.9，D8），"
                              "仅状态内可用维持"},
    "adv_ratio": {"role": "宽度类·状态依赖", "level": "C",
                  "note": "区间底弱有效；状态依赖"},
    "breadth_score": {"role": "宽度类·状态依赖", "level": "C",
                      "note": "顶部 C 0.734 接近价格基准 0.730；底部低分位有增量"},
    "mcclellan": {"role": "宽度类·状态依赖", "level": "C",
                  "note": "2016+ C 0.335/topC 0.603；宽度动能，状态依赖，不能给单一方向标签"},
    "qschsl": {"role": "量价类·状态依赖", "level": "C",
               "note": "顶部 C 0.647/分层 0.601；底部无稳定信号；"
                       "2026-12 体检：regime 敏感——2018-01/2023~2024-01 两段翻转（B2 滚动），"
                       "D8 唯一 hs300 特异候选，A2 降 MONITORING 只报轨迹不计确认"},
    "arms": {"role": "无稳定信号", "level": "D",
             "note": "2016+ C 0.463/topC 0.497；事件与分层均弱"},
    "etf300_ratio": {"role": "结构趋势·非增量", "level": "D",
                     "note": "C 0.614 但分层 0.524；底部信号主要是价格/趋势代理"},
    "pgjj_zsy": {"role": "无稳定信号", "level": "D",
                 "note": "2016+ C 0.457/topC 0.503"},
    "zzpgnh": {"role": "弱位置信号", "level": "C",
               "note": "C 0.413/topC 0.570；长端弱"},
    "dgz": {"role": "弱估值信号", "level": "C",
            "note": "C 0.587/分层 0.554；弱正；"
                    "2026-12 体检：confirm=0 态条件 +30.8pp 样本内、holdout +31.3 同号但 q 不过"
                    "——观察项（未入 A2）"},
    "a_pb": {"role": "月频·未入日频审计", "level": "D",
             "note": "月频，未进入 2016+ 日频矩阵；只作估值参考"},
    "fund_position": {"role": "周频·未入日频审计", "level": "D",
                      "note": "周频测算值，未进入日频矩阵"},
    "m1m2": {"role": "月频·未入日频审计", "level": "D",
             "note": "月频，未进入日频矩阵"},
    "repurchase": {"role": "月频·未入日频审计", "level": "D",
                   "note": "月频，未进入日频矩阵"},
    "holder_change": {"role": "月频·未入日频审计", "level": "D",
                      "note": "月频，未进入日频矩阵"},
    "fx_fe": {"role": "短历史·未入审计", "level": "D",
              "note": "2023 起，覆盖率不足，未进入 2016+ 矩阵"},
    "pcr": {"role": "短历史·未入审计", "level": "D",
            "note": "2021 起，覆盖率不足，未进入 2016+ 矩阵"},
    "composite": {"role": "位置·非择时", "level": "B",
                  "note": "长历史 C 0.66/D 0.69，但极端十分位事件提升有限；1-2 年尺度"},
    "crowding": {"role": "拥挤度参考", "level": "D",
                 "note": "当前在市股票池、轻微幸存者偏差；只作结构参考"},
}



# ---------------- 独立观察面板（均不计入综合分）----------------
def calc_compare_panel():
    """换手率·上交所官方口径（仅作口径对比）"""
    try:
        tss = fetch_turnover_sse()
        if tss is not None:
            tss = tss[tss.index <= TODAY].dropna()
            return make_panel(
                "qschsl_sse", "换手率·上交所官方口径", tss,
                "上交所官方每日股票换手率字段（成交额÷市价总值×100%），2022-01 起，全程同一口径、不拼接深市、不做系数换算。与上方全市场换手率由同一次抓取同步产出、日期严格对齐。用于与上方『全市场换手率』对比：上方为还原全市场量级的桥接口径，本项为原始沪市口径，数值系统性偏低但无拼接",
                reverse=False, unit="%",
                desc="【口径对比图】与上方全市场换手率对照：本图只用上交所官方换手率，2022年起口径统一、无深市桥接，因此2024年9月前后不出现拼接差异。数值为沪市单一市场口径，低于全市场属正常，主要用于观察形态与台阶变化，不参与综合情绪分。")
        return None
    except Exception as e:
        log(f"    [qschsl_sse] 计算失败: {e}")
        return None


def calc_crowding_panel():
    """交易拥挤度（前5%个股成交额占比），独立卡片"""
    try:
        cr = fetch_crowding()
        if cr is not None:
            cr = cr[cr.index <= TODAY].dropna()
            cp = make_panel(
                "crowding", "交易拥挤度（前5%个股成交额占比）", cr,
                "全A股票按每日成交额降序排列，前5%个股成交额之和÷全部A股成交额×100%。"
                "全A列表与个股历史成交额均取新浪公开接口(akshare)，逐日横截面自算，多进程抓取。"
                "股票池为当前在市A股（含北交所），已退市个股不在其中——早期年份存在轻微幸存者偏差，成交额总量偏低、拥挤度略偏高，近年影响可忽略。"
                "辅助指标HHI有效个股数、Top10%占比同表计算（见下方说明）",
                reverse=False, unit="%",
                desc="交易集中度/微观结构拥挤度（中金、广发研报与乐咕通用口径）。"
                "寓意：少数头部个股吃掉了全市场多少成交。越高=抱团越紧、结构越脆弱。"
                "经验阈值：<40%分散健康；40~50%集中度上升需关注；>50%结构风险信号。"
                "历史经验中高拥挤常对应阶段性高低点或风格切换，但不是单独择时信号。"
                "这是反向情绪指标，越高情绪分越高（越谨慎）。本卡片不计入综合情绪分。")
            if cp:
                try:
                    cdf = pd.read_csv(DATA / "mood_crowding.csv", parse_dates=True)
                    cdf["date"] = pd.to_datetime(cdf["date"])
                    cdf = cdf.set_index("date")
                    aux = []
                    for dt, r in cdf.iterrows():
                        if dt <= TODAY:
                            aux.append({"date": dt.strftime("%Y-%m-%d"),
                                        "top10": round(float(r["top10_ratio"]), 4),
                                        "eff_n": round(float(r["effective_n"]), 2)})
                    cp["auxiliary"] = aux
                except Exception:
                    pass
            return cp
        return None
    except Exception as e:
        log(f"    [crowding] 计算失败: {e}")
        return None


def calc_etf_ratio_panel():
    """头部300ETF占沪深300流通市值比例"""
    try:
        er = fetch_etf_ratio()
        if er is not None:
            er = er[er.index <= TODAY].dropna()
            mp = make_panel(
                "etf300_ratio", "头部300ETF占沪深300流通市值比例", er,
                "分子：三只上交所头部300ETF(510300/510310/510330)份额×单位净值之和(份额取上交所每日ETF规模表，净值取天天基金)；159919因深交所接口不可用未纳入。分母：沪深300流通市值(以指数点位×流通市值锚线性代理)。全程公开数据自算，不抓取乐咕成品数据",
                reverse=False, unit="%",
                desc="被动指数资金对沪深300的定价力量与拥挤度。2024年以来中央汇金等通过宽基ETF持续增持，头部300ETF规模快速膨胀，该比例趋势性抬升，反映被动资金对大盘核心资产边际定价权增强。该指标不含情绪方向判断，仅作市场结构观察，不参与综合情绪分。")
            if mp:
                mp["score_label"] = "历史分位"
                mp["score_hint"] = "（越高=被动资金占比越高）"
            return mp
        return None
    except Exception as e:
        log(f"    [etf300_ratio] 计算失败: {e}")
        return None


def calc_margin_panel():
    """融资余额 60 日增速（不含融券，独立卡片）"""
    try:
        d = fetch_margin()
        if d is None or "growth_60d" not in d.columns:
            return None
        s = d["growth_60d"].dropna()
        p = make_panel(
            "margin_growth", "融资余额60日增速", s,
            "融资余额相对 60 个交易日前的变动率(%)，取 akshare stock_margin_account_info（沪深两融账户统计，2012-09 起日更，接口一次返回全历史）；口径仅融资余额、不含融券余额。"
            "辅助观察：融资余额绝对规模、平均维持担保比例。",
            reverse=False, unit="%",
            desc="杠杆资金进出速度。增速快速上行=融资加杠杆、风险偏好抬升、情绪偏亢奋；增速转负且持续走低=主动去杠杆、常对应调整或底部区域。"
            "维持担保比例是杠杆安全垫，越低越接近强平压力区。本卡片为结构观察指标，不计入综合情绪分。")
        if p:
            bal = d["margin_bal"].dropna()
            mnt = d["maintenance_ratio"].dropna()
            p["score_label"] = "情绪分位"
            p["score_hint"] = "（越高=杠杆资金越亢奋）"
            p["aux_text"] = (f"辅助指标：融资余额 {bal.iloc[-1]:.0f} 亿元；"
                             f"平均维持担保比例 {mnt.iloc[-1]:.2f}%（越高=杠杆安全垫越厚，越低越接近强平压力区）。")
        return p
    except Exception as e:
        log(f"    [margin_growth] 计算失败: {e}")
        return None


def calc_margin_index_panel():
    """担保比例·安全垫缺口（水平口径）独立卡片，双轴叠加主图 + 缺口副图

    safety_gap(pp) = 750 交易日滚动中枢 − 当前平均维持担保比例。
    正值=担保比例低于近 3 年常态、杠杆安全垫偏薄、强平压力上升；负值=安全垫偏厚。
    方向为「越大越谨慎」，故 reverse=False，数值/分位/风险徽章一致。

    口径变更说明（2026-11-26）：原副图用「20 日变化的滚动回归残差」，差分把
    最有信息量的绝对水平差分掉了。实测该残差在 8 个历史大底的平均分位 85、
    在 5 个顶部平均 98（顶部反而更极端，区分度 −12）；改用水平缺口后底部 94、
    顶部 49，区分度 +45，历史底部出现明确极值。
    auxiliary 挂载担保比例/指数原值序列，供前端画上方双轴叠加图。
    """
    try:
        d = fetch_margin()
        if d is None or "safety_gap" not in d.columns:
            log("    [margin_index] 缺少 safety_gap 列，请先运行 build_margin.py")
            return None
        s = d["safety_gap"].dropna()
        if s.empty:
            return None
        p = make_panel(
            "margin_index", "两融担保比例·安全垫缺口", s,
            "akshare stock_margin_account_info（平均维持担保比例）与 index_zh_daily_sina（上证综指）。"
            "安全垫缺口 = 担保比例 750 交易日滚动中枢 − 当前担保比例（min_periods=250，"
            "仅用当日及以前数据，无前视偏差）；主图叠加上证综指收盘与 240% 维保警戒线。",
            reverse=False, unit="pp",
            desc="担保比例与指数高度同向（市值/负债的机械联动），主图双轴叠加用于观察同步性，"
            "并对维保低于 240% 的时段把指数线段标红、以虚线标出 240% 警戒线。"
            "副图改用水平口径的「安全垫缺口」=近 3 年滚动中枢 − 当前担保比例：正值=安全垫偏薄、"
            "强平压力上升，0 轴以上为压力区，用滚动中枢以规避担保比例中枢长期上移的口径漂移。"
            "早期版本用「20 日变化的回归残差」，实测在历史顶部比底部更极端（区分度 −12），"
            "无法作为顶底参照，故弃用；残差列仍保留在 CSV 中供对照。主副图缩放与竖向准星联动。"
            "本卡片为结构观察指标，不计入综合情绪分。")
        if p:
            p["score_label"] = "风险分位"
            p["score_hint"] = "（越高=安全垫越薄、强平压力越大）"
            aux = d[["maintenance_ratio", "sh_close", "mid_750", "safety_gap"]].dropna(
                subset=["maintenance_ratio", "sh_close"])
            p["auxiliary"] = [
                {"date": dt.strftime("%Y-%m-%d"),
                 "mnt": round(float(r.maintenance_ratio), 4) if pd.notna(r.maintenance_ratio) else None,
                 "sh": round(float(r.sh_close), 3) if pd.notna(r.sh_close) else None,
                 "mid": round(float(r.mid_750), 4) if pd.notna(r.mid_750) else None,
                 "gap": round(float(r.safety_gap), 4) if pd.notna(r.safety_gap) else None}
                for dt, r in aux.iterrows()
            ]
            last = s.iloc[-1]
            mnt = d["maintenance_ratio"].dropna()
            mid = d["mid_750"].dropna()
            bal = d["margin_bal"].dropna()
            p["aux_text"] = (f"当前担保比例 {mnt.iloc[-1]:.2f}%，近 3 年中枢 {mid.iloc[-1]:.2f}%，"
                             f"安全垫缺口 {last:+.2f}pp（正=低于中枢、偏薄）；"
                             f"融资余额 {bal.iloc[-1]:.0f} 亿元。")
        return p
    except Exception as e:
        log(f"    [margin_index] 计算失败: {e}")
        return None


def calc_margin_turnover_panel():
    """两融交易额占 A 股成交额比重（%）独立卡片

    2026-12-01 二次复核后替换掉「两融户均融资余额」卡：户均卡的分子（融资余额）
    与分母（有负债户数）同向周期、部分对冲，剩下的主要是名义规模与两融客户结构
    变迁，曲线被近年主导（top5% 有 106 天落在 2026 年），2025-04-07 那个大底还落在
    77.6 分位（把底读成顶），顶底区分度只有 53。

    本卡改用同源的 TRADE_AMT_RATIO：分子分母同为「元」（两融交易额 / A 股成交额），
    市场总市值的长期增长被约掉，跨时代可比；日频流量比又不吃存量累积。实测顶均 82
    分位、底均 17 分位（滚动 3 年标尺），7 个大底无一被读成顶。注意它刻画的是
    「杠杆资金参与度」，属同步/状态指标，不是前瞻择时因子：高分位组未来 60 日收益
    并不更差，别当反转信号用。

    reverse=False：数值越高=杠杆资金参与度越高、情绪越亢奋。
    """
    try:
        d = fetch_margin()
        if d is None or "trade_amt_ratio" not in d.columns:
            log("    [margin_turnover] 缺少 trade_amt_ratio 列，请先运行 build_margin.py")
            return None
        s = d["trade_amt_ratio"].dropna()
        p = make_panel(
            "margin_turnover", "两融交易额占A股成交额", s,
            "东财 datacenter RPTA_WEB_MARGIN_DAILYTRADE（columns=ALL）的 TRADE_AMT_RATIO，"
            "与 akshare stock_margin_account_info 同源；该接口的 akshare 封装只保留 13 列、"
            "把占比字段裁掉了，故 build_margin 直连同一接口取全字段（节流 + 重试）。",
            reverse=False, unit="%",
            desc="杠杆资金参与度：两融交易额 ÷ A 股交易额。分子分母同为成交金额，"
            "市场总市值的长期增长被约掉，是这批两融数据里跨时代最可比的一根。"
            "样本内 2014-15 那轮真实极端出现在这条线上（数据自 2012-09 起，不含 2007 那轮），越往上=杠杆资金主导定价越明显、"
            "情绪越亢奋、越接近需要减仓的区域。图上虚线为历史 95 分位与中位参考线。"
            "注意它是同步/状态指标而非前瞻因子：高分位组未来 60 日收益并不更差。"
            "本卡片为结构观察指标，不计入综合情绪分。")
        if p:
            win5 = s[s.index >= s.index.max() - pd.Timedelta(days=365 * 5)]
            p95, p50 = float(s.quantile(0.95)), float(s.quantile(0.5))
            p["mark_lines"] = [
                {"y": round(p95, 2), "label": f"历史95分位 {p95:.1f}%", "color": "#e8633a"},
                {"y": round(p50, 2), "label": f"历史中位 {p50:.1f}%"},
            ]
            p["score_label"] = "情绪分位"
            p["score_hint"] = "（越高=杠杆资金参与度越高）"
            peak, peak_dt = float(s.max()), s.idxmax()
            pct5 = float((win5 <= s.iloc[-1]).mean() * 100) if len(win5) > 20 else None
            txt = (f"当前 {s.iloc[-1]:.2f}%（融资余额 {d['margin_bal'].dropna().iloc[-1]:.0f} 亿元、"
                   f"两融余额占流通市值 "
                   f"{d['balance_ratio'].dropna().iloc[-1]:.2f}%）；"
                   f"历史中位 {p50:.1f}%、95 分位 {p95:.1f}%")
            if pct5 is not None:
                txt += f"，近 5 年分位 {pct5:.1f}%"
            txt += (f"；历史峰值 {peak:.2f}%（{peak_dt.strftime('%Y-%m-%d')}），"
                    f"当前距峰值 {(s.iloc[-1] / peak - 1) * 100:+.1f}%。")
            p["aux_text"] = txt
        return p
    except Exception as e:
        log(f"    [margin_turnover] 计算失败: {e}")
        return None


def calc_margin_participation_panel():
    """两融账户参与率（%）独立卡片 —— 「散户加杠杆」的可得口径

    2026-12-01 三次复核：用户指出「两融交易额占比」只反映市场整体杠杆参与度，
    没有「散户」概念。公开数据切不出账户资产分层，唯一能切出散户的是户数维度。
    实测四个户数派生的候选（滚动 3 年分位，顶 5 / 底 7）：

      part_rate    参与交易投资者 ÷ 两融投资者总数   顶 78.2 / 底 25.5，区分度 52.7
      per_chg60    户均融资余额 60 日变化率          顶 73.7 / 底 26.2，区分度 47.5
      new_acct     60 日新增户数 / 总户数（开户潮）  顶 43.2 / 底 25.6，区分度 17.6
      diverge      户数增速 − 余额增速               顶 23.4 / 底 73.2，方向反了

    开户潮最弱：牛市中期才想起来开户，等创天量时行情已走完（2024-10-08 那个顶
    只有 10 分位、2018-01-24 只有 5 分位）。「户数增速 − 余额增速」方向反了，因为
    暴跌时余额跌得比户数快，它实际是余额增速的镜像，不是散户指标。

    本卡取 part_rate：高分位组未来 60 日 −4.79%，是这批候选里唯一方向像样的，
    且「当日有多少比例的两融账户在动用杠杆」直击散户参与广度。
    reverse=False：越高=散户越活跃、越亢奋。
    """
    try:
        d = fetch_margin()
        if d is None or "part_rate" not in d.columns:
            log("    [margin_participation] 缺少 part_rate 列，请先运行 build_margin.py")
            return None
        s = d["part_rate"].dropna()
        p = make_panel(
            "margin_participation", "两融账户参与率", s,
            "东财 RPTA_WEB_MARGIN_DAILYTRADE：参与交易的投资者数量 ÷ 两融投资者总数"
            "（个人户数 + 机构户数）×100。分子分母都是户数，天然免疫名义规模漂移；"
            "与 akshare stock_margin_account_info 同源字段。",
            reverse=False, unit="%",
            desc="散户动用杠杆的广度：今天有多少比例的两融账户在动手。"
            "高=开户的、加杠杆的人都在场，散户情绪亢奋；低=无人问津，多对应调整末段或底部。"
            "它是公开数据里最接近「散户加杠杆」的可得口径——真正的账户资产分层（单笔金额分布）"
            "交易所与中证数据都不披露。与「两融交易额占成交额」分工：那张看成交里杠杆占多少（市场层面），"
            "这张看有多少散户在动（账户层面）。图上虚线为历史 95 分位与中位参考线。"
            "本卡片为结构观察指标，不计入综合情绪分。")
        if p:
            p95, p50 = float(s.quantile(0.95)), float(s.quantile(0.5))
            p["mark_lines"] = [
                {"y": round(p95, 2), "label": f"历史95分位 {p95:.2f}%", "color": "#e8633a"},
                {"y": round(p50, 2), "label": f"历史中位 {p50:.2f}%"},
            ]
            p["score_label"] = "情绪分位"
            p["score_hint"] = "（越高=散户越活跃）"
            txt = (f"当前 {s.iloc[-1]:.2f}%：两融账户里今天只有 {s.iloc[-1]:.2f}% 在动用杠杆；"
                   f"历史中位 {p50:.2f}%、95 分位 {p95:.2f}%。")
            if "per_chg60" in d.columns and d["per_chg60"].notna().any():
                pc = d["per_chg60"].dropna()
                txt += (f"对照「户均加杠杆速度」{pc.iloc[-1]:+.2f}%"
                        f"（每户融资余额 60 日变化）：速度为正=在加杠杆，"
                        f"为负=在去杠杆。两者同高才是「散户集体上杠杆」。")
            p["aux_text"] = txt
        return p
    except Exception as e:
        log(f"    [margin_participation] 计算失败: {e}")
        return None


def calc_breadth_panel():
    """全A站上 200 日均线占比；同卡叠加 60/30 日均线宽度辅助线。"""
    try:
        d = fetch_breadth()
        if d is None or "pct_above_ma200" not in d.columns:
            return None
        s = d["pct_above_ma200"].dropna()
        p = make_panel(
            "breadth_ma200", "全A站上200日均线占比", s,
            "逐日横截面：当日收盘价 > 自身200日均线的个股数 ÷ 当日有效股票数 ×100%。"
            "全A列表取新浪实时行情，个股收盘价取新浪 stock_zh_a_hist_sina（未复权，除权跳空对横截面统计影响有限），"
            "多进程逐只缓存到 data/breadth_prices/ 后自算。同卡辅助线为 60 日/30 日均线宽度，使用同一批上市满 200 日的股票。",
            reverse=False, unit="%",
            desc="市场宽度/趋势参与度。高（>70%）=普涨、趋势强、情绪偏热；低（<20%）=普跌、超卖，历史上常对应底部区域。"
            "宽度背离（指数创新高但占比走低）往往提示涨势由少数权重股支撑、内部动能转弱。本卡片不计入综合情绪分。")
        if p:
            s60 = d["pct_above_ma60"].dropna()
            s30 = d["pct_above_ma30"].dropna() if "pct_above_ma30" in d.columns else None
            p["score_label"] = "情绪分位"
            p["score_hint"] = "（越高=市场越普涨）"
            aux = []
            for dt, row in d.iterrows():
                aux.append({
                    "date": dt.strftime("%Y-%m-%d"),
                    "ma60": round(float(row["pct_above_ma60"]), 2) if pd.notna(row.get("pct_above_ma60")) else None,
                    "ma30": round(float(row["pct_above_ma30"]), 2) if "pct_above_ma30" in d.columns and pd.notna(row.get("pct_above_ma30")) else None,
                })
            p["auxiliary"] = aux
            p["aux_lines"] = [{"field": "ma60", "name": "站上60日均线占比", "color": "#8b5cf6"}]
            if s30 is not None and len(s30):
                p["aux_lines"].append({"field": "ma30", "name": "站上30日均线占比", "color": "#16a34a"})
            cur30 = float(s30.iloc[-1]) if s30 is not None and len(s30) else None
            txt = (f"主曲线=站上200日均线占比；辅助指标：站上60日均线占比 {s60.iloc[-1]:.1f}%"
                   + (f"；站上30日均线占比 {cur30:.1f}%" if cur30 is not None else "")
                   + f"；当日有效股票 {int(d['n_stocks'].iloc[-1])} 只（需上市满200个交易日）。"
                   + "30日宽度参考阈值 10%：2025-01-13 8.1%、2025-04-07 6.7%、2026-03-23 9.7% 均曾触及；"
                   + "仅作阶段性底部观察，不单独构成买卖建议。")
            p["aux_text"] = txt
        return p
    except Exception as e:
        log(f"    [breadth_ma200] 计算失败: {e}")
        return None


def calc_pb_panel():
    """全A市净率中位数（月频，新建，独立卡片）"""
    try:
        d = fetch_pb()
        if d is None or "pb_median" not in d.columns:
            return None
        s = d["pb_median"].dropna()
        p = make_panel(
            "a_pb", "全A市净率中位数（月频）", s,
            "全A个股 PB 的中位数，取 akshare stock_a_all_pb（乐咕乐股，2005 起月频，约 263 个月点，接口一次返回全历史）。"
            "辅助序列：等权平均 PB。注意与日频指标不同频，区间切换按数据点计。",
            reverse=False, unit="倍",
            desc="全市场估值中枢。PB 处于低分位=整体便宜、长期赔率较好；高分位=估值偏贵。"
            "中位数比整体法 PB 更不易被少数超大市值股拉动，等权平均则对小盘股更敏感，两者背离可观察风格分化。"
            "本卡片为估值结构观察，不含情绪方向判断，不计入综合情绪分。")
        if p:
            eq = d["pb_equal_weight"].dropna()
            p["freq"] = "monthly"
            p["score_label"] = "历史分位"
            p["score_hint"] = "（越高=估值越贵）"
            p["aux_text"] = (f"辅助指标：等权平均 PB {eq.iloc[-1]:.2f} 倍；"
                             f"共 {len(s)} 个月度数据点（月频，非日频）。")
        return p
    except Exception as e:
        log(f"    [a_pb] 计算失败: {e}")
        return None


# ---------------- 顶底信号明细卡（独立观察，均不计入综合分）----------------
def _aux_rows(d, fields):
    """扩展序列 -> 前端 auxiliary 数组（与图表主序列按日期对齐）。"""
    rows = []
    for dt, r in d.iterrows():
        if dt > TODAY:
            continue
        row = {"date": dt.strftime("%Y-%m-%d")}
        for f in fields:
            v = r.get(f)
            row[f] = round(float(v), 3) if pd.notna(v) else None
        rows.append(row)
    return rows


def calc_below_net_panel():
    """破净率：历次大底峰值同步出现的硬指标。"""
    try:
        d = _read_frame("below_net")
        if d is None or "below_net_ratio" not in d.columns:
            return None
        s = d["below_net_ratio"].dropna()
        p = make_panel(
            "below_net", "破净率（全A破净个股占比）", s,
            "破净个股数 ÷ 全A上市公司数 ×100%，取 akshare stock_a_below_net_asset_statistics（乐咕乐股，2005-01 起日频，一次返回全历史）。"
            "破净率越高=资产折价越极端，按年度峰值自动取历史前 4 大底：{@bn_peaks}（截至 {@bn_as_of}，随数据更新重算）。",
            reverse=True, unit="%",
            desc="A股顶底判断中底部指示最硬的单指标：市场愿意以低于净资产的价格卖出大量公司，通常意味着系统性的极度悲观。"
            "但它给的是赔率不是时点——破净率可以在高位维持数月，且顶部预测力明显弱于底部。"
            "外部口径（如东财财富号）因子公司剔除规则不同可能与本序列有 1~2 个百分点差异，比较时需注意口径。")
        if p:
            p["score_label"] = "底部信号分位"
            p["score_hint"] = "（越高=越接近历史底部）"
            parts = []
            for label, a, b in [("2005年998点", "2005-01-01", "2005-12-31"),
                                ("2008年1664点", "2008-09-01", "2008-12-31"),
                                ("2018年2440点", "2018-10-01", "2019-01-31"),
                                ("2024年2635点", "2024-01-01", "2024-03-31")]:
                x = s[(s.index >= a) & (s.index <= b)]
                if len(x):
                    parts.append(f"{label} {x.max():.1f}%")
            p["aux_text"] = ("历次大底峰值：" + "、".join(parts) +
                             f"；当前 {s.iloc[-1]:.2f}%（破净 {int(d['below_net_asset'].iloc[-1])} 家 / "
                             f"全A {int(d['total_company'].iloc[-1])} 家）。")
        return p
    except Exception as e:
        log(f"    [below_net] 计算失败: {e}")
        return None


def calc_nhnl_panel():
    """新高新低差：创60日新高家数 - 新低家数，观察下跌动能是否衰竭。"""
    try:
        d = _read_frame("breadth_extra")
        if d is None or "nh_nl" not in d.columns:
            return None
        s = d["nh_nl"].dropna()
        p = make_panel(
            "nhnl", "新高新低差（NH-NL）", s,
            "逐日横截面：创 60 日新高个股占比 − 创 60 日新低个股占比（%）。"
            "复用 data/breadth_prices/ 下 5547 只个股未复权收盘价，零网络请求自算；"
            "辅助线为创新高/创新低家数占比。",
            reverse=False, unit="%",
            desc="市场内部动能最直观的宽度指标。大幅为负=普跌、抛压广泛；由极负值收敛往往是下跌动能衰竭的早期迹象。"
            "顶底关键看背离：指数创 60 日新低而 NH-NL 不再创新低，说明下跌只剩少数权重股贡献；"
            "指数创新高而 NH-NL 走低则提示涨势收窄。背离判定见「顶底共振信号板」。")
        if p:
            p["score_label"] = "情绪分位"
            p["score_hint"] = "（越低=抛压越广泛）"
            p["auxiliary"] = _aux_rows(d, ["new_high", "new_low"])
            p["aux_lines"] = [
                {"name": "创新高占比", "field": "new_high", "color": "#e8633a"},
                {"name": "创新低占比", "field": "new_low", "color": "#5b8ff9"},
            ]
            p["aux_text"] = (f"辅助：当前创新高 {d['new_high'].iloc[-1]:.2f}%、"
                             f"创新低 {d['new_low'].iloc[-1]:.2f}%；"
                             f"当日有效股票 {int(d['n_stocks'].iloc[-1])} 只（需上市满 60 个交易日）。")
        return p
    except Exception as e:
        log(f"    [nhnl] 计算失败: {e}")
        return None


def calc_adv_panel():
    """涨跌家数占比 + 20日动量广度 + 均线多头排列 + 腾落线变化。"""
    try:
        d = _read_frame("breadth_extra")
        if d is None or "adv_ratio" not in d.columns:
            return None
        s = d["adv_ratio"].dropna()
        p = make_panel(
            "adv_ratio", "上涨家数占比与动能广度", s,
            "逐日横截面：收盘价高于前一日收盘的个股占比（%）。辅助线：近 20 日收益为正的个股占比、"
            "MA5>MA20>MA60 多头排列个股占比，三条序列同为 0~100% 可同轴比较。数据源同 NH-NL 卡片。",
            reverse=False, unit="%",
            desc="短周期参与度。上涨家数占比持续偏低=普跌；若指数横盘或反弹而该比例与 20 日动量广度同步回升，"
            "说明内部修复是全面的而非少数权重拉动。腾落线(ADL)为每日净广度的累计值，绝对值无意义，"
            "重点看它是否与指数同步创新低——不同步即为底部动能背离。")
        if p:
            p["score_label"] = "情绪分位"
            p["score_hint"] = "（越低=越普跌）"
            p["auxiliary"] = _aux_rows(d, ["mom20_ratio", "ma_bull"])
            p["aux_lines"] = [
                {"name": "20日动量广度", "field": "mom20_ratio", "color": "#8b5cf6"},
                {"name": "多头排列占比", "field": "ma_bull", "color": "#5b8ff9"},
            ]
            ad = d["ad_line"].dropna()
            chg = float(ad.iloc[-1] - ad.iloc[-61]) if len(ad) > 60 else float("nan")
            p["aux_text"] = (f"辅助：20 日动量广度 {d['mom20_ratio'].iloc[-1]:.2f}%、"
                             f"多头排列占比 {d['ma_bull'].iloc[-1]:.2f}%；"
                             f"腾落线近 60 交易日累计变化 {chg:+.1f} 个百分点"
                             f"（当前 {ad.iloc[-1]:.1f}，负值持续扩大=广度仍在恶化）。")
        return p
    except Exception as e:
        log(f"    [adv_ratio] 计算失败: {e}")
        return None


def calc_tech_panel():
    """沪深300 RSI14 + BIAS20：短期超卖/超买与均线乖离。"""
    try:
        d = _read_frame("tech")
        if d is None or "rsi14" not in d.columns:
            return None
        s = d["rsi14"].dropna()
        p = make_panel(
            "hs300_rsi", "沪深300 RSI14（超卖/超买）", s,
            "Wilder RSI(14)，取新浪沪深300价格指数收盘价(sh000300)自算；辅助信息给出 BIAS20=(收盘/MA20−1)×100% "
            "与 MA20/MA60 相对位置。用固定 30/70 阈值作参考线，历史分位用于观察极端程度。",
            reverse=False, unit="",
            desc="短期动量极端值。<30 为超卖、>70 为超买，但强势趋势中 RSI 可长期钝化，"
            "单独用阈值抄底/逃顶容易被趋势碾过；与宽度、破净率等结构性指标共振时参考价值更高。"
            "BIAS20 为负说明指数在 20 日均线下方，负值越深短期跌幅越急。")
        if p:
            p["score_label"] = "情绪分位"
            p["score_hint"] = "（越低=越超卖）"
            p["mark_lines"] = [
                {"y": 30, "label": "30 超卖线", "color": "#2aa876"},
                {"y": 70, "label": "70 超买线", "color": "#e8633a"},
            ]
            last = d.iloc[-1]
            p["aux_text"] = (f"辅助：BIAS20 {last['bias20']:+.2f}%（收盘 {last['hs300']:.2f} / "
                             f"MA20 {last['ma20']:.2f} / MA60 {last['ma60']:.2f}）；"
                             f"收盘{'高于' if last['hs300'] > last['ma20'] else '低于'}MA20，"
                             f"{'高于' if last['hs300'] > last['ma60'] else '低于'}MA60。")
        return p
    except Exception as e:
        log(f"    [hs300_rsi] 计算失败: {e}")
        return None


# ---------------- 新增观察卡：机构 / 宏观流动性 / 产业资本 ----------------
def calc_fund_position_panel():
    """公募基金股票仓位（周频，2017-12 起）。"""
    try:
        d = _read_frame("fund_position")
        if d is None or "position" not in d.columns:
            return None
        p = make_panel("fund_position", "公募基金股票仓位",
                       d["position"].dropna(),
                       "乐咕乐股 fund_stock_position_lg（akshare），周频，2017-12 起，一次返回全历史。"
                       "仓位为第三方用基金净值回归测算的估计值，并非季报披露的真实持仓比例。",
                       reverse=False, unit="%",
                       desc="机构已经加了多少仓。高仓位=弹药消耗充分、增量买盘有限，历史上常对应情绪偏热与"
                       "阶段性高位；低仓位=现金充裕、潜在买盘足，多对应底部区域。注意这是测算值，"
                       "不同机构口径可差 1~3 个百分点，且历史起点为 2017-12，样本短于本页其他指标。")
        if p:
            p["freq"] = "weekly"
            p["score_label"] = "历史分位"
            p["score_hint"] = "（越高=机构越满仓）"
            p["auxiliary"] = _aux_rows(d, ["ma_12w", "chg_4w"])
            p["aux_lines"] = [{"name": "12周均线", "field": "ma_12w", "color": "#5b8ff9"}]
            r = d.iloc[-1]
            chg = f"{r['chg_4w']:+.2f}pp" if pd.notna(r["chg_4w"]) else "—"
            ma = f"{r['ma_12w']:.2f}%" if pd.notna(r["ma_12w"]) else "—"
            p["aux_text"] = (f"近 4 周仓位变化 {chg}，12 周均线 {ma}；"
                             f"历史区间 {d['position'].min():.2f}~{d['position'].max():.2f}%（{len(d)} 期周频样本）。")
        return p
    except Exception as e:
        log(f"    [fund_position] 计算失败: {e}")
        return None


def calc_m1m2_panel():
    """M1-M2 剪刀差（月频，2008-01 起）。"""
    try:
        d = _read_frame("m1m2")
        if d is None or "gap" not in d.columns:
            return None
        p = make_panel("m1m2", "M1-M2 剪刀差（资金活化）", d["gap"].dropna(),
                       "东方财富 macro_china_money_supply_em（akshare），月频，2008-01 起一次返回全历史；"
                       "gap = M1 同比 − M2 同比（百分点），辅助线为 M1/M2 同比与 3 月均值。",
                       reverse=False, unit="pp",
                       desc="M1 以企业活期存款为主，M2 还含居民储蓄与定期存款。剪刀差走阔或由负转正，"
                       "说明资金「活化」、流入实体与风险资产，历史上常领先或同步于股市行情；深度为负"
                       "说明资金沉淀、风险偏好低，多对应底部区域。央行 2024 年起调整过 M1 统计范围"
                       "（纳入个人活期存款与非银支付备付金），前后绝对值不完全可比，请以历史分位与方向为主。")
        if p:
            p["freq"] = "monthly"
            p["score_label"] = "历史分位"
            p["score_hint"] = "（越高=资金越活化）"
            p["auxiliary"] = _aux_rows(d, ["m1_yoy", "m2_yoy", "gap_ma3"])
            p["aux_lines"] = [
                {"name": "M1同比", "field": "m1_yoy", "color": "#e8633a"},
                {"name": "M2同比", "field": "m2_yoy", "color": "#5b8ff9"},
            ]
            p["mark_lines"] = [{"y": 0, "label": "0 资金活化分界", "color": "#2aa876"}]
            r = d.iloc[-1]
            p["aux_text"] = (f"当前 M1 {r['m1_yoy']:.2f}% / M2 {r['m2_yoy']:.2f}%，剪刀差 {r['gap']:+.2f}pp"
                             f"（3 月均值 {r['gap_ma3']:+.2f}pp）；历史区间 "
                             f"{d['gap'].min():.2f}~{d['gap'].max():.2f}pp，共 {len(d)} 个月点。")
        return p
    except Exception as e:
        log(f"    [m1m2] 计算失败: {e}")
        return None


def calc_repurchase_panel():
    """A股回购规模（月频，2015-01 起）。"""
    try:
        d = _read_frame("repurchase")
        col = f"plan_amt_roll{REPURCHASE_ROLL}"
        if d is None or col not in d.columns:
            return None
        p = make_panel("repurchase", f"A股回购规模（滚动{REPURCHASE_ROLL}月）",
                       d[col].dropna(),
                       "东方财富 stock_repurchase_em（akshare），5811 条回购方案按(代码,起始日)去重后"
                       "按月聚合；主口径为计划回购金额（上下限均值）的 12 个月滚动合计，辅助线为已回购金额。",
                       reverse=False, unit="亿元",
                       desc="回购是产业资本用真金白银表达「自家股票便宜」的行为，规模放量常出现在市场底部"
                       "或政策鼓励期（2018Q4、2024 年回购增持再贷款），是底部/转折的辅助证据。"
                       "局限：计划金额为预案区间中值、未必全部实施；已回购金额按方案起始月归档而非实际实施月；"
                       "金额未经市值归一化，长期有规模膨胀趋势，故以历史分位与相对变化为主，不宜跨时代比绝对值。")
        if p:
            p["freq"] = "monthly"
            p["score_label"] = "历史分位"
            p["score_hint"] = "（越高=产业资本越认可低估）"
            done_col = f"done_amt_roll{REPURCHASE_ROLL}"
            p["auxiliary"] = _aux_rows(d, [done_col])
            p["aux_lines"] = [{"name": f"已回购金额({REPURCHASE_ROLL}月)", "field": done_col, "color": "#5b8ff9"}]
            r = d.iloc[-1]
            p["aux_text"] = (f"当前滚动 {REPURCHASE_ROLL} 月计划回购 {r[col]:.1f} 亿、"
                             f"其中已实施 {r[done_col]:.1f} 亿；当月新披露预案 {int(r['n_plans'])} 家。"
                             f"历史峰值 {d[col].max():.1f} 亿，区间切换按数据点计（月频）。")
        return p
    except Exception as e:
        log(f"    [repurchase] 计算失败: {e}")
        return None


def calc_holder_change_panel():
    """重要股东增减持（月频，2015-01 起）。紧邻回购卡片，同属产业资本行为。"""
    try:
        d = _read_frame("holder_change")
        col = f"net_amt_roll{HOLDER_CHANGE_ROLL}"
        inc_col = f"inc_amt_roll{HOLDER_CHANGE_ROLL}"
        dec_col = f"dec_amt_roll{HOLDER_CHANGE_ROLL}"
        sec_col = f"sec_amt_roll{HOLDER_CHANGE_ROLL}"
        if d is None or col not in d.columns:
            return None
        p = make_panel("holder_change", f"重要股东增减持（滚动{HOLDER_CHANGE_ROLL}月净额）",
                       d[col].dropna(),
                       "东方财富「股东增减持」公告 RPT_SHARE_HOLDER_INCREASE，按公告日归档（PIT 可见）；"
                       f"金额 = |变动股数|(万股) × 变动时收盘价 / 10000 估算（亿元），滚动 {HOLDER_CHANGE_ROLL} 月合计。"
                       "辅助线为增持/减持总额；接口含大宗交易与协议划转，并非全部为二级市场买卖。",
                       reverse=False, unit="亿元",
                       desc="重要股东（大股东/董监高）的净增减持是产业资本对自家股票估值的直接表态："
                       "净增持放量多见于市场底部或政策鼓励期，净减持放量多见于估值偏高、行情亢奋阶段。"
                       "与紧邻的「A股回购规模」互补——回购是公司自己买回股份，增减持是股东买卖，"
                       "主体不同、信号可相互印证。")
        if p:
            p["freq"] = "monthly"
            p["score_label"] = "历史分位"
            p["score_hint"] = "（越高=产业资本净买入越强）"
            p["auxiliary"] = _aux_rows(d, [inc_col, dec_col, sec_col])
            p["aux_lines"] = [
                {"name": f"增持总额({HOLDER_CHANGE_ROLL}月)", "field": inc_col, "color": "#e8633a"},
                {"name": f"减持总额({HOLDER_CHANGE_ROLL}月)", "field": dec_col, "color": "#5b8ff9"},
            ]
            r = d.iloc[-1]
            total = float(r[inc_col] + r[dec_col])
            sec_pct = (float(r[sec_col]) / total * 100) if total else 0.0
            p["aux_text"] = (
                f"当前滚动 {HOLDER_CHANGE_ROLL} 月净增持 {r[col]:.1f} 亿"
                f"（增持 {r[inc_col]:.1f} / 减持 {r[dec_col]:.1f} 亿），"
                f"其中仅二级市场成交约占 {sec_pct:.0f}%，其余为大宗交易与协议划转/内部转让；"
                f"当月已披露 {int(r['n_records'])} 笔（未完结月，滚动值会继续抬升）。"
                f"历史区间 {d[col].min():.1f} ~ {d[col].max():.1f} 亿，区间切换按数据点计（月频）。"
            )
        return p
    except Exception as e:
        log(f"    [holder_change] 计算失败: {e}")
        return None


# ---------------- 新增观察卡：阿姆氏指标与市场宽广度体系 ----------------
def _volx_context(d, share):
    """放量倍数 + 「同广度日」中位对照。

    广度越极端，另一侧只剩少数高换手大票，原始倍数不可跨日直接比较
    （实测 adv_share>90 的交易日 dec_volx 中位 1.26，adv_share 30~50 仅 0.85），
    因此一律连同同组基准一起给，否则 1.19 会被误读成历史高位。
    """
    if "dec_volx" not in d.columns or "up_volx" not in d.columns:
        return ""
    cur = d.iloc[-1]
    dec, upv = cur["dec_volx"], cur["up_volx"]
    if not (pd.notna(dec) and pd.notna(upv)):
        return ""
    now = float(share.iloc[-1])
    band = (share - now).abs() <= 10.0
    pool_d = d.loc[band, "dec_volx"].dropna()
    pool_u = d.loc[band, "up_volx"].dropna()
    head = (f"【量能背离】下跌股当日成交额 {dec:.2f}×其前20日均额、上涨股 {upv:.2f}×"
            f"（1.0=持平自身常态）")
    if len(pool_d) < 20 or len(pool_u) < 20:
        return head + "；同广度样本不足，仅给原始倍数。"
    md, mu = float(pool_d.median()), float(pool_u.median())
    if dec < md and upv < mu:
        tag = "两侧都低于同类=缩量普涨，家数普涨不等于资金进场"
    elif dec >= md and upv < mu:
        tag = "下跌组相对放量、上涨组相对缩量=普涨缺量，留意高位派发"
    elif dec < md:
        tag = "下跌组缩量、上涨组放量=资金仍在进攻"
    else:
        tag = "两侧都高于同类=放量对攻，分歧加剧"
    return (head + f"；同广度日（上涨占比 {max(0.0, now - 10):.0f}~{min(100.0, now + 10):.0f}%）中位 "
            f"{md:.2f}× / {mu:.2f}×（n={min(len(pool_d), len(pool_u))}），{tag}。")


def _trin_context(d, share):
    """TRIN + 「同广度日」分位对照（与 _volx_context 同 ±10pp 口径）。

    全历史分位把「广度本身抬高 TRIN」的结构性偏倚混在里面：上涨占比
    60~70% 的日子 TRIN 中位已是 1.04，而 <20% 仅 0.53。因此除非同时给
    同广度分位，否则 1.3 这种值会被误读成极端。今天（64%）全历史分位
    84、但同广度分位仅约 80、未破 90 分位——偏高但非失真。
    """
    if "trin_vol" not in d.columns:
        return ""
    val = d.iloc[-1]["trin_vol"]
    if not pd.notna(val):
        return ""
    now = float(share.iloc[-1])
    band = (share - now).abs() <= 10.0
    pool = d.loc[band, "trin_vol"].dropna()
    if len(pool) < 20:
        return "；同广度样本不足，仅给全历史分位。"
    pct = float((pool <= float(val)).mean() * 100)
    med, q90 = float(pool.median()), float(pool.quantile(0.9))
    if pct >= 90:
        tag = "已破同类 90 分位，属同广度内的极端偏高"
    elif pct >= 70:
        tag = "偏高但未破 90 分位，量略偏向下跌股"
    elif pct <= 10:
        tag = "已破同类 10 分位，属同广度内的极端偏低"
    elif pct <= 30:
        tag = "偏低，量略偏向上涨股"
    else:
        tag = "处于同类中枢附近"
    return (f"【同广度对照】上涨占比 {max(0.0, now - 10):.0f}~{min(100.0, now + 10):.0f}% 的 "
            f"{len(pool)} 个同类日 TRIN 中位 {med:.2f}、90 分位 {q90:.2f}，"
            f"今天 {float(val):.3f} 排在第 {pct:.0f} 分位——{tag}。")


def _arms_lead(r, now_share):
    """一句话定性：先说「是不是极端单边失真日」，再说「单日跳升还是趋势」。

    避免读者把全历史分位直接读成恐慌/超卖；具体数字交给 base 与
    _trin_context / _volx_context，这里只定性、不重复数字。
    """
    if 20.0 <= now_share <= 80.0:
        regime = f"上涨占比 {now_share:.1f}% 属中间带（20%~80%），非极端单边失真日"
    elif now_share > 80.0:
        regime = f"上涨占比 {now_share:.1f}% 属普涨失真带（>80%），TRIN 被家数比机械抬高"
    else:
        regime = f"上涨占比 {now_share:.1f}% 属普跌失真带（<20%），TRIN 被家数比机械压低"
    direction = "量略偏向下跌股" if float(r["trin_vol"]) > 1 else "量略偏向上涨股"
    if pd.notna(r.get("trin10")) and float(r["trin10"]) < 1 < float(r["trin_vol"]):
        persist = "且 10 日平滑仍 <1，属单日跳升而非趋势"
    elif pd.notna(r.get("trin10")) and float(r["trin10"]) > 1 and float(r["trin_vol"]) > 1:
        persist = "且 10 日平滑也在 1 以上，偏向下跌股已持续多日"
    else:
        persist = ""
    return f"【今日定性】{regime}；TRIN>1 只是{direction}{('，' + persist) if persist else ''}。"


def _trin_fwd_context(d, share):
    """条件→前瞻概率：把 TRIN 固定成优先级互斥的规则表，命中第一条即给结论。

    标尺是中证1000（TRIN 按家数统计，主体是中小市值，沪深300 是错标尺）；
    沪深300 只作对照。规则顺序（先持续、后单日，缩量压过单日偏高）：
      1. trin10>=1.5 持续极高 → 偏强（样本小，只作分布记录）
      2. trin_vol>=2.0 单日极高 → 偏强
      3. 中间带(20~80%) 且 trin_vol>1 且 dec/up_volx 双双 <1 → 两侧缩量，20 日偏弱
      4. trin10>1.0 持续偏高 → 温和偏强
      5. trin10<0.7 持续偏低 → 短线偏弱、20 日偏强
      6. 中间带且 trin_vol>1.2 → 轻微偏强
      7. 其余 → 无明确倾向
    概率只报「20 日窗口已完结」的同类日：n、次日/5 日/20 日均值与下跌率。
    """
    try:
        cols = ("trin_vol", "trin10", "dec_volx", "up_volx")
        if any(c not in d.columns for c in cols):
            return ""
        cur = d.iloc[-1]
        if not all(pd.notna(cur[c]) for c in cols):
            return ""
        zz_p = DATA / "index_px" / "sh000852.csv"
        if not zz_p.exists():
            return ""
        zz = pd.read_csv(zz_p, parse_dates=["date"]).set_index("date")["close"].sort_index()
        px = zz.reindex(d.index).ffill()
        fwd = pd.DataFrame(index=d.index)
        for k in (1, 5, 20):
            fwd[f"z{k}"] = px.shift(-k) / px - 1
        hs_txt = ""
        hs_p = DATA / "mood_hs300.csv"
        if hs_p.exists():
            hs = pd.read_csv(hs_p, parse_dates=["date"]).set_index("date")["hs300"].sort_index()
            hp = hs.reindex(d.index).ffill()
            for k in (1, 20):
                fwd[f"h{k}"] = hp.shift(-k) / hp - 1
        nonx = (share >= 20.0) & (share <= 80.0)
        rules = [
            ("持续极高 TRIN10>=1.5", d["trin10"] >= 1.5, "中证1000 偏强"),
            ("单日极高 TRIN>=2.0", d["trin_vol"] >= 2.0, "中证1000 偏强"),
            ("中间带 TRIN>1 且两侧放量倍数<1（缩量）",
             nonx & (d["trin_vol"] > 1.0) & (d["dec_volx"] < 1.0) & (d["up_volx"] < 1.0),
             "短线中性、20 日偏弱"),
            ("持续偏高 TRIN10>1.0", d["trin10"] > 1.0, "中证1000 温和偏强"),
            ("持续偏低 TRIN10<0.7", d["trin10"] < 0.7, "短线偏弱、20 日偏强"),
            ("中间带单日 TRIN>1.2", nonx & (d["trin_vol"] > 1.2), "轻微偏强"),
        ]
        hit_i = next((i for i, (_, m, _) in enumerate(rules) if bool(m.iloc[-1])), None)
        if hit_i is None:
            mask = pd.Series(True, index=d.index)
            for _, m, _ in rules:
                mask &= ~m.fillna(False)
            name, verdict = "未命中以上极端/持续条件", "无明确倾向"
        else:
            name, _, verdict = rules[hit_i]
            mask = rules[hit_i][1].fillna(False)
        pool = fwd[mask & fwd["z20"].notna()].dropna(subset=["z1", "z5", "z20"])
        if len(pool) < 20:
            return ""
        n = len(pool)
        txt = (f"【中证1000前瞻】命中「{name}」→ {verdict}：历史 {n} 个同类日"
               f"（20 日窗口已完结），次日下跌率 {(pool['z1'] < 0).mean() * 100:.1f}%"
               f"（均值 {pool['z1'].mean() * 100:+.2f}%）、5 日均值 {pool['z5'].mean() * 100:+.2f}%"
               f"、20 日下跌率 {(pool['z20'] < 0).mean() * 100:.1f}%"
               f"（均值 {pool['z20'].mean() * 100:+.2f}%）")
        if "h20" in fwd and len(pool):
            hpool = fwd[mask & fwd["h20"].notna()].dropna(subset=["h1", "h20"])
            if len(hpool) >= 20:
                hs_txt = (f"；沪深300 同条件 20 日下跌率 {(hpool['h20'] < 0).mean() * 100:.1f}%"
                          f"（均值 {hpool['h20'].mean() * 100:+.2f}%）")
        if n < 40:
            txt += "；样本偏小，只作分布记录"
        return txt + hs_txt + "。"
    except Exception:
        return ""


def calc_arms_panel():
    """阿姆氏指标 TRIN：两套口径 + 10 日平滑 + 极端单边日诊断 + 放量倍数。"""
    try:
        d = _read_frame("arms")
        if d is None or "trin_vol" not in d.columns:
            return None
        p = make_panel("arms", "阿姆氏指标 TRIN（Arms Index）", d["trin_vol"].dropna(),
                       "复用 data/breadth_prices/(5547 只未复权收盘价) 与 data/crowding_amounts/(成交额) "
                       "按日对齐自算，零个股请求。TRIN=(涨家数/跌家数)÷(涨股总成交量/跌股总成交量)，"
                       "代数上等价于「平均每只下跌股成交量 ÷ 平均每只上涨股成交量」；"
                       "主序列为经典成交量口径(amount/close 反推股数)，辅助线含 10 日平滑与成交额口径。",
                       reverse=False, unit="",
                       desc="Richard Arms 1967 年的量能分配指标：TRIN>1 表示平均每只下跌股的成交量大于上涨股，"
                       "<1 表示上涨股平均放量。它衡量的是「量在涨跌两组之间的分配」，不是全市场抛压总量。"
                       "A 股齐涨齐跌特征明显，家数比在极端单边日失去上界，会让 TRIN 机械失真："
                       "极端普跌日家数比趋近 0 → TRIN 偏低（并非买盘强劲，而是少数上涨股吸走成交叠加全面失血）；"
                       "极端普涨日家数比放大 → TRIN 偏高（并非恐慌抛售，而是上涨家数太多、单只上涨股量能被摊薄）。"
                       "因此教科书「>2 = 恐慌超卖/底部机会、<0.5 = 买盘过热」在 A 股不可机械套用，"
                       "务必同时看上涨家数占比与指数位置；10 日平滑(蓝虚线)能降噪但不能消除该结构性偏差。"
                       "辅助读法「放量倍数」dec_volx/up_volx = 该侧当日成交额 ÷ 同批股票各自前20日均额"
                       "（1.0=持平），是某一侧相对自身常态的时序水平，与 TRIN 的横截面分配正交；"
                       "它同样受广度影响（普涨日下跌组天然偏向高换手大票），必须与同广度日中位对照读。")
        if p:
            p["score_label"] = "历史分位"
            p["score_hint"] = "（越高=跌股平均量相对越大，极端单边日会失真）"
            p["auxiliary"] = _aux_rows(d, ["trin10", "trin"])
            p["aux_lines"] = [
                {"name": "TRIN 10日平滑", "field": "trin10", "color": "#5b8ff9"},
                {"name": "成交额口径 Dollar TRIN", "field": "trin", "color": "#8b5cf6"},
            ]
            p["mark_lines"] = [
                {"y": 0.5, "label": "0.5 低位参考", "color": "#e8633a"},
                {"y": 1.0, "label": "1.0 均衡", "color": "#2aa876"},
                {"y": 2.0, "label": "2.0 高位参考", "color": "#2aa876"},
            ]
            r = d.iloc[-1]
            base = (f"当前成交量口径 {r['trin_vol']:.3f}、10 日平滑 {r['trin10']:.3f}、"
                    f"成交额口径 {r['trin']:.3f}；上涨/下跌量比 {r['adv_vol_ratio']:.3f}、"
                    f"上涨股量占比 {r['up_vol_share']:.2f}%、上涨 {int(r['n_adv'])} 家 / "
                    f"下跌 {int(r['n_dec'])} 家。两套口径中位均为 "
                    f"{d['trin_vol'].median():.3f}，1%/99% 分位 "
                    f"{d['trin_vol'].quantile(.01):.3f}/{d['trin_vol'].quantile(.99):.3f}。")
            # 极端单边日诊断：TRIN 高位究竟是恐慌抛售还是普涨日家数比放大，
            # 用全历史构成与最近一次实例让用户可自行核对图上任意一个尖峰。
            share = d["n_adv"] / (d["n_adv"] + d["n_dec"]) * 100
            hi = d[d["trin_vol"] > 2.0]
            hs = share.reindex(hi.index)
            eup = d.index[(share > 80) & (d["trin_vol"] > 2.0)]
            diag = ""
            if len(hi):
                diag += (f"【极端单边日诊断】全历史 TRIN>2 共 {len(hi)} 日，其中上涨家数占比 >80% 的"
                         f"普涨日 {int((hs > 80).sum())} 日、<20% 的恐慌日 {int((hs < 20).sum())} 日"
                         "——高位极值主要由家数比放大驱动，并非恐慌抛售。")
            if len(eup):
                dt, rr = eup[-1], d.loc[eup[-1]]
                diag += (f"最近一次「普涨却 TRIN>2」：{dt.strftime('%Y-%m-%d')} "
                         f"TRIN={rr['trin_vol']:.3f}、上涨占比 {share.loc[dt]:.1f}%、"
                         f"涨 {int(rr['n_adv'])} / 跌 {int(rr['n_dec'])} 家，"
                         "此类日不可按「超卖底部」解读。")
            p["aux_text"] = (_arms_lead(r, float(share.iloc[-1])) + base + diag
                             + _trin_context(d, share) + _trin_fwd_context(d, share)
                             + _volx_context(d, share))
        return p
    except Exception as e:
        log(f"    [arms] 计算失败: {e}")
        return None


def calc_breadth_score_panel():
    """市场宽广度综合指标：6 维宽度分位等权合成 + Zweig 推力线。"""
    try:
        d = _read_frame("breadth_advance")
        if d is None or "breadth_score" not in d.columns:
            return None
        p = make_panel("breadth_score", "市场宽广度综合指标", d["breadth_score"].dropna(),
                       "复用 mood_breadth.csv 与 mood_breadth_extra.csv：站上MA200/MA60占比、NH-NL、"
                       "上涨家数占比、20日动量广度、多头排列占比，各自取全历史 expanding 分位后等权合成 0~100；"
                       "辅助线为 Zweig Breadth Thrust 的 10 日 EMA。零网络请求。",
                       reverse=False, unit="",
                       desc="把多个宽度维度压成一个可跨时代比较的读数：高=普涨、内部健康、情绪偏热；"
                       "低=普跌、内部动能枯竭，常对应底部区域。相比单一「站上 200 日线占比」，"
                       "综合分不易被某一口径的除权跳空或行业结构带偏，但也因此更平滑、更滞后。"
                       "紫虚线为宽度推力 EMA10：由 ≤40% 在 10 日内快速升破 61.5% 是经典的底部反转确认信号。")
        if p:
            p["score_label"] = "历史分位"
            p["score_hint"] = "（越高=内部越健康）"
            p["auxiliary"] = _aux_rows(d, ["bt_ema"])
            p["aux_lines"] = [{"name": "宽度推力 EMA10", "field": "bt_ema", "color": "#8b5cf6"}]
            p["mark_lines"] = [
                {"y": 20, "label": "20 宽度冰点", "color": "#2aa876"},
                {"y": 80, "label": "80 普涨过热", "color": "#e8633a"},
            ]
            r = d.iloc[-1]
            hits = d.index[d["bt_signal"] == 1]
            recent = f"，最近一次 {hits[-1].date()}" if len(hits) else ""
            p["aux_text"] = (f"当前宽度综合分 {r['breadth_score']:.2f} / 100；"
                             f"宽度推力 EMA10 {r['bt_ema']:.2f}%（确认线 61.5%，起点 40%）；"
                             f"当日净广度 {r['net_pct']:+.2f}pp（涨 {int(r['n_adv'])} / 跌 {int(r['n_dec'])} 家）。"
                             f"Zweig 推力历史触发 {len(hits)} 次{recent}。")
        return p
    except Exception as e:
        log(f"    [breadth_score] 计算失败: {e}")
        return None


def calc_mcclellan_panel():
    """McClellan Oscillator / Summation（归一化净广度的 EMA19−EMA39）。"""
    try:
        d = _read_frame("breadth_advance")
        if d is None or "mcc_osc" not in d.columns:
            return None
        p = make_panel("mcclellan", "麦克莱伦摆动指标（市场宽广度动能）", d["mcc_osc"].dropna(),
                       "由逐股涨跌家数算净广度占比(涨−跌)/有效股票数×100，再取 EMA19 − EMA39 得摆动值；"
                       "Summation Index 为其累计和。数据源同宽度扩展包，零网络请求。",
                       reverse=False, unit="pp",
                       desc="经典 McClellan 用净涨跌「家数」，但 A 股上市公司数由 2015 年约 2800 增至 2026 年"
                       "约 5500，绝对家数量纲随时代膨胀、阈值无法跨时代比较，故此处改用占比(百分点)。"
                       "摆动值上穿 0 = 短期买盘转强，深度负值后收敛常是下跌动能衰竭的早期迹象；"
                       "Summation 是长期趋势，与指数背离时提示内部参与度不足。")
        if p:
            p["score_label"] = "历史分位"
            p["score_hint"] = "（越高=短期动能越强；不是当日涨跌家数）"
            p["auxiliary"] = _aux_rows(d, ["net_pct"])
            p["aux_lines"] = [{"name": "当日净广度", "field": "net_pct", "color": "#5b8ff9"}]
            p["mark_lines"] = [{"y": 0, "label": "0 多空分界", "color": "#2aa876"}]
            r = d.iloc[-1]
            chg = r["mcc_sum"] - d["mcc_sum"].iloc[-61] if len(d) > 60 else float("nan")
            p["aux_text"] = (f"当前摆动值 {r['mcc_osc']:+.2f}pp、Summation {r['mcc_sum']:.1f}"
                             f"（近 60 交易日变化 {chg:+.1f}）；当日净广度 {r['net_pct']:+.2f}pp。"
                             f"摆动值历史区间 {d['mcc_osc'].min():.1f} ~ {d['mcc_osc'].max():.1f}pp。")
        return p
    except Exception as e:
        log(f"    [mcclellan] 计算失败: {e}")
        return None


SIGNAL_BUILDERS = [
    ("below_net", calc_below_net_panel),
    ("nhnl", calc_nhnl_panel),
    ("adv_ratio", calc_adv_panel),
    ("hs300_rsi", calc_tech_panel),
    ("arms", calc_arms_panel),
    ("breadth_score", calc_breadth_score_panel),
    ("mcclellan", calc_mcclellan_panel),
]


def build_signal_panels():
    out = {}
    for key, fn in SIGNAL_BUILDERS:
        p = fn()
        if p:
            out[key] = p
    return out


MACRO_BUILDERS = [
    ("etf300_ratio", calc_etf_ratio_panel),
    ("margin_growth", calc_margin_panel),
    ("margin_index", calc_margin_index_panel),
    ("margin_turnover", calc_margin_turnover_panel),
    ("margin_participation", calc_margin_participation_panel),
    ("breadth_ma200", calc_breadth_panel),
    ("a_pb", calc_pb_panel),
    ("erp_attrib", calc_erp_attrib_panel),
    ("fund_position", calc_fund_position_panel),
    ("m1m2", calc_m1m2_panel),
    ("repurchase", calc_repurchase_panel),
    # 与回购并列：同属产业资本行为，紧邻排放便于对照
    ("holder_change", calc_holder_change_panel),
]


def build_macro_panels():
    out = {}
    for key, fn in MACRO_BUILDERS:
        p = fn()
        if p:
            out[key] = p
    return out


# ---------------- 综合情绪分 ----------------
def _weighted_mean(values, keys, weights):
    """按 METRIC_WEIGHTS 加权平均；缺失指标按当日可用者重新归一化（不重新分配缺席者的权重）。"""
    w = np.array([weights.get(k, 1.0) for k in keys], dtype=float)
    v = np.array([values[k] for k in keys], dtype=float)
    denom = w.sum()
    return float(np.average(v, weights=w)) if denom > 0 else 50.0


def _iso_week(d) -> tuple[int, int]:
    """ISO (year, week)；Windows/POSIX 的 date/Timestamp 都兼容。"""
    iso = pd.Timestamp(d).isocalendar()
    return int(iso[0]), int(iso[1])


def weekly_view(daily_comp: pd.Series, as_of, calendar=None) -> list[dict]:
    """把日频综合分压成周频视图：已完结周保留周五周期标签，最后一周用真实末日。

    与旧 `resample("W-FRI")` 的区别只在最后一周：
      - 旧实现把当前周（如 11-30 所在周）标到未来周五 12-04；
      - 新实现最后一周用实际最后交易日，并用官方日历判断 partial；
      - 已完结周保留周五标签，避免 364 个历史周标签/下游统计被改写；
      - 最后一周若周五休市（如 2026-06-18 后的 06-19），用 06-18 且 partial=false。
    """
    if daily_comp is None or not len(daily_comp):
        return []
    s = daily_comp.copy()
    s.index = pd.to_datetime(s.index)
    s = s[~s.index.duplicated(keep="last")].sort_index().dropna()
    as_of_ts = pd.Timestamp(as_of)
    s = s[s.index <= as_of_ts]
    if not len(s):
        return []

    cal = pd.to_datetime(list(calendar)) if calendar is not None else pd.DatetimeIndex([])
    cal = cal[~cal.duplicated()].sort_values()
    week_keys = [_iso_week(d) for d in s.index]
    as_of_key = _iso_week(as_of_ts)
    out: list[dict] = []
    for key in sorted(set(week_keys)):
        sub = s[[k == key for k in week_keys]]
        dt = sub.index.max()
        if key == as_of_key:
            date_txt = dt.strftime("%Y-%m-%d")
            week_days = [x for x in cal if _iso_week(x) == key]
            if week_days:
                partial = bool(max(week_days) > as_of_ts)
            else:
                # 日历缺失时的保守兜底：周五及以后视为完结，周一至周四视为未完结。
                partial = bool(as_of_ts.weekday() < 4)
        else:
            # 已完结周用 ISO 周五作为周期标签（可能是节假日）；历史口径不变。
            date_txt = pd.Timestamp.fromisocalendar(
                int(key[0]), int(key[1]), 5).strftime("%Y-%m-%d")
            partial = False
        out.append({"date": date_txt,
                    "score": round(float(sub.loc[dt]), 2),
                    "partial": partial})
    return out


def build_composite(panels, as_of=None, calendar=None):
    """当前值 = data_date 当日综合分；历史 = 每日可用面板加权平均后的周频视图。

    2026-11-24 复核修复：
      - magic（股/债比价）方向由「反向」纠正为「正向」。它与 rp 原始值相关 -0.90，
        此前同向翻转导致两者 score 完全对冲，相当于白白浪费 25% 的权重。
      - rp/magic/zzpgnh 属同一「股债性价比」因子（修正后相关 0.78~0.91），
        等权会让单一因子占 37.5%，故三者温和降权（0.7/0.7/0.8），其余保持 1.0。
    2026-11-20 复核修复：此前用 common_start = max(各面板起点) 裁历史，
    而「新基金发行」的数据源只回溯到 2023-01，把整条综合分历史截到 2023-02，
    白白丢掉其余 7 个指标二十多年的历史。现改为「当日至少 4 个指标有效即出分」，
    早期为少指标口径，并用 composite.meta 明确标注口径变化点，不伪装成 8 指标全程可比。
    2026-12 P2：当前值取 comp.loc[data_date]（不是 panels 当前值另算），
    历史用 weekly_view 的真实末日；计算失败直接抛错，不发布半成品。
    """
    composite_parts = {k: p["score"] for k, p in panels.items()}
    composite = round(_weighted_mean(composite_parts, list(composite_parts), METRIC_WEIGHTS), 2) if composite_parts else 50.0
    comp_hist = []
    meta = {"n_metrics": len(panels), "history_start": None, "full_start": None,
            "min_metrics": 4, "weights": {k: METRIC_WEIGHTS.get(k, 1.0) for k in panels},
            "label": "week_end_friday_compat",
            "last_week_label": "actual_last_trade_day",
            "note": "综合分为加权平均：rp/magic/zzpgnh 因同属股债性价比因子各降权至 0.7/0.7/0.8，"
                    "其余指标权重 1.0（2026-11-24 起）。magic 方向由反向纠正为正向。"
                    "历史按「当日已有数据的指标加权」计算：早期部分指标尚未发布，参与指标少于 8 个，"
                    "与当前口径不完全可比；全指标齐备后才是固定权重。当前值始终为全部有效指标加权。"}
    try:
        score_series = {}
        for k, p in panels.items():
            s = pd.Series(
                [h["pct"] for h in p["history"]],
                index=pd.to_datetime([h["date"] for h in p["history"]]),
            ).dropna()
            if p["reverse"]:
                s = 100 - s
            score_series[k] = s
        df = pd.DataFrame(score_series).sort_index()
        keys = list(df.columns)
        n_avail = df.notna().sum(axis=1)          # ffill 前：用于判断是否够指标出分
        w = np.array([METRIC_WEIGHTS.get(k, 1.0) for k in keys], dtype=float)
        # 先 ffill 再加权：分子分母都基于同一份 ffill 后的数据，避免口径错配
        filled = df.ffill()
        avail_w = filled.notna().mul(w).sum(axis=1)
        num = (filled * w).sum(axis=1, min_count=1)
        comp = (num / avail_w.where(avail_w > 0)).where(n_avail >= meta["min_metrics"]).dropna()
        if as_of is not None:
            comp = comp[comp.index <= pd.Timestamp(as_of)]
        if not len(comp):
            raise ValueError("综合分历史为空")
        full = n_avail[n_avail >= len(panels)]
        meta["full_start"] = full.index.min().strftime("%Y-%m-%d") if len(full) else None
        meta["history_start"] = comp.index.min().strftime("%Y-%m-%d") if len(comp) else None
        score_date = comp.index.max()
        if as_of is not None:
            ts = pd.Timestamp(as_of)
            score_date = ts if ts in comp.index else comp.index[comp.index <= ts].max()
        composite = round(float(comp.loc[score_date]), 2)
        comp_hist = weekly_view(comp, as_of if as_of is not None else score_date, calendar)
        meta["score_date"] = score_date.strftime("%Y-%m-%d")
        meta["history_end"] = comp_hist[-1]["date"] if comp_hist else None
        meta["partial"] = comp_hist[-1]["partial"] if comp_hist else None
        log(f"    综合分历史: {comp.index.min().date()} ~ {score_date.date()}, {len(comp_hist)}周点；"
            f"当前分 {composite} @ {meta['score_date']}；"
            f"全{len(panels)}指标齐备自 {meta['full_start']}")
    except Exception as e:
        log(f"    综合分历史计算失败: {e}")
        raise RuntimeError(f"综合分历史计算失败，拒绝发布半成品: {e}") from e
    return composite, comp_hist, meta


# ---------------- 输出 ----------------
def hs300_close_series():
    """供前端「同分位历史前瞻收益」使用的沪深300收盘价交易日序列。

    复用 build_fear_greed.py 已落盘的 mood_hs300.csv（2002 起全历史），零网络请求。
    前端按 date 查找该日及之后第 20/60 个交易日的收盘价，用于给每个分项的
    「当前分位在历史上意味着什么」提供可核查的描述性统计。
    """
    try:
        h = pd.read_csv(DATA / "mood_hs300.csv", parse_dates=["date"]).dropna()
        h = h[h["date"] <= pd.Timestamp(TODAY)].sort_values("date")
        h = h[h["date"].notna()]
        return [[d.strftime("%Y-%m-%d"), round(float(v), 3)]
                for d, v in zip(h["date"], h["hs300"])]
    except Exception as e:
        log(f"    [hs300_close] 读取失败，前瞻统计将不可用: {e}")
        return []


MIN_PANELS = 4


def ensure_min_panels(panels, n: int = MIN_PANELS) -> None:
    """有效指标面板少于 n 时拒绝发布，避免综合分静默退化成 50（中性）。"""
    if len(panels) < int(n):
        raise RuntimeError(f"有效指标面板 {len(panels)} < {int(n)}")


def last_data_date(panels, macro_panels, signal_panels, turning_panel, hs300) -> str:
    """产物真正的数据末日：取各面板 history、共振板、沪深300 的最大日期。

    2026-11-30 修复：此前写 TODAY（构建日），周末/假日会把页面“数据截至”显示成
    非交易日。这里不再依赖构建时间，只有全部来源都缺失时才回退到市场时钟。
    """
    dates: list[str] = []
    for coll in (panels, macro_panels, signal_panels):
        for p in (coll or {}).values():
            if not isinstance(p, dict):
                continue
            h = p.get("history") or []
            if h and isinstance(h[-1], dict) and h[-1].get("date"):
                dates.append(str(h[-1]["date"]))
    if isinstance(turning_panel, dict) and turning_panel.get("data_date"):
        dates.append(str(turning_panel["data_date"]))
    if hs300:
        dates.append(str(hs300[-1][0]))
    if not dates:
        try:
            from workbench.clock import clock

            return clock().last_closed().isoformat()
        except Exception:
            return TODAY.strftime("%Y-%m-%d")
    return max(dates)


# ---------------- 动态历史结论 ----------------
# 原先 desc / 页面说明里写死了「PCR 低15%分位未来60日 +2.6%」「破净率历次大底
# 24.4%/14.1%/...」「TRIN>2 绝大多数是普涨日」等结论，它们会随数据累积失真
# （2026-11-20 复核时 PCR 实际已变成 +1.12% / -1.17%）。改为每次构建重算，
# 以扁平字典写入 D.facts，前端用 {@key} 占位符替换，零额外网络请求。
def _fwd_bucket(points, lo, hi, dates, vals, gap=20, wins=(20, 60)):
    """按 PIT 分位区间取历史观测日，间隔 gap 交易日去重，需完整前瞻窗口。"""
    import bisect
    n = len(vals)
    acc = {w: [] for w in wins}
    if n < max(wins) + 1:
        return {w: {"n": 0, "avg": None, "win": None} for w in wins}
    last = -10 ** 9
    for q in points:
        v = q.get("pct")
        if v is None or not (lo <= v <= hi):
            continue
        i = bisect.bisect_left(dates, q["date"])
        if i >= n or dates[i] != q["date"] or i + max(wins) >= n or i - last < gap:
            continue
        for w in wins:
            acc[w].append((vals[i + w] / vals[i] - 1.0) * 100.0)
        last = i
    return {w: {"n": len(a),
                "avg": round(float(np.mean(a)), 2) if a else None,
                "win": round(float(np.mean([x > 0 for x in a]) * 100), 1) if a else None}
            for w, a in acc.items()}


def _signed(x, digits=2):
    return "—" if x is None else ("+" if x >= 0 else "") + f"{x:.{digits}f}"


def build_facts(panels, signal_panels):
    """随数据自动重算的历史结论，供前端 {@key} 替换。"""
    facts = {"as_of": TODAY.strftime("%Y-%m-%d")}
    try:
        h = pd.read_csv(DATA / "mood_hs300.csv", parse_dates=["date"]).dropna().sort_values("date")
        dates = [d.strftime("%Y-%m-%d") for d in h["date"]]
        vals = [float(v) for v in h["hs300"]]
    except Exception as e:
        log(f"    [facts] 沪深300序列不可用: {e}")
        dates, vals = [], []
    n = len(vals)

    # 全历史基准：每 20 交易日取样
    base = {w: [] for w in (20, 60)}
    for i in range(0, n - 60, 20):
        for w in base:
            base[w].append((vals[i + w] / vals[i] - 1.0) * 100.0)
    facts["pcr_base20"] = _signed(round(float(np.mean(base[20])), 2) if base[20] else None)
    facts["pcr_base60"] = _signed(round(float(np.mean(base[60])), 2) if base[60] else None)
    facts["pcr_base_n"] = len(base[60])

    # ① PCR 低 / 高 15% 分位的未来收益（原写死 +2.6% / -3.5%）
    p = panels.get("pcr")
    if p and n and p.get("history"):
        hp = p["history"]
        lo = _fwd_bucket(hp, 0, 15, dates, vals)
        hi = _fwd_bucket(hp, 85, 100, dates, vals)
        facts.update({
            "pcr_start": hp[0]["date"],
            "pcr_low_n": lo[60]["n"], "pcr_high_n": hi[60]["n"],
            "pcr_low20": _signed(lo[20]["avg"]), "pcr_low60": _signed(lo[60]["avg"]),
            "pcr_high20": _signed(hi[20]["avg"]), "pcr_high60": _signed(hi[60]["avg"]),
            "pcr_low_win": "—" if lo[60]["win"] is None else f"{lo[60]['win']:.1f}",
            "pcr_high_win": "—" if hi[60]["win"] is None else f"{hi[60]['win']:.1f}",
        })

    # ② 破净率历次大底峰值：按年度最大值自动取前 4，不再人工写年份与数值
    bn = signal_panels.get("below_net")
    if bn and bn.get("history"):
        s = pd.Series({pd.Timestamp(q["date"]): float(q["value"])
                       for q in bn["history"] if q.get("value") is not None})
        if len(s):
            yearly = s.groupby(s.index.year).max()
            top = yearly.sort_values(ascending=False).head(4).sort_index()
            facts["bn_peaks"] = " / ".join(f"{int(y)}年 {v:.1f}%" for y, v in top.items())
            facts["bn_as_of"] = bn["history"][-1]["date"]

    # ③ TRIN>2 的成因分布（普涨日 / 普跌日），直接读 build_arms 的零请求产物
    try:
        a = pd.read_csv(DATA / "mood_arms.csv", parse_dates=["date"])
        g = a[a["trin_vol"] > 2]
        eu = int((g["adv_share"] > 80).sum())
        pa = int((g["adv_share"] < 20).sum())
        nn = len(g)
        share = round(eu / nn * 100, 1) if nn else 0.0
        start = a["date"].min().strftime("%Y-%m-%d")
        facts.update({
            "arms_n": nn, "arms_euphoria": eu, "arms_panic": pa,
            "arms_euphoria_share": share, "arms_start": start,
            "arms_as_of": a["date"].max().strftime("%Y-%m-%d"),
            "arms_sentence": (f"本页 {start} 起全历史 TRIN>2 的 {nn} 个交易日中，"
                              f"普涨日 {eu} 个（{share}%）、普跌日 {pa} 个"),
        })
    except Exception as e:
        log(f"    [facts] 阿姆氏分布不可用: {e}")

    log(f"    [facts] 动态结论: PCR低档60日 {facts.get('pcr_low60','—')}% / "
        f"高档 {facts.get('pcr_high60','—')}%；破净峰值 {facts.get('bn_peaks','—')}；"
        f"TRIN>2 共 {facts.get('arms_n','—')} 日")
    return facts


# ---------------- 首屏 summary（W6 Phase C：载荷压缩） ----------------
# 完整产物 mood_data.js 保留给 legacy/回滚；首屏只带降采样后的历史，控制 payload。
# 抽点规则：最近 SUMMARY_TAIL_DAILY 个日点逐日保留（页面“近20日变化/历史回放”按数组取点），
# 更早历史等距抽点。只改变采样密度，不改变任何数值/口径/当前读数。
SUMMARY_HISTORY_LIMIT = 450
SUMMARY_TAIL_DAILY = 21
# 这些面板的 auxiliary 必须保留完整（不降采样）：
# - margin_index：副图 gap 逐日序列被 tests.frontend_contract 断言，且主副图联动按日期对齐；
# - mcclellan：卡片「当日净广度分位」由 auxiliary 全历史 ranking 现算，抽样会改动读数。
SUMMARY_AUX_FULL_KEYS = frozenset({"margin_index", "mcclellan"})


def _downsample(hist, limit=SUMMARY_HISTORY_LIMIT):
    if not isinstance(hist, list) or len(hist) <= limit:
        return hist
    # 最近 21 个日点必须逐日保留（页面“近20日变化”按数组取点）；
    # 只对更早历史等距降采样，避免改变当前读数/近期变化。
    tail_n = min(SUMMARY_TAIL_DAILY, len(hist))
    head, tail = hist[:-tail_n], hist[-tail_n:]
    step = max(1, (len(head) + max(1, limit - tail_n) - 1) // max(1, limit - tail_n))
    out_h = head[::step] + tail
    return out_h


def _summarize_holder(p):
    """就地降采样一个面板/序列容器（history / variants / auxiliary），只抽点不改数值。"""
    if not isinstance(p, dict):
        return
    if "history" in p:
        n0 = len(p["history"])
        p["history"] = _downsample(p["history"])
        p["n_history"] = n0
        p["history_step"] = round(n0 / max(1, len(p["history"])), 2)
    # PCR 标签页嵌套面板同样降采样，避免首屏 JS 体积暴涨；尾 21 点保留。
    for vp in ((p.get("variants") or {}).values()):
        if isinstance(vp, dict) and "history" in vp:
            n1 = len(vp["history"])
            vp["history"] = _downsample(vp["history"])
            vp["n_history"] = n1
            vp["history_step"] = round(n1 / max(1, len(vp["history"])), 2)
    # auxiliary 也是首屏载荷大头（图表辅助线/副图）；同样抽点，但保留必要面板全量。
    aux = p.get("auxiliary")
    if isinstance(aux, list) and aux and p.get("key") not in SUMMARY_AUX_FULL_KEYS:
        n2 = len(aux)
        p["auxiliary"] = _downsample(aux)
        p["n_auxiliary"] = n2
        p["auxiliary_step"] = round(n2 / max(1, len(p["auxiliary"])), 2)


def build_summary(out):
    """从完整产物生成首屏 summary（只降采样，不改任何数值）。"""
    summary = copy.deepcopy(out)
    for group in ("panels", "macro_panels", "signal_panels"):
        for p in summary.get(group, {}).values():
            _summarize_holder(p)
    for key in ("crowding_panel", "turning_panel", "compare_panel"):
        _summarize_holder(summary.get(key))
    summary["payload"] = "summary"
    summary["summary"] = {"history_limit": SUMMARY_HISTORY_LIMIT,
                          "history_tail_daily": SUMMARY_TAIL_DAILY,
                          "full_file": "mood_data.js"}
    return summary


def write_summary(out=None):
    """写首屏 mood_summary；out 为空时读已落盘 mood_data.json 重刷（零网络纯派生）。

    单独重刷入口（不重跑整套采集/计算）：python -m workbench.pipeline.mood_core
    """
    if out is None:
        out = json.loads((DATA / "mood_data.json").read_text(encoding="utf-8"))
    n, _ = write_json_js("mood_summary", build_summary(out), "MOOD_DATA")
    log(f"summary 首屏载荷 {n / 1024:.0f}KB（每序列历史限制 {SUMMARY_HISTORY_LIMIT} 点）")
    return n


def write_output(panels, compare_panel, macro_panels, crowding_panel,
                 signal_panels, turning_panel, composite, comp_hist, comp_meta, t0,
                 data_date=None, hs_close=None):
    # 研究角色徽章：只挂展示元数据，不改任何数值/口径
    for coll in (panels, macro_panels, signal_panels):
        for k, p in coll.items():
            r = RESEARCH_ROLES.get(k)
            if r:
                p["research_role"] = r
    if isinstance(crowding_panel, dict) and "crowding" in RESEARCH_ROLES:
        crowding_panel["research_role"] = RESEARCH_ROLES["crowding"]
    hs_close = hs_close if hs_close is not None else hs300_close_series()
    if data_date is None:
        data_date = last_data_date(panels, macro_panels, signal_panels,
                                   turning_panel, hs_close)
    try:
        from workbench.clock import clock

        expected = clock().last_closed().isoformat()
        if data_date != expected:
            log(f"[data_date] 实际数据末日 {data_date}，最近收盘交易日 {expected}（以实际为准）")
    except Exception:
        pass
    facts = build_facts(panels, signal_panels)
    facts["as_of"] = data_date
    out = {
        "schema_version": 1,
        "generated_at": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data_date": data_date,
        "composite_date": comp_meta.get("score_date", data_date),
        "composite": {"score": composite, "state": state_of(composite)[0],
                      "date": comp_meta.get("score_date", data_date),
                      "history": comp_hist, "meta": comp_meta,
                      "research_role": RESEARCH_ROLES.get("composite")},
        "panels": panels,
        "compare_panel": compare_panel,
        "macro_panels": macro_panels,
        "macro_order": [k for k, _ in MACRO_BUILDERS if k in macro_panels],
        "crowding_panel": crowding_panel,
        "signal_panels": signal_panels,
        "signal_order": [k for k, _ in SIGNAL_BUILDERS if k in signal_panels],
        "turning_panel": turning_panel,
        "order": METRIC_ORDER,
        "hs300_close": hs_close,
        "facts": facts,
        "proxy_flags": {
            "rp": "精确", "dgz": "近似", "fx_fe": "精确", "pgjj_zsy": "代理",
            "qschsl": "精确", "pcr": "精确", "zzpgnh": "代理", "magic": "代理",
        },
    }

    jpath = DATA / "mood_data.json"
    jspath = DATA / "mood_data.js"
    # 一次序列化 + 原子替换；失败保留上一版，不留下半截 5.7MB 页面产物。
    write_json_js("mood_data", out, "MOOD_DATA")

    # 首屏 summary：只压缩采样密度（当前值/口径/综合分不变），完整产物保留给回滚。
    write_summary(out)

    log("=" * 60)
    log(f"完成，用时 {time.time() - t0:.1f} 秒")
    log(f"生成综合分面板 {len(panels)}/8: {', '.join(panels.keys())}")
    for k in out["order"]:
        if k in panels:
            p = panels[k]
            log(f"  {p['name']:16s} 值={p['value']:>8.3f} 情绪分={p['score']:>6.2f} {p['state']} [{out['proxy_flags'][k]}] 历史{len(p['history'])}日")
    log(f"结构观察卡片 {len(macro_panels)}/{len(MACRO_BUILDERS)}: {', '.join(macro_panels.keys())}")
    log(f"顶底信号卡片 {len(signal_panels)}/{len(SIGNAL_BUILDERS)}: {', '.join(signal_panels.keys())}")
    if turning_panel:
        c = turning_panel["current"]
        log(f"共振信号板: 底部{c['bottom_score']} 顶部{c['top_score']} "
            f"趋势确认{c['confirm']}/3 底部确认{c.get('bottom_confirm')}/3 -> {c['state']}")
    log(f"综合情绪分: {composite} ({state_of(composite)[0]})")
    log(f"输出: {jpath.name} ({jpath.stat().st_size/1024:.0f}KB) / {jspath.name}")
    log(f"附沪深300收盘价 {len(out['hs300_close'])} 个交易日（供前端同分位前瞻统计）")


if __name__ == "__main__":
    # 单独重刷首屏 summary（读 mood_data.json，零网络纯派生，不重跑采集/计算）。
    write_summary()
