# -*- coding: utf-8 -*-
"""尾盘信号研究：数据装配（日频口径）。

输入（仓库已有缓存 + 研究补齐的 CFFEX 日行情）：
  data/futures_holdings/cache/YYYYMMDD/quote.csv   2024-11-07 ~ 2026-12-01
  research/_cffex_quotes/YYYYMMDD.csv              2022-07-01 ~ 2024-11-08（补齐）
  data/index_px/sh000905.csv                       现货收盘（至 2026-11-27，末端用新浪补）
  data/own_iv/cache/px_000852.csv                  现货收盘（至 2026-12-01）
  data/own_iv/zz500.csv / zz1000.csv               期权隐波（30D ATM 插值，%）

关键口径：
  - 主力 = 当日持仓量最大合约；
  - 基差 bp = 主力合约收盘/现货收盘 - 1；
  - Δ基差 用「同一合约」前一交易日基差相减，换月日不再产生假跳变（roll-free）；
  - 隐波变化 = 当日 IV - 前一交易日 IV（相邻交易日）。

输出 research/_tail_panel.csv + _tail_panel_meta.json。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from workbench.option_core import third_friday

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RES = Path(__file__).resolve().parent

FUT_CACHE = DATA / "futures_holdings" / "cache"
FUT_EXTRA = RES / "_cffex_quotes"
IV_FILE = {"IC": DATA / "own_iv" / "zz500.csv", "IM": DATA / "own_iv" / "zz1000.csv"}
SPOT_FILE = {"IC": DATA / "index_px" / "sh000905.csv",
             "IM": DATA / "own_iv" / "cache" / "px_000852.csv"}
PRODUCT_INDEX = {"IC": "000905", "IM": "000852"}


def contract_expiry(contract: str) -> date:
    return third_friday(2000 + int(contract[2:4]), int(contract[4:6]))


def load_quotes() -> pd.DataFrame:
    frames = []
    for p in sorted(FUT_CACHE.glob("*/quote.csv")):
        try:
            frames.append(pd.read_csv(p))
        except Exception:
            continue
    for p in sorted(FUT_EXTRA.glob("*.csv")):
        try:
            frames.append(pd.read_csv(p))
        except Exception:
            continue
    q = pd.concat(frames, ignore_index=True)
    q["date"] = pd.to_datetime(q["date"])
    q = q[q["product"].isin(("IC", "IM"))].copy()
    q["contract"] = q["contract"].astype(str).str.strip()
    q = q.dropna(subset=["close", "oi"])
    q = q[q["close"] > 0].drop_duplicates(["date", "product", "contract"], keep="last")
    return q.sort_values(["product", "contract", "date"])


def load_spot() -> dict[str, pd.Series]:
    out = {}
    for prod, p in SPOT_FILE.items():
        s = pd.read_csv(p)
        dcol = "date" if "date" in s.columns else s.columns[0]
        s[dcol] = pd.to_datetime(s[dcol])
        out[prod] = s.set_index(dcol)["close"].astype(float).sort_index()
    return out


def fill_spot_from_sina(need: dict[str, list[pd.Timestamp]]) -> dict[str, list]:
    import requests

    from workbench.core import throttle

    hdr = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"}
    url = ("https://quotes.sina.cn/cn/api/jsonp_v2.php/var%20t=/"
           "CN_MarketDataService.getKLineData")
    out = {}
    for prod, ds in need.items():
        got = {}
        if ds:
            try:
                throttle()
                r = requests.get(url, params={"symbol": "sh" + PRODUCT_INDEX[prod],
                                              "scale": "240", "ma": "no", "datalen": "30"},
                                 headers=hdr, timeout=12)
                t = r.text
                rows = json.loads(t[t.index("(") + 1: t.rindex(")")])
                got = {pd.Timestamp(x["day"]): float(x["close"]) for x in rows}
            except Exception:
                got = {}
        out[prod] = [(d, got[d]) for d in ds if d in got]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--end", default="", help="只保留 <= 该日（YYYY-MM-DD），用于锁定报告口径")
    args = ap.parse_args()
    q = load_quotes()
    if args.end:
        q = q[q["date"] <= pd.Timestamp(args.end)]
    spot = load_spot()
    # 补齐缓存落后于行情的所有交易日
    need = {}
    for prod, s in spot.items():
        dates = sorted(q.loc[q["product"] == prod, "date"].unique())
        need[prod] = [pd.Timestamp(d) for d in dates if pd.Timestamp(d) > s.index.max()]
    filled = fill_spot_from_sina({k: v[:5] for k, v in need.items()})
    for prod, rows in filled.items():
        for d, v in rows:
            spot[prod].loc[d] = v

    ivs = {}
    for prod, p in IV_FILE.items():
        d = pd.read_csv(p)
        ivs[prod] = d.set_index(pd.to_datetime(d["date"]))["iv"].astype(float).sort_index()

    frames = []
    for prod in ("IC", "IM"):
        g = q[q["product"] == prod].copy()
        sp = spot[prod]
        g = g[g["date"].isin(sp.index)]
        g["spot"] = g["date"].map(sp)
        g["basis_bp"] = (g["close"] / g["spot"] - 1) * 1e4
        g = g.sort_values(["contract", "date"])
        g["prev_basis"] = g.groupby("contract")["basis_bp"].shift(1)
        g["prev_date"] = g.groupby("contract")["date"].shift(1)
        gap = (g["date"] - g["prev_date"]).dt.days
        g.loc[gap > 7, ["prev_basis", "prev_date"]] = pd.NA
        g["db_bp"] = g["basis_bp"] - g["prev_basis"]
        g["db5_bp"] = g.groupby("contract")["basis_bp"].shift(5)
        g["db5_bp"] = g["basis_bp"] - g["db5_bp"]
        # 当日主力
        dom = g.loc[g.groupby("date")["oi"].idxmax()].copy()
        dom["product"] = prod
        frames.append(dom)
    panel = pd.concat(frames, ignore_index=True).sort_values(["product", "date"])
    panel["dte"] = [(contract_expiry(c) - d.date()).days
                    for c, d in zip(panel["contract"], panel["date"])]
    panel["basis_ann_bp"] = panel["basis_bp"] * 365 / panel["dte"].clip(lower=1)
    panel["iv"] = [ivs[p].get(d) for p, d in zip(panel["product"], panel["date"])]
    panel["spot_ret"] = panel.groupby("product")["spot"].pct_change() * 100
    panel["div"] = panel.groupby("product")["iv"].diff()
    panel["r_next"] = panel.groupby("product")["spot_ret"].shift(-1)
    panel["db_next"] = panel.groupby("product")["db_bp"].shift(-1)
    panel["iv_next"] = panel.groupby("product")["iv"].shift(-1)
    panel["roll"] = panel.groupby("product")["contract"].shift(1).notna() & \
        (panel["contract"] != panel.groupby("product")["contract"].shift(1))

    panel = panel.rename(columns={"close": "fut_close", "settle": "fut_settle"})
    keep = ["date", "product", "contract", "dte", "oi", "fut_close", "fut_settle", "spot",
            "basis_bp", "basis_ann_bp", "db_bp", "db5_bp", "iv", "div",
            "spot_ret", "r_next", "db_next", "iv_next", "roll"]
    panel[keep].to_csv(RES / "_tail_panel.csv", index=False, encoding="utf-8")
    meta = {
        "rows": int(len(panel)),
        "end": args.end or None,
        "by_product": {k: int(v) for k, v in panel.groupby("product").size().items()},
        "date_range": {k: [v["date"].min().strftime("%Y-%m-%d"),
                           v["date"].max().strftime("%Y-%m-%d")]
                       for k, v in panel.groupby("product")},
        "n_with_target": int(panel["r_next"].notna().sum()),
        "n_with_iv": int(panel["iv"].notna().sum()),
        "n_roll": int(panel["roll"].sum()),
        "spot_filled": {k: [[d.strftime("%Y-%m-%d"), v] for d, v in rows]
                        for k, rows in filled.items()},
        "iv_definition": "IC=510500 ETF期权IV；IM=MO中证1000股指期权IV（30D ATM±5%方差插值，%）",
        "basis_definition": "主力（当日持仓量最大）收盘/现货收盘-1，bp；Δ基差为同一合约对前一日，换月无假跳",
    }
    (RES / "_tail_panel_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
