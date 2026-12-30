# -*- coding: utf-8 -*-
"""
后复权收盘价缓存（腾讯 hfq，回测底座，独立 asset）
====================================================
用途：给需要算**复权收益率**的功能（严谨回测、板块浓度）提供正确的复权收盘价。
      现存 stock_daily/ 是不复权价，除权跳空会污染收益率（实测 300750 单日
      -41.82% 跳空），本缓存修正此问题。

为什么用 hfq（后复权）而不是 qfq（前复权）：
  腾讯 qfq 是**减法复权**，早期价格会变负（300750 2018 年 close=-2.07），
  算收益率完全失真；hfq 是正值且连续。复权因子是乘性常数，**前复权与后复权
  的日收益率完全相同**（(P_t·f)/(P_{t-1}·f) - 1 = P_t/P_{t-1} - 1），
  所以用 hfq 算收益率与 qfq 等价，且无负价坑。实测 hfq 把 300750 的
  -41.82% 跳空修正为真实的 -14.37%。

数据源：akshare stock_zh_a_hist_tx(symbol, start_date, end_date, adjust="hfq")，
        只取 date + close 两列。经 core.throttle 统一节流 + retry。
落盘：data/stock_daily_adj/{code}.csv（date,close），与 stock_daily 平行但
      独立，不覆盖共享层。多进程 + 逐只文件 → 天然断点续抓。
      code 格式与 stockcache 一致（sh600000 / sz300750 / bj920000）。

共享约定：本目录是**单一生产者**维护的独立 asset；消费方只读（通过 adj_close
      模块），不得自行抓取或写入。不进 REGISTRY（非 mood_*.csv 日频报告），
      但盖章出处。它是回测底座，不进入看板 consent（看板用不复权价即可）。

用法：
  python -m workbench.pipeline.build_adj_close              # 全量补齐（断点续传）
  python -m workbench.pipeline.build_adj_close --codes sh600000,sz300750  # 指定
  python -m workbench.pipeline.build_adj_close --status     # 只看覆盖进度
"""
from __future__ import annotations

import argparse
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

from workbench.config import NPROC
from workbench.core import (DATA, today_tag, init_throttle,
                            log, make_throttle_state, retry, throttle)
from workbench import stockcache

ADIR = DATA / "stock_daily_adj"
QUARANTINE = DATA / "stock_daily_adj_bad"   # 质量不合格的隔离区（不消费）
START = "20150101"
COLUMNS = ["date", "close"]
FRESH_DAYS = 1     # 缓存新鲜度容差（自然日）


def _fresh_cutoff() -> str:
    """返回视为'已最新'的最早日期：TODAY 往前 FRESH_DAYS 天。"""
    return (pd.Timestamp(today_tag()) - pd.Timedelta(days=FRESH_DAYS)).strftime("%Y%m%d")


def quality_reason(df: pd.DataFrame) -> str | None:
    """返回数据不可用原因；None 表示通过。负价和 >50% 单日跳空都不可用。"""
    if df is None or df.empty or "close" not in df:
        return "empty"
    close = pd.to_numeric(df["close"], errors="coerce")
    if close.isna().any() or (close <= 0).any():
        return "nonpositive"
    r = close / close.shift(1) - 1
    if r.abs().max() > 0.5:
        return "gap"
    return None


def quarantine(fp: Path, reason: str) -> None:
    """把坏文件移到隔离区（不删除，便于追溯）。"""
    QUARANTINE.mkdir(parents=True, exist_ok=True)
    target = QUARANTINE / f"{fp.stem}.{reason}{fp.suffix}"
    if target.exists():
        target = QUARANTINE / f"{fp.stem}.{reason}.{int(time.time())}{fp.suffix}"
    fp.replace(target)
    log(f"[adj] 隔离 {fp.name} → {target.name}")


def repair_cache() -> dict[str, int]:
    """扫描已有缓存并隔离不合格文件；历史残留也一并清洗。"""
    counts: dict[str, int] = {}
    for fp in sorted(ADIR.glob("*.csv")):
        if fp.name.startswith("bj"):
            reason = "bj"        # 北交所 hfq 源数据有跳变 bug，不纳入回测底座
        else:
            try:
                reason = quality_reason(pd.read_csv(fp)) or ""
            except Exception:  # noqa: BLE001
                reason = "unreadable"
        if reason:
            quarantine(fp, reason)
            counts[reason] = counts.get(reason, 0) + 1
    return counts


def fetch_one(code: str) -> tuple[str, str]:
    """抓单只 hfq 收盘价；已到最新则跳过，否则增量补。返回 (code, status)。"""
    import akshare as ak

    fp = ADIR / f"{code}.csv"
    last_date = None
    old = None
    if fp.exists():
        try:
            old = pd.read_csv(fp, dtype={"date": str})
            reason = quality_reason(old)
            if reason:
                quarantine(fp, reason)
                old = None
            elif len(old):
                last_date = str(old["date"].iloc[-1]).replace("-", "")[:8]
                # 容差 1 天：今天盘中未收盘，数据止于上一交易日属正常，
                # 避免每日维护把 5400 只全量重抓（2 小时）。差 >1 天才增量补。
                if last_date >= _fresh_cutoff():
                    return code, "cached"
        except Exception as e:  # noqa: BLE001
            log(f"[adj] {code} 缓存读取失败（{type(e).__name__}），重抓")
            old = None

    start = START
    if last_date:
        start = (pd.Timestamp(last_date) - pd.Timedelta(days=7)).strftime("%Y%m%d")

    def pull():
        throttle()
        d = ak.stock_zh_a_hist_tx(symbol=code, start_date=start,
                                   end_date=today_tag(), adjust="hfq")
        if d is None or len(d) == 0:
            raise ValueError("hfq 返回空")
        return d

    try:
        d = retry(pull, attempts=3, base=0.5, factor=2.0, max_sleep=1.5)
    except Exception as e:  # noqa: BLE001
        return code, f"err:{type(e).__name__}"

    dt = pd.to_datetime(d["date"]).dt.strftime("%Y-%m-%d")
    cl = pd.to_numeric(d["close"], errors="coerce")
    new = pd.DataFrame({"date": dt.values, "close": cl.values}).dropna()
    if new.empty:
        return code, "empty"
    # 质量门禁：腾讯 hfq 对少数长期停牌/重组股（含北交所）会算出负价或
    # 极端跳空（实测 sh600076 -560%、bj920090 -78%）。这类数据算收益率
    # 完全失真，拒绝落盘，标记 bad 由回测方显式决定如何处理。
    reason = quality_reason(new)
    if reason:
        return code, f"bad:{reason}"

    if old is not None and len(old):
        merged = pd.concat([old, new], ignore_index=True)
        merged["date"] = merged["date"].astype(str).str[:10]
        merged = (merged.drop_duplicates(subset=["date"], keep="last")
                        .sort_values("date"))
    else:
        merged = new.drop_duplicates(subset=["date"], keep="last").sort_values("date")

    tmp = fp.with_suffix(".tmp")
    merged[COLUMNS].to_csv(tmp, index=False, encoding="utf-8")
    tmp.replace(fp)
    return code, "ok" if old is None or old.empty else "updated"


def status() -> dict[str, int]:
    codes = [c for c in stockcache.codes() if not c.startswith("bj")]
    ADIR.mkdir(parents=True, exist_ok=True)
    have = sum(1 for c in codes if (ADIR / f"{c}.csv").exists())
    return {"total": len(codes), "have": have, "missing": len(codes) - have}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--codes", help="逗号分隔的指定代码（调试用）")
    ap.add_argument("--status", action="store_true", help="只看覆盖进度")
    ap.add_argument("--repair", action="store_true", help="隔离已缓存的坏文件后重抓")
    args = ap.parse_args()

    ADIR.mkdir(parents=True, exist_ok=True)
    if args.repair:
        fixed = repair_cache()
        log(f"[adj] 缓存清洗：{fixed or '无坏文件'}")
    st = status()
    log(f"[adj] 覆盖 {st['have']}/{st['total']}（缺 {st['missing']}）")

    if args.status:
        return

    codes = ([c.strip() for c in args.codes.split(",") if c.strip()]
             if args.codes else stockcache.codes())
    # 北交所（bj）的腾讯 hfq 复权数据有跳变 bug（实测多只单日 -52%~-78%），
    # 且北交所 2021 年才成立、不在 2015 起回测主轴内，故排除。
    n_bj = sum(1 for c in codes if c.startswith("bj"))
    if n_bj:
        log(f"[adj] 排除 {n_bj} 只北交所股票（腾讯 hfq 数据异常）")
        codes = [c for c in codes if not c.startswith("bj")]
    # skip 已到最新的：逐个交给 fetch_one 判断（它有 last_date >= TODAY 快路径）
    t0 = time.time()
    done = errs = 0
    counts: dict[str, int] = {}
    # 多进程与 build_crowding 同款：init_throttle 保证全局 >=0.35s
    with ProcessPoolExecutor(max_workers=NPROC,
                             initializer=init_throttle,
                             initargs=make_throttle_state()) as ex:
        for code, stt in ex.map(fetch_one, codes, chunksize=4):
            done += 1
            counts[stt] = counts.get(stt, 0) + 1
            if stt.startswith("err") or stt == "empty":
                errs += 1
            if done % 200 == 0:
                log(f"[adj] 进度 {done}/{len(codes)} 错误 {errs} 耗时 {time.time()-t0:.0f}s")
    log(f"[adj] 完成 {done} 只，错误 {errs}，耗时 {time.time()-t0:.0f}s，明细 {counts}")

    # 盖章出处（字典型资产集合，单一生产者）
    from workbench.core import stamp_collected
    stamp_collected("stock_daily_adj",
                    source="akshare stock_zh_a_hist_tx(adjust=hfq)",
                    collector="workbench.pipeline.build_adj_close.fetch_one",
                    freq="D", start=START[:4] + "-" + START[4:6] + "-" + START[6:])


if __name__ == "__main__":
    main()
