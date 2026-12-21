# -*- coding: utf-8 -*-
"""股指期货升贴水盘中服务：东财 CFFEX 期货报价 + 指数实时价，同源 API + 页面心跳按需采集。

模式照 services/option_feed.py：DAG（build_futures_premium）负责收盘权威口径，
本服务负责盘中活口径。
    GET /api/futures_premium/state?product=IF   最新合约行（盘中或收盘降级）+ 现货实时价
    GET /api/futures_premium/health            观察者 / 最近轮询（不续约）

交易时段且有观察者才轮询东财（FUTURES_PREMIUM_POLL_SEC，全局节流走 core.throttle）；
收盘后 / 非交易日 / 源故障自动降级为收盘口径（mode=eod，读 data/futures_premium_data.json
最新日），页面不报错。盘中行以收盘日到期日/剩余天数为锚，用实时价重算基差与年化。
"""
from __future__ import annotations

import json
import re
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from workbench import config as cfg
from workbench.core import DATA, throttle

FEED_DIR = DATA / "futures_premium"
PREM_JSON = DATA / "futures_premium_data.json"
_INST_RE = re.compile(r"(IF|IH|IC|IM)(\d{2})(\d{2})")
PRODUCTS = ("IF", "IH", "IC", "IM")
CFFEX_LIST_URL = ("https://futsseapi.eastmoney.com/list/CFFEX"
                  "?orderBy=zdf&sort=desc&pageSize=100&pageIndex=0")
INDEX_SECID = {"IF": "1.000300", "IH": "1.000016",
               "IC": "1.000905", "IM": "1.000852"}
INDEX_URL = ("https://push2.eastmoney.com/api/qt/stock/get"
             "?secid={secid}&fields=f43,f170,f86")

_FEED = None
_FEED_LOCK = threading.Lock()
_EOD_CACHE = {"mtime": 0.0, "data": None}


def _now():
    return datetime.now()


def _in_session(now=None):
    """中金所交易时段：9:30–11:30 / 13:00–15:00（与原独立项目口径一致）。"""
    now = now or _now()
    if now.weekday() >= 5:
        return False
    hm = now.hour * 60 + now.minute
    return (9 * 60 + 30) <= hm <= (11 * 60 + 30) or (13 * 60) <= hm <= (15 * 60)


def _http_json(url: str, timeout: float = 8.0):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; data_research/1.0)",
        "Referer": "https://quote.eastmoney.com/",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _load_eod() -> dict | None:
    """收盘产物按 mtime 缓存，降级路径不重复解析大 JSON。"""
    try:
        mt = PREM_JSON.stat().st_mtime
    except OSError as e:
        print(f"[premium] eod stat failed: {e}", flush=True)
        return None
    if _EOD_CACHE["data"] is None or _EOD_CACHE["mtime"] != mt:
        try:
            _EOD_CACHE["data"] = json.loads(PREM_JSON.read_text(encoding="utf-8"))
            _EOD_CACHE["mtime"] = mt
        except Exception as e:
            print(f"[premium] eod json failed: {e}", flush=True)
            return None
    return _EOD_CACHE["data"]


_BAD_F = [0]


def _f(v):
    try:
        f = float(v)
        return f if f == f else None
    except (TypeError, ValueError):
        _BAD_F[0] += 1
        return None


class FuturesPremiumFeed:
    def __init__(self):
        self._lock = threading.Lock()
        self._observers = {}
        self._state = None
        self._last_poll = 0.0
        self._poll_err = ""
        self._thread = None
        self._stop = threading.Event()

    def start(self):
        self._thread = threading.Thread(target=self._run, name="premium-feed", daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    # ---------------- 观察者心跳 ----------------
    def _touch(self):
        self._observers["page"] = time.time()

    def _active(self):
        cutoff = time.time() - cfg.FUTURES_PREMIUM_OBSERVER_TTL
        return any(t >= cutoff for t in self._observers.values())

    # ---------------- 采集 ----------------
    def _poll(self):
        throttle()
        obj = _http_json(CFFEX_LIST_URL)
        items = ((obj.get("data") or {}).get("list")) or []
        live_px: dict[str, tuple[float, float | None]] = {}
        for it in items:
            inst = str(it.get("dm") or "").strip().upper()
            if not _INST_RE.fullmatch(inst):
                continue
            p = _f(it.get("p"))
            if p and p > 0:
                live_px[inst] = (p, _f(it.get("zdf")))
        if not live_px:
            raise RuntimeError("东财 CFFEX 期货列表为空")

        spot: dict[str, dict] = {}
        for prod in PRODUCTS:
            try:
                throttle()
                q = (_http_json(INDEX_URL.format(secid=INDEX_SECID[prod]))).get("data") or {}
                px = _f(q.get("f43"))
                chg = _f(q.get("f170"))
                spot[prod] = {"close": round(px / 100.0, 2) if px else None,
                              "chg_pct": round(chg / 100.0, 2) if chg is not None else None,
                              "ts": q.get("f86")}
            except Exception:
                spot[prod] = {"close": None, "chg_pct": None, "ts": None}

        eod = _load_eod() or {}
        prods = eod.get("products") or {}
        out: dict[str, dict] = {}
        for prod in PRODUCTS:
            base = prods.get(prod) or {}
            rows = base.get("rows") or []
            sp = spot.get(prod, {})
            sp_close = sp.get("close") or base.get("spot_close")
            new_rows = []
            for r in rows:
                px = live_px.get(r.get("instrument"))
                fut = px[0] if px else r.get("future_close")
                chg_pct = px[1] if px else None
                nr = dict(r)
                nr["future_close"] = fut
                nr["chg_pct"] = chg_pct
                if fut and sp_close and sp_close > 0:
                    basis = fut - sp_close
                    nr["basis"] = round(basis, 4)
                    nr["basis_rate"] = round(basis / sp_close * 100.0, 4)
                    dl = r.get("days_left") or 0
                    nr["annual_return"] = (round((sp_close - fut) / fut * 365.0 / dl * 100.0, 4)
                                           if dl > 0 else None)
                    nr["spot_close"] = round(sp_close, 4)
                new_rows.append(nr)
            cands = [r for r in new_rows if r.get("annual_return") is not None]
            for r in new_rows:
                r["best"] = False
            if cands:
                max(cands, key=lambda r: r["annual_return"])["best"] = True
            out[prod] = {"rows": new_rows, "spot": sp,
                         "best_instrument": base.get("best_instrument"),
                         "live": bool(px)}
        state = {"mode": "live", "ts": _now().strftime("%Y-%m-%d %H:%M:%S"),
                 "date": _now().strftime("%Y-%m-%d"), "products": out}
        with self._lock:
            self._state = state
            self._last_poll = time.time()
            self._poll_err = ""

    def _run(self):
        while not self._stop.is_set():
            try:
                if self._active() and _in_session() and \
                        time.time() - self._last_poll >= cfg.FUTURES_PREMIUM_POLL_SEC:
                    try:
                        self._poll()
                    except Exception as e:
                        self._poll_err = f"{type(e).__name__}: {str(e)[:80]}"
            except Exception as e:
                self._poll_err = f"feed loop: {type(e).__name__}"
            self._stop.wait(5)

    # ---------------- 对外状态 ----------------
    def state(self, product=None):
        self._touch()
        with self._lock:
            st = self._state
        if st and _in_session() and time.time() - self._last_poll < cfg.FUTURES_PREMIUM_POLL_SEC * 3:
            live = st["products"].get(product) if product else st["products"]
            if live is None:
                return {"ok": False, "mode": "none", "error": f"未知品种 {product}"}
            return {"ok": True, **st, "live_data": live}
        eod = _load_eod()
        if not eod or not product:
            p = (eod or {}).get("products", {}).get(product) if product else None
            if not p:
                return {"ok": False, "mode": "none",
                        "error": self._poll_err or "无收盘产物，请先运行 build_futures_premium"}
            return {"ok": True, "mode": "eod", "ts": eod["meta"].get("data_date"),
                    "date": eod["meta"].get("data_date"),
                    "products": {product: p},
                    "note": self._poll_err or "非盘中 / 降级收盘口径"}
        p = eod["products"].get(product)
        if not p:
            return {"ok": False, "mode": "none", "error": f"收盘产物无品种 {product}"}
        return {"ok": True, "mode": "eod", "ts": eod["meta"].get("data_date"),
                "date": eod["meta"].get("data_date"),
                "products": {product: p},
                "note": self._poll_err or "非盘中 / 降级收盘口径"}

    def health(self):
        with self._lock:
            st = self._state
        return {"ok": True, "active_observers": self._active(),
                "in_session": _in_session(),
                "bad_f_values": _BAD_F[0],
                "last_poll": datetime.fromtimestamp(self._last_poll).strftime("%H:%M:%S")
                if self._last_poll else None,
                "mode": st["mode"] if st else "eod",
                "poll_err": self._poll_err}

    # ---------------- HTTP ----------------
    def handle_api(self, handler) -> bool:
        try:
            parsed = urlsplit(handler.path)
        except Exception:
            return False
        path = parsed.path
        if not path.startswith("/api/futures_premium/"):
            return False
        try:
            if path == "/api/futures_premium/state":
                qs = parse_qs(parsed.query)
                product = (qs.get("product") or ["IF"])[0].strip().upper() or None
                payload = self.state(product=product)
            elif path == "/api/futures_premium/health":
                payload = self.health()
            else:
                self._json(handler, 404, {"ok": False, "error": "未知接口"})
                return True
            self._json(handler, 200, payload)
        except Exception as e:  # noqa: BLE001
            print(f"[premium] request failed: {type(e).__name__}: {e}", flush=True)
            self._json(handler, 500, {"ok": False, "error": "internal error"})
        return True

    @staticmethod
    def _json(handler, code, payload):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        handler.send_response(code)
        handler.send_header("Content-Type", "application/json; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store, max-age=0")
        handler.end_headers()
        try:
            handler.wfile.write(body)
        except Exception as e:
            print(f"[premium] wfile write failed: {e}", flush=True)


def get_feed() -> FuturesPremiumFeed:
    global _FEED
    if _FEED is None:
        with _FEED_LOCK:
            if _FEED is None:
                _FEED = FuturesPremiumFeed().start()
    return _FEED


def handle_api(handler) -> bool:
    return get_feed().handle_api(handler)
