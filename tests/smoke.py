# -*- coding: utf-8 -*-
"""无网络冒烟测试：包导入 + 旧 URL 302 + 静态资源 + 报告资源路径。

运行：python -m tests.smoke
"""
from __future__ import annotations

import http.client
import json
import socketserver
import sys
import threading
from urllib.parse import quote

from workbench.paths import DATA, REPORTS, ROOT
from workbench.web.server import SiteHandler


class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


def get(port: int, path: str):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        return resp.status, resp.getheader("Location") or "", resp.read()
    finally:
        conn.close()


def main() -> int:
    failures = []

    def check(name, cond, detail=""):
        if cond:
            print(f"  PASS  {name}")
        else:
            failures.append(name)
            print(f"  FAIL  {name}  {detail}")

    print("[1/4] 包导入与路径")
    import workbench.config  # noqa: F401
    import workbench.core  # noqa: F401
    import workbench.factor_utils  # noqa: F401
    import workbench.services.us_dark  # noqa: F401
    import workbench.services.option_feed  # noqa: F401
    import workbench.option_core  # noqa: F401
    check("ROOT 指向项目根", (ROOT / "README.md").exists())
    check("DATA 存在", DATA.is_dir())
    check("REPORTS 存在", REPORTS.is_dir())

    # 回归：目录刷新失败时绝不能缩容（否则 61 个股票被退订，页面永久「报价停滞」）
    from workbench.services import us_dark as U

    feed = U.UsDarkFeed()
    feed._catalog = [
        {"coin": "xyz:NVDA", "symbol": "NVDA", "name": "英伟达", "group": "美股", "dex": "xyz"},
        {"coin": "BTC", "symbol": "BTC", "name": "比特币", "group": "商品", "dex": "main"},
        {"coin": "ETH", "symbol": "ETH", "name": "以太坊", "group": "商品", "dex": "main"},
    ]
    orig_post = U.post_info

    def fake_post(body, timeout=8.0):
        if body.get("dex") == "xyz":
            raise RuntimeError("simulated 502")
        return ({"universe": [{"name": "BTC", "szDecimals": 5},
                              {"name": "ETH", "szDecimals": 4}]},
                [{"prevDayPx": "1", "markPx": "2"},
                 {"prevDayPx": "3", "markPx": "4"}])

    U.post_info = fake_post
    try:
        feed._refresh_catalog()
    finally:
        U.post_info = orig_post
    check("目录刷新失败不缩容", len(feed._catalog) == 3 and bool(feed._catalog_err),
          f"catalog={len(feed._catalog)} err={feed._catalog_err}")

    print("[2/4] 启动静态服务")
    srv = Server(("127.0.0.1", 0), SiteHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        print("[3/4] 旧 URL 302 与资源")
        status, loc, _ = get(port, "/index.html")
        check("/index.html 302", status == 302 and loc.endswith("/web/index.html"), f"{status} {loc}")
        status, loc, _ = get(port, "/mood.html")
        check("/mood.html 302", status == 302 and loc.endswith("/web/mood.html"), f"{status} {loc}")
        status, loc, _ = get(port, "/daily.html")
        check("/daily.html 302", status == 302 and loc.endswith("/web/daily.html"), f"{status} {loc}")
        status, loc, _ = get(port, "/vix.html")
        check("/vix.html 302", status == 302 and loc.endswith("/web/vix.html"), f"{status} {loc}")

        status, _, body = get(port, "/web/index.html")
        text = body.decode("utf-8", "replace")
        check("/web/index.html 200", status == 200)
        check("index 引用 ../data", "../data/index_data.js" in text)
        check("index 引用 reports", "../reports/因子周期画像" in text)
        check("index 有每日报告入口", 'href="daily.html"' in text)
        check("index 有主题预置脚本", "fg_theme" in text and "data-theme" in text)

        status, _, body = get(port, "/web/daily.html")
        dtext = body.decode("utf-8", "replace")
        check("/web/daily.html 200", status == 200)
        check("daily 引用 daily_report.js", "../data/daily_report.js" in dtext)
        check("daily 引用 daily.js", 'src="daily.js"' in dtext)

        status, _, body = get(port, "/data/daily_report.js")
        check("/data/daily_report.js 200", status == 200 and body.startswith(b"window.DAILY_REPORT"), str(status))
        try:
            dr = json.loads((DATA / "daily_report.json").read_text(encoding="utf-8"))
            ddate = dr["meta"]["data_date"]
            status, _, body = get(port, "/data/daily_reports/index.json")
            check("每日报告历史 index 200", status == 200 and b'"latest"' in body, str(status))
            status, _, body = get(port, f"/data/daily_reports/{ddate}.json")
            check("每日报告历史份 200", status == 200 and body.startswith(b"{"), str(status))
            check("每日报告含相似历史日", bool(dr.get("horizons")) and
                  any(x.get("analogs") for x in dr.get("horizons", []) if x.get("h") == 20))
        except Exception as e:  # noqa: BLE001
            check("每日报告历史产物可读", False, repr(e))

        status, _, body = get(port, "/data/index_data.js")
        check("/data/index_data.js 200", status == 200 and body.startswith(b"window.FG_DATA"))
        try:
            fg = json.loads((DATA / "index_data.json").read_text(encoding="utf-8"))
            check("恐贪 7 指数齐备", len(fg.get("indices", {})) == 7, str(len(fg.get("indices", {}))))
            check("恐贪降级有记录", bool(fg.get("qvix_fallback")) or not fg.get("unavailable"))
            check("恐贪有自建IV", any(v.get("iv_source") == "own" for v in fg.get("indices", {}).values()))
        except Exception as e:  # noqa: BLE001
            check("恐贪数据结构可读", False, repr(e))

        status, loc, _ = get(port, "/futures.html")
        check("/futures.html 302", status == 302 and loc.endswith("/web/futures.html"), f"{status} {loc}")
        status, _, body = get(port, "/web/futures.html")
        check("/web/futures.html 200", status == 200 and b"futures_data.js" in body, str(status))
        check("futures 有历史回看条", b"rvSlider" in body and b"reviewBar" in body)
        status_js, _, js_body = get(port, "/web/futures.js")
        check("futures.js 有回看加载", status_js == 200 and b"futures_history" in js_body)
        status, _, body = get(port, "/data/futures_data.js")
        check("/data/futures_data.js 200", status == 200 and body.startswith(b"window.FUTURES_DATA"), str(status))
        try:
            fu = json.loads((DATA / "futures_data.json").read_text(encoding="utf-8"))
            check("期指持仓 4 品种", len(fu.get("products", {})) == 4, str(len(fu.get("products", {}))))
            check("期指持仓探针日期", fu.get("meta", {}).get("data_date") == fu.get("meta", {}).get("date"))
            check("期指持仓有净持仓与净变化", "total_net" in fu.get("summary", {}) and
                  "total_net_chg" in fu.get("summary", {}) and "citic_net" in fu.get("summary", {}))
            check("期指持仓有历史序列", len((fu.get("history") or {}).get("date", [])) >= 20)
            check("期指持仓有中信/国君", all("citic" in p and "gtja" in p for p in fu.get("products", {}).values()))
            fd = fu["meta"]["date"]
            status, _, body = get(port, "/data/futures_history/index.csv")
            check("期指回看索引 200", status == 200 and b"date,n_members" in body, str(status))
            status, _, body = get(port, f"/data/futures_history/{fd}.json")
            check("期指回看快照 200", status == 200 and body.startswith(b"{"), str(status))
            snap = json.loads(body)
            check("期指回看快照字段", snap.get("date") == fd and
                  snap.get("summary", {}).get("total_net") == fu.get("summary", {}).get("total_net") and
                  len(snap.get("members", [])) > 0)
        except Exception as e:  # noqa: BLE001
            check("期指持仓数据结构可读", False, repr(e))
        check("app.js 统一一级导航含期指持仓", b"topnav" in get(port, "/web/app.js")[2] and
              "期指持仓".encode() in get(port, "/web/app.js")[2])

        status, _, body = get(port, "/data/own_iv.js")
        check("/data/own_iv.js 200", status == 200 and body.startswith(b"window.OWN_IV"), str(status))
        try:
            own = json.loads((DATA / "own_iv.json").read_text(encoding="utf-8"))
            check("自建IV 序列齐备", len(own.get("series", {})) >= 5, str(len(own.get("series", {}))))
            check("自建IV 有 300/1000", "hs300" in own.get("series", {}) and "zz1000" in own.get("series", {}))
        except Exception as e:  # noqa: BLE001
            check("自建IV 数据结构可读", False, repr(e))

        status, _, body = get(port, "/web/vix.html")
        check("/web/vix.html 200", status == 200 and b"vix_panel.js" in body, str(status))
        status, _, body = get(port, "/data/vix_panel.js")
        check("/data/vix_panel.js 200", status == 200 and body.startswith(b"window.VIX_PANEL"), str(status))
        try:
            vp = json.loads((DATA / "vix_panel.json").read_text(encoding="utf-8"))
            check("VIX 面板 8 序列", len(vp.get("cards", {})) == 8, str(len(vp.get("cards", {}))))
        except Exception as e:  # noqa: BLE001
            check("VIX 面板数据可读", False, repr(e))

        status, loc, _ = get(port, "/option.html")
        check("/option.html 302", status == 302 and loc.endswith("/web/option.html"), f"{status} {loc}")
        status, _, body = get(port, "/web/option.html")
        check("/web/option.html 200", status == 200 and b"option_chain.js" in body, str(status))
        status, _, body = get(port, "/data/option_chain.js")
        check("/data/option_chain.js 200", status == 200 and body.startswith(b"window.OPTION_CHAIN"), str(status))
        status, _, body = get(port, "/web/app.js")
        check("app.js 统一一级导航含波动率曲面", b"topnav" in body and "波动率曲面".encode() in body, str(status))
        try:
            oc = json.loads((DATA / "option_chain.json").read_text(encoding="utf-8"))
            check("期权链有最近两日", len(oc.get("chains", {})) == 2, str(len(oc.get("chains", {}))))
            tg = oc.get("meta", {}).get("targets", {})
            check("期权链标的覆盖金融+商品", {"000852", "000300", "510050", "cu", "SR", "m"} <= set(tg), str(len(tg)))
            latest = oc["chains"][oc["meta"]["data_date"]]
            check("期权链最新日有行", len(latest.get("rows", [])) > 500, str(len(latest.get("rows", []))))
            check("期权链门禁无偏差", not oc["meta"].get("warnings"), str(oc["meta"].get("warnings")))
            check("期权链含持仓字段", any(r.get("oi") is not None for r in latest["rows"]))
        except Exception as e:  # noqa: BLE001
            check("期权链数据结构可读", False, repr(e))

        try:
            mood = json.loads((DATA / "mood_data.json").read_text(encoding="utf-8"))
            bp = (mood.get("macro_panels") or {}).get("breadth_ma200") or {}
            fields = {x.get("field") for x in (bp.get("aux_lines") or [])}
            check("宽度卡含30/60日辅助线", {"ma30", "ma60"} <= fields, str(fields))
            check("宽度卡有30日当前值", "站上30日均线占比" in (bp.get("aux_text") or ""))
        except Exception as e:  # noqa: BLE001
            check("宽度卡数据可读", False, repr(e))
        status, _, body = get(port, "/vendor/echarts.min.js")
        check("/vendor/echarts.min.js 200", status == 200 and len(body) > 500000)
        status, _, body = get(port, "/web/app.css")
        check("/web/app.css 200", status == 200)

        print("[4/4] 报告与资源路径")
        report = REPORTS / "整体总结-20261120.html"
        if report.exists():
            status, _, body = get(port, "/reports/" + quote(report.name))
            check("报告 200", status == 200)
            check("报告用 ../vendor", 'src="../vendor/echarts.min.js"' in body.decode("utf-8", "replace"))
        else:
            check("报告存在", False, str(report))
        bad = []
        for p in REPORTS.glob("*.html"):
            t = p.read_text(encoding="utf-8")
            if 'src="vendor/' in t:
                bad.append(p.name)
        check("报告无裸 vendor 引用", not bad, ",".join(bad))
    finally:
        srv.shutdown()
        srv.server_close()

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        return 1
    print("ALL PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
