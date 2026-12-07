# -*- coding: utf-8 -*-
"""股指升贴水：做期限结构与分解，不做「今天贴水多少」的读数卡。

现货对齐有缺口时的降级：不用旧现货硬套今日期货，改用**跨期年化价差**
（同日远月/近月合约价差），口径由 basis_kind 显式标注。
"""
from __future__ import annotations

import pandas as pd

from workbench.review import analytics as A

TITLE = "升贴水期限结构"


def _n(v, nd=2):
    return A.fnum(v, nd) if pd.notna(v) else None


def cross_style_text(kind: str, ic: float, im: float) -> dict:
    """跨品种结论文案按实际口径分流（纯函数，便于契约测试）。

    kind 只取 "spot" / "calendar"：前者比「近月期货相对现货」，后者比
    「远月相对近月」。不靠中文 metric 猜口径（两种 metric 都含「现货」二字）。
    早期版本固定用跨期措辞，IC/IM 都有现货时会把近月贴水误写成远月折价。
    """
    spot = kind == "spot"
    im_deeper = im < ic
    name = "IM(中证1000)" if im_deeper else "IC(中证500)"
    style = "小盘" if im_deeper else "中盘"
    if spot:
        return {
            "text": f"{name} 近月相对现货贴水更深：对冲需求偏向{style}",
            "note": "口径 =(近月期货/现货−1)×10000 按到期日年化；更负 = 贴水更深；"
                    "两品种必须用同一口径比较",
        }
    return {
        "text": f"{name} 远月相对近月折价更深：对冲需求偏向{style}",
        "note": "口径 =(远月/近月−1)×10000 年化；更负 = 远月相对近月更便宜"
                "（远月贴水更深）。两品种必须用同一口径比较",
    }


def build(ctx) -> dict:
    q = ctx.raw.get("_basis_quotes")
    if not isinstance(q, pd.DataFrame) or q.empty:
        return {"title": TITLE, "degraded": True, "rows": [],
                "reason": "无逐合约 quote.csv 缓存"}
    days = sorted(pd.to_datetime(q["date"]).dropna().unique())
    latest = days[-1]
    prev = days[-2] if len(days) > 1 else None
    day = q[pd.to_datetime(q["date"]) == latest]

    rows = []
    for prod in sorted(str(x) for x in day["product"].dropna().unique()):
        sub = day[day["product"] == prod].sort_values("days", na_position="last")
        if sub.empty:
            continue
        near = sub.iloc[0]
        near_close = float(near["close"]) if pd.notna(near["close"]) and float(near["close"]) else None
        near_days = int(near["days"]) if pd.notna(near["days"]) else None
        contracts = []
        for _, r in sub.iterrows():
            bp = _n(r.get("basis_bp"), 1)
            ann = _n(r.get("annual_bp"), 1)
            dd = int(r["days"]) if pd.notna(r.get("days")) else None
            cal_bp, cal_ann = None, None
            if near_close and dd is not None and near_days is not None and dd > near_days \
                    and pd.notna(r.get("close")):
                cal_bp = A.fnum((float(r["close"]) / near_close - 1.0) * 10000, 1)
                cal_ann = A.fnum(float(cal_bp) * 365.0 / (dd - near_days), 1) if cal_bp is not None else None
            contracts.append({
                "contract": str(r.get("contract")), "days": dd,
                "close": _n(r.get("close"), 1), "spot": _n(r.get("spot"), 1),
                "oi": _n(r.get("oi"), 0),
                "basis_bp": bp, "annual_bp": ann,
                "calendar_bp": cal_bp, "calendar_annual": cal_ann,
                "basis_kind": "spot" if bp is not None else "calendar",
                "spot_mapped": bool(pd.notna(r.get("spot"))),
            })
        curve = [(c["annual_bp"] if c["annual_bp"] is not None else c["calendar_annual"])
                 for c in contracts]
        valid = [x for x in curve if x is not None]      # 近月跨期值恒为 None，自然跳过
        slope = A.fnum(valid[-1] - valid[0], 1) if len(valid) >= 2 else None
        n_spot = sum(1 for c in contracts if c["spot_mapped"])
        rows.append({
            "product": prod, "contracts": contracts,
            "kind": "spot" if n_spot == len(contracts) else ("calendar" if n_spot == 0 else "mixed"),
            "spot_coverage": A.fnum(n_spot / len(contracts), 2),
            "slope": slope,
            "near": contracts[0] if contracts else None,
            "shape": ("远月相对近月更贵、近月折价更深" if slope is not None and slope > 0
                      else ("远月相对近月更便宜、远月折价更深" if slope is not None else "合约不足")),
        })

    by_prod = {r["product"]: r for r in rows}
    cross = None
    if "IC" in by_prod and "IM" in by_prod:
        ic = by_prod["IC"]["contracts"]
        im = by_prod["IM"]["contracts"]
        # 跨品种只比同口径：优先两者都有现货的年化基差，否则统一用远月跨期年化价差
        a = next((c["annual_bp"] for c in ic if c["annual_bp"] is not None), None)
        b = next((c["annual_bp"] for c in im if c["annual_bp"] is not None), None)
        metric, kind = "年化基差（现货口径）", "spot"
        if a is None or b is None:
            a = next((c["calendar_annual"] for c in ic if c["calendar_annual"] is not None), None)
            b = next((c["calendar_annual"] for c in im if c["calendar_annual"] is not None), None)
            metric, kind = "跨期年化价差（无现货降级口径）", "calendar"
        if a is not None and b is not None:
            wording = cross_style_text(kind, a, b)
            cross = {"metric": metric, "IC": a, "IM": b, "diff": A.fnum(b - a, 1),
                     "text": wording["text"], "note": wording["note"]}

    decomposition = []
    if prev is not None:
        pq = q[pd.to_datetime(q["date"]) == prev]
        for r in rows:
            c = r["near"]
            if not c or not c["spot_mapped"]:
                continue
            pr = pq[pq["contract"] == c["contract"]]
            if pr.empty:
                continue
            p0 = pr.iloc[0]
            fut = A.fnum((float(c["close"]) / float(p0["close"]) - 1) * 100, 3) if p0["close"] else None
            spot = A.fnum((float(c["spot"]) / float(p0["spot"]) - 1) * 100, 3) \
                if pd.notna(p0.get("spot")) else None
            prev_bp = float(p0["basis_bp"]) if pd.notna(p0.get("basis_bp")) else None
            db = A.fnum(c["basis_bp"] - prev_bp, 1) if c["basis_bp"] is not None and prev_bp is not None else None
            decomposition.append({
                "product": r["product"], "contract": c["contract"],
                "fut_chg": fut, "spot_chg": spot, "basis_chg": db,
                "driver": ("期货端主导(近似)" if fut is not None and spot is not None and abs(fut) > abs(spot)
                           else ("现货端主导(近似)" if fut is not None and spot is not None else "数据不足")),
            })

    stale_spot = sorted({r["product"] for r in rows if r["spot_coverage"] < 1})
    # 「本日无有效现货」不等于「全期无映射」：IC/IM 有现货文件但可能滞后超过
    # 5 天容忍度，IH 才是从未映射过。两种降级原因必须分开写，否则说明会失真。
    ever_spot = ({str(x) for x in q.loc[q["spot"].notna(), "product"]}
                 if "spot" in q else set())
    no_spot = sorted(p for p in stale_spot if p not in ever_spot)
    lagged = sorted(p for p in stale_spot if p in ever_spot)
    return {
        "title": TITLE, "date": pd.Timestamp(latest).date().isoformat(),
        "rows": rows, "cross_style": cross, "decomposition": decomposition,
        "stale_spot_products": stale_spot, "no_spot_products": no_spot,
        "lagged_spot_products": lagged,
        "n_quote_days": len(days),
        "method": "现货口径 basis_bp=(期货收盘/现货收盘−1)×10000，年化按到期月第三个周五剩余自然日；"
                  "merge_asof 对齐不晚于当日的最近现货且最多容忍 5 天；"
                  "超期或无现货映射时该合约 basis_bp 留空，改用同日跨期年化价差"
                  "（=(远月/近月−1)×10000 按到期日差年化），不造伪基差。",
        "disclaimer": "只作结构解释，不引用 N1「会员净持仓→次日」做预测（该回测已灭）。"
                      + (f" 本日 {', '.join(stale_spot)} 存在无有效现货的合约，这些合约只给跨期口径；"
                         if stale_spot else " 本日所有合约均取到有效现货。")
                      + (f" {', '.join(lagged)} 历史上曾对齐现货，本日因超过 5 天容忍度降级；"
                         if lagged else "")
                      + (f" {', '.join(no_spot)} 全期无现货映射。"
                         if no_spot else ""),
    }
