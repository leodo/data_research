# -*- coding: utf-8 -*-
"""R5-02 option state：gzip ≤300KB、ETag 304、codes/expiry 过滤。

运行：python -m tests.option_state_check
"""
from __future__ import annotations

import gzip
import io
import json
import threading
from pathlib import Path

from tests._harness import Suite
from workbench.services.option_feed import OptionFeed


class _H:
    def __init__(self, headers=None):
        self.path = "/api/option/state"
        self.headers = headers or {}
        self.wfile = io.BytesIO()
        self.status = None
        self.sent = {}

    def send_response(self, code):
        self.status = code

    def send_header(self, k, v):
        self.sent[k] = v

    def end_headers(self):
        pass


def main() -> int:
    s = Suite("option state check")
    p = Path("data/option_chain.json")
    if not p.exists():
        print("  SKIP  无 option_chain.json")
        return s.finish()
    raw = json.loads(p.read_text(encoding="utf-8"))
    last = raw["chains"][raw["meta"]["data_date"]]
    feed = object.__new__(OptionFeed)
    feed._lock = threading.Lock()
    feed._state = None
    feed._last_poll = 0
    feed._poll_err = None
    feed._touch = lambda: None
    feed._latest_eod = lambda: last
    # 2026-12-01 修：原断言取 rows[0]["expiry"]，默认首行就是 000300 的合约。
    # 实测首行是 510050（到期 2026-12-23），而 000300 的到期是 12-18/01-15/…，
    # 用别的标的的到期日去过滤 000300 必然 0 行——是断言脆弱，不是过滤逻辑坏。
    # 改为从 000300 自己的行里取到期日，断言口径不变。
    exp300 = next((r["expiry"] for r in last["rows"] if r["underlying"] == "000300"), None)
    s.check("存在 000300 合约", exp300 is not None, str(exp300))
    filtered = feed.state(touch=False, codes=["000300"], expiry=exp300)
    s.check("codes/expiry 过滤", filtered["rows"] and all(
        r["underlying"] == "000300" and r["expiry"] == exp300
        for r in filtered["rows"]), str(filtered.get("n")))

    h = _H({"Accept-Encoding": "gzip"})
    OptionFeed._json(h, 200, {"ok": True, "rows": last["rows"],
                              "px": last.get("px", {}), "fwd": last.get("fwd", {})})
    body = h.wfile.getvalue()
    s.check("gzip Content-Encoding", h.sent.get("Content-Encoding") == "gzip")
    s.check("gzip ≤300KB", len(body) <= 300 * 1024, f"{len(body)/1024:.1f}KB")
    s.check("gzip 可解", len(gzip.decompress(body)) > len(body))

    etag = h.sent.get("ETag")
    h2 = _H({"If-None-Match": etag})
    OptionFeed._json(h2, 200, {"ok": True, "rows": last["rows"],
                               "px": last.get("px", {}), "fwd": last.get("fwd", {})})
    s.check("ETag 304", h2.status == 304 and not h2.wfile.getvalue(), str(h2.status))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
