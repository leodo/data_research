# -*- coding: utf-8 -*-
"""最新日板块韭菜浓度解读报告生成器（纯派生零网络）。

读 data/sector_crowding.json + data/sector_emflow.json，产出 reports/leek_concentration_<as_of>.html：
KPI 卡 + 4 张内联 SVG 图（浓度 Top15 横条 / Top5 60 日轨迹线 / 自身分位×成交额分位散点 / 小单净占比发散条）
+ 规则化解读文字 + 口径局限披露。图表为手写 SVG，不依赖浏览器运行时。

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
META, LATEST, SERIES = CROWD["meta"], CROWD["latest"], CROWD["series"]
EM = {r["code"]: r for r in EMFLOW["rows"]}
AS_OF = META["as_of"]

latest_sorted = sorted(LATEST, key=lambda r: -r["score"])
median_score = sorted(r["score"] for r in LATEST)[len(LATEST) // 2]
own_hot = [r for r in LATEST if (r.get("self_pct") or 0) >= 90]
double_high = [r for r in LATEST
               if (r.get("self_pct") or 0) >= 80 and (r.get("amt_pct") or 0) >= 80]
accel = [r for r in LATEST if (r.get("d5") or 0) >= 3]
decel = [r for r in LATEST if (r.get("d5") or 0) <= -3]
em_sorted = sorted(EMFLOW["rows"], key=lambda r: -r["sm_ratio_today"])
em_top, em_bot = em_sorted[:8], em_sorted[-8:]


# ---------------- SVG helpers ----------------
def svg_bar_h(rows, w=860, bh=26, gap=8):
    """横向条：score 轴 0-100，条色按 self_pct 分层。"""
    h = len(rows) * (bh + gap) + 46
    maxv = 100.0
    bw = w - 250
    out = [f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img">']
    for i, r in enumerate(rows):
        y = 10 + i * (bh + gap)
        ln = max(2.0, r["score"] / maxv * bw)
        sp = r.get("self_pct")
        color = "#e23b2e" if sp is not None and sp >= 90 else (
            "#e8842c" if sp is not None and sp >= 70 else "#8a93a0")
        out.append(f'<text x="0" y="{y + bh - 8}" font-size="12" fill="#c8ccd4">{r["name"]}</text>')
        out.append(f'<rect x="110" y="{y}" width="{ln:.1f}" height="{bh}" rx="4" fill="{color}" opacity="0.85"/>')
        out.append(f'<text x="{116 + ln:.1f}" y="{y + bh - 8}" font-size="11" fill="#e6e8ec">'
                   f'{r["score"]:.1f} · 自身{sp if sp is not None else "-"}%</text>')
    out.append('</svg>')
    return "".join(out)


def svg_line_multi(code_names, days=60):
    """Top5 板块最近 days 日浓度轨迹 + 全行业中位线。"""
    w, h = 860, 260
    dates = None
    series_map = {}
    med = []
    for code, name in code_names:
        s = SERIES.get(code)
        if not s or not s.get("date"):
            continue
        series_map[code] = s
        if dates is None:
            dates = s["date"][-days:]
    if not dates:
        return "<p>无序列数据</p>"
    # 中位线：对齐日期取各行业中位 score
    for i, d in enumerate(dates):
        vals = []
        for s in series_map.values():
            idx = s["date"].index(d) if d in s["date"] else None
            if idx is not None:
                vals.append(s["score"][idx])
        med.append(sorted(vals)[len(vals) // 2] if vals else None)
    lo, hi = 0, 100
    for s in series_map.values():
        idx0 = s["date"].index(dates[0]) if dates[0] in s["date"] else 0
        vals = s["score"][idx0:idx0 + len(dates)]
        vals = [v for v in vals if v is not None]
        if vals:
            lo = min(lo, min(vals))
            hi = max(hi, max(vals))
    pad = 6
    lo = max(0, lo - pad)
    hi = min(100, hi + pad)
    def yof(v):
        return h - 30 - (v - lo) / max(1e-6, hi - lo) * (h - 50)
    def xof(i):
        return 46 + i / max(1, len(dates) - 1) * (w - 66)
    colors = ["#e23b2e", "#e8842c", "#1e88ff", "#12864f", "#a05ce2"]
    out = [f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img">']
    for gv in range(int(lo), int(hi) + 1, 20):
        out.append(f'<line x1="46" y1="{yof(gv):.1f}" x2="{w - 20}" y2="{yof(gv):.1f}" stroke="#2a2f36"/>')
        out.append(f'<text x="8" y="{yof(gv) + 4:.1f}" font-size="10" fill="#8a93a0">{gv}</text>')
    for gi, (code, name) in enumerate(code_names):
        s = series_map.get(code)
        if not s:
            continue
        idx0 = s["date"].index(dates[0]) if dates[0] in s["date"] else 0
        pts = []
        for i, d in enumerate(dates):
            idx = s["date"].index(d) if d in s["date"] else None
            if idx is None:
                continue
            pts.append(f"{xof(i):.1f},{yof(s['score'][idx]):.1f}")
        if len(pts) > 1:
            out.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{colors[gi % 5]}" stroke-width="1.6"/>')
            lx, ly = pts[-1].split(",")
            out.append(f'<text x="{float(lx) + 4:.1f}" y="{float(ly) + 3:.1f}" font-size="10" fill="{colors[gi % 5]}">{name}</text>')
    mpts = [f"{xof(i):.1f},{yof(v):.1f}" for i, v in enumerate(med) if v is not None]
    if len(mpts) > 1:
        out.append(f'<polyline points="{" ".join(mpts)}" fill="none" stroke="#e6e8ec" stroke-width="1" stroke-dasharray="4 3"/>')
        out.append('<text x="46" y="14" font-size="10" fill="#8a93a0">虚线=全行业中位</text>')
    out.append(f'<text x="46" y="{h - 8}" font-size="10" fill="#8a93a0">{dates[0]} → {dates[-1]}</text>')
    out.append('</svg>')
    return "".join(out)


def svg_scatter(rows, w=860, h=320):
    """x=自身分位(0-100) y=成交额分位(0-100) 气泡=score；80 象限线。"""
    out = [f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img">']
    def xof(v):
        return 52 + v / 100 * (w - 90)
    def yof(v):
        return h - 42 - v / 100 * (h - 70)
    out.append(f'<line x1="{xof(80)}" y1="16" x2="{xof(80)}" y2="{h - 42}" stroke="#2a2f36"/>')
    out.append(f'<line x1="52" y1="{yof(80)}" x2="{w - 38}" y2="{yof(80)}" stroke="#2a2f36"/>')
    out.append(f'<text x="{xof(81)}" y="26" font-size="10" fill="#8a93a0">自身分位≥80 且成交额分位≥80 = 双高</text>')
    for r in rows:
        sp, ap = r.get("self_pct"), r.get("amt_pct")
        if sp is None or ap is None:
            continue
        rad = 4 + min(10, r["score"] / 10)
        color = "#e23b2e" if sp >= 80 and ap >= 80 else ("#e8842c" if sp >= 90 else "#8a93a0")
        out.append(f'<circle cx="{xof(sp):.1f}" cy="{yof(ap):.1f}" r="{rad:.1f}" fill="{color}" opacity="0.75"/>')
        if sp >= 80 and ap >= 80:
            out.append(f'<text x="{xof(sp) + rad + 3:.1f}" y="{yof(ap) + 3:.1f}" font-size="10" fill="#e6e8ec">{r["name"]}</text>')
    out.append(f'<text x="52" y="{h - 20}" font-size="10" fill="#8a93a0">自身两年分位（横轴） vs 成交额自身分位（纵轴）</text>')
    out.append('</svg>')
    return "".join(out)


def svg_diverge(rows, w=860, bh=22, gap=6):
    """小单净占比发散条：正红负绿，中轴 0。"""
    h = len(rows) * (bh + gap) + 40
    mx = max(abs(r["sm_ratio_today"]) for r in rows) or 1
    half = (w - 200) / 2
    out = [f'<svg viewBox="0 0 {w} {h}" xmlns="http://www.w3.org/2000/svg" role="img">']
    cx = 150 + half
    out.append(f'<line x1="{cx}" y1="4" x2="{cx}" y2="{h - 30}" stroke="#2a2f36"/>')
    for i, r in enumerate(rows):
        y = 8 + i * (bh + gap)
        v = r["sm_ratio_today"]
        ln = abs(v) / mx * half
        color = "#e23b2e" if v >= 0 else "#12864f"
        x = cx if v >= 0 else cx - ln
        out.append(f'<text x="0" y="{y + bh - 7}" font-size="12" fill="#c8ccd4">{r["name"]}</text>')
        out.append(f'<rect x="{x:.1f}" y="{y}" width="{ln:.1f}" height="{bh}" rx="3" fill="{color}" opacity="0.8"/>')
        out.append(f'<text x="{(cx + ln + 6) if v >= 0 else (cx - ln - 6):.1f}" y="{y + bh - 7}" font-size="10" '
                   f'fill="#e6e8ec" text-anchor="{"start" if v >= 0 else "end"}">'
                   f'{v:+.2f}% · 自身分位{r.get("ratio_pct_own", "-")}</text>')
    out.append('</svg>')
    return "".join(out)


# ---------------- 解读文字（规则化） ----------------
def fmt_em(code):
    r = EM.get(code)
    if not r:
        return "无小单对照"
    return (f"小单净占比 {r['sm_ratio_today']:+.2f}%（自身分位 {r.get('ratio_pct_own', '-')}）、"
            f"5 日累计 {r['sm_5d_yi']:+.1f} 亿")


paras = []
paras.append(f"<b>总体水位：</b>{AS_OF} 全行业浓度分中位 {median_score:.1f}；"
             f"自身两年分位≥90 的行业 {len(own_hot)} 个"
             f"（{ '、'.join(r['name'] for r in own_hot[:6]) or '无' }），"
             f"双高（自身分位≥80 且成交额分位≥80）{len(double_high)} 个。"
             f"横截面分位每日必有高低，判断异常拥挤须结合自身两年分位与成交额占比量级，单看排名容易误读。")
if double_high:
    seg = []
    for r in double_high[:6]:
        seg.append(f"<b>{r['name']}</b>（分 {r['score']:.1f}、自身 {r['self_pct']:.0f}%、成交额分位 {r['amt_pct']:.0f}%、"
                   f"5 日Δ {r.get('d5', 0):+.1f}、涨停 {r.get('limit_up', 0)} 家；{fmt_em(r['code'])}）")
    paras.append("<b>双高拥挤清单：</b>" + "；".join(seg) +
                 "。双高=追钱浓度自身异常+成交体量确认；叠加小单方向区分：小单净占比高且自身分位高=散户追热延续，"
                 "小单净流出而浓度自身分位高=主力高位派发嫌疑，优先信资金流口径。")
if accel:
    paras.append("<b>5 日加速：</b>" + "、".join(f"{r['name']}（{r['d5']:+.1f}）" for r in sorted(accel, key=lambda x: -x['d5'])[:5]) +
                 "。浓度分 5 日跳升≥3 属脉冲加速，结合涨停家数与连板高度判断情绪龙头候选。")
if decel:
    paras.append("<b>5 日退潮：</b>" + "、".join(f"{r['name']}（{r['d5']:+.1f}）" for r in sorted(decel, key=lambda x: x['d5'])[:5]) + "。")
leader = [r for r in LATEST if (r.get("limit_up") or 0) >= 4 and (r.get("max_streak") or 0) >= 2]
if leader:
    paras.append("<b>情绪龙头候选（涨停≥4 家且最高连板≥2）：</b>" +
                 "、".join(f"{r['name']}（涨停 {r['limit_up']}、连板 {r['max_streak']}、上涨占比 {r.get('up_share', '-')}%、离散 {r.get('disp', '-')}）" for r in leader) +
                 "。上涨占比高而离散度同样高=板块内部已分化，追高胜负手在个股不在板块。")
pulse = [r for r in em_sorted[:3] if (r.get("ratio_pct_own") or 0) >= 80]
if pulse:
    paras.append("<b>小单脉冲（净占比自身分位≥80）：</b>" +
                 "、".join(f"{r['name']}（{r['sm_ratio_today']:+.2f}%、自身分位 {r['ratio_pct_own']}）" for r in pulse) +
                 "。东财小单=散户+游资拆单混合非纯散户，历史深度约 138 交易日仅短期脉冲参照。")
paras.append("<b>浓度与小单背离时：</b>两口径独立并列，背离优先信资金流——浓度分是交易拥挤代理（成交额+涨停结构派生），"
             "小单净占比是资金行为口径；浓度高而小单净流出，更像存量资金高位换手而非增量追热。")

caliber = META.get("disclaimer", "") + " 涨停阈值：" + META.get("limit_rule", "") + \
    f" 自身分位窗口 {META.get('own_pct_window', 484)} 交易日、最少观测 {META.get('own_pct_min_obs', 250)}。" + \
    EMFLOW["meta"].get("disclaimer", "")

css = """
body{background:#14161a;color:#e6e8ec;font:14px/1.75 -apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;margin:0;padding:28px 18px}
.wrap{max-width:920px;margin:0 auto}
h1{font-size:22px;margin:0 0 6px}
h2{font-size:16px;margin:26px 0 10px;border-left:3px solid #e23b2e;padding-left:9px}
.sub{color:#8a93a0;font-size:12px;margin-bottom:18px}
.kpis{display:flex;flex-wrap:wrap;gap:10px;margin:14px 0}
.kpi{background:#1d2126;border:1px solid #2a2f36;border-radius:9px;padding:10px 14px;min-width:150px}
.kpi .k{font-size:11px;color:#8a93a0}
.kpi .v{font-size:19px;font-weight:800;margin-top:2px}
.card{background:#1d2126;border:1px solid #2a2f36;border-radius:10px;padding:14px 16px;margin:12px 0}
p{margin:8px 0}
.warn{background:rgba(226,59,46,.10);border-left:3px solid #e23b2e;border-radius:6px;padding:10px 12px;font-size:12.5px;color:#c8ccd4}
svg{width:100%;height:auto;display:block}
.foot{color:#8a93a0;font-size:11.5px;margin-top:22px;border-top:1px solid #2a2f36;padding-top:10px}
code{background:#2a2f36;border-radius:4px;padding:1px 5px;font-size:12px}
"""

top5 = [(r["code"], r["name"]) for r in latest_sorted[:5]]
html = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>板块韭菜浓度解读 · {AS_OF}</title><style>{css}</style></head><body><div class="wrap">
<h1>板块韭菜浓度 · 最新日解读报告</h1>
<div class="sub">数据截至 {AS_OF} · 构建于 {META.get('built_at', '-')} · 行业 {META.get('n_industries', 31)} 个 · 纯派生零网络（stockcache+点时行业映射）</div>
<div class="kpis">
<div class="kpi"><div class="k">浓度分中位</div><div class="v">{median_score:.1f}</div></div>
<div class="kpi"><div class="k">最高板块</div><div class="v">{latest_sorted[0]['name']} {latest_sorted[0]['score']:.1f}</div></div>
<div class="kpi"><div class="k">自身分位≥90</div><div class="v">{len(own_hot)} 个</div></div>
<div class="kpi"><div class="k">双高（自身+额分位≥80）</div><div class="v">{len(double_high)} 个</div></div>
<div class="kpi"><div class="k">小单净占比最高</div><div class="v">{em_top[0]['name']} {em_top[0]['sm_ratio_today']:+.2f}%</div></div>
</div>
<h2>① 浓度分 Top15（横条色阶=自身两年分位：红≥90 / 橙≥70）</h2>
<div class="card">{svg_bar_h(latest_sorted[:15])}</div>
<h2>② Top5 板块近 60 交易日浓度轨迹 vs 全行业中位</h2>
<div class="card">{svg_line_multi(top5)}</div>
<h2>③ 自身分位 × 成交额分位散点（气泡=浓度分，双高红标）</h2>
<div class="card">{svg_scatter(LATEST)}</div>
<h2>④ 东财小单净占比 Top8 / Bottom8（红=净流入 绿=净流出）</h2>
<div class="card">{svg_diverge(em_top + em_bot)}</div>
<h2>解读</h2>
<div class="card">{'</p><p>'.join(paras)}</div>
<h2>口径与局限</h2>
<div class="warn">{caliber}</div>
<div class="foot">复现：<code>python -m workbench.pipeline.build_sector_crowding</code> + <code>build_sector_emflow</code> + 本报告生成器
<code>python tools/build_leek_report.py</code> · 页面版见 web/sector.html · 生成于 {datetime.now().strftime('%Y-%m-%d %H:%M')}</div>
</div></body></html>"""

out = OUT / f"leek_concentration_{AS_OF.replace('-', '')}.html"
out.write_text(html, encoding="utf-8")
print(f"written {out} ({len(html)} bytes)")
print(f"as_of={AS_OF} median={median_score:.1f} own_hot={len(own_hot)} double_high={len(double_high)}")