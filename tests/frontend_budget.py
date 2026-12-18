# -*- coding: utf-8 -*-
"""R5-01 首屏预算：mood/option summary decoded ≤3MB、gzip ≤1.2MB；回滚开关存在。

W5/W6 服务端性能回归：``GET /api/health``（本机只读、no-store、不压缩）与
文本静态资源 gzip/Vary 的断言**不依赖 data/**，因此 CI 的零网络无产物环境
也覆盖这些服务端契约；只有 summary 预算与产物断言在无 data/ 时 SKIP。

W6 Phase C（载荷压缩）：新增首屏 JS 载荷预算 + ECharts 懒加载接线断言。
mood 首屏 ≤1.5MB、sector 首屏 ≤1.2MB、review/daily 不回归（≤300KB）；
同时按 W6 设计 §5 校验 gzip 目标（mood ≤500KB、sector ≤200KB）。

运行：python -m tests.frontend_budget
"""
from __future__ import annotations

import gzip
import http.client
import json
import socketserver
import threading
from pathlib import Path

from tests._harness import Suite
from workbench.web.server import SiteHandler

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
MAX_DECODED = 3 * 1024 * 1024
MAX_GZIP = int(1.2 * 1024 * 1024)
# 首屏 JS 载荷预算（decoded）：(产物, 说明, 上限字节, gzip 上限或 None)
# 2026-12-10 W6 Phase C 实测：mood_summary 2.92MB→1.41MB；sector_crowding 2.17MB→0.48MB。
JS_BUDGETS = (
    ("mood_summary.js", "mood 首屏 summary", int(1.5 * 1024 * 1024), 500 * 1024),
    ("sector_crowding.js", "sector 首屏 summary", int(1.2 * 1024 * 1024), 200 * 1024),
    ("review_data.js", "review 首屏", 300 * 1024, None),
    ("daily_report.js", "daily 首屏", 300 * 1024, None),
    # 2026-12-18 agent-6 P2：三大全量回退产物纳入预算（原仅默认载荷有约束）。
    # 实测基线 2026-12-18：mood_data 6.40/1.20、option_chain 6.53/0.51、
    # sector_crowding_full 2.10/0.56（full 已尾部裁剪 1000 交易日，−61%）。
    ("mood_data.js", "mood 全量回退 legacy=1", int(7.0 * 1024 * 1024), int(1.3 * 1024 * 1024)),
    ("option_chain.js", "option 全量回退 legacy=1", int(7.0 * 1024 * 1024), int(0.7 * 1024 * 1024)),
    ("sector_crowding_full.js", "sector 全量回退 ?full=1", int(2.6 * 1024 * 1024), int(0.75 * 1024 * 1024)),
)


class _Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = False


def main() -> int:
    s = Suite("frontend budget")
    checks = (("mood_summary.js", "mood_data.js"), ("option_summary.js", "option_chain.js"))
    missing = [a for a, _ in checks if not (DATA / a).exists()]

    httpd = _Server(("127.0.0.1", 0), SiteHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def _get(path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", path, headers=headers or {})
        r = c.getresponse()
        b = r.read()
        h = dict(r.getheaders())
        c.close()
        return r.status, h, b
    try:
        # ---- 服务端契约：不依赖 data/（CI 无产物也跑） ----
        s.section("服务端 gzip/health（零网络、不依赖 data/）")
        st, h, body = _get("/api/health", {"Accept-Encoding": "gzip"})
        s.check("/api/health 200 且不 gzip（API 不压缩）",
                st == 200 and "Content-Encoding" not in h,
                f"{st} {h.get('Content-Encoding')}")
        s.check("/api/health no-store", "no-store" in (h.get("Cache-Control") or ""),
                h.get("Cache-Control", ""))
        try:
            health = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            health = {}
        s.check("/api/health 字段与 64 位 pages_sig",
                set(health) == {"ok", "started_at", "pages_sig", "git_sha"}
                and health.get("ok") is True
                and isinstance(health.get("pages_sig"), str)
                and len(health["pages_sig"]) == 64, str(health)[:120])
        raw_page = (ROOT / "web" / "mood.html").read_bytes()
        st, h, body = _get("/web/mood.html", {"Accept-Encoding": "gzip"})
        s.check("页面 gzip + Vary: Accept-Encoding",
                st == 200 and h.get("Content-Encoding") == "gzip"
                and "accept-encoding" in (h.get("Vary") or "").lower(),
                f"{st} {h.get('Content-Encoding')} {h.get('Vary')}")
        s.check("页面 gzip 解压后逐字节一致",
                h.get("Content-Encoding") == "gzip" and gzip.decompress(body) == raw_page)
        for path, prefix in (("/web/mood.html", "text/html"),
                             ("/web/app.css", "text/css"),
                             ("/data/mood_summary.js", "text/javascript")):
            if path.startswith("/data/") and missing:
                continue
            st, h, _ = _get(path)
            s.check(f"{path} MIME {prefix}", st == 200
                    and (h.get("Content-Type") or "").startswith(prefix),
                    h.get("Content-Type", ""))

        # ---- 首屏 JS 载荷与 ECharts 懒加载接线：不依赖 data/（CI 也跑） ----
        s.section("首屏 JS 载荷 + ECharts 懒加载接线（不依赖 data/）")
        lazy = (ROOT / "web/lib/lazy_echarts.js").read_text(encoding="utf-8")
        s.check("懒加载器存在且 Promise 化",
                "Promise" in lazy and "ensure" in lazy and "echarts.min.js" in lazy)
        s.check("懒加载器有失败回退且可重试",
                "加载失败" in lazy and "loading = null" in lazy)
        for page, label in (("mood.html", "mood"), ("sector.html", "sector")):
            html = (ROOT / "web" / page).read_text(encoding="utf-8")
            s.check(f"{label} 不再阻塞加载 echarts",
                    '<script src="../vendor/echarts.min.js"></script>' not in html)
            s.check(f"{label} 引用懒加载器", 'src="lib/lazy_echarts.js"' in html)
        sector_html = (ROOT / "web/sector.html").read_text(encoding="utf-8")
        s.check("sector 默认 summary + full 回滚",
                "sector_crowding.js" in sector_html
                and "sector_crowding_full.js" in sector_html
                and "full=1" in sector_html)
        moodjs = (ROOT / "web/mood.js").read_text(encoding="utf-8")
        s.check("mood 图表初始化等待 loader",
                "lazyECharts" in moodjs and "renderChartsWithECharts" in moodjs)
        s.check("sector 图表初始化等待 loader",
                "lazyECharts" in sector_html and "sectorWithCharts" in sector_html)

        # ---- 产物预算：无 data/ 时 SKIP（服务端断言已跑） ----
        if missing:
            print(f"  SKIP  缺少 summary: {missing}")
            return s.finish()

        for summary, full in checks:
            b = (DATA / summary).read_bytes()
            gz = gzip.compress(b, 6)
            s.check(f"{summary} decoded ≤3MB", len(b) <= MAX_DECODED,
                    f"{len(b) / 1048576:.2f}MB")
            s.check(f"{summary} gzip ≤1.2MB", len(gz) <= MAX_GZIP,
                    f"{len(gz) / 1048576:.2f}MB")
            s.check(f"{full} 旧完整产物保留", (DATA / full).exists())
        mood_html = (ROOT / "web/mood.html").read_text(encoding="utf-8")
        opt_html = (ROOT / "web/option.html").read_text(encoding="utf-8")
        s.check("mood 默认 summary + legacy 回滚",
                "mood_summary.js" in mood_html and "mood_data.js" in mood_html
                and "legacy=1" in mood_html)
        s.check("option 默认 summary + legacy 回滚",
                "option_summary.js" in opt_html and "option_chain.js" in opt_html
                and "legacy=1" in opt_html)

        # ---- W6 Phase C 首屏 JS 载荷预算（产物缺失时逐个 SKIP） ----
        s.section("W6 Phase C 首屏 JS 载荷预算")
        for name, label, cap, gz_cap in JS_BUDGETS:
            p = DATA / name
            if not p.exists():
                print(f"  SKIP  缺少 {name}")
                continue
            b = p.read_bytes()
            s.check(f"{label} {name} ≤{cap // 1024}KB", len(b) <= cap,
                    f"{len(b) / 1024:.0f}KB")
            if gz_cap:
                gz = gzip.compress(b, 6)
                s.check(f"{label} {name} gzip ≤{gz_cap // 1024}KB", len(gz) <= gz_cap,
                        f"{len(gz) / 1024:.0f}KB")
        mood_pair = (DATA / "mood_summary.js").exists() and (DATA / "mood_data.js").exists()
        if mood_pair:
            s.check("mood summary 显著小于全量 mood_data.js",
                    (DATA / "mood_summary.js").stat().st_size
                    < (DATA / "mood_data.js").stat().st_size)
        sector_pair = ((DATA / "sector_crowding.js").exists()
                       and (DATA / "sector_crowding_full.js").exists())
        if sector_pair:
            s.check("sector 全量回退产物大于 summary",
                    (DATA / "sector_crowding_full.js").stat().st_size
                    > (DATA / "sector_crowding.js").stat().st_size)
        elif (DATA / "sector_crowding.js").exists():
            print("  SKIP  缺少 sector_crowding_full.js（?full=1 回退产物）")

        st, h, body = _get("/data/mood_summary.js", {"Accept-Encoding": "gzip"})
        s.check("summary 静态 gzip", st == 200 and h.get("Content-Encoding") == "gzip"
                and len(body) <= MAX_GZIP, f"{st} {len(body) / 1048576:.2f}MB")
        s.check("gzip 响应 Vary: Accept-Encoding",
                "accept-encoding" in (h.get("Vary") or "").lower(), str(h.get("Vary")))
        s.check("gzip Content-Length 与 body 一致",
                h.get("Content-Length") == str(len(body)),
                f"{h.get('Content-Length')} vs {len(body)}")
        s.check("gzip 解压后是 MOOD_DATA",
                gzip.decompress(body).startswith(b"window.MOOD_DATA="))
        st, h, _ = _get("/data/mood_summary.js",
                        {"If-Modified-Since": "Wed, 01 Jan 2030 00:00:00 GMT"})
        s.check("静态 304", st == 304, str(st))
        st, h, body = _get("/data/option_chain/cache/eod/2026-11-27.json.gz")
        s.check("历史 eod .json.gz 200", st == 200 and h.get("Content-Encoding") == "gzip",
                f"{st} {h.get('Content-Type')}")
        return s.finish()
    finally:
        httpd.shutdown()
        httpd.server_close()


if __name__ == "__main__":
    raise SystemExit(main())
