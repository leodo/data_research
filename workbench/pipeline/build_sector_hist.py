# -*- coding: utf-8 -*-
"""
申万一级行业「点时分类历史」（字典型元数据，非日频序列）
==========================================================
用途：给板块浓度等按板块聚合的功能提供**时点正确**的 个股→申万一级行业 映射，
      消除"用当前成分回算历史"的前视偏差。

数据源：akshare `stock_industry_clf_hist_sw()`（申万官方分类变更历史，
        12942 行，每只股票一串 start_date + 6 位行业码）+ 现有
        `sw_industry_cons.json` 的 31 个一级码（建立 6 位码前 2 位 → 801 映射）。
        实测：6 位码前 2 位 = 一级行业，31 个前缀零冲突；2015 后分类记录
        99.7% 可映射。全部走 core.throttle 统一节流。

为什么前缀 2 位：申万 6 位码（440101/480301…）前两位就是一级行业大类，
  与 801xxx 一一对应（480301→801780 银行等），由当前成分反推 0 冲突。
  2014 年前的旧口径（110xxx 等）不在 31 个前缀内 → 记为 None，派生层
  对无映射日期跳过该股，绝不用未来成分回填。

落盘：data/sw_industry_hist.json（不进 REGISTRY、不写 mood_*.csv）。结构：
  {
    "meta": {as_of, n_codes, n_records, n_mapped, coverage, source, collector},
    "prefix_to_industry": {"48":"801780", ...},
    "hist": {"000001": [["1991-04-03", null], ["2014-02-21", "801780"], ...], ...}
  }
  hist 每个 list 按 start_date 升序；industry 为 801 一级码或 null（旧口径不可映射）。

共享约定：本文件由 sector 步骤经 ensure() 统一维护（陈旧重抓、失败沿用旧缓存），
  消费方只读 industry_at()；任何页面不得自行抓取或改写。
"""
from __future__ import annotations

import datetime
import json
from bisect import bisect_right
from typing import Any

from workbench.core import DATA, atomic_write_text, log, retry, throttle

OUT = DATA / "sw_industry_hist.json"
SOURCE = "akshare stock_industry_clf_hist_sw + sw_industry_cons prefix map"
COLLECTOR = "workbench.pipeline.build_sector_hist.fetch"
MAX_AGE_DAYS = 30          # 申万分类调整低频；月度重抓足够
MIN_COVERAGE = 0.80        # 2015 后记录可映射率下界，低于此不写盘


def fetch_hist() -> Any:
    """拉申万官方分类变更历史（1 次请求）。"""
    import akshare as ak

    def pull():
        throttle()
        df = ak.stock_industry_clf_hist_sw()
        if df is None or df.empty:
            raise ValueError("stock_industry_clf_hist_sw 返回空")
        return df

    return retry(pull, attempts=3, base=1.0, factor=2.0, max_sleep=4.0)


def fetch(cons: dict[str, Any]) -> dict[str, Any]:
    """全量构建点时历史。cons 提供 31 个一级码白名单。失败不写盘。"""
    import akshare as ak
    from collections import defaultdict

    # 31 个当前成分：股票 -> 801 码（31 次请求，与 cons 同源但这里独立拿，
    # 因为要把 6 位码和 801 码对上；cons 本身只存了 801 码）。
    throttle()
    first = ak.index_first_info_sw()
    ind_codes = [str(x).replace(".SI", "").strip() for x in first["行业代码"]]
    current: dict[str, str] = {}
    for c in ind_codes:
        throttle()
        d = ak.index_stock_cons(symbol=c)
        for _, r in d.iterrows():
            current[str(r["品种代码"]).strip().zfill(6)] = c

    df = fetch_hist()
    # 每只股票最新 6 位码 → 前缀映射
    latest6: dict[str, tuple[str, str]] = {}
    for _, r in df.iterrows():
        s = str(r["symbol"]).strip().zfill(6)
        sd = str(r["start_date"])
        if s not in latest6 or sd > latest6[s][0]:
            latest6[s] = (sd, str(r["industry_code"]))
    pref: dict[str, set[str]] = defaultdict(set)
    for s, (sd, c6) in latest6.items():
        if s in current:
            pref[str(c6)[:2]].add(current[s])
    conflicts = {k: v for k, v in pref.items() if len(v) > 1}
    if conflicts:
        raise ValueError(f"6位前缀映射冲突：{list(conflicts.items())[:3]}")
    prefix_map = {k: next(iter(v)) for k, v in pref.items()}

    # 逐股历史：start_date 升序，行业码用前缀映射；不可映射记 None。
    hist: dict[str, list[list[Any]]] = defaultdict(list)
    n_rec = 0
    n_mapped = 0
    n_rec_15 = 0
    n_mapped_15 = 0
    for _, r in df.iterrows():
        s = str(r["symbol"]).strip().zfill(6)
        sd = str(r["start_date"])[:10]
        c6 = str(r["industry_code"])
        ind = prefix_map.get(c6[:2])
        hist[s].append([sd, ind])
        n_rec += 1
        if ind:
            n_mapped += 1
        if sd >= "2015-01-01":
            n_rec_15 += 1
            if ind:
                n_mapped_15 += 1
    for s in hist:
        hist[s].sort(key=lambda x: x[0])

    coverage = n_mapped_15 / n_rec_15 if n_rec_15 else 0.0
    return {
        "meta": {
            "as_of": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "n_codes": len(hist),
            "n_records": n_rec,
            "n_mapped": n_mapped,
            "coverage_2015": round(coverage, 4),
            "n_prefix": len(prefix_map),
            "source": SOURCE,
            "collector": COLLECTOR,
        },
        "prefix_to_industry": prefix_map,
        "hist": dict(hist),
    }


def load() -> dict[str, Any] | None:
    """读已落盘历史；不存在或损坏返回 None。"""
    if not OUT.exists():
        return None
    try:
        return json.loads(OUT.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        log(f"[sector_hist] 历史缓存不可读（{type(e).__name__}），按缺失处理")
        return None


def is_stale(cached: dict[str, Any] | None,
             today: datetime.date | None = None) -> bool:
    if cached is None:
        return True
    today = today or datetime.date.today()
    try:
        as_of = datetime.datetime.strptime(
            cached["meta"]["as_of"][:10], "%Y-%m-%d").date()
    except (KeyError, TypeError, ValueError):
        return True
    return (today - as_of).days > MAX_AGE_DAYS


def _write(obj: dict[str, Any]) -> None:
    cov = obj["meta"].get("coverage_2015", 0.0)
    if obj["meta"]["n_codes"] < 1000 or cov < MIN_COVERAGE:
        raise ValueError(f"点时历史不完整：codes={obj['meta']['n_codes']} cov={cov}")
    atomic_write_text(OUT, json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    from workbench.core import stamp_collected
    stamp_collected("sw_industry_hist", source=SOURCE, collector=COLLECTOR,
                    freq="E", start=obj["meta"]["as_of"][:10])
    log(f"[sector_hist] 已建点时历史：{obj['meta']['n_codes']} 只 / "
        f"{obj['meta']['n_records']} 条 / 2015后覆盖 {cov*100:.1f}%")


def ensure(cons: dict[str, Any]) -> dict[str, Any]:
    """缓存优先；陈旧重抓，失败沿用旧缓存。"""
    from workbench.pipeline import build_sector_cons
    cached = load()
    if not is_stale(cached):
        return cached
    try:
        obj = fetch(cons)
        _write(obj)
        return obj
    except Exception as e:  # noqa: BLE001
        if cached is not None:
            log(f"[sector_hist] 重抓失败（{type(e).__name__}），沿用旧缓存")
            return cached
        raise


class IndustryAt:
    """点时行业查询器：给定股票与日期，返回当日申万一级码或 None。"""

    def __init__(self, obj: dict[str, Any]):
        self.hist = obj["hist"]
        self.names = {}
        self._dates: dict[str, list[str]] = {}
        for s, recs in self.hist.items():
            self._dates[s] = [r[0] for r in recs]

    def at(self, code6: str, date: str) -> str | None:
        recs = self.hist.get(code6)
        if not recs:
            return None
        i = bisect_right(self._dates[code6], date[:10]) - 1
        if i < 0:
            return None
        return recs[i][1]


def industry_at(obj: dict[str, Any], code6: str, date: str) -> str | None:
    """便捷函数：单次查询。批量场景请构造 IndustryAt 复用索引。"""
    return IndustryAt(obj).at(code6, date)


def main() -> None:
    from workbench.pipeline import build_sector_cons
    cons = build_sector_cons.ensure()
    obj = ensure(cons)
    print(f"点时历史就绪：{obj['meta']}")


if __name__ == "__main__":
    main()
