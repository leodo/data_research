# -*- coding: utf-8 -*-
"""板块韭菜浓度解读报告生成器 v2（纯派生零网络，浅色专业配色，信息量扩版）。

读 sector_crowding.json + sector_emflow.json + confirm_data.json + mood_data.json，
产出 reports/leek_concentration_<as_of>.html：
市场背景卡 / KPI 六卡 / 六张内联 SVG（Top15 横条 / Top5 轨迹 / 双高散点 / 小单发散 /
5 日动量发散 / 涨停家数横条）/ 全行业 31 行明细表 / 浓度×小单排名错位表 /
决策剧本（信号→动作→止损/证伪）/ 口径局限。

用法：python tools/build_leek_report.py
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "reports"
OUT.mkdir(exist_ok=True)

CROWD = json.loads((ROOT / "data" / "sector_crowding.json").read_text(encoding="utf-8"))
EMFLOW = json.loads((ROOT / "data" / "sector_emflow.json").read_text(encoding="utf-8"))
CONFIRM = json.loads((ROOT / "data" / "confirm_data.json").read_text(encoding="utf-8"))
META, LATEST, SERIES = CROWD["meta"], CROWD["latest"], CROWD["series"]
EM = {r["code"]: r for r in EMFLOW["rows"]}
AS_OF = META["as_of"]

latest_sorted = sorted(LATEST, key=lambda r: -r["score"])
scores = sorted(r["score"] for r in LATEST)
median_score = scores[len(scores) // 2]
p75 = scores[int(len(scores) * 0.75)]
own_hot = [r for r in LATEST if (r.get("self_pct") or 0) >= 90]
double_high = [r for r in LATEST
               if (r.get("self_pct") or 0) >= 80 and (r.get("amt_pct") or 0) >= 80]
accel = [r for r in LATEST if (r.get("d5") or 0) >= 3]
decel = [r for r in LATEST if (r.get("d5") or 0) <= -3]
em_sorted = sorted(EMFLOW["rows"], key=lambda r: -r["sm_ratio_today"])
em_top, em_bot = em_sorted[:10], em_sorted[-10:]
limit_sorted = sorted(LATEST, key=lambda r: -(r.get("limit_up") or 0))
# 排名错位：浓度排名 vs 小单净占比排名差 ≥ 10
rank_c = {r["code"]: i + 1 for i, r in enumerate(latest_sorted)}
rank_e = {r["code"]: i + 1 for i, r in enumerate(em_sorted)}
mismatch = [r for r in LATEST
            if abs(rank_c.get(r["code"], 31) - rank_e.get(r["code"], 31)) >= 10]

lay = CONFIRM.get("layer", {})
clim = CONFIRM.get("cards", [])
lim_detail = next((c.get("detail") or {} for c in clim if c.get("key") == "limits"), {})
vrp_detail = next((c.get("detail") or {} for c in clim if c.get("key") == "vrp"), {})
ctx_score = META.get("composite_score") or vrp_detail.get("hs300") and None
mood_score = CONFIRM.get("meta", {}).get("composite_score")
hs300 = CONFIRM.get("meta", {}).get("hs300_last")


# ---------------- SVG helpers（浅色） ----------------
INK, SUB, GRID = "#1f2329", "#6b7280", "#e5e7eb"
RED, ORANGE, TEAL, BLUE, PURPLE = "#c2410c", "#b45309", "#0f766e", "#1d4ed8", "#7c3aed"


def svg_bar_h(rows, w=900, bh=24, gap=7):
    h = len(rows) * (bh + gap) + 34
    bw = w - 300
    out = [f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img">']
    for i, r in enumerate(rows):
        y = 8 + i * (bh + gap)
        ln = max(2.0, r["score"] / 100 * bw)
        sp = r.get("self_pct")
        color = RED if sp is not None and sp >= 90 else (ORANGE if sp is not None and sp >= 70 else "#9ca3af")
        out.append(f'<text x="0" y="{y + bh - 7}" font-size="12.5" fill="{INK}">{r["name"]}</text>')
        out.append(f'<rect x="86" y="{y}" width="{ln:.1f}" height="{bh}" rx="4" fill="{color}" opacity="0.82"/>')
        out.append(f'<text x="{92 + ln:.1f}" y="{y + bh - 7}" font-size="11" fill="{SUB}">'
                   f'分 {r["score"]:.1f} · 自身 {sp if sp is not None else "-" }% · 额分位 {r.get("amt_pct", "-")} · 5日Δ {r.get("d5", 0):+.1f} · 涨停 {r.get("limit_up", 0)}</text>')
    out.append(f'<text x="86" y="{h - 6}" font-size="10.5" fill="{SUB}">横条长度=浓度分(0-100)；色阶=自身两年分位：红≥90 / 橙≥70 / 灰&lt;70</text>')
    out.append('</svg>')
    return "".join(out)


def svg_line_multi(code_names, days=60):
    w, h = 900, 280
    dates = None
    smap = {}
    for code, name in code_names:
        s = SERIES.get(code)
        if s and s.get("date"):
            smap[code] = s
            if dates is None:
                dates = s["date"][-days:]
    if not dates:
        return "<p>无序列数据</p>"
    med = []
    for d in dates:
        vals = []
        for s in smap.values():
            if d in s["date"]:
                vals.append(s["score"][s["date"].index(d)])
        med.append(sorted(vals)[len(vals) // 2] if vals else None)
    lo, hi = 100.0, 0.0
    for s in smap.values():
        i0 = s["date"].index(dates[0]) if dates[0] in s["date"] else 0
        vals = [v for v in s["score"][i0:i0 + len(dates)] if v is not None]
        if vals:
            lo, hi = min(lo, min(vals)), max(hi, max(vals))
    lo, hi = max(0, lo - 6), min(100, hi + 6)
    def yof(v): return h - 34 - (v - lo) / max(1e-6, hi - lo) * (h - 56)
    def xof(i): return 48 + i / max(1, len(dates) - 1) * (w - 70)
    colors = [RED, ORANGE, BLUE, TEAL, PURPLE]
    out = [f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img">']
    for gv in range(int(lo // 10 * 10), int(hi) + 1, 20):
        out.append(f'<line x1="48" y1="{yof(gv):.1f}" x2="{w - 22}" y2="{yof(gv):.1f}" stroke="{GRID}"/>')
        out.append(f'<text x="10" y="{yof(gv) + 4:.1f}" font-size="10" fill="{SUB}">{gv}</text>')
    for gi, (code, name) in enumerate(code_names):
        s = smap.get(code)
        if not s:
            continue
        pts = []
        for i, d in enumerate(dates):
            if d in s["date"]:
                pts.append((xof(i), yof(s["score"][s["date"].index(d)]), name))
        if len(pts) > 1:
            out.append('<polyline points="' + " ".join(f"{x:.1f},{y:.1f}" for x, y, _ in pts) +
                       f'" fill="none" stroke="{colors[gi % 5]}" stroke-width="1.8"/>')
            lx, ly, ln = pts[-1]
            out.append(f'<text x="{lx + 5:.1f}" y="{ly + 3:.1f}" font-size="10.5" fill="{colors[gi % 5]}">{ln}</text>')
    mpts = [(xof(i), yof(v)) for i, v in enumerate(med) if v is not None]
    if len(mpts) > 1:
        out.append('<polyline points="' + " ".join(f"{x:.1f},{y:.1f}" for x, y in mpts) +
                   f'" fill="none" stroke="{SUB}" stroke-width="1.1" stroke-dasharray="5 4"/>')
        out.append(f'<text x="48" y="14" font-size="10.5" fill="{SUB}">虚线=全行业中位（对照：个股板块相对中位的偏离才是拥挤信号）</text>')
    out.append(f'<text x="48" y="{h - 8}" font-size="10.5" fill="{SUB}">{dates[0]} → {dates[-1]}（60 交易日）</text>')
    out.append('</svg>')
    return "".join(out)


def svg_scatter(rows, w=900, h=360):
    out = [f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img">']
    def xof(v): return 56 + v / 100 * (w - 100)
    def yof(v): return h - 48 - v / 100 * (h - 80)
    out.append(f'<line x1="{xof(80)}" y1="20" x2="{xof(80)}" y2="{h - 48}" stroke="{GRID}"/>')
    out.append(f'<line x1="56" y1="{yof(80)}" x2="{w - 44}" y2="{yof(80)}" stroke="{GRID}"/>')
    out.append(f'<text x="{xof(80) + 6:.0f}" y="30" font-size="11" fill="{SUB}">双高象限：自身分位≥80 且成交额分位≥80</text>')
    out.append(f'<text x="{xof(82):.0f}" y="{yof(88):.0f}" font-size="10" fill="{RED}">拥挤确认区</text>')
    for r in rows:
        sp, ap = r.get("self_pct"), r.get("amt_pct")
        if sp is None or ap is None:
            continue
        rad = 4 + min(9, r["score"] / 11)
        color = RED if sp >= 80 and ap >= 80 else (ORANGE if sp >= 90 else "#9ca3af")
        out.append(f'<circle cx="{xof(sp):.1f}" cy="{yof(ap):.1f}" r="{rad:.1f}" fill="{color}" opacity="0.7"/>')
        if sp >= 80 and ap >= 80 or r["score"] >= p75:
            out.append(f'<text x="{xof(sp) + rad + 3:.1f}" y="{yof(ap) + 3:.1f}" font-size="10" fill="{INK}">{r["name"]}</text>')
    out.append(f'<text x="56" y="{h - 22}" font-size="10.5" fill="{SUB}">横轴=浓度分自身两年分位 · 纵轴=成交额自身分位 · 气泡面积=浓度分</text>')
    out.append('</svg>')
    return "".join(out)


def svg_diverge(rows, val_key="sm_ratio_today", suffix_fn=None,
                w=900, bh=20, gap=5, title_pos="净流入", title_neg="净流出"):
    h = len(rows) * (bh + gap) + 44
    mx = max(abs(r[val_key]) for r in rows) or 1
    half = (w - 260) / 2
    cx = 130 + half
    out = [f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img">']
    out.append(f'<line x1="{cx}" y1="4" x2="{cx}" y2="{h - 34}" stroke="{GRID}"/>')
    out.append(f'<text x="{cx - 40:.0f}" y="{h - 12}" font-size="10.5" fill="{SUB}">← {title_neg} 0 {title_pos} →</text>')
    for i, r in enumerate(rows):
        y = 6 + i * (bh + gap)
        v = r[val_key]
        ln = abs(v) / mx * half
        color = RED if v >= 0 else TEAL
        x = cx if v >= 0 else cx - ln
        out.append(f'<text x="0" y="{y + bh - 6}" font-size="12" fill="{INK}">{r["name"]}</text>')
        out.append(f'<rect x="{x:.1f}" y="{y}" width="{ln:.1f}" height="{bh}" rx="3" fill="{color}" opacity="0.78"/>')
        anchor = "start" if v >= 0 else "end"
        tx = cx + ln + 6 if v >= 0 else cx - ln - 6
        suffix = suffix_fn(r, v) if suffix_fn else (
            f'{v:+.2f}% · 5日 {r.get("sm_5d_yi", 0):+.0f} 亿 · 自身分位 {r.get("ratio_pct_own", "-")}')
        out.append(f'<text x="{tx:.1f}" y="{y + bh - 6}" font-size="10" fill="{SUB}" text-anchor="{anchor}">{suffix}</text>')
    out.append('</svg>')
    return "".join(out)


def svg_limit(rows, w=900, bh=20, gap=5):
    rows = rows[:10]
    h = len(rows) * (bh + gap) + 30
    mx = max((r.get("limit_up") or 0) for r in rows) or 1
    bw = w - 260
    out = [f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img">']
    for i, r in enumerate(rows):
        y = 6 + i * (bh + gap)
        ln = (r.get("limit_up") or 0) / mx * bw
        out.append(f'<text x="0" y="{y + bh - 6}" font-size="12" fill="{INK}">{r["name"]}</text>')
        out.append(f'<rect x="86" y="{y}" width="{max(1.5, ln):.1f}" height="{bh}" rx="3" fill="{BLUE}" opacity="0.75"/>')
        out.append(f'<text x="{92 + max(1.5, ln):.1f}" y="{y + bh - 6}" font-size="10" fill="{SUB}">'
                   f'涨停 {r.get("limit_up", 0)} · 最高连板 {r.get("max_streak", 0)} · 上涨占比 {r.get("up_share", "-")}% · 离散 {r.get("disp", "-")}</text>')
    out.append('</svg>')
    return "".join(out)


# ---------------- 决策剧本 ----------------
def fmt_em(code):
    r = EM.get(code)
    if not r:
        return "无小单对照"
    return f"小单净占比 {r['sm_ratio_today']:+.2f}%（自身分位 {r.get('ratio_pct_own', '-')}）、5 日累计 {r['sm_5d_yi']:+.1f} 亿"


playbook = [
    ("<b>双高 + 小单净占比自身分位≥80</b>", "散户追热延续区：板块动量短线延续概率高。动作：顺势观察龙头连板延续与浓度分次日是否续升；浓度分自身分位拐头向下（d5 转负）即离场信号，不等到排名跌出 Top10。"),
    ("<b>双高 + 小单净流出</b>", "主力高位派发嫌疑区：浓度自身分位高但增量资金在撤。动作：不追；若持有，浓度分续升而小单持续净流出=派发确认，分批减；脉冲耗尽后看超跌反弹口径（浓度低分位+恐慌缓解）而非追高。"),
    ("<b>浓度高分位 + 小单中性（自身分位 40-60）</b>", "存量高换手区：拥挤是事实但方向未定。动作：等方向——小单净占比自身分位突破 80 或跌破 20 再表态；期间只做板块内个股 alpha（离散度高时优选领涨不追补涨）。"),
    ("<b>5 日Δ≥+3 加速 + 涨停≥4 + 连板≥2</b>", "情绪龙头候选区。动作：核对上涨占比与离散度——上涨占比高且离散度低=板块齐涨真龙头区；离散度高=内部分化，胜负手在个股不在板块；龙头断板日=板块浓度见顶候选信号。"),
    ("<b>5 日Δ≤-3 退潮</b>", "退潮区。动作：新开仓避开；观察浓度分是否跌回自身分位 50 以下+小单恐慌缓解（confirm 层缩量止跌条件）作为左侧候选触发。"),
    ("<b>浓度排名与小单排名错位≥10</b>", "口径背离区：浓度（交易结构派生）与资金行为不一致。动作：优先信小单资金流方向；浓度高而小单撤=存量博弈，浓度低而小单猛抢=主力先手建仓候选，两者都不构成追高理由。"),
]
cross_checks = [
    f"confirm 层状态：{lay.get('state', '-')}（{lay.get('n_signals', 0)}/{lay.get('n_total', 3)} 触发）——"
    + "、".join(f"{i.get('name')}:{'触发' if i.get('on') else '未触发'}" for i in lay.get("items", [])),
    f"涨跌停环境：涨停 {lim_detail.get('n_limit_up', '-')} 只 / 跌停 {lim_detail.get('n_limit_down', '-')} 只，跌停占比 {lim_detail.get('down_ratio', '-')}%（5 日前 {lim_detail.get('down_ratio_5d_ago', '-')}%）——涨停家数高企时浓度分 Top 板块的涨停计数才是情绪强度有效读法。",
    f"VRP {vrp_detail.get('vrp', '-')}pp（历史分位 {vrp_detail.get('vrp_pct', '-')}%）：隐波相对已实现波动偏{'低' if (vrp_detail.get('vrp') or 0) < 0 else '高'}，尾部定价{'便宜' if (vrp_detail.get('vrp_pct') or 100) < 50 else '贵'}——浓度高+VRP 低分位=市场不为拥挤买保险，延续概率偏斜。",
    f"综合情绪分 {mood_score}（confirm meta 口径）：浓度层独立不进综合分，两者背离时浓度层提供结构解释、综合分提供水位解释。",
]

paras = []
paras.append(f"<b>总体水位：</b>{AS_OF} 全行业浓度分中位 {median_score:.1f}、P75 分位 {p75:.1f}；"
             f"自身两年分位≥90 的行业 {len(own_hot)} 个（{'、'.join(r['name'] for r in own_hot) or '无'}），"
             f"双高（自身分位≥80 且成交额分位≥80）{len(double_high)} 个（{'、'.join(r['name'] for r in double_high) or '无'}）。"
             f"横截面分位每日必有高低，单看 Top 排名容易误读；判断异常拥挤必须结合自身两年分位与成交额占比量级双确认。")
if accel:
    paras.append("<b>5 日加速脉冲：</b>" + "、".join(f"{r['name']}（Δ{r['d5']:+.1f}）" for r in sorted(accel, key=lambda x: -x['d5'])[:6]) + "。Δ≥+3 属跳升，核对涨停计数与连板高度区分真情绪脉冲与单日补涨。")
if decel:
    paras.append("<b>5 日退潮：</b>" + "、".join(f"{r['name']}（Δ{r['d5']:+.1f}）" for r in sorted(decel, key=lambda x: x['d5'])[:6]) + "。退潮板块浓度分回落慢于价格回落（结构惯性），左侧候选需等小单恐慌缓解确认。")
leader = [r for r in LATEST if (r.get("limit_up") or 0) >= 4 and (r.get("max_streak") or 0) >= 2]
if leader:
    paras.append("<b>情绪龙头候选（涨停≥4 且连板≥2）：</b>" + "、".join(
        f"{r['name']}（涨停 {r['limit_up']}、连板 {r['max_streak']}、上涨占比 {r.get('up_share', '-')}%、离散 {r.get('disp', '-')}）" for r in leader) +
        "。上涨占比与离散度联合读：齐涨低离散=板块级行情；高离散=个股行情借板块名义。")
pulse = [r for r in em_sorted[:4] if (r.get("ratio_pct_own") or 0) >= 70]
if pulse:
    paras.append("<b>小单脉冲（净占比自身分位≥70）：</b>" + "、".join(
        f"{r['name']}（{r['sm_ratio_today']:+.2f}%、自身分位 {r['ratio_pct_own']}、5 日 {r['sm_5d_yi']:+.0f} 亿）" for r in pulse) +
        "。与浓度 Top 名单交叉看错位表：小单先动浓度后动=资金引领结构；浓度先动小单后动=结构引领资金（追高已晚半拍）。")

css = """
body{background:#f6f7f9;color:#1f2329;font:14px/1.8 -apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;margin:0;padding:30px 18px}
.wrap{max-width:960px;margin:0 auto}
h1{font-size:23px;margin:0 0 4px;letter-spacing:.3px}
h2{font-size:16.5px;margin:30px 0 10px;border-left:4px solid #c2410c;padding-left:10px}
h3{font-size:14px;margin:14px 0 6px}
.sub{color:#6b7280;font-size:12.5px;margin-bottom:16px}
.kpis{display:flex;flex-wrap:wrap;gap:10px;margin:14px 0}
.kpi{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:10px 14px;min-width:140px;box-shadow:0 1px 2px rgba(16,24,40,.04)}
.kpi .k{font-size:11px;color:#6b7280}
.kpi .v{font-size:19px;font-weight:800;margin-top:2px;color:#1f2329}
.kpi .e{font-size:10.5px;color:#9ca3af;margin-top:1px}
.card{background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:14px 16px;margin:12px 0;box-shadow:0 1px 2px rgba(16,24,40,.04)}
p{margin:8px 0}
.warn{background:#fff7ed;border-left:4px solid #b45309;border-radius:6px;padding:10px 14px;font-size:12.5px;color:#78350f}
.ctx{background:#eff6ff;border-left:4px solid #1d4ed8;border-radius:6px;padding:10px 14px;font-size:12.5px;color:#1e3a8a;margin:12px 0}
table{border-collapse:collapse;width:100%;font-size:12px}
th,td{border:1px solid #e5e7eb;padding:5px 7px;text-align:right;white-space:nowrap}
th{background:#f3f4f6;color:#374151;position:sticky;top:0}
td:first-child,th:first-child{text-align:left}
tr.hl td{background:#fff1f0}
tr.hl2 td{background:#fff7ed}
.pos{color:#c2410c;font-weight:700}.neg{color:#0f766e;font-weight:700}
.pb{border-left:3px solid #0f766e;background:#f0fdfa;border-radius:6px;padding:9px 12px;margin:8px 0;font-size:12.8px}
.pb b{color:#0f766e}
.foot{color:#6b7280;font-size:11.5px;margin-top:24px;border-top:1px solid #e5e7eb;padding-top:10px}
code{background:#eef0f2;border-radius:4px;padding:1px 5px;font-size:12px}
svg{width:100%;height:auto;display:block}
"""

top5 = [(r["code"], r["name"]) for r in latest_sorted[:5]]
rows_html = []
for r in latest_sorted:
    emr = EM.get(r["code"], {})
    cls = ' class="hl"' if r["code"] in [x["code"] for x in double_high] else (
        ' class="hl2"' if (r.get("self_pct") or 0) >= 90 else "")
    rows_html.append(
        f"<tr{cls}><td>{r['name']}</td><td>{r['score']:.1f}</td><td>{r.get('pct', '-')}</td>"
        f"<td>{r.get('self_pct', '-')}</td><td>{r.get('amt_share', '-')}</td><td>{r.get('amt_pct', '-')}</td>"
        f"<td>{r.get('d5', 0):+.1f}</td><td>{r.get('limit_up', 0)}</td><td>{r.get('max_streak', 0)}</td>"
        f"<td>{r.get('up_share', '-')}</td><td>{r.get('disp', '-')}</td>"
        f"<td>{emr.get('sm_ratio_today', '-') if emr else '-'}</td><td>{emr.get('ratio_pct_own', '-') if emr else '-'}</td>"
        f"<td>{emr.get('sm_5d_yi', '-') if emr else '-'}</td></tr>")
mis_html = []
for r in sorted(mismatch, key=lambda x: -abs(rank_c[x["code"]] - rank_e[x["code"]])):
    dc, de = rank_c[r["code"]], rank_e[r["code"]]
    mis_html.append(f"<tr><td>{r['name']}</td><td>浓度第 {dc}</td><td>小单净占比第 {de}</td>"
                    f"<td>错位 {abs(dc - de)}</td><td>{r['score']:.1f} / {EM[r['code']]['sm_ratio_today']:+.2f}%</td></tr>")

html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>板块韭菜浓度解读 · {AS_OF}</title><style>{css}</style></head><body><div class="wrap">
<h1>板块韭菜浓度 · 最新日解读报告</h1>
<div class="sub">数据截至 {AS_OF} · 构建于 {META.get('built_at', '-')} · {META.get('n_industries', 31)} 个申万一级行业 · {META.get('n_stocks', 5512)} 只股票派生 · 纯派生零网络（stockcache + 点时行业映射）</div>

<div class="ctx"><b>市场背景（confirm 层口径，与浓度层独立）：</b>{'；'.join(cross_checks)}</div>

<div class="kpis">
<div class="kpi"><div class="k">浓度分中位</div><div class="v">{median_score:.1f}</div><div class="e">P75 = {p75:.1f}</div></div>
<div class="kpi"><div class="k">最高板块</div><div class="v">{latest_sorted[0]['name']} {latest_sorted[0]['score']:.1f}</div><div class="e">自身分位 {latest_sorted[0].get('self_pct', '-')}</div></div>
<div class="kpi"><div class="k">自身分位≥90</div><div class="v">{len(own_hot)} 个</div><div class="e">两年窗口异常拥挤</div></div>
<div class="kpi"><div class="k">双高板块</div><div class="v">{len(double_high)} 个</div><div class="e">自身+成交额分位≥80</div></div>
<div class="kpi"><div class="k">小单净占比最高</div><div class="v">{em_top[0]['name']} {em_top[0]['sm_ratio_today']:+.2f}%</div><div class="e">自身分位 {em_top[0].get('ratio_pct_own', '-')}</div></div>
<div class="kpi"><div class="k">涨停环境</div><div class="v">{lim_detail.get('n_limit_up', '-')} / {lim_detail.get('n_limit_down', '-')}</div><div class="e">涨停 / 跌停（只）</div></div>
</div>

<h2>① 浓度分 Top15 · 附自身分位 / 成交额分位 / 5 日动量 / 涨停计数</h2>
<div class="card">{svg_bar_h(latest_sorted[:15])}</div>

<h2>② Top5 板块近 60 交易日浓度轨迹 vs 全行业中位</h2>
<div class="card">{svg_line_multi(top5)}</div>

<h2>③ 双高定位散点：自身两年分位 × 成交额自身分位</h2>
<div class="card">{svg_scatter(LATEST)}</div>

<h2>④ 东财小单净占比 Top10 / Bottom10（红=净流入 绿=净流出）</h2>
<div class="card">{svg_diverge(em_top + em_bot)}</div>

<h2>⑤ 5 日浓度动量发散（Δ≥+3 加速 / Δ≤-3 退潮）</h2>
<div class="card">{svg_diverge(sorted(accel, key=lambda x: -x['d5'])[:6] + sorted(decel, key=lambda x: x['d5'])[:6], val_key="d5", suffix_fn=lambda r, v: f'{v:+.1f} · 浓度分 {r["score"]:.1f} · 自身分位 {r.get("self_pct", "-")}', title_pos="5日Δ加速", title_neg="5日Δ退潮")}</div>

<h2>⑥ 涨停家数 Top10 · 附连板与板块内分化</h2>
<div class="card">{svg_limit(limit_sorted)}</div>

<h2>全行业明细（31 行 · 红底=双高 · 橙底=自身分位≥90）</h2>
<div class="card" style="overflow-x:auto"><table>
<tr><th>行业</th><th>浓度分</th><th>截面分位</th><th>自身分位</th><th>额占比%</th><th>额分位</th><th>5日Δ</th><th>涨停</th><th>连板</th><th>上涨占比%</th><th>离散</th><th>小单净占比%</th><th>小单自身分位</th><th>小单5日亿</th></tr>
{''.join(rows_html)}
</table></div>

<h2>浓度 × 小单排名错位表（错位≥10 位）</h2>
<div class="card" style="overflow-x:auto"><table>
<tr><th>行业</th><th>浓度排名</th><th>小单净占比排名</th><th>错位</th><th>浓度分 / 小单净占比</th></tr>
{''.join(mis_html) or '<tr><td colspan="5">无错位≥10 的行业</td></tr>'}
</table></div>

<h2>看了能做什么：信号→动作决策剧本</h2>
{''.join(f'<div class="pb"><b>{t}</b>　{a}</div>' for t, a in playbook)}
<h3>交叉验证清单（浓度层不进综合分，背离时按下表归因）</h3>
<div class="card"><ul style="margin:4px 0;padding-left:18px">{''.join(f'<li>{c}</li>' for c in cross_checks)}</ul></div>

<h2>解读</h2>
<div class="card">{'</p><p>'.join(paras)}</div>

<h2>口径与局限（读数前必读）</h2>
<div class="warn">{META.get('disclaimer', '')} 涨停阈值：{META.get('limit_rule', '')} 自身分位窗口 {META.get('own_pct_window', 484)} 交易日、最少观测 {META.get('own_pct_min_obs', 250)}。{EMFLOW['meta'].get('disclaimer', '')} 浓度分是散户行为代理非真实散户持仓；历史触发按 20 观测去重且 t+N≤末日严格 PIT。</div>

<div class="foot">复现：<code>python -m workbench.pipeline.build_sector_crowding</code> + <code>build_sector_emflow</code> + <code>python tools/build_leek_report.py</code> · 页面版见 web/sector.html · confirm 层口径见 web/mood.html · 生成于 {datetime.now().strftime('%Y-%m-%d %H:%M')}</div>
</div></body></html>"""

out = OUT / f"leek_concentration_{AS_OF.replace('-', '')}.html"
out.write_text(html, encoding="utf-8")
print(f"written {out} ({len(html)} bytes)")
print(f"as_of={AS_OF} median={median_score:.1f} p75={p75:.1f} own_hot={len(own_hot)} double_high={len(double_high)} mismatch={len(mismatch)}")
