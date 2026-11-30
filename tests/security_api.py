# -*- coding: utf-8 -*-
"""R4-02 API：CORS 同源白名单、500 不回异常文本。

运行：python -m tests.security_api
"""
from __future__ import annotations

import io
import json

from tests._harness import Suite
from workbench.services.option_feed import OptionFeed
from workbench.services.us_dark import UsDarkFeed


class _H:
    def __init__(self, path="/", origin=""):
        self.path = path
        self.headers = {"Origin": origin} if origin else {}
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
    s = Suite("security api")
    h = _H(origin="http://localhost:8040")
    UsDarkFeed._json(h, 200, {"ok": True})
    s.check("同源 Origin 回显", h.sent.get("Access-Control-Allow-Origin") ==
            "http://localhost:8040", str(h.sent))
    h2 = _H(origin="http://evil.example")
    UsDarkFeed._json(h2, 200, {"ok": True})
    s.check("跨源不回 ACAO", "Access-Control-Allow-Origin" not in h2.sent, str(h2.sent))
    h3 = _H(origin="null")
    UsDarkFeed._json(h3, 200, {"ok": True})
    s.check("null Origin 被拒", "Access-Control-Allow-Origin" not in h3.sent)
    h3b = _H(origin="http://[::1")
    UsDarkFeed._json(h3b, 200, {"ok": True})
    s.check("畸形 Origin 不抛且被拒", "Access-Control-Allow-Origin" not in h3b.sent,
            str(h3b.sent))
    ho = _H(origin="http://127.0.0.1:8040")
    OptionFeed._json(ho, 200, {"ok": True})
    s.check("option API 同源回显", ho.sent.get("Access-Control-Allow-Origin") ==
            "http://127.0.0.1:8040", str(ho.sent))
    ho2 = _H(origin="http://evil.example")
    OptionFeed._json(ho2, 200, {"ok": True})
    s.check("option API 跨源拒绝", "Access-Control-Allow-Origin" not in ho2.sent)

    feed = object.__new__(UsDarkFeed)
    def boom(**kwargs):
        raise RuntimeError("secret stack detail")
    feed.state = boom
    h4 = _H(path="/api/usdark/state")
    feed.handle_api(h4)
    body = json.loads(h4.wfile.getvalue().decode("utf-8"))
    s.check("500 通用错误", h4.status == 500 and body.get("error") == "internal error",
            str(body))
    s.check("500 带 request_id", bool(body.get("request_id")), str(body))
    s.check("500 不泄露异常文本", "secret" not in json.dumps(body), str(body))
    return s.finish()


if __name__ == "__main__":
    raise SystemExit(main())
