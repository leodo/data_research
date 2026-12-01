# -*- coding: utf-8 -*-
"""
重建全市场换手率历史（基于交易所权威成交额/市值）
==================================================
换手率定义 = 两市成交额 / 两市总市值 * 100（总市值口径）

数据可用性（2026-11-29 实测，akshare 1.20.65）：
  深交所 stock_summary_szse：2015-01 ~ 2021-12 逐日探测均正常返回
  上交所 stock_deal_daily_sse：2022-01 起可用
  旧注释「2021-07 后返回损坏文件」已过时；深市段统一抓到 2021-12-31，
  2022 起仍用上交所口径，保持历史序列前后一致。

口径统一（关键）：
  深市换手率系统性高于沪市（深市流通盘小、交投活跃），不能直接拼接。
  用市值权重把单市场换手率换算到"全市场"口径：
    2015-2021：全市场 ≈ 深市换手率 × K_SZ_TO_ALL(0.72)
    2022 起：  全市场 ≈ 沪市换手率 × K_SH_TO_ALL(1.36)
  这是用单市场权威数据 + 市值权重还原的"全市场换手率"近似，
  量级与真实全市场一致，分位走势可靠；页面来源中会明确标注。

采集治理：
  逐日请求间隔 PACE_S 节流，失败指数退避重试（防 IP 限流）；
  DONE/RAW 每 100 日增量落盘，中断后重跑续抓；
  产出对照官方交易日历做连续性审计（core.audit_daily_continuity）：
  短缺口（≤7 个交易日）插值并逐日登记，长缺口/边界缺口直接报错，
  绝不静默 interpolate/dropna 藏掉缺失。审计报告写 mood_turnover_audit.json。

输出：data/mood_turnover_rate.csv   (index=date, 列=turnover_rate，全市场桥接口径)
      data/mood_turnover_sse.csv    (index=ds, 列=turnover_sse，上交所原始口径对比图)
两份文件同一次运行产出，日期严格对齐；后者由 2022 起的沪市结果除以
K_SH_TO_ALL 精确还原，不额外发请求。
"""
import json
import time
from datetime import datetime

import numpy as np
import pandas as pd

import akshare as ak

from workbench.config import (START_TURNOVER as START, K_SZ_TO_ALL, K_SH_TO_ALL)
from workbench.core import (DATA, TODAY_TAG as TODAY, log, retry, trade_dates,
                            write_series,
                            audit_daily_continuity, stamp_manifest)

OUT = DATA / "mood_turnover_rate.csv"
RAW = DATA / "mood_turnover_raw.csv"
DONE = DATA / "mood_turnover_done.csv"
AUDIT = DATA / "mood_turnover_audit.json"

SZ_END = "20211231"     # 深市段截止；2022 起走上交所口径
PACE_S = 0.35           # 逐日请求间隔，防 IP 限流
ATTEMPTS = 4            # 单日抓取重试次数（指数退避 0.5/1/2s）


def fetch_sz_raw(ds):
    sz = ak.stock_summary_szse(date=ds)
    row = sz[sz["证券类别"] == "股票"].iloc[0]
    return {"amt": float(row["成交金额"]), "tot": float(row["总市值"]),
            "flow": float(row["流通市值"])}


def fetch_sh_rate(ds):
    sh = ak.stock_deal_daily_sse(date=ds)

    def val(name):
        row = sh[sh["单日情况"] == name]
        v = float(row["股票"].iloc[0])
        if np.isfinite(v):
            return v
        # 2022-02-25 前「股票」汇总列为 NaN，只有分板列；分板求和与汇总列
        # 在近期日期上逐项相等（2026-11-29 实测差 0.0），口径不变。
        return float(np.nansum([float(row[c].iloc[0]) for c in ("主板A", "主板B", "科创板")
                                if c in row.columns]))

    amt, tot = val("成交金额"), val("市价总值")
    return amt / tot * 100.0 if amt > 0 and tot > 0 else np.nan


def _with_backoff(fn, ds):
    try:
        return retry(lambda: fn(ds), attempts=ATTEMPTS, base=0.5, factor=2.0,
                     max_sleep=2.0, sleep=time.sleep,
                     on_retry=lambda i, e: log(
                         f"{ds} 第{i+1}/{ATTEMPTS} 次失败：{type(e).__name__}"))
    except Exception as e:
        log(f"{ds} 抓取失败（{ATTEMPTS} 次）：{type(e).__name__} {str(e)[:120]}")
        return None


def _flush(done, raw):
    pd.DataFrame({"date": list(done.keys()), "rate": list(done.values())}).to_csv(DONE, index=False)
    if raw:
        pd.DataFrame([
            {"date": ds, "sz_amt": r["amt"], "sz_tot": r["tot"], "sz_flow": r["flow"],
             "sh_amt": np.nan, "sh_tot": np.nan, "sh_flow": np.nan}
            for ds, r in sorted(raw.items())
        ]).to_csv(RAW, index=False)


def l3_fetch_day(ds: str):
    """L3 统一接口：单日换手率（与采集同一分段公式）。"""
    time.sleep(PACE_S)
    if ds <= SZ_END:
        r = fetch_sz_raw(ds)
        return r["amt"] / r["tot"] * 100.0 * K_SZ_TO_ALL
    return fetch_sh_rate(ds) * K_SH_TO_ALL


def main():
    # 用官方完整交易日历（含当日），而非新浪指数日历——后者常滞后1个交易日
    cal = trade_dates(START, TODAY)
    log(f"交易日 {len(cal)}  {cal[0]} ~ {cal[-1]}")

    # 断点续抓：优先读已算好的结果
    done = {}
    if DONE.exists():
        old = pd.read_csv(DONE)
        done = {str(r["date"]).split(".")[0]: float(r["rate"]) for _, r in old.iterrows() if np.isfinite(r["rate"])}
        log(f"续抓：已有结果 {len(done)} 日")
    raw = {}
    if RAW.exists():
        old = pd.read_csv(RAW)
        for _, r in old.iterrows():
            ds = str(r["date"]).split(".")[0]
            if np.isfinite(r.get("sz_amt", np.nan)) and r["sz_amt"] > 0 and np.isfinite(r.get("sz_tot", np.nan)):
                raw[ds] = {"amt": float(r["sz_amt"]), "tot": float(r["sz_tot"]),
                           "flow": float(r.get("sz_flow", np.nan))}
                if ds not in done:
                    done[ds] = r["sz_amt"] / r["sz_tot"] * 100.0 * K_SZ_TO_ALL
        log(f"复用深市缓存 {len(raw)} 日")

    t0 = time.time()
    failures = []
    for i, ds in enumerate(cal):
        if ds in done:
            continue
        if ds <= SZ_END:
            r = _with_backoff(fetch_sz_raw, ds)
            if r and r["amt"] > 0 and r["tot"] > 0:
                done[ds] = r["amt"] / r["tot"] * 100.0 * K_SZ_TO_ALL
                raw[ds] = r
            else:
                failures.append(ds)
        else:
            v = _with_backoff(fetch_sh_rate, ds)
            if v is not None and np.isfinite(v) and v > 0:
                done[ds] = v * K_SH_TO_ALL
            else:
                failures.append(ds)
        time.sleep(PACE_S)
        if i % 100 == 0 and i > 0:
            # 增量落盘，防中断丢失
            _flush(done, raw)
            log(f"进度 {i}/{len(cal)} 有效{len(done)} 用时{time.time()-t0:.0f}s")
    _flush(done, raw)
    if failures:
        log(f"本日未抓到的交易日 {len(failures)} 个：{failures[:10]}{'…' if len(failures) > 10 else ''}")
    if not done:
        raise RuntimeError("换手率：无任何有效数据（源全部失败），不产出空序列")

    s = pd.Series(done)
    s.index = pd.to_datetime([str(x).split(".")[0] for x in s.index], format="%Y%m%d")
    s = s.sort_index()
    full = pd.Series(index=pd.to_datetime(cal), dtype=float)
    full.loc[s.index] = s.values
    # 官方交易日历含「今天」，但盘后数据尚未发布时该日无真实值；
    # 截断到最后一个有真实数据的交易日，避免制造「幽灵数据点」。
    full = full.loc[:s.index.max()]
    full, report = audit_daily_continuity(full, cal, max_gap=7,
                                          label="turnover_rate", expected_start=cal[0])
    report["generated_at"] = datetime.now().isoformat(timespec="seconds")
    report["fetch_failures_today"] = failures
    report["segments"] = {"szse": f"{START}~{SZ_END}", "sse": "20220104~"}
    AUDIT.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    full.name = "turnover_rate"
    write_series(OUT, full, value_col="turnover_rate")
    stamp_manifest("turnover_rate", source="szse stock_summary_szse / sse stock_deal_daily_sse",
                   collector="workbench.pipeline.rebuild_turnover.main",
                   start=cal[0], audit="mood_turnover_audit.json")

    # 同步输出「上交所官方原始口径」对比序列：2022 起 done 本身就是
    # sh_rate × K_SH_TO_ALL，除以系数即可精确还原，零额外网络请求。
    sse = s[s.index >= "2022-01-04"] / K_SH_TO_ALL
    sse.name = "turnover_sse"
    write_series(DATA / "mood_turnover_sse.csv", sse,
                 value_col="turnover_sse", date_col="ds")
    log(f"同步上交所官方口径 {len(sse)} 日，末日 {sse.index[-1].date()} = {sse.iloc[-1]:.4f}%")

    log(f"完成 {len(full)} 日 {full.index.min().date()} ~ {full.index.max().date()}，"
        f"插值 {len(report['interpolated'])} 日，硬缺口 {len(report['hard_gaps'])} 个")
    log(f"最新 {full.iloc[-1]:.4f}% 近5日 {[round(x,3) for x in full.tail(5).tolist()]}")
    log(f"min/max = {full.min():.3f}% / {full.max():.3f}%")
    log(f"输出 {OUT}")


if __name__ == "__main__":
    main()
