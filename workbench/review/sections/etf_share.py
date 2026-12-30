# -*- coding: utf-8 -*-
"""宽基 ETF 份额：指数分组走势（各组独立折线，不堆叠）+ 同口径留存比（状态层，不归因、不预测）。

硬边界：
  * 份额是基金总份额（净申赎结果），**不知道谁在申赎**；季报持有人只作人工锚点。
  * 留存比只能同源同口径：沪市用交易所日频，深市用通达信 F10 cnfebd 日频
    （两者逐日对账一致），各自只与自身历史峰值比；东财季末份额另列交叉锚点，
    绝不混入日频走势图、绝不与日频数值互除。
  * 份额相加不是资金额（各 ETF 净值不同），A500 上市短、峰值参考意义有限。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from workbench.etf_universe import (CODES, FUNDS, GROUPS, GROUP_LABELS, SSE_CODES,
                                    SZSE_CODES)
from workbench.paths import DATA
from workbench.review import analytics as A

TITLE = "宽基ETF份额"

_SSE = {f[0]: f for f in FUNDS if f[3] == "SSE"}
_SZSE = {f[0]: f for f in FUNDS if f[3] == "SZSE"}


def _daily_series(wide: pd.DataFrame, code: str) -> pd.Series:
    if wide.empty or code not in wide.columns:
        return pd.Series(dtype=float)
    return pd.to_numeric(wide[code], errors="coerce").dropna()


def _quarter_series(quarter: pd.DataFrame, code: str) -> pd.Series:
    if quarter.empty or "code" not in quarter.columns:
        return pd.Series(dtype=float)
    sub = quarter[quarter["code"].astype(str) == code]
    if sub.empty:
        return pd.Series(dtype=float)
    return pd.to_numeric(sub["shares_yi"], errors="coerce").dropna()


def build(ctx) -> dict:
    data = ctx.raw.get("_etf_share") or {}
    wide = data.get("wide") if isinstance(data.get("wide"), pd.DataFrame) else pd.DataFrame()
    quarter = data.get("quarter") if isinstance(data.get("quarter"), pd.DataFrame) else pd.DataFrame()
    audit = data.get("audit") if isinstance(data.get("audit"), dict) else {}
    anchors = data.get("anchors") if isinstance(data.get("anchors"), list) else []

    # 指数分组：与采集端同一批代码分组，单位亿份，供走势图与分组留存比共用。
    index_df = pd.DataFrame(index=wide.index) if not wide.empty else pd.DataFrame()
    sse_days = wide.index[:0]
    # 深市快照可能比沪市披露早一天：那天只有部分沪市成分，不能当「全组合计」画进走势图。
    if not wide.empty:
        # 必须是沪市全部代码已披露的交易日；TDX 会让深市提前一天有值，
        # 若只要求「非全空」，残缺截面会被画成骤降。
        sse_days = wide[list(SSE_CODES)].dropna(how="any").index
        if len(sse_days):
            index_df = index_df.loc[index_df.index <= sse_days.max()]
    # 深市 TDX 快照反向滞后沪市交易所表一天：截断日组内合计若按当日原始值求和，
    # 会静默塌缩成「仅沪市」——走势图右端出现假悬崖，留存比拿全成分峰值除以
    # 沪市单市场当前值（A500 曾因此算出 34.5%，同成分口径实为 ~76%）。
    # 按最近可得值前向填充（≤5 个交易日，与净买卖额同一容忍度），组内合计
    # 逐日成分稳定；头部缺失不回填（未上市留空，与「不伪造」一致）。
    filled = wide.ffill(limit=5) if not wide.empty else wide
    for g in GROUPS:
        cols = [f[0] for f in FUNDS if f[2] == g and f[0] in filled.columns]
        index_df[g] = (filled[cols].sum(axis=1, min_count=1) / 1e8) if cols else np.nan

    fund_rows = []
    for code, name, group, exch, label in FUNDS:
        daily = _daily_series(wide, code)
        qtr = _quarter_series(quarter, code)
        row = {"code": code, "name": name, "index": label, "group": group,
               "exchange": exch, "cur_daily_yi": A.fnum(float(daily.iloc[-1]) / 1e8, 2)
               if len(daily) else None,
               "daily_start": daily.index.min().date().isoformat() if len(daily) else None,
               "n_daily": int(len(daily)), "daily_z": A.share_change_z(daily)}
        # 日频序列统一口径：沪市交易所表、深市 TDX cnfebd（与交易所逐份对账一致）。
        row.update(A.share_retention(daily) if len(daily) >= 2 else {
            "cur": None, "peak": None, "peak_date": None,
            "retention_pct": None, "gap": None})
        qret = A.share_retention(qtr, scale=1) if len(qtr) >= 2 else {
            "cur": None, "peak": None, "peak_date": None,
            "retention_pct": None, "gap": None}
        row.update({"basis": "交易所日频" if exch == "SSE" else "TDX F10 日频(cnfebd)",
                    "basis_date": row["daily_start"],
                    "quarters": int(len(qtr)) if exch == "SZSE" else None,
                    "quarter_retention": qret["retention_pct"] if exch == "SZSE" else None,
                    "quarter_peak": qret["peak"] if exch == "SZSE" else None,
                    "quarter_peak_date": qret["peak_date"] if exch == "SZSE" else None})
        fund_rows.append(row)

    index_total = {}
    for g in GROUPS:
        s = index_df[g].dropna() if g in index_df else pd.Series(dtype=float)
        # 同成分窗口：组内全部成员都有原始值的交易日。深市成分接入日不齐
        # （2025-12-09/17 分批），且沪市历史峰值日可能早于深市接入（沪深300
        # 2024-09 峰值日只有沪市成分）——峰值与当前值都限制在同一窗口内，
        # 保证同成分可比；窗口不足 2 日时退回全序列口径并在提示里说明。
        members = [f[0] for f in FUNDS if f[2] == g and f[0] in wide.columns]
        window_start = cur_date = None
        if members and len(sse_days):
            pres = wide[members].notna().all(axis=1)
            pres = pres[pres.index <= sse_days.max()]
            common = pres[pres].index
            if len(common) >= 2:
                window_start = common.min().date().isoformat()
                cur_date = common.max().date().isoformat()
                s = s.loc[(s.index >= pd.Timestamp(window_start))
                           & (s.index <= pd.Timestamp(cur_date))]
        r = A.share_retention(s, scale=1)
        exch = {f[3] for f in FUNDS if f[2] == g}
        basis = "交易所日频" if exch == {"SSE"} else (
            "TDX F10 日频(2025-12 起)" if exch == {"SZSE"}
            else "交易所日频 + TDX 回填(深市 2025-12 起)")
        if window_start:
            note = (f"同成分窗口 {window_start} 起（组内最晚成分接入日），"
                    f"峰值与当前值同窗口同成分；当前值日 {cur_date}"
                    "（深市滞后一天，截断日组内合计含前向填充）")
        else:
            note = "同成分窗口不足，退回全序列口径"
        note += "；峰值日组内可能不含深市成分，成分变化影响可比性"
        if exch != {"SSE"}:
            note += "；深市峰值仅为 TDX 约一年窗口，与沪市长历史峰值不可横比"
        if g == "a500":
            note += "；A500 上市时间短，峰值参考意义有限"
        r.update({"name": GROUP_LABELS[g], "basis": basis, "note": note,
                  "window_start": window_start, "cur_date": cur_date})
        index_total[g] = r

    stack = A.index_stack(index_df)

    # 净买卖额（亿元）：Σ(当日份额−最近可得份额)×当日收盘（新浪日收盘），近 21 个交易日。
    # 份额口径不齐的基金当日跳过并计入 n_funds；净买卖额≠国家队仓位（公开数据不揭示主体）。
    flow_days: list[dict] = []
    price = pd.DataFrame()
    try:
        pf = DATA / "etf_price_daily.csv"
        if pf.exists():
            pdf = pd.read_csv(pf, dtype={"code": str})
            pdf["date"] = pd.to_datetime(pdf["date"], errors="coerce").dt.strftime("%Y-%m-%d")
            pdf["close"] = pd.to_numeric(pdf["close"], errors="coerce")
            price = pdf.dropna(subset=["date", "close"]).pivot_table(
                index="date", columns="code", values="close", aggfunc="last")
    except (OSError, ValueError, KeyError) as e:
        ctx.note_error("etf_share", e)
    flow_total, flow_npos = 0.0, 0
    if not wide.empty and not price.empty:
        wide_idx = list(wide.index)
        pos_of = {d: i for i, d in enumerate(wide_idx)}
        # 份额披露不全的日子不进窗口：SSE 当日表可能只回部分代码（凌晨时点），
        # 深市当晚官方 xlsx 未发布/抓取失败时当日也会只剩沪市 21/35
        # （2026-12-24 曾因此整晚滞后：xlsx 值被 apply_tdx 整列清空，12-25 修复合并顺序）。
        # 历史日仍要求全成分齐，避免一张图混着 36 只与 22 只口径；但最新一日
        # （宽表末日）只要有份额+收盘就先按已发布只数进窗并标 partial，
        # tooltip 注明 n/36 与待补采完整——补齐后下次重建自动变完整日（2026-12-30
        # 用户要求：有多少先显示多少，后面补采完整）。多取 6 天候选再截最后 21 日。
        cand = wide_idx[-27:]
        day_counts: dict = {}
        for d in cand:
            nf = sum(1 for code in CODES
                       if code in wide.columns and d in wide[code].dropna().index
                       and code in price.columns
                       and pd.notna(price[code].get(pd.Timestamp(d).strftime("%Y-%m-%d"))))
            day_counts[d] = nf
        window = [d for d in cand if day_counts.get(d, 0) >= len(CODES)][-21:]
        if cand and 0 < day_counts.get(cand[-1], 0) < len(CODES):
            window = (window + [cand[-1]])[-21:]
        for d in window:
            di = pos_of.get(d)
            if di is None:
                continue
            ds = pd.Timestamp(d).strftime("%Y-%m-%d")   # price 索引统一为 YYYY-MM-DD 字符串
            net, nf = 0.0, 0
            for code in CODES:
                if code not in wide.columns or code not in price.columns:
                    continue
                s = wide[code].dropna()
                if s.empty or d not in s.index:
                    continue
                lo = s.index[s.index < d]      # 严格取 d 之前最近可得份额，Δ 才非恒零
                if lo.empty:
                    continue
                prev_d = lo[-1]
                if di - pos_of.get(prev_d, di) > 5:
                    continue
                close = price[code].get(ds)
                if close is None or not np.isfinite(float(close)):
                    continue
                net += (float(s.loc[d]) - float(s.loc[prev_d])) / 1e8 * float(close)
                nf += 1
            flow_days.append({"date": d, "net_yi": round(net, 1), "n_funds": nf,
                              "partial": nf < len(CODES)})
    if flow_days:
        flow_total = round(sum(x["net_yi"] for x in flow_days), 1)
        flow_npos = sum(1 for x in flow_days if x["net_yi"] > 0)

    tdx_ok = bool(audit.get("tdx_ok"))
    lineage = {
        "n_funds": len(FUNDS), "n_history_full": len(SSE_CODES),
        "n_snapshot_only": 0 if tdx_ok else len(SZSE_CODES),
        "n_tdx_backfill": int(audit.get("tdx_codes") or 0),
        "tdx_rows": int(audit.get("tdx_rows") or 0),
        "szse_start": audit.get("szse_start"),
        "n_calendar": audit.get("n_calendar"), "n_present": audit.get("n_present"),
        "hard_gaps": len(audit.get("hard_gaps") or []),
        "funds": [{"code": r["code"], "start": r["daily_start"], "n": r["n_daily"],
                   "basis": r["basis"]} for r in fund_rows],
    }

    lines = []
    if flow_days:
        lines.insert(0, f"近 {len(flow_days)} 个交易日 {len(CODES)} 只合计净买卖约 {flow_total:+.1f} 亿元"
                     f"（净申购 {flow_npos} 天 / 净赎回 {len(flow_days) - flow_npos} 天）；"
                     "口径：Σ(当日份额−最近可得份额)×当日收盘（新浪日收盘），"
                     "份额不齐的基金当日跳过；净买卖额≠国家队仓位。")
    lines.append("组内留存比为同成分窗口口径：深市 TDX 快照滞后沪市一天，截断日组内合计对深市成分"
                 "按最近可得值前向填充（≤5 交易日）；峰值与当前值同窗口同成分，窗口起点=组内最晚成分接入日。"
                 "逐只留存比仍为各自同源全历史口径，与组内窗口口径不可直接互比。")
    for g in GROUPS:
        r = index_total[g]
        if r.get("retention_pct") is None:
            continue
        lines.append(f"{GROUP_LABELS[g]}组当前份额 {r['cur']:.0f} 亿份（当前值日 {r.get('cur_date') or '—'}），"
                     f"为同成分窗口（{r.get('window_start') or '全历史'} 起）内峰值 "
                     f"（{r['peak']:.0f} 亿份，{r['peak_date']}）的 {r['retention_pct']:.1f}%；"
                     "峰值与当前值同窗口同成分，只作同表刻度。")
    lines.append("A500 组上市时间短，峰值参考意义有限，不与其他指数横向比较。")
    lines.append(f"沪市 {len(SSE_CODES)} 只交易所日频可回填至 2018 年；深市 {len(SZSE_CODES)} 只官网接口虽无历史日期参数，"
                 "但通达信 F10「份额变动」可取约一年日频份额，已按真实截止日回填"
                 "（与沪市官方表逐份对账一致）；更早无免费日频源，留空、不伪造。")
    lines.append("东财 F10 季末份额只作交叉锚点，单独存放在季末表；"
                 "受份额折算与季末口径影响，绝对值不与日频互除、不混入走势图，"
                 "逐只表另列季末留存比供对照。深市日频峰值仅覆盖约一年窗口"
                 "（如 159915 期间发生份额折算），与季末锚点差距大时按口径差异处理，"
                 "不能当成「已回补」结论。")
    lines.append("份额是基金总份额的净申赎结果，不等于资金额、也不代表国家队仓位；"
                 "本卡只给可观测刻度，不给「已回补/未回补」结论。")
    if anchors:
        latest = max(anchors, key=lambda x: x["date"])
        total_shares = sum(r["cur_daily_yi"] or 0 for r in fund_rows)
        if total_shares < latest["holder_yi"]:
            lines.append(f"下界推断：{latest['date']} 季报两主体持有 "
                         f"{latest['holder_yi']:.0f} 亿份，高于当前 {len(CODES)} 只合计 "
                         f"{total_shares:.0f} 亿份，可断言至少已减少 "
                         f"{latest['holder_yi'] - total_shares:.0f} 亿份（推断，非每日观测）。")
        else:
            lines.append(f"{latest['date']} 季报两主体持有 {latest['holder_yi']:.0f} 亿份"
                         "低于当前总份额；差额可能来自其他资金，不能反推「已回补」。")

    return {
        "title": TITLE, "as_of": ctx.date, "lineage": lineage,
        "index_total": index_total, "fund_retention": fund_rows, "stack": stack,
        "flow": {"days": flow_days, "total_yi": flow_total, "n_pos": flow_npos},
        "unit": "亿份（非资金额）", "lines": lines,
        "method": "当前份额 ÷ 同一序列历史峰值；沪市=交易所日频，深市=TDX F10 cnfebd 日频；"
                  "东财季末份额只作交叉锚点、不互除；指数分组走势按周频抽样、各组独立不堆叠。",
        "disclaimer": "份额≠资金额；公开数据不揭示申赎主体。季报持有人为滞后锚点，"
                      "只给可证伪的下界判断，不冒充每日持仓。",
    }
