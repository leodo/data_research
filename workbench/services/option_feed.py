# -*- coding: utf-8 -*-
"""期权专栏盘中服务：东财实时快照 + 同源 API + 页面心跳按需采集。

模式照 services/us_dark.py：DAG 负责收盘权威口径，本服务负责盘中活口径。
    GET /api/option/state    最新链（盘中或收盘降级）+ 快照时间戳；续约观察者心跳
    GET /api/option/health   连接 / 观察者 / 最近快照（不续约）

交易时段且有观察者才轮询东财（OPTION_POLL_SEC）；收盘后 / 非交易日 / 源故障
自动降级为收盘链（mode=eod），页面不报错。快照落 cache/em/YYYYMMDD.jsonl，7 天清理。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import secrets
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import urlsplit, parse_qs

from workbench import option_core as oc
from workbench.config import OPTION_POLL_SEC, OPTION_OBSERVER_TTL

_FEED = None
_FEED_LOCK = threading.Lock()


def _now():
    return datetime.now()


def _in_session(now=None):
    now = now or _now()
    if now.weekday() >= 5:
        return False
    hm = now.hour * 60 + now.minute
    return (9 * 60 + 15) <= hm <= (15 * 60 + 5)


class OptionFeed:
    def __init__(self):
        self._lock = threading.Lock()
        self._observers = {}
        self._state = None
        self._last_poll = 0.0
        self._poll_err = ""
        self._thread = None
        self._stop = threading.Event()
        self._px_eod = None

    def start(self):
        self._prune()
        self._thread = threading.Thread(target=self._run, name="option-feed", daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    # ---------------- 观察者心跳 ----------------
    def _touch(self):
        self._observers["page"] = time.time()

    def _active(self):
        cutoff = time.time() - OPTION_OBSERVER_TTL
        return any(t >= cutoff for t in self._observers.values())

    # ---------------- 采集 ----------------
    def _eod_px(self):
        if self._px_eod is None:
            self._px_eod = oc.load_all_px()
        return self._px_eod

    def _latest_eod(self):
        ds = oc.eod_dates()
        if not ds:
            return None
        return oc.read_eod(ds[-1])

    def _poll(self):
        now = _now()
        date_s = now.strftime("%Y-%m-%d")
        px_live = oc.em_underlying_px()
        rows = oc.live_chain(date_s, px_live=px_live, px_eod=self._eod_px())
        if not rows:
            raise RuntimeError("东财快照为空")
        px_map = {c: oc.px_at(s, date_s) for c, s in self._eod_px().items()}
        px_map.update(px_live)
        fwd = oc.apply_forwards(rows, px_map, date_s)
        state = {"mode": "live", "ts": now.strftime("%Y-%m-%d %H:%M:%S"),
                 "date": date_s, "rows": rows, "fwd": fwd,
                 "px": px_live, "n": len(rows)}
        with self._lock:
            self._state = state
            self._last_poll = time.time()
            self._poll_err = ""
        self._snapshot(state)
        return state

    def _snapshot(self, state):
        try:
            day = _now().strftime("%Y%m%d")
            p = oc.EM_CACHE / f"{day}.jsonl"
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": state["ts"], "n": state["n"]},
                                   ensure_ascii=False) + "\n")
            (oc.CHAIN / "live.json").write_text(
                json.dumps(state, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            oc.stamp_once("option_live", source="em push2 盘中快照（东财）",
                          collector="workbench.services.option_feed._snapshot")
        except Exception:
            pass

    def _prune(self):
        cutoff = (_now() - timedelta(days=7)).strftime("%Y%m%d")
        for p in oc.EM_CACHE.glob("*.jsonl"):
            if p.stem < cutoff:
                try:
                    p.unlink()
                except Exception:
                    pass

    def _run(self):
        while not self._stop.is_set():
            try:
                if self._active() and _in_session() and \
                        time.time() - self._last_poll >= OPTION_POLL_SEC:
                    try:
                        self._poll()
                    except Exception as e:
                        self._poll_err = f"{type(e).__name__}: {str(e)[:80]}"
            except Exception:
                pass
            self._stop.wait(5)

    # ---------------- 对外状态 ----------------
    def state(self, touch=True, codes=None, expiry=None):
        if touch:
            self._touch()
        with self._lock:
            st = self._state
        if st and _in_session() and time.time() - self._last_poll < OPTION_POLL_SEC * 3:
            payload = {"ok": True, **st}
        else:
            eod = self._latest_eod()
            if eod:
                payload = {"ok": True, "mode": "eod", "ts": eod["date"], "date": eod["date"],
                           "rows": eod["rows"], "px": eod.get("px", {}),
                           "fwd": eod.get("fwd", {}), "n": len(eod["rows"]),
                           "note": self._poll_err or "非盘中 / 降级收盘口径"}
            else:
                return {"ok": False, "mode": "none", "rows": [], "error": self._poll_err or "无数据"}
        rows = payload.get("rows") or []
        if codes:
            keep = {c.strip() for c in codes if c and c.strip()}
            rows = [r for r in rows if r.get("underlying") in keep]
        if expiry:
            rows = [r for r in rows if r.get("expiry") == expiry]
        if codes or expiry:
            payload["rows"] = rows
            payload["n"] = len(rows)
            payload["filtered"] = {"codes": sorted(codes or []), "expiry": expiry}
        return payload

    def health(self):
        with self._lock:
            st = self._state
        return {"ok": True, "active_observers": self._active(),
                "in_session": _in_session(),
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
        if not path.startswith("/api/option/"):
            return False
        try:
            if path == "/api/option/state":
                qs = parse_qs(parsed.query)
                codes = [x for part in qs.get("codes", []) for x in part.split(",") if x]
                expiry = (qs.get("expiry") or [None])[0]
                payload = self.state(touch=True, codes=codes or None, expiry=expiry)
            elif path == "/api/option/health":
                payload = self.health()
            else:
                self._json(handler, 404, {"ok": False, "error": "未知接口"})
                return True
            self._json(handler, 200, payload)
        except Exception as e:  # noqa: BLE001
            rid = secrets.token_hex(6)
            print(f"[option] request {rid} failed: {type(e).__name__}: {e}", flush=True)
            self._json(handler, 500, {"ok": False, "error": "internal error",
                                      "request_id": rid})
        return True

    @staticmethod
    def _json(handler, code, payload):
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        etag = '"' + hashlib.sha1(body).hexdigest()[:16] + '"'
        if handler.headers.get("If-None-Match") == etag:
            handler.send_response(304)
            handler.send_header("ETag", etag)
            handler.send_header("Cache-Control", "no-store, max-age=0")
            handler.end_headers()
            return
        origin = handler.headers.get("Origin", "")
        try:
            p = urlsplit(origin)
            allow = (p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1"))
        except ValueError:
            allow = False
        encoded = b""
        if "gzip" in (handler.headers.get("Accept-Encoding") or "").lower() and len(body) > 1024:
            encoded = gzip.compress(body, 6)
        out = encoded or body
        try:
            handler.send_response(code)
            handler.send_header("Content-Type", "application/json; charset=utf-8")
            handler.send_header("Content-Length", str(len(out)))
            handler.send_header("Cache-Control", "no-store, max-age=0")
            handler.send_header("ETag", etag)
            if encoded:
                handler.send_header("Content-Encoding", "gzip")
                handler.send_header("Vary", "Accept-Encoding")
            if allow:
                handler.send_header("Access-Control-Allow-Origin", origin)
                handler.send_header("Vary", "Origin")
            handler.end_headers()
            handler.wfile.write(out)
        except Exception:
            pass


def get_feed() -> OptionFeed:
    global _FEED
    if _FEED is None:
        with _FEED_LOCK:
            if _FEED is None:
                _FEED = OptionFeed().start()
    return _FEED


def handle_api(handler) -> bool:
    return get_feed().handle_api(handler)
