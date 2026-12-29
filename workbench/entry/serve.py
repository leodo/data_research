# -*- coding: utf-8 -*-
"""纯静态预览服务（不更新数据）：python serve.py → http://localhost:8040/index.html

同时托管「暗盘行情」实时行情接口 /api/usdark/*（Hyperliquid HIP-3，按需采集）：
页面打开期间保持 WebSocket（含标签页 / 窗口切到后台），关掉页面 20 秒后自动断开。

需要自动更新数据请用 python start_site.py 或根目录的 启动.bat。
"""
import argparse
import os
import socketserver

from workbench.config import PORT
from workbench.paths import ROOT, DATA
from workbench.core import try_lock
from workbench.logstamp import install as install_log_stamps
from workbench.services import etf_tick_feed, futures_premium_feed, option_feed, us_dark
from workbench.web.server import SiteHandler

FEED = None
FEED_OPTION = None
FEED_PREMIUM = None
FEED_TICK = None


class Handler(SiteHandler):
    def do_GET(self):
        if not self._host_ok():
            self.send_error(403, "Forbidden host")
            return
        if FEED is not None and FEED.handle_api(self):
            return
        if FEED_OPTION is not None and FEED_OPTION.handle_api(self):
            return
        if FEED_PREMIUM is not None and FEED_PREMIUM.handle_api(self):
            return
        if FEED_TICK is not None and FEED_TICK.handle_api(self):
            return
        super().do_GET()


class ThreadedServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True      # 挂起的客户端连接不阻塞其他请求
    # Windows 的 SO_REUSEADDR 语义与 POSIX 相反：允许第二个进程绑定已监听端口。
    # 与 start_site 保持一致，仅在非 Windows 上启用端口复用。
    allow_reuse_address = (os.name != "nt")


def main():
    install_log_stamps()   # 控制台每行带 [MM-DD HH:MM:SS]
    lock = try_lock(DATA / "_run.lock")
    if lock is None:
        print("[退出] 已有 start_site/更新器实例在运行（data/_run.lock 被占用）", flush=True)
        return 2
    try:
        global FEED, FEED_OPTION, FEED_PREMIUM, FEED_TICK
        os.chdir(ROOT)
        # 可选端口参数，便于在已被占用的 8040 之外做本地验证：python serve.py 8041
        ap = argparse.ArgumentParser(description="纯静态预览服务（不更新数据）")
        ap.add_argument("port", nargs="?", type=int, default=PORT)
        port = ap.parse_args().port
        # SITE_BIND 与 start_site.py 同义：默认仅本机，远程部署设 0.0.0.0。
        bind_host = os.environ.get("SITE_BIND", "127.0.0.1")
        # 锁后惰性初始化：第二个实例/--help 不会启动行情线程或清理快照。
        FEED = us_dark.get_feed()
        FEED_OPTION = option_feed.get_feed()
        FEED_PREMIUM = futures_premium_feed.get_feed()
        FEED_TICK = etf_tick_feed.get_feed()
        with ThreadedServer((bind_host, port), Handler) as httpd:
            print(f"Serving at http://localhost:{port}/index.html", flush=True)
            print("[暗盘行情] 行情接口 /api/usdark/* 已挂载（按需连接 Hyperliquid）", flush=True)
            print("[期权专栏] 行情接口 /api/option/* 已挂载（按需轮询）", flush=True)
            print("[期指升贴水] 行情接口 /api/futures_premium/* 已挂载（交易时段按需轮询）", flush=True)
            print("[ETF逐笔] 行情接口 /api/etf_tick/* 已挂载（点击单只按需增量采集）", flush=True)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                print("\n[退出] 服务已停止。", flush=True)
    finally:
        lock.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
