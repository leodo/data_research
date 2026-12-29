# -*- coding: utf-8 -*-
"""36 只宽基 ETF 份额：沪市官方日频 + 通达信 F10 日频回填 + 东财季末锚点。

口径边界（见 docs/ETF_SHARE_DESIGN.md）：
  1. 公开的是**基金总份额**（一级市场净申赎结果），不知道谁在申赎；本模块不做
     国家队归因，季报持有人只作人工锚点，不自动抓、不插值。
  2. 沪市 10 只走上交所官方 ETF 规模表，可回填至 2018；深交所官网接口只有当日
     快照，但**通达信 F10「规模份额 → 份额变动」(cnfebd) 可取约一年日频份额**
     （万份），与本仓库沪市官方表逐份对账一致。TDX 覆盖段优先于深市快照，
     更早仍无免费日频源，留 NaN 不伪造。
  3. 东财 F10「股本变动」是**季末口径**，单独落表，只作历史峰值交叉锚点，
      绝不混入日频走势图、绝不与日频数值相除。
  4. 所有落盘文件只增不减；同日重抓只覆盖当天，旧日期与旧列一律保留。

采集全部走 workbench.core.throttle / retry / stamp_collected，禁止自建第二套。
TDX 依赖本机通达信终端（7615 F10 通道），不可用时自动降级为原快照方案。
"""
from __future__ import annotations

import argparse
import json
import random
import re
from datetime import datetime
from io import StringIO, BytesIO

import numpy as np
import pandas as pd
import requests

from workbench import core
from workbench.clock import Clock
from workbench.etf_universe import CODES, FUNDS, GROUPS, SSE_CODES, SZSE_CODES
from workbench.paths import DATA, ROOT

START = "20180102"                       # 沪市历史回填起点（A500 上市前自然为空）
LAG = 1                                  # 份额清算后披露，与 etf_ratio 同口径
WIDE = DATA / "etf_share_wide.csv"       # date + 36 只代码，单位：份
PRICE_FILE = DATA / "etf_price_daily.csv"  # date,code,close：36 只 ETF 日收盘（新浪），复盘净买卖额换算用
INDEX_FILE = DATA / "etf_share_index.csv"  # date + 7 个指数分组，单位：亿份
TOTAL_FILE = DATA / "etf_share_total.csv"  # date + total_yi，单位：亿份
QUARTER_FILE = DATA / "etf_share_quarterly.csv"  # 东财季末口径：date,code,shares_yi
TDX_FILE = DATA / "etf_share_tdx_cnfebd.csv"    # TDX F10 日频原始份额：code,date,shares,change_wan,change_pct
AUDIT = DATA / "etf_share_audit.json"

F10_URL = "https://fundf10.eastmoney.com/FundArchivesDatas.aspx?type=gmbd&code={code}"
F10_HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://fundf10.eastmoney.com/"}
TDX_ENTRY = "CWServ.skef10_jj_fxsy"             # F10「规模份额 → 份额变动」页
TDX_SUB = "cnfebd"                              # JYRQ / JZRFE(万份) / FEBD / FEBHL

WORKER_BASE = "https://a-stock-api.wj4020410.workers.dev"   # 对方同源 Worker 代理上交所官方表（Cloudflare 出口规避限流）
SZSE_XLSX_URL = "https://www.szse.cn/api/report/ShowReport"  # 深交所官方基金规模 xlsx，当日发布
SZSE_HEADERS = {
    "Host": "www.szse.cn",
    "Referer": "https://www.szse.cn/market/fund/volume/etf/index.html",
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/132",
}


# ---------------------------------------------------------------- 采集
def _target_end() -> str:
    """份额清算后 T+1 披露：只抓到「最近收盘交易日回退 LAG」为止。"""
    return Clock(tuple(core.trade_dates(START))).expected(LAG).strftime("%Y%m%d")


def fetch_sse_day(ds: str) -> dict[str, float]:
    """上交所官方表直连 query.sse.com.cn（akshare 内部同端点，补 timeout 与重试）。

    TOT_VOL 单位是**万份**，×10000 换算为份；与对方 Worker shares_10k×10000 同口径。"""
    core.throttle()
    params = {"isPagination": "true", "pageHelp.pageSize": "10000", "pageHelp.pageNo": "1",
              "pageHelp.beginPage": "1", "pageHelp.cacheSize": "1", "pageHelp.endPage": "1",
              "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L",
              "STAT_DATE": f"{ds[:4]}-{ds[4:6]}-{ds[6:]}"}
    headers = {"Referer": "https://www.sse.com.cn/",
               "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/132"}

    def _get():
        r = requests.get("https://query.sse.com.cn/commonQuery.do", params=params,
                         headers=headers, timeout=60)
        r.raise_for_status()
        rows = (r.json() or {}).get("result") or []
        out: dict[str, float] = {}
        for x in rows:
            try:
                code = str(x.get("SEC_CODE")).zfill(6)
                v = float(x.get("TOT_VOL")) * 10000.0
            except (TypeError, ValueError) as e:
                print(f"[etf_share] SSE 行解析跳过: {type(e).__name__}")
                continue
            if code in SSE_CODES and np.isfinite(v) and v > 0:
                out[code] = v
        return out

    return core.retry(_get, attempts=2, base=0.5, factor=1.0)


def fetch_szse_snapshot() -> tuple[str, dict[str, float]]:
    """深交所当前快照（无历史日期参数），返回 (快照交易日, code → 份)。"""
    import akshare as ak

    core.throttle()
    df = core.retry(ak.fund_etf_scale_szse, attempts=2, base=0.5, factor=1.0)
    if df is None or df.empty:
        raise ValueError("SZSE 快照为空")
    cal = core.trade_dates((pd.Timestamp(core.today()) - pd.DateOffset(days=40)).strftime("%Y%m%d"))
    snap = Clock(tuple(cal)).last_closed().strftime("%Y%m%d")
    out = {}
    for code in SZSE_CODES:
        row = df[df.iloc[:, 0].astype(str).str.zfill(6) == code]
        if row.empty:
            continue
        cols = {str(c): c for c in df.columns}
        v = float(row[cols["基金份额"]].iloc[0])
        if np.isfinite(v) and v > 0:
            out[code] = v
    return snap, out


def _fetch_worker_sh(ds: str) -> dict[str, float]:
    """Worker 代理的上交所官方表：shares_10k 万份 ×10000 → 份；与直连同口径。

    需 A_ETF_WORKER_KEY 环境变量鉴权（对方 Worker 无 key 返回 401）；未配置时直接跳过，
    避免逐日 401 噪声日志。"""
    import os

    if not os.environ.get("A_ETF_WORKER_KEY"):
        return {}
    core.throttle()

    def _get():
        r = requests.get(f"{WORKER_BASE}/api/etf-shares",
                         params={"exchange": "SH", "date": f"{ds[:4]}-{ds[4:6]}-{ds[6:]}"},
                         timeout=60)
        r.raise_for_status()
        return r.json()

    j = core.retry(_get, attempts=2, base=0.5, factor=1.0)
    out: dict[str, float] = {}
    for row in (j or {}).get("data") or []:
        try:
            code = str(row.get("code")).zfill(6)
            v = float(row.get("shares_10k")) * 10000.0
        except (TypeError, ValueError) as e:
            print(f"[etf_share] 行解析跳过: {type(e).__name__}")
            continue
        if code in SSE_CODES and np.isfinite(v) and v > 0:
            out[code] = v
    return out


def fetch_szse_xlsx(start: str, end: str) -> dict[str, dict[str, float]]:
    """深交所官网基金规模 xlsx 直连（当日发布，等价对方 _szse_scale）；start/end YYYYMMDD，区间 ≤6 个月。

    「基金规模(份)」单位已是份，不得再乘 10000。"""
    core.throttle()
    params = {"SHOWTYPE": "xlsx", "CATALOGID": "scsj_fund_jjgm", "TABKEY": "tab1",
              "txtStart": f"{start[:4]}-{start[4:6]}-{start[6:]}",
              "txtEnd": f"{end[:4]}-{end[4:6]}-{end[6:]}",
              "jjlb": "ETF", "random": str(random.random())}

    def _get():
        r = requests.get(SZSE_XLSX_URL, params=params, headers=SZSE_HEADERS, timeout=60)
        r.raise_for_status()
        df = pd.read_excel(BytesIO(r.content), engine="openpyxl").dropna(how="all")
        if df.empty:
            raise ValueError("SZSE xlsx 空表")
        return df

    df = core.retry(_get, attempts=2, base=0.5, factor=1.0)
    cols = {str(c): c for c in df.columns}
    if "日期" not in cols or "基金代码" not in cols:
        raise ValueError(f"SZSE xlsx 字段异常: {list(df.columns)[:8]}")
    share_col = cols.get("基金规模(份)") or cols.get("基金份额")
    if not share_col:
        raise ValueError(f"SZSE xlsx 无规模列: {list(df.columns)[:8]}")
    out: dict[str, dict[str, float]] = {}
    for _, row in df.iterrows():
        try:
            dd = pd.to_datetime(row[cols["日期"]]).strftime("%Y%m%d")
            code = str(int(float(row[cols["基金代码"]]))).zfill(6)
            v = float(str(row[share_col]).replace(",", ""))
        except (KeyError, TypeError, ValueError) as e:
            print(f"[etf_share] SZSE 行解析跳过: {type(e).__name__}")
            continue
        if code in SZSE_CODES and np.isfinite(v) and v > 0:
            out.setdefault(dd, {})[code] = v
    return out


def fetch_f10_quarters(code: str) -> list[dict]:
    """东财 F10 季末总份额（亿份）。只用于深市历史峰值锚点，非日频。"""
    core.throttle()
    url = F10_URL.format(code=code)

    def _once():
        r = requests.get(url, headers=F10_HEADERS, timeout=15)
        r.raise_for_status()
        return r.text

    txt = core.retry(_once, attempts=2, base=0.5, factor=1.0)
    m = re.search(r'content:"(.*?)"\s*[,}]', txt, re.S)
    if not m:
        raise ValueError(f"F10 {code} 未找到份额表")
    html = m.group(1).replace('\\"', '"').replace('\\\\', '\\')
    df = pd.read_html(StringIO(html))[0]
    cols = {str(c): str(c) for c in df.columns}
    date_col = next((c for c in cols if "日期" in c), None)
    share_col = next((c for c in cols if "期末总份额" in c), None)
    if not date_col or not share_col:
        raise ValueError(f"F10 {code} 字段异常: {list(df.columns)}")
    out = []
    for _, row in df.iterrows():
        ds = pd.to_datetime(str(row[date_col]), errors="coerce")
        v = pd.to_numeric(str(row[share_col]).replace(",", ""), errors="coerce")
        if pd.isna(ds) or pd.isna(v) or v <= 0:
            continue
        out.append({"date": ds.strftime("%Y-%m-%d"), "code": code,
                    "shares_yi": float(v), "source": "em F10 gmbd 季末总份额"})
    return out


def _tdx_client():
    """本机通达信 7615 F10 通道；vendored 在 research/_vendor_eltdx，不污染全局环境。"""
    import sys

    vendor = ROOT / "research" / "_vendor_eltdx"
    if str(vendor) not in sys.path:
        sys.path.insert(0, str(vendor))
    from eltdx.f10 import F10Client  # noqa: PLC0415

    return F10Client(timeout=10)


def fetch_tdx_cnfebd(code: str, client=None) -> pd.DataFrame:
    """通达信 F10「份额变动」日频序列。

    页面脚本 skef10_jj_gmfe.js 定义：JYRQ=截止日、JZRFE=截止日份额(万份)、
    FEBD=份额变动(万)、FEBHL=变化率(%)。第一张表必须是「交易所基金」门控。
    返回列 shares 已换算为**份**，与交易所官方表同单位、逐日对账一致。
    """
    c = client or _tdx_client()
    core.throttle()
    resp = core.retry(lambda: c.params(TDX_ENTRY, TDX_SUB, code, ""),
                      attempts=2, base=0.5, factor=1.0)
    tables = list(getattr(resp, "tables", []) or [])
    if len(tables) < 2 or not tables[0].rows:
        return pd.DataFrame(columns=["code", "date", "shares", "change_wan", "change_pct"])
    if str(tables[0].rows[0].get("N001") or "") != "交易所基金":
        return pd.DataFrame(columns=["code", "date", "shares", "change_wan", "change_pct"])
    recs = []
    for row in tables[1].rows:
        ds = str(row.get("JYRQ") or "")
        if len(ds) != 8 or not ds.isdigit():
            continue
        shares = float(row["JZRFE"]) * 1e4          # 万份 → 份
        if not np.isfinite(shares) or shares <= 0:
            continue
        recs.append({"code": code,
                     "date": pd.Timestamp(ds).strftime("%Y-%m-%d"),
                     "shares": shares,
                     "change_wan": float(row.get("FEBD") or 0),
                     "change_pct": float(row.get("FEBHL") or 0)})
    return pd.DataFrame(recs)


def fetch_tdx_all(codes=None) -> tuple[pd.DataFrame, list[str]]:
    """逐只抓 TDX cnfebd；单只失败不影响其它标的，失败清单进审计。"""
    client = _tdx_client()
    frames, failed = [], []
    for code in (codes or CODES):
        try:
            df = fetch_tdx_cnfebd(code, client=client)
            if not df.empty:
                frames.append(df)
            else:
                failed.append(code)
        except Exception as e:
            core.log(f"[etf_share] TDX {code} 失败: {type(e).__name__}: {e}")
            failed.append(code)
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(
        columns=["code", "date", "shares", "change_wan", "change_pct"])
    return out, failed


def merge_tdx(old: pd.DataFrame, fresh: pd.DataFrame) -> pd.DataFrame:
    """TDX 原始表只增不减：保留历史抓取行，同 (code,date) 以新值为准。

    通达信最近一日是逐只陆续披露的，两次请求间同一只的末日可能前后移动；
    若直接覆盖原表，已入库的合法日会消失，违反宽表「只增不减」。
    """
    cols = ["code", "date", "shares", "change_wan", "change_pct"]
    if old is None or old.empty:
        return fresh[cols].copy() if not fresh.empty else pd.DataFrame(columns=cols)
    if fresh.empty:
        return old[cols].copy()
    new = fresh[cols].copy()
    both = pd.concat([new, old[cols]], ignore_index=True)
    both["code"] = both["code"].astype(str)
    both = both.drop_duplicates(["code", "date"], keep="first")
    return both.sort_values(["date", "code"]).reset_index(drop=True)


def apply_tdx(wide: pd.DataFrame, tdx: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """TDX 覆盖段回填：深市整列以 TDX 正确截止日替换（消掉快照晚标一天）。

    沪市官方表更完整，TDX 只填其缺口，绝不覆盖已有官方值。
    深市旧快照按「发布日」标记、比真实截止日晚一天；若只在 TDX 段内清空，
    TDX 覆盖段之后残留的那一行仍是错位值（例：TDX 到 12-08、快照 12-09
    实际就是 12-08）。因此深市在 TDX 可用时整列只用 TDX 值重填。

    防御：单只行数不足同批中位数的一半时视为残缺源，保持原样并跳过，
    避免上游只回一行就把整列历史抹掉。
    """
    info: dict[str, tuple[str, str, int]] = {}
    if tdx.empty:
        return wide, info
    counts = tdx.groupby(tdx["code"].astype(str)).size()
    typical = float(counts.median()) if len(counts) else 0.0
    for code in CODES:
        sub = tdx[tdx["code"].astype(str) == code]
        if sub.empty:
            continue
        s = pd.Series(sub["shares"].to_numpy(dtype=float),
                      index=pd.to_datetime(sub["date"]).dt.strftime("%Y-%m-%d"),
                      dtype=float).dropna()
        if s.empty:
            continue
        s = s[~s.index.duplicated(keep="last")].sort_index()
        if typical and len(s) < typical * 0.5:
            core.log(f"[etf_share] TDX {code} 仅 {len(s)} 行（中位 {typical:.0f}），"
                     "判为残缺源，跳过回填以保留已有缓存")
            continue
        lo, hi = s.index.min(), s.index.max()
        extra = sorted(set(s.index) - set(wide.index))
        if extra:
            wide = wide.reindex(wide.index.union(extra))
        if code in SZSE_CODES:
            # 整列替换：段前/段后的旧快照都是错位值，不能留下。
            wide[code] = np.nan
        mask = wide.index.isin(s.index) & wide[code].isna()
        wide.loc[mask, code] = s.reindex(wide.index[mask]).to_numpy()
        info[code] = (lo, hi, int(len(s)))
    return wide[list(CODES)].dropna(how="all"), info


def backfill_sse_columns(wide: pd.DataFrame) -> pd.DataFrame:
    """宽表新增沪市代码无历史时，逐日重抓全市场官方表、只补这些列。

    SSE 官方表是「某交易日全市场 ETF 份额」，旧缓存只抽了当时登记的代码；
    universe 扩容后新代码历史为空，须全日历重抓一次（约 2173 请求，后台跑）。
    已有任何历史的代码跳过，避免无谓重抓。
    """
    # 判据是「历史截止落后于目标日」而非「完全无历史」：回补中断后重启要能续补到最新。
    end_iso = pd.Timestamp(_target_end()).strftime("%Y-%m-%d")
    cutoff = pd.Timestamp(end_iso) - pd.Timedelta(days=7)
    missing = []
    for c in SSE_CODES:
        s = wide[c].dropna()
        if s.empty or pd.Timestamp(s.index.max()) < cutoff:
            missing.append(c)
    if not missing:
        return wide
    cal = core.trade_dates(START, _target_end())
    core.log(f"[etf_share] 历史滞后的沪市代码 {len(missing)} 只回补至 {end_iso}：{len(cal)} 天 × 全市场表")
    for i, ds in enumerate(cal):
        ymd = ds.replace("-", "")
        ds_iso = pd.Timestamp(ds).strftime("%Y-%m-%d")   # 宽表索引统一 YYYY-MM-DD
        try:
            r = fetch_sse_day(ymd)
        except Exception as e:
            core.log(f"[etf_share] 回补 {ymd} 失败: {type(e).__name__}: {e}")
            continue
        for c in missing:
            if c in r:
                wide.loc[ds_iso, c] = r[c]
        if i and i % 200 == 0:
            _write_wide(wide)
            core.log(f"[etf_share] 沪市回补进度 {i}/{len(cal)}")
    _write_wide(wide)
    core.log(f"[etf_share] 沪市回补完成：{len(missing)} 只新代码入宽表")
    return wide


# ---------------------------------------------------------------- ETF 日收盘（净买卖额换算用）
def fetch_sina_close(code: str, exch: str) -> pd.DataFrame:
    """新浪 ETF 日收盘全历史（fund_etf_hist_sina，东财 push2 限流时的平行源）。

    只取 date/close 两列；失败由调用方逐只降级，不影响份额主链。
    """
    import akshare as ak

    sym = ("sh" if exch == "SSE" else "sz") + code
    core.throttle()
    df = core.retry(lambda: ak.fund_etf_hist_sina(symbol=sym),
                     attempts=2, base=0.5, factor=1.0)
    if df is None or df.empty or "close" not in df.columns:
        return pd.DataFrame(columns=["date", "code", "close"])
    out = pd.DataFrame({
        "date": pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d"),
        "code": code,
        "close": pd.to_numeric(df["close"], errors="coerce")})
    return out.dropna(subset=["date", "close"])


def update_price_cache() -> int:
    """etf_price_daily.csv 只增不减：同日新值覆盖、旧日期旧代码保留。

    复盘章节用它把 Δ份额换算成净买卖额（亿元）；取价失败只记日志不阻塞份额主链。
    """
    frames, failed = [], []
    for code, _name, _group, exch, _label in FUNDS:
        try:
            d = fetch_sina_close(code, exch)
            if d.empty:
                failed.append(code)
            else:
                frames.append(d)
        except Exception as e:
            core.log(f"[etf_share] sina {code} 收盘失败: {type(e).__name__}: {e}")
            failed.append(code)
    if not frames:
        core.log("[etf_share] 新浪收盘全部失败，etf_price_daily 本轮不更新")
        return 0
    fresh = pd.concat(frames, ignore_index=True)
    cols = ["date", "code", "close"]
    if PRICE_FILE.exists():
        try:
            old = pd.read_csv(PRICE_FILE, dtype={"code": str})
            for c in cols:
                if c not in old.columns:
                    old[c] = None
            old = old[cols]
        except (OSError, ValueError) as e:
            core.log(f"[etf_share] etf_price_daily 不可读，拒绝覆盖：{e}")
            old = pd.DataFrame(columns=cols)
    else:
        old = pd.DataFrame(columns=cols)
    both = pd.concat([fresh[cols], old], ignore_index=True)
    both = both.drop_duplicates(["date", "code"], keep="first")
    both = both.sort_values(["date", "code"]).reset_index(drop=True)
    core.atomic_write_text(PRICE_FILE, both.to_csv(index=False))
    core.stamp_manifest("etf_price_daily",
                        source="sina fund_etf_hist_sina 日收盘（36 只宽基 ETF）",
                        collector="workbench.pipeline.build_etf_share.update_price_cache",
                        freq="D")
    core.log(f"[etf_share] etf_price_daily 更新：新增/覆盖 {len(fresh)} 行，"
             f"累计 {len(both)} 行，失败 {','.join(failed) if failed else '无'}")
    return len(fresh)


# ---------------------------------------------------------------- 落盘工具
def _read_wide() -> pd.DataFrame:
    if not WIDE.exists():
        return pd.DataFrame(columns=list(CODES), dtype=float)
    df = pd.read_csv(WIDE, dtype={"date": str})
    df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    df = df.dropna(subset=["date"]).drop_duplicates("date", keep="last").set_index("date").sort_index()
    for c in CODES:
        if c not in df:
            df[c] = np.nan
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df[list(CODES)]


def _write_wide(df: pd.DataFrame) -> None:
    out = df.copy()
    out.index.name = "date"
    core.atomic_write_text(WIDE, out.reset_index().to_csv(index=False, na_rep=""))


def _merge_wide(old: pd.DataFrame, fresh_rows: dict[str, dict]) -> pd.DataFrame:
    """同日新值覆盖、旧日期/旧列保留；fresh 为空的列沿用旧值。"""
    if not fresh_rows:
        return old
    rows = []
    for ds, vals in fresh_rows.items():
        row = {c: np.nan for c in CODES}
        row.update(vals)
        rows.append(pd.DataFrame([row], index=[ds]))
    fresh = pd.concat(rows) if len(rows) > 1 else rows[0]
    fresh.index.name = "date"
    fresh.index = pd.to_datetime(fresh.index).strftime("%Y-%m-%d")
    fresh = fresh[~fresh.index.duplicated(keep="last")]
    out = fresh.combine_first(old).sort_index()
    return out[list(CODES)]


def _derive(wide: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series]:
    """按指数/全组聚合为亿份；组内缺失时仍只按已观测成分求和，标注见 catalog。"""
    index_df = pd.DataFrame(index=wide.index)
    for g in GROUPS:
        cols = [f[0] for f in FUNDS if f[2] == g]
        index_df[g] = wide[cols].sum(axis=1, min_count=1) / 1e8
    index_df.index.name = "date"
    total = wide[list(CODES)].sum(axis=1, min_count=1) / 1e8
    total.name = "total_yi"
    total.index.name = "date"
    return index_df, total


def _write_frame(path, df: pd.DataFrame, value_name: str | None = None) -> None:
    out = df.copy()
    out.index.name = "date"
    core.atomic_write_text(path, out.reset_index().to_csv(index=False, na_rep=""))


def _stamp(start: str, audit_note: str) -> None:
    common = dict(source="sse ETFGM 日频(worker 代理主取/akshare 备取) + szse 官方 xlsx 当日直连 + tdx F10 cnfebd 日频回填 + em F10 季末锚点",
                  collector="workbench.pipeline.build_etf_share.main",
                  start=start, audit="etf_share_audit.json", note=audit_note)
    # stamp_manifest 是 stamp_collected 的兼容别名；治理门禁按此字面量识别采集盖章路径。
    core.stamp_manifest("etf_share", **common)
    core.stamp_manifest("etf_share_total", **common)
    core.stamp_manifest("etf_share_index", **common)


# ---------------------------------------------------------------- 主流程
def run_backfill(wide: pd.DataFrame, *, max_days: int | None = None,
                 include_snapshot: bool = True, include_tdx: bool = True
                 ) -> tuple[pd.DataFrame, int, dict]:
    # 待抓窗口扩到「最近收盘交易日」当日（expected(0)）：上交所官方表当晚 ~19:30-22:30 发布、
    # 深交所 xlsx 常在 23:10 后至午夜发布，小时档 16:10-23:10 + 00:10 自动在发布后首槽补齐当日；早槽空表不写行、下槽重试。
    fetch_end = Clock(tuple(core.trade_dates(START))).expected(0).strftime("%Y%m%d")
    cal = core.trade_dates(START, fetch_end)
    # 交易日历用 YYYYMMDD，宽表索引用 YYYY-MM-DD；统一后再判断断点，避免重跑全量。
    known = {pd.Timestamp(d).strftime("%Y%m%d") for d in wide.index}
    pending = [d for d in cal if d not in known]
    # 行存在 ≠ 源齐全：深市 TDX 回填会先创建宽表行，若该日沪市官方代码全空
    # （如 SSE 当晚未发布、抓取落空），该日仍须进待抓列表重抓全市场表覆盖补齐。
    cov = wide[list(SSE_CODES)].notna().sum(axis=1)
    zero_cov = [pd.Timestamp(d).strftime("%Y%m%d") for d in wide.index if cov.loc[d] == 0]
    pending = sorted(set(pending) | set(zero_cov))
    if max_days is not None:
        pending = pending[-max_days:]
    core.log(f"[etf_share] 沪市待抓 {len(pending)} 日（缓存已有 {len(known)} 日）")
    fresh_rows: dict[str, dict] = {}
    fail = 0
    for i, ds in enumerate(pending):
        ymd = ds.replace("-", "")
        r: dict[str, float] = {}
        try:
            r = _fetch_worker_sh(ymd)      # 主通道：同源 Worker 代理上交所官方表，当日发布可靠
        except Exception as e:
            core.log(f"[etf_share] {ymd} Worker 失败: {type(e).__name__}: {e}")
        if not r:
            try:
                r = fetch_sse_day(ymd)     # 备通道：akshare 直连 SSE
            except Exception as e:
                fail += 1
                core.log(f"[etf_share] {ymd} 抓取失败({fail}): {type(e).__name__}: {e}")
                if fail >= 20:
                    core.log("[etf_share] 连续失败 20 日，提前停止；重跑续抓")
                    break
        if r:
            fresh_rows[ds] = r
            fail = 0
        if i and i % 200 == 0:
            wide = _merge_wide(wide, fresh_rows)
            _write_wide(wide)
            fresh_rows = {}
            core.log(f"[etf_share] 沪市进度 {i}/{len(pending)}")
    wide = _merge_wide(wide, fresh_rows)
    tdx_info: dict = {}
    tdx_ok = False
    if include_tdx:
        try:
            tdx, failed = fetch_tdx_all()
            if not tdx.empty:
                tdx_ok = True
                old_tdx = pd.DataFrame()
                if TDX_FILE.exists():
                    old_tdx = pd.read_csv(TDX_FILE, dtype={"code": str})
                tdx = merge_tdx(old_tdx, tdx)
                core.atomic_write_text(
                    TDX_FILE,
                    tdx.sort_values(["date", "code"]).to_csv(index=False))
                core.stamp_manifest(
                    "etf_share_tdx", source="tdx F10 cnfebd 日频份额(万份→份，只增不减)",
                    collector="workbench.pipeline.build_etf_share.run_backfill",
                    start=str(tdx["date"].min()), freq="D",
                    note=f"失败代码 {','.join(failed) if failed else '无'}")
                wide, tdx_info = apply_tdx(wide, tdx)
                core.log(f"[etf_share] TDX cnfebd {len(tdx)} 行 / {len(tdx_info)} 只"
                         f"（失败 {len(failed)}），深市历史已按真实截止日回填")
            else:
                core.log("[etf_share] TDX cnfebd 全空，降级为深市当日快照")
        except Exception as e:
            core.log(f"[etf_share] TDX cnfebd 不可用，降级为深市快照: "
                     f"{type(e).__name__}: {e}")
    # TDX 成功时深市段已由正确截止日覆盖，不再合并可能晚标一天的官网快照。
    if include_snapshot and not tdx_ok:
        try:
            snap, sz = fetch_szse_snapshot()
            wide = _merge_wide(wide, {snap: sz})
            core.log(f"[etf_share] 深市快照(降级) {snap}：{len(sz)}/{len(SZSE_CODES)} 只")
        except Exception as e:
            core.log(f"[etf_share] 深市快照失败: {type(e).__name__}: {e}")
    # 深交所官方 xlsx 当日直连：近 12 个交易日窗口覆盖合并（官方值优先于 TDX/快照），当日发布当槽即得。
    # 必须放在 apply_tdx 之后：apply_tdx 对深市整列先清空再按 TDX 截止日重填，若 xlsx 先合并，
    # TDX 未覆盖的当日（如 TDX 止于 D-1 时的 D 日）官方值会被整列清空抹掉，复盘净买卖柱状图
    # 因此恒滞后一天（2026-12-25 修复：12-24 官方 xlsx 已有全量深市值却被 TDX 清空）。
    # xlsx 日期标签=交易日（与 TDX 逐份对账中位差 0.0%），可安全覆盖 TDX 同段值。
    try:
        win = core.trade_dates(START, fetch_end)[-12:]
        sx = fetch_szse_xlsx(win[0], win[-1])
        if sx:
            wide = _merge_wide(wide, {f"{d[:4]}-{d[4:6]}-{d[6:]}": v for d, v in sx.items()})
            core.log(f"[etf_share] SZSE 官方 xlsx 直连覆盖 {len(sx)} 日（{win[0]}~{win[-1]}）")
    except Exception as e:
        core.log(f"[etf_share] SZSE xlsx 不可用，深市维持 TDX/快照: {type(e).__name__}: {e}")
    _write_wide(wide)
    return wide, len(pending), {"tdx": tdx_info, "tdx_ok": tdx_ok}


def run_quarters() -> int:
    old = {}
    if QUARTER_FILE.exists():
        try:
            d = pd.read_csv(QUARTER_FILE, dtype={"code": str})
            for _, r in d.iterrows():
                old[(str(r["date"]), str(r["code"]))] = {
                    "date": str(r["date"]), "code": str(r["code"]),
                    "shares_yi": float(r["shares_yi"]), "source": str(r.get("source") or "")}
        except (OSError, ValueError, KeyError) as e:
            core.log(f"[etf_share] 季末锚点缓存不可读，拒绝覆盖：{type(e).__name__}: {e}")
            return 0
    added = 0
    for code in SZSE_CODES:
        try:
            rows = fetch_f10_quarters(code)
        except Exception as e:
            core.log(f"[etf_share] F10 {code} 失败: {type(e).__name__}: {e}")
            continue
        for r in rows:
            k = (r["date"], code)
            if k not in old:
                added += 1
            old[k] = r
    if old:
        df = pd.DataFrame(sorted(old.values(), key=lambda x: (x["date"], x["code"])))
        core.atomic_write_text(QUARTER_FILE, df.to_csv(index=False))
    core.log(f"[etf_share] 季末锚点 {len(old)} 行（新增 {added}）")
    return added


def write_derived(wide: pd.DataFrame, meta: dict | None = None) -> None:
    index_df, total = _derive(wide)
    # 派生序列必须与日频口径一致：深市快照可能比沪市披露早一天，那天只有 6 只，
    # 若混入「全组合计」会让留存比与走势图骤降。只保留沪市已披露的交易日；
    # 那一天的深市快照仍留在宽表里，等下一交易日沪市披露后自动合并成完整截面。
    end = pd.Timestamp(_target_end()).strftime("%Y-%m-%d")   # 与宽表索引格式一致
    index_df = index_df.loc[index_df.index <= end].dropna(how="all")
    total = total.loc[total.index <= end].dropna()
    _write_frame(INDEX_FILE, index_df)
    _write_frame(TOTAL_FILE, total.to_frame())
    cal_w = core.trade_dates(START, _target_end())
    rep = core.audit_presence(wide.index, cal_w, label="etf_share_wide",
                              expected_start=START)
    sz_cols = list(SZSE_CODES)
    tdx = (meta or {}).get("tdx") or {}
    rep.update(generated_at=datetime.now().isoformat(timespec="seconds"),
               n_funds=len(CODES), n_sse=len(SSE_CODES), n_szse=len(SZSE_CODES),
               szse_start=(wide[sz_cols].notna().any(axis=1).pipe(
                   lambda s: s[s].index.min()) if wide[sz_cols].notna().any().any() else None),
               tdx_ok=bool((meta or {}).get("tdx_ok")),
               tdx_codes=len(tdx), tdx_rows=sum(v[2] for v in tdx.values()),
               tdx_span=(min(v[0] for v in tdx.values()), max(v[1] for v in tdx.values()))
               if tdx else None,
               note="深市日频由 TDX F10 cnfebd 按真实截止日回填（约一年）；更早为 NaN。"
                    "季末口径单列 etf_share_quarterly.csv，绝不互除")
    core.atomic_write_text(AUDIT, json.dumps(rep, ensure_ascii=False, indent=1))
    core.log(f"[etf_share] 连续审计 硬缺口 {len(rep['hard_gaps'])} 个，"
             f"覆盖 {rep['n_present']}/{rep['n_calendar']} 日")


def l3_fetch_day(ds: str):
    """L3 统一接口：重抓某日 36 只合计（亿份），走与采集同一套 fetcher。

    TDX cnfebd 覆盖段（含深市）可直接重抓；更早的沪市历史仍走上交所官方表。
    TDX 不可用时回退沪市口径，返回 None 让 L3 跳过该样本，不把降级伪装成验证。
    """
    day = pd.to_datetime(ds, format="%Y%m%d").strftime("%Y-%m-%d")
    try:
        tdx, _ = fetch_tdx_all()
        sub = tdx[tdx["date"] == day]
        if len(sub) >= len(CODES) - 2:
            return float(sub["shares"].sum()) / 1e8
    except Exception as e:
        core.log(f"[etf_share] L3 TDX 不可用，回退 SSE: {type(e).__name__}")
    core.throttle()
    r = fetch_sse_day(ds)
    if not r:
        return None
    return sum(r.values()) / 1e8


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="36 只宽基 ETF 份额（沪市日频 + 深市快照 + 季末锚点）")
    ap.add_argument("--max-days", type=int, default=None, help="本次最多补抓最近 N 个新交易日")
    ap.add_argument("--skip-snapshot", action="store_true", help="不抓深市当日快照（TDX 失败时的降级源）")
    ap.add_argument("--skip-tdx", action="store_true", help="不抓通达信 F10 cnfebd（仅调试/降级演练）")
    ap.add_argument("--skip-quarter", action="store_true", help="不更新东财 F10 季末锚点")
    ap.add_argument("--probe", action="store_true", help="只探测各源，不写任何文件")
    args = ap.parse_args(argv)

    core.log("=" * 56)
    core.log("宽基 ETF 份额：沪市官方 / TDX 日频回填 / 季末锚点")
    core.log("=" * 56)
    if args.probe:
        r = fetch_sse_day(_target_end())
        core.log(f"SSE {_target_end()} 命中 {len(r)}/{len(SSE_CODES)}，样例 {list(r.items())[:2]}")
        snap, sz = fetch_szse_snapshot()
        core.log(f"SZSE 快照 {snap} 命中 {len(sz)}/{len(SZSE_CODES)}")
        q = fetch_f10_quarters("159915")
        core.log(f"F10 159915 季末 {len(q)} 期，最近 {q[-1] if q else None}")
        tdx = fetch_tdx_cnfebd("159915")
        core.log(f"TDX 159915 cnfebd {len(tdx)} 日，"
                 f"{tdx['date'].min() if len(tdx) else '—'}~{tdx['date'].max() if len(tdx) else '—'}")
        return

    wide = _read_wide()
    wide = backfill_sse_columns(wide)
    wide, _, meta = run_backfill(wide, max_days=args.max_days,
                                 include_snapshot=not args.skip_snapshot,
                                 include_tdx=not args.skip_tdx)
    if not args.skip_quarter:
        run_quarters()
    write_derived(wide, meta)
    try:
        update_price_cache()
    except Exception as e:  # 收盘缓存是复盘净买卖额的换算原料，失败不阻塞份额主链
        core.log(f"[etf_share] 收盘缓存更新失败（不阻塞份额链）：{type(e).__name__}: {e}")
    _stamp(START, "深市日频由 TDX cnfebd 回填；季末口径见 etf_share_quarterly.csv")
    core.log(f"[etf_share] 完成：宽表 {len(wide)} 日 "
             f"{wide.index.min() if len(wide) else '—'}~{wide.index.max() if len(wide) else '—'}")


if __name__ == "__main__":
    main()
