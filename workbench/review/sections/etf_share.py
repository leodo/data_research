# -*- coding: utf-8 -*-
"""宽基 ETF 份额：累计堆积 + 同口径留存比（状态层，不归因、不预测）。

硬边界：
  * 份额是基金总份额（净申赎结果），**不知道谁在申赎**；季报持有人只作人工锚点。
  * 留存比只能同源同口径：沪市用交易所日频自身峰值，深市用东财 F10 季末
    自身峰值；两个源的数值绝不互除，季末口径不混入日频堆积图。
  * 份额相加不是资金额（各 ETF 净值不同），A500 上市短、峰值参考意义有限。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from workbench.etf_universe import (FUNDS, GROUPS, GROUP_LABELS, SSE_CODES,
                                    SZSE_CODES)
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

    # 指数分组：与采集端同一批代码分组，单位亿份，供堆积图与分组留存比共用。
    index_df = pd.DataFrame(index=wide.index) if not wide.empty else pd.DataFrame()
    # 深市快照可能比沪市披露早一天：那天只有 6 只，不能当「全组合计」画进堆积图。
    if not wide.empty:
        sse_days = wide[list(SSE_CODES)].dropna(how="all").index
        if len(sse_days):
            index_df = index_df.loc[index_df.index <= sse_days.max()]
    for g in GROUPS:
        cols = [f[0] for f in FUNDS if f[2] == g and f[0] in wide.columns]
        index_df[g] = (wide[cols].sum(axis=1, min_count=1) / 1e8) if cols else np.nan

    fund_rows = []
    for code, name, group, exch, label in FUNDS:
        daily = _daily_series(wide, code)
        qtr = _quarter_series(quarter, code)
        row = {"code": code, "name": name, "index": label, "group": group,
               "exchange": exch, "cur_daily_yi": A.fnum(float(daily.iloc[-1]) / 1e8, 2)
               if len(daily) else None,
               "daily_start": daily.index.min().date().isoformat() if len(daily) else None,
               "n_daily": int(len(daily)), "daily_z": A.share_change_z(daily)}
        if exch == "SSE":
            row.update(A.share_retention(daily))
            row.update({"basis": "交易所日频", "basis_date": row["daily_start"],
                        "quarters": None})
        else:
            # 深市：留存比取季末序列自身（同一源同一口径），日频当前值只作增量展示。
            qret = A.share_retention(qtr, scale=1) if len(qtr) >= 2 else {
                "cur": None, "peak": None, "peak_date": None,
                "retention_pct": None, "gap": None}
            row.update(qret)
            row.update({"basis": "东财F10季末", "basis_date": qtr.index.max().date().isoformat()
                        if len(qtr) else None, "quarters": int(len(qtr))})
        fund_rows.append(row)

    index_total = {}
    for g in GROUPS:
        s = index_df[g].dropna() if g in index_df else pd.Series(dtype=float)
        r = A.share_retention(s, scale=1)
        exch = {f[3] for f in FUNDS if f[2] == g}
        basis = "交易所日频" if exch == {"SSE"} else (
            "交易所日频(仅深市快照)" if exch == {"SZSE"} else "交易所日频(深市成分自接入日起)")
        note = "峰值日组内可能不含深市成分，成分变化影响可比性"
        if g == "a500":
            note += "；A500 上市时间短，峰值参考意义有限"
        r.update({"name": GROUP_LABELS[g], "basis": basis, "note": note})
        index_total[g] = r

    stack = A.index_stack(index_df)
    lineage = {
        "n_funds": len(FUNDS), "n_history_full": len(SSE_CODES),
        "n_snapshot_only": len(SZSE_CODES),
        "szse_start": audit.get("szse_start"),
        "n_calendar": audit.get("n_calendar"), "n_present": audit.get("n_present"),
        "hard_gaps": len(audit.get("hard_gaps") or []),
        "funds": [{"code": r["code"], "start": r["daily_start"], "n": r["n_daily"],
                   "basis": r["basis"]} for r in fund_rows],
    }

    lines = []
    for g in GROUPS:
        r = index_total[g]
        if r.get("retention_pct") is None:
            continue
        lines.append(f"{GROUP_LABELS[g]}组当前份额 {r['cur']:.0f} 亿份，"
                     f"为日频表历史峰值（{r['peak']:.0f} 亿份，{r['peak_date']}）的 "
                     f"{r['retention_pct']:.1f}%；峰值日组内成分可能不同，只作同表刻度。")
    lines.append("A500 组上市时间短，峰值参考意义有限，不与其他指数横向比较。")
    lines.append("沪市 10 只可回填至 2018 年；深市 6 只官方接口无历史日期参数，"
                 "只有接入日起的逐日快照，接入段之前留空、不伪造；"
                 "深市快照可能早于沪市披露一天，那天不进全组合计。")
    lines.append("深市留存比取东财 F10 季末份额自身峰值（季末口径），"
                 "与沪市日频序列分表存放；两源绝对值受口径/份额折算影响不可比，"
                 "绝不互除、不混入同一堆积图，各自只与同源自身历史比。")
    lines.append("份额是基金总份额的净申赎结果，不等于资金额、也不代表国家队仓位；"
                 "本卡只给可观测刻度，不给「已回补/未回补」结论。")
    if anchors:
        latest = max(anchors, key=lambda x: x["date"])
        total_shares = sum(r["cur_daily_yi"] or 0 for r in fund_rows)
        if total_shares < latest["holder_yi"]:
            lines.append(f"下界推断：{latest['date']} 季报两主体持有 "
                         f"{latest['holder_yi']:.0f} 亿份，高于当前 16 只合计 "
                         f"{total_shares:.0f} 亿份，可断言至少已减少 "
                         f"{latest['holder_yi'] - total_shares:.0f} 亿份（推断，非每日观测）。")
        else:
            lines.append(f"{latest['date']} 季报两主体持有 {latest['holder_yi']:.0f} 亿份"
                         "低于当前总份额；差额可能来自其他资金，不能反推「已回补」。")

    return {
        "title": TITLE, "as_of": ctx.date, "lineage": lineage,
        "index_total": index_total, "fund_retention": fund_rows, "stack": stack,
        "unit": "亿份（非资金额）", "lines": lines,
        "method": "当前份额 ÷ 同一序列历史峰值；沪市=交易所日频，深市=东财F10季末；"
                  "堆积图按指数分组、周频抽样，深市接入点单独标注。",
        "disclaimer": "份额≠资金额；公开数据不揭示申赎主体。季报持有人为滞后锚点，"
                      "只给可证伪的下界判断，不冒充每日持仓。",
    }
