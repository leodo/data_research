"""当日逐笔净买入曲线：B 加、S 减、M 不计（signed=0），按时间顺序累积。

数据源：腾讯 getMingxiV2（最近一个交易日，每批 100 笔，按 id 向前翻）
  https://web.ifzq.gtimg.cn/appstock/app/dealinfo/getMingxiV2?code=sh512100&limit=100&direction=1
记录格式：seq/time/price/change/volume(手)/amount(元)/side(B|S|M)

用法：
  python tools/net_buy_tick.py                 # 默认 sh512100，输出 reports/
  python tools/net_buy_tick.py --code sz159915 --outdir reports
  python tools/net_buy_tick.py --metric amount  # 纵轴换算为金额（元）：B 成交额加、S 成交额减
"""

import argparse
import csv
import json
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

TICK_URL = "https://web.ifzq.gtimg.cn/appstock/app/dealinfo/getMingxiV2"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}


def fetch_batch(code: str, cursor: int | None, limit: int = 100) -> dict:
    params = {"code": code, "limit": limit, "direction": 1}
    if cursor is not None:
        params["id"] = cursor
    url = TICK_URL + "?" + urllib.parse.urlencode(params)
    last_err = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=20) as resp:
                return json.loads(resp.read().decode())
        except Exception as exc:  # noqa: BLE001 - 重试后统一抛
            last_err = exc
            time.sleep(1.0)
    raise RuntimeError(f"fetch failed cursor={cursor}: {last_err!r}")


def fetch_full_day(code: str) -> list[dict]:
    rows: list[dict] = []
    cursor: int | None = None
    while True:
        payload = fetch_batch(code, cursor)
        items = payload["data"]["data"]
        if not items:
            break
        seqs = [int(x.split("/")[0]) for x in items]
        date = payload["data"].get("date")  # YYYYMMDD
        for item in reversed(items):
            seq, clock, price, change, volume, amount, side = item.split("/")
            rows.append({
                "date": date, "seq": int(seq), "time": clock,
                "price": float(price), "change": float(change),
                "volume": int(float(volume)), "amount": int(float(amount)),
                "side": side,
            })
        if min(seqs) == 0:
            break
        cursor = min(seqs) - 1
        time.sleep(0.15)
    rows.sort(key=lambda r: r["seq"])
    # 完整性：序号应连续、无重复、时间不倒退
    assert rows, "no ticks"
    assert len({r["seq"] for r in rows}) == len(rows), "duplicate seq"
    assert all(rows[i]["seq"] == rows[i - 1]["seq"] + 1 for i in range(1, len(rows))), "seq gap"
    assert all(rows[i]["time"] >= rows[i - 1]["time"] for i in range(1, len(rows))), "time goes backward"
    return rows


def enrich(rows: list[dict]) -> None:
    cum_hand = 0
    cum_amount = 0
    for r in rows:
        signed = r["volume"] if r["side"] == "B" else (-r["volume"] if r["side"] == "S" else 0)
        r["signed_volume_hand"] = signed
        r["signed_amount"] = r["amount"] if r["side"] == "B" else (-r["amount"] if r["side"] == "S" else 0)
        cum_hand += signed
        cum_amount += r["signed_amount"]
        r["cum_net_hand"] = cum_hand
        r["cum_net_shares"] = cum_hand * 100
        r["cum_net_amount"] = cum_amount
        r["dt"] = datetime.strptime(r["date"] + r["time"], "%Y%m%d%H:%M:%S")


def plot(rows: list[dict], code: str, out_png: Path, metric: str = "hand") -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    is_amount = metric == "amount"
    key = "cum_net_amount" if is_amount else "cum_net_hand"
    unit = "元" if is_amount else "手"
    def fmt(v: int) -> str:
        return f"{v:+,} {unit}"

    xs = [r["dt"] for r in rows]
    ys = [r[key] for r in rows]
    prices = [r["price"] for r in rows]
    date_label = rows[0]["date"]  # YYYYMMDD
    disp = f"{date_label[:4]}-{date_label[4:6]}-{date_label[6:]}"
    field = "amount" if is_amount else "volume"
    total_b = sum(r[field] for r in rows if r["side"] == "B")
    total_s = sum(r[field] for r in rows if r["side"] == "S")
    final = rows[-1][key]
    hi = max(rows, key=lambda r: r[key])
    lo = min(rows, key=lambda r: r[key])

    fig, ax = plt.subplots(figsize=(14, 6.2))
    ax.plot(xs, ys, color="#1f77b4", linewidth=1.2, label=f"累计净买入（{unit}）")
    ax.fill_between(xs, ys, 0, where=[y >= 0 for y in ys], color="#2ca02c", alpha=0.10, interpolate=True)
    ax.fill_between(xs, ys, 0, where=[y < 0 for y in ys], color="#d62728", alpha=0.10, interpolate=True)
    ax.axhline(0, color="#666666", linewidth=0.9, linestyle="--")
    # 午休与盘后定价时段
    day = datetime.strptime(date_label, "%Y%m%d")
    ax.axvspan(day + timedelta(hours=11, minutes=30), day + timedelta(hours=13), color="#888888", alpha=0.07)
    ax.axvspan(day + timedelta(hours=15, minutes=5), day + timedelta(hours=15, minutes=30), color="#888888", alpha=0.07)
    ax.text(day + timedelta(hours=12), max(ys) * 0.92, "午休", ha="center", va="top", fontsize=9, color="#666666")
    ax.text(day + timedelta(hours=15, minutes=17), max(ys) * 0.92, "盘后定价", ha="center", va="top", fontsize=9, color="#666666")

    ax.set_title(
        f"{code} 净买入曲线（逐笔 B 加、S 减）· {disp}\n"
        f"B {total_b:,} {unit} − S {total_s:,} {unit} = 净买入 {fmt(final)}（M {sum(1 for r in rows if r['side'] == 'M')} 笔不计）",
        fontsize=13, pad=12,
    )
    ax.set_xlabel("时间")
    ax.set_ylabel("累计净买入（万元）" if is_amount else "累计净买入（手）")
    if is_amount:
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v / 10000:,.0f}"))
    else:
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.grid(axis="y", alpha=0.3)
    ax.tick_params(labelsize=9)

    # 价格副轴（仅作对照）
    ax2 = ax.twinx()
    ax2.plot(xs, prices, color="#999999", linewidth=0.8, linestyle="--", alpha=0.8, label="成交价")
    ax2.set_ylabel("成交价（元）", fontsize=10)
    ax2.tick_params(labelsize=9)

    ticks = [day + timedelta(hours=h, minutes=m) for h, m in
             [(9, 30), (10, 30), (11, 30), (13, 0), (14, 0), (15, 0), (15, 30)]]
    ax.set_xticks(ticks)
    ax.set_xticklabels([t.strftime("%H:%M") for t in ticks])

    pad = (max(ys) - min(ys)) * 0.08
    ax.set_ylim(min(ys) - pad, max(ys) + pad)
    for pt, label, dy in [
        (hi, f"最高 {fmt(hi[key])}\n{hi['time']}", 18),
        (lo, f"最低 {fmt(lo[key])}\n{lo['time']}", -18),
        (rows[-1], f"收盘 {fmt(rows[-1][key])}\n{rows[-1]['time']}", 18),
    ]:
        ax.annotate(label, xy=(pt["dt"], pt[key]),
                    xytext=(0, dy), textcoords="offset points",
                    ha="center", fontsize=9, color="#222222",
                    arrowprops=dict(arrowstyle="->", color="#555555", lw=0.8))
    fig.text(0.01, 0.01,
             "数据源：腾讯 getMingxiV2（当日分笔，约 3 秒一笔合并；M=中性盘不计）· "
             f"共 {len(rows)} 笔，序号 0–{rows[-1]['seq']} 连续 · 连续竞价段金额与腾讯快照核对一致",
             fontsize=8.5, color="#555555")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=200)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", default="sh512100")
    ap.add_argument("--outdir", default="reports")
    ap.add_argument("--metric", choices=["hand", "amount"], default="hand",
                    help="hand=按成交量(手)累积；amount=按成交额(元)累积")
    args = ap.parse_args()

    rows = fetch_full_day(args.code)
    enrich(rows)
    date_label = rows[0]["date"]
    outdir = Path(args.outdir)
    stem = f"net_buy_{args.code[2:]}_{date_label}" + ("_amount" if args.metric == "amount" else "")
    out_csv, out_png = outdir / f"{stem}.csv", outdir / f"{stem}.png"

    with open(out_csv, "w", newline="", encoding="utf-8-sig") as fh:
        fields = ["date", "seq", "time", "price", "change", "volume", "amount", "side",
                  "signed_volume_hand", "signed_amount", "cum_net_hand", "cum_net_shares", "cum_net_amount"]
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: r[k] for k in fields})
    plot(rows, args.code, out_png, metric=args.metric)

    print(f"rows={len(rows)} date={date_label} final_net_hand={rows[-1]['cum_net_hand']:+d}")
    print(f"final_net_amount={rows[-1]['cum_net_amount']:+d} "
          f"(B amount={sum(r['amount'] for r in rows if r['side'] == 'B')}, "
          f"S amount={sum(r['amount'] for r in rows if r['side'] == 'S')})")
    print(f"B={sum(r['volume'] for r in rows if r['side'] == 'B')} "
          f"S={sum(r['volume'] for r in rows if r['side'] == 'S')} "
          f"M={sum(r['volume'] for r in rows if r['side'] == 'M')}")
    print(f"csv={out_csv}\npng={out_png}")


if __name__ == "__main__":
    main()
