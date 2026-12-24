# -*- coding: utf-8 -*-
"""一次性校验：旧格式排名解析的结构正确性 + 新格式回归 diff（逐日）。"""
import sys
sys.path.insert(0, r"D:\project\develop\data_research")
import io
import pandas as pd
from workbench.pipeline import build_futures as bf

OLD_DATES = ["20100416", "20120104", "20150416", "20200102",
             "20200313", "20200316", "20200317", "20220722"]


def category_totals(raw: bytes):
    """从旧格式文件的「会员类别」段提取 合约 -> (期货公司长总, 非期货公司长总)。"""
    text = raw.decode("gbk", errors="replace")
    out = {}
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 9 and parts[2] in ("期货公司", "非期货公司") and parts[1]:
            try:
                long_oi = float(parts[5])
            except ValueError:
                continue
            key = (parts[1], parts[2])
            out[key] = out.get(key, 0) + long_oi
    return out


fails = []
for ds in OLD_DATES:
    products = [p for p in bf.PRODUCT_ORDER
                if ds >= bf.PRODUCTS[p]["start"].replace("-", "")]
    for p in products:
        raw = bf._http_get(bf.RANK_URL.format(ym=ds[:6], dd=ds[6:], product=p))
        if raw is None:
            fails.append(f"{ds} {p}: raw None(404)")
            continue
        df = bf.parse_rank_csv(raw, p, ds)
        if df.empty:
            fails.append(f"{ds} {p}: empty parse")
            continue
        # 结构校验 1：同合约同 side 内 rank 升序 <=> oi 降序（CFFEX 按持仓量排名披露）
        for (contract, side), g in df.groupby(["contract", "side"]):
            g = g.sort_values("rank")
            if (g["oi"].diff().dropna() > 0).any():
                bad = g[g["oi"].diff() > 0]
                fails.append(f"{ds} {p} {contract}/{side}: rank-oi 非降序 {bad[['rank','member','oi']].to_dict('records')}")
            if set(g["rank"]) != set(range(1, len(g) + 1)):
                fails.append(f"{ds} {p} {contract}/{side}: rank 不连续 {sorted(g['rank'])}")
        # 结构校验 2：前20长单合计 <= 类别汇总（期货公司+非期货公司）上限
        cats = category_totals(raw)
        if cats:
            for contract, g in df[df["side"] == "long"].groupby("contract"):
                top20 = g["oi"].sum()
                bound = cats.get((contract, "期货公司"), 0) + cats.get((contract, "非期货公司"), 0)
                if bound and top20 > bound:
                    fails.append(f"{ds} {p} {contract}: 前20长单 {top20} > 类别汇总 {bound}")
        print(f"{ds} {p}: rows={len(df)} contracts={df['contract'].nunique()} "
              f"citic={df[(df.side=='long') & (df.member.str.startswith('中信'))]['member'].unique().tolist()}")

# 回归：新格式日重抓 vs 现有缓存逐值 diff
ds = "20241127"
for p in bf.PRODUCT_ORDER:
    raw = bf._http_get(bf.RANK_URL.format(ym=ds[:6], dd=ds[6:], product=p))
    if raw is None:
        fails.append(f"regress {ds} {p}: raw None")
        continue
    fresh = bf.parse_rank_csv(raw, p, ds)
    cached = pd.read_csv(bf.cache_dir(ds) / f"rank_{p}.csv")
    cols = ["contract", "side", "rank", "member", "oi", "oi_chg"]
    a = fresh[cols].sort_values(["contract", "side", "rank"]).reset_index(drop=True)
    b = cached[cols].sort_values(["contract", "side", "rank"]).reset_index(drop=True)
    if not a.equals(b):
        fails.append(f"regress {ds} {p}: 缓存与重抓不一致 fresh={len(a)} cached={len(b)}")
    else:
        print(f"regress {ds} {p}: 缓存与重抓逐值一致 rows={len(a)}")

print("=" * 40)
if fails:
    print("FAIL:")
    for f in fails:
        print(" -", f)
    sys.exit(1)
print("ALL PASS")
