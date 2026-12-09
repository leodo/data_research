# -*- coding: utf-8 -*-
"""
申万一级行业成分映射（字典型元数据，非日频序列）
==================================================
用途：给「板块韭菜浓度」等按板块聚合的功能提供 个股代码 → 申万一级行业 的映射。

数据源：akshare `index_first_info_sw()`（31 个申万一级行业代码/名称）
        + `index_stock_cons(symbol=801xxx)`（各行业当前成分股 + 纳入日期）。
全部经 workbench.core.throttle 统一节流（≥0.35s/请求），不自建第二套采集。

为什么用成分接口而不是 stock_industry_clf_hist_sw 的 6 位码：
  后者给的是申万内部行业码（440101/480301…），与本项目 sw_industries/ 的
  801010 一级行业指数码不同体系；index_stock_cons 直接接受 801xxx，与板块
  指数一一对应，且带「纳入日期」可做点时判断（本次仅存，不在浓度里前视使用）。

落盘：data/sw_industry_cons.json（字典型元数据，不是日期命名的源缓存，不进
  REGISTRY，也不写 mood_*.csv）。结构：
  {
    "meta": {as_of, n_industries, n_members, n_codes, source, collector},
    "industries": [{"code":"801010","name":"农林牧渔","n":104}, ...],
    "members": {"000001": {"code":"801780","name":"银行","since":"..."}, ...}
  }
  同一只股票若出现在多个行业（指数调整期），保留纳入日期最新的一条。

共享约定：本文件是 sector 步骤的派生输入，消费方只读；重采由 sector 步骤
  通过 fetch() 统一触发，任何页面/功能不得自行抓取或改写。
"""
from __future__ import annotations

import datetime
from typing import Any

import pandas as pd

from workbench.config import STOCK_FULL_CODES
from workbench.core import DATA, atomic_write_text, log, retry, throttle

OUT = DATA / "sw_industry_cons.json"
SOURCE = "akshare index_first_info_sw + index_stock_cons(801xxx)"
COLLECTOR = "workbench.pipeline.build_sector_cons.fetch"
# 申万成分每年调整若干次；缓存超过此天数即重抓（scheduler 每日跑 sector 步
# 时会自然触发），避免"每天自动维护"对映射这张表形同虚设。
MAX_AGE_DAYS = 7


def fetch_industries() -> list[dict[str, Any]]:
    """拉 31 个申万一级行业的代码与名称。"""
    import akshare as ak

    def pull():
        throttle()
        df = ak.index_first_info_sw()
        if df is None or df.empty:
            raise ValueError("index_first_info_sw 返回空")
        return df

    df = retry(pull, attempts=3, base=1.0, factor=2.0, max_sleep=4.0)
    rows = []
    for _, r in df.iterrows():
        code = str(r["行业代码"]).replace(".SI", "").strip()
        rows.append({"code": code, "name": str(r["行业名称"]).strip()})
    return rows


def fetch_members(code: str) -> pd.DataFrame:
    """拉单个行业的成分股（带纳入日期）。"""
    import akshare as ak

    def pull():
        throttle()
        d = ak.index_stock_cons(symbol=code)
        if d is None or d.empty:
            raise ValueError(f"{code} 成分为空")
        return d

    return retry(pull, attempts=3, base=1.0, factor=2.0, max_sleep=4.0)


def fetch() -> dict[str, Any]:
    """全量构建映射字典。失败不写盘，由调用方决定是否沿用旧缓存。"""
    industries = fetch_industries()
    members: dict[str, dict[str, str]] = {}
    since_rank: dict[str, str] = {}
    n_entries = 0
    for ind in industries:
        df = fetch_members(ind["code"])
        ind["n"] = len(df)
        for _, r in df.iterrows():
            code = str(r["品种代码"]).strip().zfill(6)
            since = str(r.get("纳入日期", "") or "")
            n_entries += 1
            # 一只股票多行业时保留纳入日期最新者；空日期视为最早。
            if code not in members or since > since_rank.get(code, ""):
                members[code] = {"code": ind["code"], "name": ind["name"]}
                since_rank[code] = since
    return {
        "meta": {
            "as_of": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "n_industries": len(industries),
            "n_members": n_entries,
            "n_codes": len(members),
            "source": SOURCE,
            "collector": COLLECTOR,
        },
        "industries": industries,
        "members": members,
    }


def load() -> dict[str, Any] | None:
    """读已落盘映射；不存在或损坏返回 None。"""
    if not OUT.exists():
        return None
    try:
        import json
        return json.loads(OUT.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        log(f"[sector_cons] 映射缓存不可读（{type(e).__name__}），本次按缺失处理")
        return None


def is_stale(cached: dict[str, Any] | None, today: datetime.date | None = None) -> bool:
    """映射是否超过 MAX_AGE_DAYS；缓存缺失或 as_of 不可解析视为陈旧。"""
    if cached is None:
        return True
    today = today or datetime.date.today()
    try:
        as_of = datetime.datetime.strptime(cached["meta"]["as_of"][:10], "%Y-%m-%d").date()
    except (KeyError, TypeError, ValueError):
        return True
    return (today - as_of).days > MAX_AGE_DAYS


def _write(obj: dict[str, Any]) -> None:
    """完整性校验 + 盖章写盘。"""
    if obj["meta"]["n_industries"] < 30 or obj["meta"]["n_codes"] < STOCK_FULL_CODES:
        raise ValueError(f"映射不完整：{obj['meta']}")
    import json
    atomic_write_text(OUT, json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    from workbench.core import stamp_collected
    stamp_collected("sw_industry_cons", source=SOURCE, collector=COLLECTOR,
                    freq="E", start=obj["meta"]["as_of"][:10])
    log(f"[sector_cons] 已建映射：{obj['meta']['n_industries']} 行业 / "
        f"{obj['meta']['n_codes']} 只股票 / {obj['meta']['n_members']} 条成分")


def ensure() -> dict[str, Any]:
    """缓存优先；无缓存或缓存陈旧则重抓。重抓失败但旧缓存可用时沿用旧缓存。

    这样既满足"每天自动维护"（陈旧会重抓），又不因源临时不可达而丢历史映射。
    """
    cached = load()
    if not is_stale(cached):
        return cached
    try:
        obj = fetch()
        _write(obj)
        return obj
    except Exception as e:  # noqa: BLE001
        if cached is not None:
            log(f"[sector_cons] 重抓失败（{type(e).__name__}），沿用旧缓存 "
                f"as_of={cached.get('meta', {}).get('as_of', '?')}")
            return cached
        raise


def main() -> None:
    obj = ensure()
    print(f"映射就绪：{obj['meta']}")


if __name__ == "__main__":
    main()
