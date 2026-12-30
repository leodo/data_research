# -*- coding: utf-8 -*-
"""ETF 逐笔净买入盘中服务：腾讯 getMingxiV2 增量采集，B 加 / S 减 / M 不计。

模式照 services/option_feed.py：DAG 负责收盘权威口径，本服务是盘中「活口径」，
内存态为主，不进 REGISTRY / data/mood_*.csv。状态按代码 + 交易日保留在服务端，
以最后看到的 seq 定格（同一秒可有多笔，时间不可作游标）。

    GET /api/etf_tick/state?code=512100&metric=amount   净买入曲线点 + 汇总
    GET /api/etf_tick/state?code=512100&metric=turnover 毛成交额累计曲线（B+S+M 全计）
    GET /api/etf_tick/state?code=512100&metric=amount&date=20261228
                                                       历史日（通达信 get_history_transaction_data）
    GET /api/etf_tick/health                             观察者 / 时段

增量规则：
  * 从没打开过 → 回填当日 seq 0 起到最新（按 id 向前翻，每批 100 笔）；
  * 打开时 → 每 ETF_TICK_POLL_SEC 拉最新一批，只追加 seq 更大且连续的新笔；
  * 弹窗关闭 → 心跳 TTL 过期停轮询，last_seq 定格在关闭那一刻；
  * 再打开 → 先返回缓存曲线，再只补缺失段（从最新批往前翻到 last_seq 为止）；
  * 补采发现 seq 不连续（腾讯多份明细副本差几笔）→ 整天重拉一次兜底；
  * 接口日期与缓存日期不一致 → 清零重拉当天（周末点开即上一个交易日全天）。

历史日（date 参数）：腾讯只给最近一个交易日，历史走通达信行情服务器
get_history_transaction_data（market 0=深市 1=沪市，date 传 int YYYYMMDD，
每批至多 2000 笔、start 从尾部数）。价格 ×10（÷10 还原）、量为手，
buyorsell 0=B、1=S、其余（2/5/8）=M；时间只有分钟精度。按 (code, date)
算一次后内存缓存，前后交易日靠探测相邻日是否有数据（±10 天内）。

只追踪弹窗打开的那一只：36 只不做后台全量轮询。同步快照落
data/cache/etf_tick/YYYYMMDD/<code>.json（留档；服务器重启后先读快照再补缺失段，内存为准）。
"""
from __future__ import annotations

import gzip
import hashlib
import json
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from urllib.parse import urlsplit, parse_qs

from workbench import config as cfg
from workbench.etf_universe import BY_CODE
from workbench.paths import DATA

TICK_URL = "https://web.ifzq.gtimg.cn/appstock/app/dealinfo/getMingxiV2"
HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}
CACHE_DIR = DATA / "cache" / "etf_tick"
_TDX_PAGE = 2000          # 通达信每批上限
_TDX_HOST_TRY = 25        # 最多试前 25 个行情服务器
_ADJ_SCAN_DAYS = 10       # 前后交易日探测范围

_FEED = None
_FEED_LOCK = threading.Lock()
_TDX_GOOD: tuple | None = None  # 上次连通的通达信服务器，优先复用


def _now():
    return datetime.now()


def _in_session(now=None):
    """ETF 分笔时段：9:15–15:35（覆盖 15:05–15:30 盘后定价段），仅工作日。"""
    now = now or _now()
    if now.weekday() >= 5:
        return False
    hm = now.hour * 60 + now.minute
    return (9 * 60 + 15) <= hm <= (15 * 60 + 35)


def _tx_code(code: str) -> str:
    info = BY_CODE[code]
    return ("sh" if info[3] == "SSE" else "sz") + code


def _norm_code(raw: str) -> str | None:
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    return digits if digits in BY_CODE else None


def _fetch_batch(tx_code: str, cursor: int | None, limit: int = 100) -> dict:
    params = {"code": tx_code, "limit": limit, "direction": 1}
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


def _parse_item(raw: str, date: str) -> dict:
    seq, clock, price, change, volume, amount, side = raw.split("/")
    return {"date": date, "seq": int(seq), "time": clock, "price": float(price),
            "change": float(change), "volume": int(float(volume)),
            "amount": int(float(amount)), "side": side}


def _payload_items(payload: dict) -> list[str]:
    return (payload.get("data") or {}).get("data") or []


def _payload_date(payload: dict) -> str | None:
    return (payload.get("data") or {}).get("date")


# ---------------- 历史日：通达信 ----------------
def _valid_date(s: str) -> bool:
    try:
        datetime.strptime(s, "%Y%m%d")
        return True
    except (TypeError, ValueError):
        return False


def _tdx_market(code: str) -> int:
    return 1 if BY_CODE[code][3] == "SSE" else 0


def _tdx_fetch_day(code: str, date: str, count: int | None = None) -> list[dict]:
    """拉某交易日的通达信分笔（原始行：time/price(×10)/vol(手)/buyorsell）。

    count 给定 → 只取最新 count 笔（探测交易日用）；否则翻完整天。
    依次尝试 pytdx 内置行情服务器，第一个连上的用到底。
    """
    try:
        from pytdx.config.hosts import hq_hosts
        from pytdx.hq import TdxHq_API
    except ImportError as exc:  # pragma: no cover - 依赖缺失
        raise RuntimeError("pytdx 未安装，历史分笔不可用") from exc
    global _TDX_GOOD
    hosts = list(hq_hosts[:_TDX_HOST_TRY])
    if _TDX_GOOD and _TDX_GOOD in hosts:
        hosts.remove(_TDX_GOOD)
        hosts.insert(0, _TDX_GOOD)
    last_err: Exception | None = None
    for _name, ip, port in hosts:
        api = TdxHq_API()
        try:
            if not api.connect(ip, port):
                continue
            _TDX_GOOD = (_name, ip, port)
            if count is not None:
                rows = api.get_history_transaction_data(
                    _tdx_market(code), code, 0, count, int(date)) or []
                return list(rows)
            rows_all: list[dict] = []
            start = 0
            while True:
                rows = api.get_history_transaction_data(
                    _tdx_market(code), code, start, _TDX_PAGE, int(date)) or []
                if not rows:
                    break
                rows_all.extend(rows)
                if len(rows) < _TDX_PAGE:
                    break
                start += _TDX_PAGE
            return rows_all
        except Exception as exc:  # noqa: BLE001 - 换下一台服务器
            last_err = exc
        finally:
            try:
                api.disconnect()
            except Exception:
                pass
    raise RuntimeError(f"通达信服务器全部不可达: {last_err!r}")


def _tdx_day_has_data(code: str, date: str) -> bool:
    try:
        return bool(_tdx_fetch_day(code, date, count=1))
    except Exception:
        return False


def _history_summary(code: str, date: str, rows: list[dict]) -> dict:
    """原始通达信行 → 净买入曲线点（B 加 / S 减 / 其余 M 不计）+ 汇总。"""
    ticks = []
    for r in rows:
        vol = int(r.get("vol") or 0)
        if vol <= 0:
            continue
        price = float(r.get("price") or 0) / 10.0
        side = "B" if r.get("buyorsell") == 0 else ("S" if r.get("buyorsell") == 1 else "M")
        ticks.append({"time": r.get("time") or "", "price": price, "volume": vol,
                      "amount": int(round(price * vol * 100)), "side": side})
    ticks.sort(key=lambda r: r["time"])  # 分钟精度，稳定排序保同分钟内序
    points: list[list] = []
    cum_hand = cum_amount = cum_turnover = 0
    hi_hand = lo_hand = hi_amount = lo_amount = None
    for r in ticks:
        signed_h = r["volume"] if r["side"] == "B" else (-r["volume"] if r["side"] == "S" else 0)
        signed_a = r["amount"] if r["side"] == "B" else (-r["amount"] if r["side"] == "S" else 0)
        cum_hand += signed_h
        cum_amount += signed_a
        cum_turnover += r["amount"]
        points.append([r["time"], cum_hand, cum_amount, cum_turnover, r["volume"]])
        if hi_hand is None or cum_hand > hi_hand[0]:
            hi_hand = (cum_hand, r["time"])
        if lo_hand is None or cum_hand < lo_hand[0]:
            lo_hand = (cum_hand, r["time"])
        if hi_amount is None or cum_amount > hi_amount[0]:
            hi_amount = (cum_amount, r["time"])
        if lo_amount is None or cum_amount < lo_amount[0]:
            lo_amount = (cum_amount, r["time"])
    return {"code": code, "date": date, "points": points, "last_time": points[-1][0] if points else None,
            "final_hand": cum_hand, "final_amount": cum_amount, "final_turnover": cum_turnover,
            "hi_hand": list(hi_hand) if hi_hand else None,
            "lo_hand": list(lo_hand) if lo_hand else None,
            "hi_amount": list(hi_amount) if hi_amount else None,
            "lo_amount": list(lo_amount) if lo_amount else None}


class EtfTickFeed:
    def __init__(self):
        self._lock = threading.RLock()  # state() 与 _get_state() 嵌套取锁
        self._observers: dict[str, float] = {}   # code -> last heartbeat
        self._states: dict[str, dict] = {}       # code -> state dict
        self._threads: dict[str, threading.Thread] = {}
        self._stop = threading.Event()
        self._hist: dict[tuple[str, str], dict] = {}      # (code, date) -> 历史汇总
        self._day_probe: dict[tuple[str, str], bool] = {}  # (code, date) -> 是否有数据

    def stop(self):
        self._stop.set()

    # ---------------- 观察者心跳 ----------------
    def _touch(self, code: str):
        self._observers[code] = time.time()

    def _active(self, code: str) -> bool:
        return time.time() - self._observers.get(code, 0) < cfg.ETF_TICK_OBSERVER_TTL

    # ---------------- 状态 ----------------
    def _get_state(self, code: str) -> dict:
        with self._lock:
            st = self._states.get(code)
            if st is None:
                st = {"code": code, "date": None, "points": [], "last_seq": -1,
                      "last_time": None, "cum_hand": 0, "cum_amount": 0,
                      "cum_turnover": 0,
                      "hi_hand": None, "lo_hand": None,
                      "hi_amount": None, "lo_amount": None,
                      "status": "idle", "err": "", "last_sync": 0.0}
                self._states[code] = st
            return st

    @staticmethod
    def _apply_ticks(st: dict, ticks: list[dict]) -> None:
        """ticks 必须按 seq 升序且从 last_seq+1 起连续；就地累积。"""
        for r in ticks:
            signed_h = r["volume"] if r["side"] == "B" else (-r["volume"] if r["side"] == "S" else 0)
            signed_a = r["amount"] if r["side"] == "B" else (-r["amount"] if r["side"] == "S" else 0)
            st["cum_hand"] += signed_h
            st["cum_amount"] += signed_a
            st["cum_turnover"] = st.get("cum_turnover", 0) + r["amount"]
            st["points"].append([r["time"], st["cum_hand"], st["cum_amount"], st["cum_turnover"], r["volume"]])
            st["last_seq"] = r["seq"]
            st["last_time"] = r["time"]
            if st["hi_hand"] is None or st["cum_hand"] > st["hi_hand"][0]:
                st["hi_hand"] = (st["cum_hand"], r["time"])
            if st["lo_hand"] is None or st["cum_hand"] < st["lo_hand"][0]:
                st["lo_hand"] = (st["cum_hand"], r["time"])
            if st["hi_amount"] is None or st["cum_amount"] > st["hi_amount"][0]:
                st["hi_amount"] = (st["cum_amount"], r["time"])
            if st["lo_amount"] is None or st["cum_amount"] < st["lo_amount"][0]:
                st["lo_amount"] = (st["cum_amount"], r["time"])

    @staticmethod
    def _reset(st: dict):
        st.update(points=[], last_seq=-1, last_time=None, cum_hand=0, cum_amount=0, cum_turnover=0,
                  hi_hand=None, lo_hand=None, hi_amount=None, lo_amount=None,
                  date=None, err="")

    def _snapshot(self, st: dict):
        try:
            if not st.get("date"):
                return
            d = CACHE_DIR / st["date"]
            d.mkdir(parents=True, exist_ok=True)
            payload = {"code": st["code"], "date": st["date"], "last_seq": st["last_seq"],
                       "last_time": st["last_time"], "points": st["points"]}
            (d / f"{st['code']}.json").write_text(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        except Exception:
            pass

    # ---------------- 同步（仅 worker 线程调用） ----------------
    def _backfill_sync(self, st: dict) -> bool:
        collected: list[str] = []
        date = None
        cursor: int | None = None
        while True:
            payload = _fetch_batch(_tx_code(st["code"]), cursor)
            items = _payload_items(payload)
            if not items:
                break
            date = _payload_date(payload)
            collected.extend(items)
            seqs = [int(x.split("/")[0]) for x in items]
            if min(seqs) == 0:
                break
            cursor = min(seqs) - 1
            time.sleep(cfg.ETF_TICK_BATCH_SLEEP)
        if not collected or not date:
            raise RuntimeError("回填为空")
        ticks = sorted((_parse_item(x, date) for x in collected), key=lambda r: r["seq"])
        if len({r["seq"] for r in ticks}) != len(ticks):
            raise RuntimeError("回填 seq 重复")
        if [r["seq"] for r in ticks] != list(range(ticks[0]["seq"], ticks[-1]["seq"] + 1)):
            raise RuntimeError("回填 seq 不连续")
        if ticks[0]["seq"] != 0:
            raise RuntimeError("回填未到 seq 0")
        # 分块落内存：每 1000 笔一批、逐批放锁，弹窗可先画出已到的部分曲线
        with self._lock:
            self._reset(st)
            st["date"] = date
            st["status"] = "backfilling"
        for i in range(0, len(ticks), 1000):
            with self._lock:
                self._apply_ticks(st, ticks[i:i + 1000])
                st["status"] = "ready" if i + 1000 >= len(ticks) else "backfilling"
                st["last_sync"] = time.time()
        self._snapshot(st)
        return True

    def _catchup_sync(self, st: dict) -> bool:
        first = _fetch_batch(_tx_code(st["code"]), None)
        items = _payload_items(first)
        if not items:
            return False
        date = _payload_date(first)
        if date and st.get("date") and date != st["date"]:
            return self._backfill_sync(st)  # 跨日：清零重拉
        latest_seq = max(int(x.split("/")[0]) for x in items)
        if latest_seq <= st["last_seq"]:
            with self._lock:
                st["status"] = "ready"
            return False
        with self._lock:
            # 补缺失段期间置 backfilling：重开弹框时前端已有半天缓存，
            # 不改状态的话遮罩会立刻隐藏，用户只看到停在 11:30 的半截曲线
            st["status"] = "backfilling"
        collected: list[str] = list(items)
        seqs = [int(x.split("/")[0]) for x in items]
        cursor = min(seqs) - 1
        while min(seqs) > st["last_seq"] and min(seqs) != 0:
            payload = _fetch_batch(_tx_code(st["code"]), cursor)
            items = _payload_items(payload)
            if not items:
                break
            collected.extend(items)
            seqs = [int(x.split("/")[0]) for x in items]
            if min(seqs) == 0:
                break
            cursor = min(seqs) - 1
            time.sleep(cfg.ETF_TICK_BATCH_SLEEP)
        ticks = sorted((_parse_item(x, date or st["date"]) for x in collected
                        if int(x.split("/")[0]) > st["last_seq"]), key=lambda r: r["seq"])
        if not ticks:
            with self._lock:
                st["status"] = "ready"
            return False
        if [r["seq"] for r in ticks] != list(range(st["last_seq"] + 1, ticks[-1]["seq"] + 1)):
            return self._backfill_sync(st)  # 副本差几笔 → 整天重拉兜底
        with self._lock:
            if date:
                st["date"] = date
            self._apply_ticks(st, ticks)
            st["status"] = "ready"
            st["last_sync"] = time.time()
        self._snapshot(st)
        return True

    def _load_disk_cache(self, st: dict) -> bool:
        """从磁盘快照 data/cache/etf_tick/<date>/<code>.json 预载内存态。

        服务器重启后内存为空时先读留档快照（最新日期优先），再由 _catchup_sync
        只补缺失段；快照日期与实时日期不一致时由 _catchup_sync 兜底整天重拉。
        """
        try:
            dirs = sorted((d for d in CACHE_DIR.iterdir() if d.is_dir()), reverse=True)
        except Exception:
            return False
        for d in dirs:
            try:
                payload = json.loads((d / f"{st['code']}.json").read_text(encoding="utf-8"))
            except Exception:
                continue
            points = payload.get("points") or []
            # 只认实时快照（last_seq >= 0）；历史快照 last_seq=-1（分钟精度、无 seq 语义），
            # 混入后 _catchup_sync 会在它的 cum 之上叠加整天，画出两条错位曲线
            if (not points or not isinstance(points, list)
                    or not _valid_date(payload.get("date") or "")
                    or not isinstance(payload.get("last_seq"), int)
                    or payload["last_seq"] < 0
                    or any(not isinstance(p, list) or len(p) < 5 for p in points)):
                continue  # 含历史段（4 元素）即视为混入，重拉整天更稳妥
            with self._lock:
                st["date"] = payload["date"]
                st["points"] = [list(p) for p in points]
                st["last_seq"] = payload.get("last_seq", -1)
                st["last_time"] = payload.get("last_time")
                last = points[-1]
                st["cum_hand"], st["cum_amount"], st["cum_turnover"] = last[1], last[2], last[3]
                hi_hand = lo_hand = hi_amount = lo_amount = None
                for p in points:
                    if hi_hand is None or p[1] > hi_hand[0]:
                        hi_hand = (p[1], p[0])
                    if lo_hand is None or p[1] < lo_hand[0]:
                        lo_hand = (p[1], p[0])
                    if hi_amount is None or p[2] > hi_amount[0]:
                        hi_amount = (p[2], p[0])
                    if lo_amount is None or p[2] < lo_amount[0]:
                        lo_amount = (p[2], p[0])
                st["hi_hand"], st["lo_hand"] = hi_hand, lo_hand
                st["hi_amount"], st["lo_amount"] = hi_amount, lo_amount
                st["status"] = "ready"
                st["last_sync"] = time.time()
            return True
        return False

    def _sync_once(self, st: dict) -> bool:
        if not st.get("points"):
            if self._load_disk_cache(st):
                return self._catchup_sync(st)
            return self._backfill_sync(st)
        return self._catchup_sync(st)

    def _worker(self, code: str):
        try:
            while not self._stop.is_set():
                if not self._active(code):
                    break
                st = self._get_state(code)
                if _in_session() or not st.get("points"):
                    with self._lock:
                        st["status"] = "backfilling" if not st.get("points") else st["status"]
                    try:
                        self._sync_once(st)
                    except Exception as e:  # noqa: BLE001
                        with self._lock:
                            st["status"] = "error"
                            st["err"] = f"{type(e).__name__}: {str(e)[:80]}"
                    self._stop.wait(cfg.ETF_TICK_POLL_SEC)
                else:
                    # 收盘后：状态定格，不再轮询；等心跳过期退出
                    self._stop.wait(2)
        finally:
            with self._lock:
                if self._threads.get(code) is threading.current_thread():
                    del self._threads[code]

    def _ensure_worker(self, code: str):
        with self._lock:
            t = self._threads.get(code)
            if t is not None and t.is_alive():
                return
            t = threading.Thread(target=self._worker, args=(code,),
                                 name=f"etf-tick-{code}", daemon=True)
            self._threads[code] = t
        t.start()

    # ---------------- 对外状态 ----------------
    def _adjacent(self, code: str, date: str, direction: int) -> str | None:
        """相邻交易日：从 date ±1 天起探测有数据的第一天（±_ADJ_SCAN_DAYS 内）。"""
        base = datetime.strptime(date, "%Y%m%d")
        for step in range(1, _ADJ_SCAN_DAYS + 1):
            cand = (base + timedelta(days=direction * step)).strftime("%Y%m%d")
            key = (code, cand)
            if key not in self._day_probe:
                self._day_probe[key] = _tdx_day_has_data(code, cand)
            if self._day_probe[key]:
                return cand
        return None

    def _history_state(self, code: str, metric: str, date: str) -> dict:
        key = (code, date)
        with self._lock:
            cached = self._hist.get(key)
        if cached is None:
            try:
                summary = _history_summary(code, date, _tdx_fetch_day(code, date))
            except Exception as e:  # noqa: BLE001
                return {"ok": True, "code": code, "name": BY_CODE[code][1],
                        "metric": metric, "date": date, "history": True, "status": "error",
                        "in_session": _in_session(), "n": 0, "last_seq": -1, "last_time": None,
                        "points": [], "err": f"{type(e).__name__}: {str(e)[:80]}",
                        "final_hand": 0, "final_amount": 0,
                        "final_turnover": 0,
                        "hi_hand": None, "lo_hand": None, "hi_amount": None, "lo_amount": None,
                        "prev_date": None, "next_date": None}
            if summary["points"]:
                try:
                    d = CACHE_DIR / date
                    d.mkdir(parents=True, exist_ok=True)
                    (d / f"{code}_hist.json").write_text(
                        json.dumps({"code": code, "date": date, "last_seq": -1,
                                    "last_time": summary["last_time"], "points": summary["points"]},
                                   ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
                except Exception:
                    pass
            with self._lock:
                self._hist[key] = summary
                cached = self._hist[key]
        payload = {"ok": True, "code": code, "name": BY_CODE[code][1],
                   "metric": metric, "date": date, "history": True, "status": "ready",
                   "in_session": _in_session(), "n": len(cached["points"]),
                   "last_seq": -1, "last_time": cached["last_time"],
                   "points": cached["points"], "err": "",
                   "final_hand": cached["final_hand"], "final_amount": cached["final_amount"],
                   "final_turnover": cached.get("final_turnover", 0),
                   "hi_hand": cached["hi_hand"], "lo_hand": cached["lo_hand"],
                   "hi_amount": cached["hi_amount"], "lo_amount": cached["lo_amount"],
                   "prev_date": self._adjacent(code, date, -1),
                   "next_date": self._adjacent(code, date, +1)}
        return payload

    def state(self, code: str, metric: str = "amount", date: str | None = None) -> dict:
        if code not in BY_CODE:
            return {"ok": False, "error": f"未知代码 {code}（仅 36 只宽基 ETF）"}
        if metric not in ("hand", "amount", "turnover"):
            metric = "amount"
        if date:
            if not _valid_date(date):
                return {"ok": False, "error": "date 需为 YYYYMMDD"}
            today = datetime.now().strftime("%Y%m%d")
            if date >= today and datetime.now().weekday() < 5:
                # 今天（或未来）走实时路径：通达信历史只服务完整交易日，盘中查不到；
                # 实时 worker 从腾讯分笔回填，跨日时 _catchup_sync 整天重拉兜底
                pass
            else:
                with self._lock:
                    st = self._states.get(code)
                if st and st.get("date") == date and st.get("points"):
                    pass  # 实时缓存已是该日：走实时路径（腾讯分笔）
                else:
                    return self._history_state(code, metric, date)
        self._touch(code)
        self._ensure_worker(code)
        with self._lock:
            st = self._get_state(code)
            points = list(st["points"])
            payload = {
                "ok": True, "code": code, "name": BY_CODE[code][1],
                "metric": metric, "date": st.get("date"), "status": st.get("status", "idle"),
                "in_session": _in_session(), "n": len(points),
                "last_seq": st.get("last_seq", -1), "last_time": st.get("last_time"),
                "points": points, "err": st.get("err") or "",
                "final_hand": st.get("cum_hand", 0), "final_amount": st.get("cum_amount", 0),
                "final_turnover": st.get("cum_turnover", 0),
                "hi_hand": list(st["hi_hand"]) if st.get("hi_hand") else None,
                "lo_hand": list(st["lo_hand"]) if st.get("lo_hand") else None,
                "hi_amount": list(st["hi_amount"]) if st.get("hi_amount") else None,
                "lo_amount": list(st["lo_amount"]) if st.get("lo_amount") else None,
            }
            if st.get("date"):
                payload["prev_date"] = self._adjacent(code, st["date"], -1)
        return payload

    def health(self, code: str | None = None) -> dict:
        return {"ok": True, "in_session": _in_session(),
                "codes": {c: {"active": self._active(c),
                              "status": self._states.get(c, {}).get("status"),
                              "n": len(self._states.get(c, {}).get("points", [])),
                              "last_seq": self._states.get(c, {}).get("last_seq", -1)}
                          for c in (self._observers if code is None else [code] if code in BY_CODE else [])}}

    # ---------------- HTTP ----------------
    def handle_api(self, handler) -> bool:
        try:
            parsed = urlsplit(handler.path)
        except Exception:
            return False
        path = parsed.path
        if not path.startswith("/api/etf_tick/"):
            return False
        try:
            if path == "/api/etf_tick/state":
                qs = parse_qs(parsed.query)
                code = _norm_code((qs.get("code") or [""])[0])
                metric = (qs.get("metric") or ["amount"])[0]
                date = (qs.get("date") or [""])[0].replace("-", "") or None
                if code is None:
                    self._json(handler, 400, {"ok": False, "error": "code 需为 36 只宽基 ETF 之一"})
                    return True
                payload = self.state(code, metric, date)
            elif path == "/api/etf_tick/health":
                qs = parse_qs(parsed.query)
                code = _norm_code((qs.get("code") or [""])[0])
                payload = self.health(code)
            else:
                self._json(handler, 404, {"ok": False, "error": "未知接口"})
                return True
            self._json(handler, 200, payload)
        except Exception as e:  # noqa: BLE001
            print(f"[etf_tick] request failed: {type(e).__name__}: {e}", flush=True)
            self._json(handler, 500, {"ok": False, "error": "internal error"})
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
            handler.end_headers()
            handler.wfile.write(out)
        except Exception:
            pass


def get_feed() -> EtfTickFeed:
    global _FEED
    if _FEED is None:
        with _FEED_LOCK:
            if _FEED is None:
                _FEED = EtfTickFeed()
    return _FEED


def handle_api(handler) -> bool:
    return get_feed().handle_api(handler)
