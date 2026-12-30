# -*- coding: utf-8 -*-
"""
破净率：A股顶底判断最硬的单指标之一（公开数据自算）
=====================================================
口径：破净个股数 ÷ 全A上市公司数 × 100%（akshare stock_a_below_net_asset_statistics，
      乐咕乐股，2005-01-05 起日频，接口一次返回全历史，无需增量合并）。
      破净率越高 = 资产折价越极端 = 市场越接近历史底部；峰值与 998/1664/2440/2635
      等历次大底高度重合。顶部预测力弱于底部，属"赔率"而非"时点"指标。

数据类别 B：一次调用返回全历史，每次整抓即可吸收新数据。接口失败时沿用旧缓存。

连续性门禁（2026-12-01 新增）：乐咕乐股在 16 个交易日上不发布该统计（实测
2018-11-13、2019-03-19、2019-05-06/08/14、2020-08-17/18、2020-12-15、2023-08-31、
2024-05-07、2024-08-16、2025-08-15/18/19、2026-02-27、2026-03-02；重抓源后仍缺，
不是采集时序问题）。这 16 日均为内部短缺口（最长 3 日 ≤7），按
docs/DATA_REPAIR_SPEC.md 走 core.audit_daily_continuity：线性插值 + 逐日登记到
data/mood_below_net_audit.json，绝不静默 dropna 把缺口藏掉。辅列中
below_net_asset 同步线性插值，total_company（家数，阶梯量）用前值填充。

输出：data/mood_below_net.csv (date, below_net_ratio, below_net_asset, total_company)
      data/mood_below_net_audit.json（插值日/硬缺口/生成时间）
用法：python -m workbench.pipeline.build_below_net
"""
import json
from datetime import datetime

import akshare as ak
import pandas as pd

from workbench.core import (DATA, today, audit_daily_continuity, atomic_write_text,
                            log, stamp_manifest, throttle, trade_dates)

OUT = DATA / "mood_below_net.csv"
AUDIT = DATA / "mood_below_net_audit.json"
MAX_GAP = 7


def fetch():
    """纯抓取（主流程与校验器 L3 共用）：一次返回全历史，含去重/排序/截尾。"""
    throttle(0.35)
    d = ak.stock_a_below_net_asset_statistics()
    d["date"] = pd.to_datetime(d["date"])
    d["below_net_ratio"] = pd.to_numeric(d["below_net_asset_ratio"], errors="coerce") * 100
    d["below_net_asset"] = pd.to_numeric(d["below_net_asset"], errors="coerce")
    d["total_company"] = pd.to_numeric(d["total_company"], errors="coerce")
    out = (d[["date", "below_net_ratio", "below_net_asset", "total_company"]]
           .dropna(subset=["below_net_ratio"])
           .drop_duplicates("date", keep="last")   # 接口偶发重复日期(实测5条)，必须去重
           .sort_values("date"))
    out = out[out["date"] <= today()]
    if len(out) < 100:
        raise ValueError(f"有效行数仅 {len(out)}，疑似接口异常")
    return out


def apply_continuity(out: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """对照官方交易日历补内部短缺口，并把插值日登记进审计 json。

    主列 below_net_ratio 走 core.audit_daily_continuity（raise_on_hard=True）：
    短缺口线性插值 + 登记，长缺口/边界缺口直接报错，不静默丢弃。
    辅列按同一批日期补齐：below_net_asset 同步线性插值；total_company 是阶梯
    计数量，用前值填充比插值更贴近真实（新股上市才跳变）。
    """
    cal_all = trade_dates("19901219")
    if not cal_all:
        log("  [below_net] 无官方交易日历缓存，跳过连续性门禁（不插值）")
        return out, {"label": "below_net", "note": "无交易日历，跳过对照",
                     "interpolated": [], "hard_gaps": []}
    s = out.set_index("date")
    s = s[~s.index.duplicated(keep="last")].sort_index()
    filled, report = audit_daily_continuity(
        s["below_net_ratio"], cal_all, max_gap=MAX_GAP, label="below_net",
        expected_start=str(s.index.min().date()))
    idx = filled.index
    aux = s[["below_net_asset", "total_company"]].reindex(idx)
    aux["below_net_asset"] = aux["below_net_asset"].interpolate(
        method="linear", limit_area="inside")
    aux["total_company"] = aux["total_company"].ffill()
    res = pd.DataFrame({"below_net_ratio": filled})
    res = res.join(aux)
    res = res.dropna(subset=["below_net_ratio"])
    res.index.name = "date"
    res = res.reset_index()
    report["generated_at"] = datetime.now().isoformat(timespec="seconds")
    return res, report


def main():
    t0 = pd.Timestamp.now()
    try:
        out = fetch()
        if OUT.exists():
            # 缓存读不出来（历史格式/损坏）时不阻断重建：上游是整抓即全历史，重建即恢复。
            try:
                old = pd.read_csv(OUT, parse_dates=["date"])
            except Exception as e:
                log(f"  旧缓存不可读（{type(e).__name__}: {e}），直接重建")
                old = None
            if old is not None and len(old) and out["date"].max() < old["date"].max():
                log("上游数据源回退，拒绝覆盖，沿用旧缓存")
                return
        out, report = apply_continuity(out)
        OUT.parent.mkdir(exist_ok=True)
        out.to_csv(OUT, index=False)
        atomic_write_text(AUDIT, json.dumps(report, ensure_ascii=False, indent=1))
        stamp_manifest("below_net", source="legulegu stock_a_below_net_asset_statistics",
                       collector="workbench.pipeline.build_below_net.main",
                       start=str(out["date"].iloc[0].date()),
                       audit="mood_below_net_audit.json")
        log(f"破净率：{len(out)} 行，{out['date'].iloc[0].date()} ~ {out['date'].iloc[-1].date()}，"
            f"当前 {out['below_net_ratio'].iloc[-1]:.2f}%，"
            f"插值 {len(report['interpolated'])} 日，硬缺口 {len(report['hard_gaps'])} 个，"
            f"用时 {(pd.Timestamp.now()-t0).total_seconds():.1f}s")
        # 历史大底对照（仅日志，供口径复核）
        for label, s, e in [("2005 998点", "2005-01-01", "2005-12-31"),
                            ("2008 1664点", "2008-09-01", "2008-12-31"),
                            ("2018 2440点", "2018-10-01", "2019-01-31"),
                            ("2024 2635点", "2024-01-01", "2024-03-31")]:
            x = out[(out["date"] >= s) & (out["date"] <= e)]
            if len(x):
                log(f"  {label:12s} 峰值 {x['below_net_ratio'].max():.2f}%")
    except Exception as e:
        log(f"破净率抓取失败：{type(e).__name__}: {e}")
        if not OUT.exists():
            raise
        log("沿用已有缓存")


if __name__ == "__main__":
    main()
