# -*- coding: utf-8 -*-
"""申万官方行业估值日频采集（V3-P2c 六步准入，2026-12-16）。

源：swsresearch.com/institute-sw/api/index_analysis/index_analysis_report/
  * index_type=一级行业 → 申万 31 个一级行业指数（801010..801980，与
    data/sw_industries/ 的 cross_section 行业集精确同码）日频 pe/pb/换手率/股息率；
  * index_type=市场表征 swindexcode=801003 → 申万 A 指（全市场口径）日频 pe，
    作 P2c market_pe_pct_exp 市场对照因子源。
  实测 bargaindate=交易日、时间戳 08:00+08:00 → T+1 早晨发布口径，登记 lag=1
  （P8 结论：日频 lag=1 组 IC 衰减 ±11% 内，收盘口径高估风险集中月频组）。
  实测历史深度 ≥2003-01-02（早年仅 16 个行业有数据，分类修订渐进扩至 31）。

采集纪律（AGENTS 规则 1/2/6）：
  * 每页请求前 core.throttle()（全局 ≥0.35s/请求）；页级 core.retry 退避；
  * 缓存走 core.get_or_fetch（mood_industry_pe_sw_<code>.csv ×31 +
    mood_market_pe_sw_a.csv），内部 stamp_manifest 盖出处章；只增不减合并；
  * 日期门控 expected=最近收盘交易日回退 1 个交易日（T+1 发布口径），缓存落后即补抓；
  * 连续性审计：逐行业 core.audit_daily_continuity 对照 data/_trade_calendar.csv
    （expected_start=该行业首个有效日，避免分类 era 边界误报硬缺口）；
    短缺口 ≤7 交易日线性插值并写回缓存 + 逐日登记 industry_pe_sw_audit.json
    （对齐 bond10_audit.json 惯例）；硬缺口（>7 日内部缺口）逐行业登记不抛错——
    源自身 era 洞（早年起始晚/分类修订）同源重采填不上，披露优先于静默；
    顶层 hard_gaps 只收最近 120 自然日窗口内的硬缺口（plan.audit_hard_gaps
    判脏信号口径）；市场序列对齐 bond10：raise_on_hard=True，硬缺口抛错判脏重采。
  * swsresearch TLS 证书链本机验证失败（实测 CERTIFICATE_VERIFY_FAILED），
    verify=False + InsecureRequestWarning 屏蔽，与 akshare _sw_session 行为一致。

运行：python -m workbench.pipeline.build_industry_pe   # start_site industry_val 步同入口
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta

import numpy as np
import pandas as pd
import requests
import urllib3

from workbench.core import (DATA, atomic_write_text, audit_daily_continuity,
                            get_or_fetch, log, throttle, today_tag, trade_dates,
                            write_series)

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

SW_API = "https://www.swsresearch.com/institute-sw/api/index_analysis/index_analysis_report/"
SW_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"),
}
SW_START = "20030101"          # 全历史下界（实测 2003-01-02 起有数据）
SW_PAGE_SIZE = 5000          # 实测 5000/页 ~35s、2000/页 ~19s、500/页 ~16s；取总时长最优
SW_INCR_DAYS = 150             # 增量窗口（自然日）：缓存齐全时只补最近段
RECENT_HARD_GAP_DAYS = 120     # 顶层 hard_gaps 判脏窗口（自然日）

# 申万 31 个一级行业指数码（与 data/sw_industries/ 文件集精确一致，2026-12-16 实测）
INDUSTRY_CODES = (
    "801010", "801030", "801040", "801050", "801080", "801110", "801120",
    "801130", "801140", "801150", "801160", "801170", "801180", "801200",
    "801210", "801230", "801710", "801720", "801730", "801740", "801750",
    "801760", "801770", "801780", "801790", "801880", "801890", "801950",
    "801960", "801970", "801980",
)
MARKET_CODE = "801003"         # 申万 A 指（市场表征口径）

_PANEL_MEMO: dict | None = None      # 单进程内面板只抓一次（31 个闭包共享）
_MARKET_MEMO: pd.Series | None = None


def _api_page(index_type: str, start: str, end: str, page: int) -> list[dict]:
    """单页拉取：throttle ≥0.35s/请求 + 页级重试退避；返回 results 列表。"""
    params = {
        "page": str(page), "page_size": str(SW_PAGE_SIZE),
        "index_type": index_type,
        "start_date": f"{start[:4]}-{start[4:6]}-{start[6:]}",
        "end_date": f"{end[:4]}-{end[4:6]}-{end[6:]}",
        "type": "DAY", "swindexcode": "all",
    }

    def _one():
        throttle()
        r = requests.get(SW_API, params=params, headers=SW_HEADERS,
                         timeout=60, verify=False)
        r.raise_for_status()
        j = r.json()
        d = j.get("data") or {}
        return int(d.get("count") or 0), d.get("results") or []

    from workbench.core import retry
    return retry(_one, attempts=3, base=0.5, factor=2.0, max_sleep=8.0)


def fetch_sw_panel(index_type: str, start: str, end: str) -> pd.DataFrame:
    """分页拉全窗口：返回长表 [bargaindate, swindexcode, pe]（pe 数值化）。"""
    rows: list[dict] = []
    page, total = 1, None
    while True:
        count, results = _api_page(index_type, start, end, page)
        total = count if total is None else total
        rows.extend(results)
        if not results or len(rows) >= total:
            break
        page += 1
        if page % 50 == 0:
            log(f"    [sw] 分页进度 page={page} rows={len(rows)}/{total or '?'}")
        if page > 2000:                      # 防御性上界（2000 页 × 500 = 100 万行）
            log(f"    [sw] 分页超过 2000 页提前截断（count={total}, rows={len(rows)}）")
            break
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df["date"] = pd.to_datetime(df["bargaindate"], errors="coerce", utc=True)
    df["date"] = df["date"].dt.tz_localize(None).dt.normalize()
    df["pe"] = pd.to_numeric(df["pe"], errors="coerce")
    df = df[["date", "swindexcode", "pe"]].dropna(subset=["date"])
    return df


def _codes_in_window(df: pd.DataFrame, codes) -> dict[str, pd.Series]:
    """长表 → {code: Series(date 索引, pe)}；只保留 codes 清单内行业。"""
    out = {}
    keep = set(codes)
    sub = df[df["swindexcode"].isin(keep)]
    for code, g in sub.groupby("swindexcode"):
        g = g[["date", "pe"]].dropna(subset=["pe"])
        g = g[~g["date"].duplicated(keep="last")].sort_values("date")
        s = pd.Series(g["pe"].to_numpy(), index=pd.DatetimeIndex(g["date"]),
                       name=code)
        out[code] = s
    return out


def fetch_industry_pe_sw_all() -> dict[str, pd.Series]:
    """31 行业 pe 面板：缓存齐全 → 增量窗口（最近 SW_INCR_DAYS 自然日）；
    任一缺失 → 全历史 SW_START 起。单进程 memo，31 个 get_or_fetch 闭包共享。"""
    global _PANEL_MEMO
    if _PANEL_MEMO is not None:
        return _PANEL_MEMO
    all_present = all((DATA / f"mood_industry_pe_sw_{c}.csv").exists()
                       for c in INDUSTRY_CODES)
    start = SW_START
    if all_present:
        start = (datetime.now() - timedelta(days=SW_INCR_DAYS)).strftime("%Y%m%d")
        log(f"    [sw] 31 行业缓存齐全，增量窗口 {start} 起")
    else:
        log(f"    [sw] 缓存不齐全，全历史窗口 {start} 起")
    end = today_tag()
    df = fetch_sw_panel("一级行业", start, end)
    if df.empty:
        raise RuntimeError("swsresearch 一级行业面板抓取为空")
    panel = _codes_in_window(df, INDUSTRY_CODES)
    missing = [c for c in INDUSTRY_CODES if c not in panel]
    if missing:
        log(f"    [sw] 面板缺行业 {missing}（窗口内无数据或源缺失）")
    _PANEL_MEMO = panel
    return panel


def fetch_market_pe_sw_a() -> pd.Series:
    """申万 A 指（801003）日频 pe 单序列：同增量口径。"""
    global _MARKET_MEMO
    if _MARKET_MEMO is not None:
        return _MARKET_MEMO
    cache = DATA / "mood_market_pe_sw_a.csv"
    start = SW_START
    if cache.exists():
        start = (datetime.now() - timedelta(days=SW_INCR_DAYS)).strftime("%Y%m%d")
    end = today_tag()
    df = fetch_sw_panel("市场表征", start, end)
    if df.empty:
        raise RuntimeError("swsresearch 市场表征面板抓取为空")
    sub = df[df["swindexcode"] == MARKET_CODE]
    sub = sub[["date", "pe"]].dropna(subset=["pe"])
    sub = sub[~sub["date"].duplicated(keep="last")].sort_values("date")
    s = pd.Series(sub["pe"].to_numpy(), index=pd.DatetimeIndex(sub["date"]),
                  name="pe")
    _MARKET_MEMO = s
    return s


def _expected_publish_date() -> str | None:
    """T+1 发布口径的期望缓存末日 = 最近收盘交易日回退 1 个交易日；日历缺失返回 None。"""
    try:
        cal = trade_dates("20260101", today_tag())
        if len(cal) >= 2:
            return pd.Timestamp(cal[-2]).strftime("%Y-%m-%d")
        if cal:
            return pd.Timestamp(cal[-1]).strftime("%Y-%m-%d")
    except Exception as e:  # noqa: BLE001
        log(f"    [sw] 日历不可用（{type(e).__name__}），expected 门控跳过")
    return None


def _make_industry_fetcher(code: str):
    """逐行业 refetch 函数工厂：模块级命名 fetch_industry_pe_sw_<code>，
    供 REGISTRY refetch 元数据与 verify L3（full 型重叠日比对）复用。"""
    def _fetch():
        panel = fetch_industry_pe_sw_all()
        s = panel.get(code)
        if s is None or len(s) == 0:
            raise ValueError(f"sw panel 无 {code}")
        return s
    _fetch.__name__ = f"fetch_industry_pe_sw_{code}"
    return _fetch


for _c in INDUSTRY_CODES:
    globals()[f"fetch_industry_pe_sw_{_c}"] = _make_industry_fetcher(_c)


def fetch_all_industries() -> dict[str, pd.Series]:
    """31 行业逐一 core.get_or_fetch 落缓存（盖出处章、只增不减合并、日期门控）。"""
    panel = fetch_industry_pe_sw_all()
    exp = _expected_publish_date()
    out = {}
    for code in INDUSTRY_CODES:
        s = panel.get(code)
        if s is None or len(s) == 0:
            log(f"    [sw] {code} 面板无数据，跳过本次写入")
            continue
        key = f"industry_pe_sw_{code}"
        fetcher = globals()[f"fetch_industry_pe_sw_{code}"]
        merged = get_or_fetch(key, fetcher, max_age_hours=20, retries=3,
                              source="swsresearch index_analysis_report 一级行业 pe",
                              value_col="pe", expected=exp)
        if merged is not None:
            out[code] = merged
    return out


def fetch_all_market() -> pd.Series | None:
    return get_or_fetch("market_pe_sw_a", fetch_market_pe_sw_a, max_age_hours=20,
                        retries=3, source="swsresearch index_analysis_report 市场表征 申万A指 pe",
                        value_col="pe", expected=_expected_publish_date())


def _recent_hard_gap(rep: dict, code: str) -> list[dict]:
    """只保留最近 RECENT_HARD_GAP_DAYS 自然日窗口内的硬缺口（判脏信号口径）。"""
    cutoff = pd.Timestamp(datetime.now() - timedelta(days=RECENT_HARD_GAP_DAYS))
    out = []
    for g in rep.get("hard_gaps") or []:
        try:
            if pd.Timestamp(g["start"]) >= cutoff:
                out.append({"industry": code, **g})
        except Exception:  # noqa: BLE001
            out.append({"industry": code, **g})
    return out


def audit_industries(series_by_code: dict[str, pd.Series]) -> dict:
    """逐行业连续性审计：短缺口插值写回缓存 + 登记 industry_pe_sw_audit.json。

    expected_start=该行业首个有效日（era 边界不误报）；raise_on_hard=False
    （源 era 洞同源重采填不上，逐行业披露）；顶层 hard_gaps 只收最近窗口。
    """
    cal = trade_dates("19900101", today_tag())
    per_industry, recent_hard, total_interp, full_hard_ind = {}, [], 0, []
    for code, s in sorted(series_by_code.items()):
        if s is None or len(s) < 2:
            continue
        filled, rep = audit_daily_continuity(
            s, cal, max_gap=7, label=f"industry_pe_sw_{code}",
            expected_start=str(s.index.min().date()), raise_on_hard=False)
        rep["generated_at"] = datetime.now().isoformat(timespec="seconds")
        per_industry[code] = rep
        n_interp = len(rep.get("interpolated") or [])
        total_interp += n_interp
        if rep.get("hard_gaps"):
            full_hard_ind.append(code)
        recent_hard.extend(_recent_hard_gap(rep, code))
        if n_interp:
            # 只增不减：filled ⊇ 原始行（窗口内插值补日），原子写回同 schema 缓存
            write_series(DATA / f"mood_industry_pe_sw_{code}.csv", filled,
                         value_col="pe")
            log(f"    [sw] {code} 短缺口插值 {n_interp} 日已写回缓存并登记审计 json")
    audit = {
        "label": "industry_pe_sw",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "hard_gaps": recent_hard,
        "per_industry": per_industry,
        "interpolated_total_days": total_interp,
        "hard_gaps_full_history_industries": full_hard_ind,
        "note": ("短缺口≤7日插值写回缓存（bond10 惯例）；硬缺口逐行业登记不抛错"
                 "（源 era 洞同源重采填不上）；顶层 hard_gaps 仅最近 "
                 f"{RECENT_HARD_GAP_DAYS} 自然日窗口（plan.audit_hard_gaps 判脏口径）。"),
    }
    atomic_write_text(DATA / "industry_pe_sw_audit.json",
                      json.dumps(audit, ensure_ascii=False, indent=1))
    log(f"    [sw] 行业审计完成：插值 {total_interp} 日；全史硬缺口行业 {full_hard_ind or '无'}")
    return audit


def audit_market(s: pd.Series) -> dict:
    """市场序列对齐 bond10 惯例：raise_on_hard=True，硬缺口抛错判脏重采。"""
    cal = trade_dates("19900101", today_tag())
    if not cal:
        log("    [sw] 无交易日历缓存，市场序列审计跳过（不插值）")
        return {}
    filled, rep = audit_daily_continuity(
        s, cal, max_gap=7, label="market_pe_sw_a",
        expected_start=str(s.index.min().date()), raise_on_hard=True)
    rep["generated_at"] = datetime.now().isoformat(timespec="seconds")
    atomic_write_text(DATA / "market_pe_sw_a_audit.json",
                      json.dumps(rep, ensure_ascii=False, indent=1))
    interp = rep.get("interpolated") or []
    if interp:
        add = filled.loc[filled.index.isin([pd.Timestamp(d) for d in interp])]
        out = pd.concat([s, add])
        out = out[~out.index.duplicated(keep="last")].sort_index()
        write_series(DATA / "mood_market_pe_sw_a.csv", out, value_col="pe")
        log(f"    [sw] 市场序列短缺口插值 {len(interp)} 日已写回缓存并登记审计 json")
    else:
        log(f"    [sw] 市场序列审计通过（{rep.get('n_present', '?')}/{rep.get('n_calendar', '?')} 日无缺口）")
    return rep


def main() -> int:
    log("[industry_val] 申万行业估值日频采集（一级行业 pe ×31 + 申万A指 pe）")
    ind = fetch_all_industries()
    mkt = fetch_all_market()
    if mkt is not None:
        audit_market(mkt)
    if ind:
        audit_industries(ind)
    log(f"[industry_val] 完成：行业缓存 {len(ind)}/31，市场序列 "
        f"{'已更新' if mkt is not None else '缺失'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
