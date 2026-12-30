# -*- coding: utf-8 -*-
"""公共基础层：路径 / 日期 / 日志 / 缓存 / 分位 / 状态判定。

所有 build_*.py 复用本模块，避免各脚本重复定义导致的口径漂移。
设计原则：只抽取行为完全一致的公共逻辑；两个 state_of 语义不同
（恐贪=五档带颜色，情绪=三档带等级），各自保留在对应脚本，不强行合并。
"""
from __future__ import annotations

import json
import os
import threading
import time
import warnings
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

import pandas as pd

# 注意：不在 import 期调用 warnings.filterwarnings("ignore")（会污染整个进程，
# 包括测试与调用方）。子进程统一由 start_site 注入 PYTHONWARNINGS=ignore。

# ---------------- 路径与日期 ----------------
from workbench.paths import ROOT as BASE, DATA
DATA.mkdir(exist_ok=True)

# TODAY_TAG / TODAY 是 import 时快照，仅作兼容常量；长驻进程跨日后会过期，
# 动态调用请用 today_tag() / today()（每次调用取当前日期）。
TODAY_TAG = date.today().strftime("%Y%m%d")          # YYYYMMDD，供 akshare 接口
TODAY = pd.Timestamp.today().normalize()             # pd.Timestamp，供序列对齐

# 兼容/测试覆盖：None 表示按 argv 动态判断（不在 import 期固化）。
FORCE_REFRESH = None


def force_refresh() -> bool:
    """是否强制刷新：测试覆盖值 > 环境变量；不读 sys.argv。"""
    if FORCE_REFRESH is not None:
        return FORCE_REFRESH
    env = os.environ.get("WORKBENCH_FORCE_REFRESH")
    return env is not None and env.strip().lower() not in ("", "0", "false", "no")


# ---------------- 日志 ----------------
def log(msg):
    print(msg, flush=True)


# ---------------- 全局请求节流 ----------------
_throttle_lock = threading.Lock()
_last_request = 0.0
_MP_LOCK = None
_MP_LAST = None


def make_throttle_state():
    """父进程创建共享锁/时间戳，传给 Pool(initializer=...)。

    注意：跨进程节流只在同一个 Pool 内共享；多个独立子进程之间仍各自限速。
    """
    import multiprocessing as mp

    return mp.Lock(), mp.Value("d", 0.0)


def init_throttle(lock, last) -> None:
    """Pool worker 初始化：接管父进程的共享节流状态。"""
    global _MP_LOCK, _MP_LAST
    _MP_LOCK, _MP_LAST = lock, last


def throttle(min_interval: float = 0.35):
    """兼容 API：Pool 内用共享锁，Pool 外退回线程锁。

    全局限速的语义是“同一采集进程（或同一 Pool）内相邻请求 ≥min_interval”；
    不同 DAG 步骤是串行子进程，不会并发发请求。
    """
    if os.environ.get("WORKBENCH_GLOBAL_THROTTLE") == "1":
        global_throttle(min_interval)
        return
    global _last_request
    if _MP_LOCK is not None:
        with _MP_LOCK:
            wait = _MP_LAST.value + min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            _MP_LAST.value = time.monotonic()
        return
    with _throttle_lock:
        wait = _last_request + min_interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()


# ---------------- 重试 ----------------
def retry(fn, *, attempts=3, base=0.5, factor=2.0, max_sleep=8.0, on_retry=None,
          sleep=None):
    """同步重试：失败后按 base*factor^i 退避；最后一次失败原样抛出。

    on_retry(i, exc) 可选，用于调用方记录“第 i 次失败”。attempts < 1 按 1 次处理。
    """
    attempts = max(1, int(attempts))
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:
            if i >= attempts - 1:
                raise
            if on_retry is not None:
                on_retry(i, e)
            (sleep or time.sleep)(min(max_sleep, base * (factor ** i)))
    raise RuntimeError("retry: unreachable")


# ---------------- 序列工具 ----------------
def sjoin(s: pd.Series, name: str) -> pd.Series:
    """标准化单列序列：去空、转日期索引、去重取名。"""
    s = s.dropna().copy()
    s.index = pd.to_datetime(s.index)
    s = s[~s.index.duplicated(keep="last")].sort_index()
    s.name = name
    return s


# ---------------- 缓存（带重试 + 过期降级） ----------------
def cache_path(key: str) -> Path:
    return DATA / f"mood_{key}.csv"


def read_series(path, value_col=None) -> pd.Series:
    """读单列序列，兼容 date 列 / 首列索引两种 CSV 布局。"""
    df = pd.read_csv(path)
    dcol = "date" if "date" in df.columns else df.columns[0]
    df[dcol] = pd.to_datetime(df[dcol], errors="coerce")
    if value_col is None or value_col not in df.columns:
        nums = list(df.select_dtypes("number").columns)
        value_col = nums[0] if nums else df.columns[-1]
    s = df.set_index(dcol)[value_col]
    s = s[~s.index.duplicated(keep="last")].sort_index()
    s.name = value_col
    return s


def write_series(path, s: pd.Series, *, value_col: str = "value",
                 date_col: str = "date") -> None:
    """统一序列落盘：date 列 + 数值列，原子写。

    T2（2026-11-30）：新写出的序列统一为 date 列；旧索引格式仍由 read_series 兼容。
    """
    s = s.dropna()
    df = pd.DataFrame({date_col: pd.to_datetime(s.index).strftime("%Y-%m-%d"),
                       value_col: s.to_numpy()})
    atomic_write_text(path, df.to_csv(index=False))


def _read_series(path: Path) -> pd.Series:
    return read_series(path)


class CacheCorrupt(RuntimeError):
    """旧缓存存在但读不出来：禁止用 fresh 覆盖（历史可能是孤本）。"""


def merge_series(path, fresh: pd.Series) -> pd.Series:
    """只增不减合并：旧有新无的日期保留，同日新值覆盖，按日期排序去重。

    旧缓存存在但解析失败时抛 CacheCorrupt，调用方必须保留旧文件、不许覆盖。
    """
    fresh = fresh.copy()
    fresh.index = pd.to_datetime(fresh.index)
    fresh = fresh[~fresh.index.duplicated(keep="last")].sort_index()
    old = None
    if Path(path).exists():
        try:
            old = _read_series(path)
        except Exception as e:
            raise CacheCorrupt(f"旧缓存不可读，拒绝覆盖: {Path(path).name}") from e
    if old is None or not len(old):
        return fresh
    old = old[~old.index.duplicated(keep="last")].sort_index()
    name = fresh.name or old.name
    old.name = name
    fresh.name = name
    merged = pd.concat([old, fresh])
    merged = merged[~merged.index.duplicated(keep="last")].sort_index()
    merged.name = name
    return merged


def guarded_write_frame(path, df, *, label: str | None = None) -> pd.DataFrame | None:
    """多列整表写盘：覆盖度守卫 + 只增不减合并 + 原子写（B 类整抓 builder 共用）。

    语义（与旧各 builder 手写守卫一致，2026-12-18 收敛）：
    - 新表末日 < 旧缓存末日 → 源降级回部分历史，保留旧缓存、返回 None；
    - 否则按日期索引合并：旧有新无的日期保留（只增不减），同日新值覆盖；
    - 旧缓存读失败 → 拒绝覆盖（CacheCorrupt 语义），返回 None 待下轮重试；
    - 空表不写、返回 None。
    返回合并后的表（调用方用它打统计日志），未写盘时返回 None。
    """
    path = Path(path)
    name = label or path.name
    if df is None or not len(df):
        return None
    df = df.copy()
    df.index = pd.to_datetime(df.index)
    df = df[~df.index.duplicated(keep="last")].sort_index()
    if not len(df):
        return None
    old = None
    if path.exists():
        try:
            old = pd.read_csv(path, index_col=0, parse_dates=True)
            if len(old):
                old.index = pd.to_datetime(old.index)
                old = old[~old.index.duplicated(keep="last")].sort_index()
                if df.index.max() < old.index.max():
                    log(f"[{name}] 源覆盖倒退（新末 {df.index.max().date()} < "
                        f"旧缓存末 {old.index.max().date()}），保留旧缓存")
                    return None
        except Exception as e:  # noqa: BLE001 - 读失败拒绝覆盖（CacheCorrupt 语义）
            log(f"[{name}] 覆盖度守卫读取旧缓存失败，拒绝覆盖保留原文件：{type(e).__name__}")
            return None
    if old is None or not len(old):
        merged = df
    else:
        merged = pd.concat([old, df])
        merged = merged[~merged.index.duplicated(keep="last")].sort_index()
    if merged.index.name is None:
        merged.index.name = "date"
    atomic_write_text(path, merged.to_csv(date_format="%Y-%m-%d"))
    return merged


def _date_refresh_off() -> bool:
    """日期门控的全局开关：WORKBENCH_NO_DATE_REFRESH=1 时退回旧的纯 mtime 行为。"""
    env = os.environ.get("WORKBENCH_NO_DATE_REFRESH")
    return env is not None and env.strip().lower() not in ("", "0", "false", "no")


def _expected_ts(expected):
    """把 expected（date / 'YYYY-MM-DD' / 无参 callable）归一为 Timestamp。

    坏值只打一行日志并返回 None：日期门控是“可能抓早了”的提示，不能因为
    一个配置错误把整条取数链打断。
    """
    if expected is None:
        return None
    try:
        v = expected() if callable(expected) else expected
        return pd.Timestamp(v).normalize()
    except Exception as e:  # noqa: BLE001 - 见 docstring
        log(f"    [get_or_fetch] expected 解析失败（{type(e).__name__}: {e}），忽略日期门控")
        return None


def get_or_fetch(key, fetcher, max_age_hours=20, retries=3, source=None,
                 merge=True, value_col=None, *, expected=None, retry_hours=1.0):
    """读缓存；无缓存则带重试抓取。任何失败返回 None，绝不让单源拖垮全局。

    merge=True（默认）：源只回部分窗口时与旧缓存合并，不削历史；同日新值覆盖。
    value_col：给定时按 date 列格式写盘（新序列约定）；否则沿用旧索引格式。

    expected / retry_hours（2026-12-04 新增）：
      缓存「末日 < expected」时，即使 mtime 还在 max_age_hours 内也允许重抓，
      因为“抓取时间新”不等于“数据已覆盖应有日期”——源在发布前被抓一次就会被
      mtime TTL 冻住一整天。日期落后时距上次写盘至少 retry_hours 小时才重抓：
      抓取成功（即使源仍没新数据）会 merge 写盘并刷新 mtime，天然形成冷却；
      抓取失败不写盘，按调度频率重试即可。expected=None（默认）与旧行为完全一致。
      全局开关：WORKBENCH_NO_DATE_REFRESH=1。
    """
    p = cache_path(key)
    exp = None if _date_refresh_off() else _expected_ts(expected)
    if p.exists() and not force_refresh():
        age = (time.time() - p.stat().st_mtime) / 3600
        cached = None
        try:
            cached = _read_series(p)
        except Exception:
            cached = None
        if cached is not None:
            last = cached.index.max().normalize() if len(cached) else None
            behind = bool(exp is not None and last is not None and last < exp)
            if age < max_age_hours and not (behind and age >= retry_hours):
                return cached
            if behind and age < max_age_hours:
                log(f"    [{key}] 缓存止于 {last.strftime('%Y-%m-%d')} < 应到 "
                    f"{exp.strftime('%Y-%m-%d')}，距上次写盘 {age:.1f}h，按日期门控重抓")
    # 合并模式：旧缓存存在但不可读时，宁可本次不更新，也不能用 fresh 覆盖孤本。
    if merge and p.exists():
        try:
            _read_series(p)
        except Exception as e:
            log(f"    [{key}] 旧缓存不可读（{type(e).__name__}），拒绝覆盖并跳过本次更新")
            return None
    def _attempt():
        s = fetcher()
        if s is None or len(s) == 0:
            raise ValueError("empty fetch")
        merged = merge_series(p, s) if (merge and p.exists()) else s
        if value_col:
            write_series(p, merged, value_col=value_col)
        else:
            atomic_write_text(p, merged.to_csv())
        stamp_manifest(key, source=source or "akshare",
                       collector=f"{getattr(fetcher, '__module__', '?')}."
                                 f"{getattr(fetcher, '__qualname__', '?')}",
                       start=pd.Timestamp(merged.index.min()).strftime("%Y-%m-%d"))
        return merged

    try:
        return retry(_attempt, attempts=retries, base=2.0, factor=2.0,
                     max_sleep=8.0,
                     on_retry=lambda i, e: log(
                         f"    [{key}] 第{i+1}/{max(1, int(retries))}次失败: {type(e).__name__}"))
    except Exception as e:
        log(f"    [{key}] 重试耗尽: {type(e).__name__}: {e}")
    # 重试全失败：即使缓存过期也勉强用旧缓存
    if p.exists():
        try:
            log(f"    [{key}] 用过期缓存降级")
            return _read_series(p)
        except Exception:
            pass
    return None


# ---------------- 分位（expanding 全历史口径，各脚本统一） ----------------
def pct_rank(series: pd.Series) -> pd.Series:
    """全历史 expanding 分位(0-100)，情绪面板口径 min_periods=20。"""
    return series.expanding(min_periods=20).rank(pct=True) * 100


def pct_score(s: pd.Series, direction: bool = True, win: int = 250):
    """恐贪指数口径：全历史分位 + 滚动250日分位，min_periods=60。"""
    s = s.dropna().astype(float)
    all_pct = s.expanding(min_periods=60).rank(pct=True) * 100
    year_pct = s.rolling(win, min_periods=60).rank(pct=True) * 100
    if not direction:
        all_pct = 100 - all_pct
        year_pct = 100 - year_pct
    return all_pct.dropna(), year_pct.dropna()


def window_pct(series: pd.Series, years: int | None) -> float:
    """当前值在指定窗口内的分位(0-100)。"""
    if years is None:
        sub = series.dropna()
    else:
        cutoff = series.index.max() - pd.DateOffset(years=years)
        sub = series[series.index >= cutoff].dropna()
    if len(sub) < 20:
        return 50.0
    return float((sub <= sub.iloc[-1]).sum() / len(sub) * 100)


# ---------------- 交易日历 ----------------
_CAL_CACHE = DATA / "_trade_calendar.csv"


def today_tag() -> str:
    """调用时取日期，避免长进程跨日仍用 import 期常量。"""
    return date.today().strftime("%Y%m%d")


def today() -> pd.Timestamp:
    return pd.Timestamp.today().normalize()


def trade_dates(start: str, end: str | None = None) -> list[str]:
    """官方完整交易日历（含最新交易日），返回 YYYYMMDD 字符串列表。

    落缓存 _trade_calendar.csv（7 天有效）供无网络校验复用；抓取失败降级旧缓存。
    网络请求走 throttle，缓存原子写并登记出处；日期默认在调用时取。
    """
    end = end or today_tag()
    days = None
    if _CAL_CACHE.exists() and not force_refresh():
        age = (time.time() - _CAL_CACHE.stat().st_mtime) / 3600
        if age < 24 * 7:
            try:
                days = pd.read_csv(_CAL_CACHE)["trade_date"].astype(str).tolist()
            except Exception:
                days = None
    if days is None:
        import akshare as ak
        try:
            throttle()
            d = ak.calendar_trade_date_hist_sina()
            days = [x.strftime("%Y%m%d") for x in pd.to_datetime(d["trade_date"])]
            atomic_write_text(_CAL_CACHE,
                              pd.DataFrame({"trade_date": days}).to_csv(index=False))
            stamp_manifest("_trade_calendar",
                           source="akshare calendar_trade_date_hist_sina",
                           collector="workbench.core.trade_dates",
                           start=days[0] if days else None)
        except Exception:
            if _CAL_CACHE.exists():
                days = pd.read_csv(_CAL_CACHE)["trade_date"].astype(str).tolist()
            else:
                raise
    return [x for x in days if start <= x <= end]


# ---------------- 原子写 ----------------
def atomic_write_text(path, text: str) -> None:
    """同目录 tmp + fsync + os.replace；失败不留半截。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def write_json_js(name: str, obj: dict, var: str, *, data_dir=None) -> tuple[int, int]:
    """写 data/<name>.json 与 .js（window.<var>=...），两者逐字节一致、原子替换。

    allow_nan=False 强制合法 JSON；返回 (json 字符数, js 字符数)。
    """
    root = Path(data_dir or DATA)
    txt = json.dumps(obj, ensure_ascii=False, allow_nan=False,
                     separators=(",", ":"))
    atomic_write_text(root / f"{name}.json", txt)
    js = f"window.{var}={txt};"
    atomic_write_text(root / f"{name}.js", js)
    return len(txt), len(js)


class _LockHandle:
    def __init__(self, f):
        self._f = f

    def release(self):
        f = self._f
        try:
            f.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except OSError as e:
            print(f"[提示] 释放锁失败：{type(e).__name__}", flush=True)
        finally:
            try:
                f.close()
            except OSError as e:
                print(f"[提示] 关闭锁文件失败：{type(e).__name__}", flush=True)


def try_lock(path) -> _LockHandle | None:
    """非阻塞跨进程锁；拿不到立即返回 None（单实例入口用）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")
    try:
        f.seek(0, 2)
        if f.tell() == 0:
            f.write(b"0")
            f.flush()
        f.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _LockHandle(f)
    except OSError:
        f.close()
        return None


def global_throttle(min_interval: float = 0.35, path=None) -> None:
    """跨进程节流：锁文件串行化 + 时间戳文件，保证多 worker 也 ≥min_interval。"""
    lock = Path(path or (DATA / "_throttle.lock"))
    ts = lock.with_suffix(".ts")
    with _file_lock(lock):
        try:
            last = float(ts.read_text(encoding="utf-8").strip())
        except Exception:
            last = 0.0
        # 2026-12-18 agent-1 P2：跨进程时间戳必须用墙上时钟（monotonic 进程本地不可共享），
        # 但加时钟回拨守卫：now 远落后于 last 视为异常跳变，重置时间戳不等待；
        # 写入取 max(now, last) 防回拨后窗口漏算。
        now = time.time()
        wait = last + min_interval - now
        if wait > 0:
            if now < last - min_interval * 2:
                wait = 0.0
            else:
                time.sleep(wait)
        atomic_write_text(ts, str(max(time.time(), last)))


@contextmanager
def _file_lock(path: Path):
    """跨线程/跨进程文件锁（Windows msvcrt / POSIX flock）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o666)
    f = os.fdopen(fd, "r+b")
    try:
        if os.fstat(fd).st_size == 0:
            f.write(b"0")
            f.flush()
            os.fsync(fd)
        f.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(f.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        f.close()


# ---------------- 出处清单 ----------------
_MANIFEST = DATA / "_manifest.json"
_SCHEMA = 2
_commit_cache = None
_MANIFEST_THREAD_LOCK = threading.Lock()


def _git_commit() -> str:
    global _commit_cache
    if _commit_cache is None:
        try:
            import subprocess
            r = subprocess.run(["git", "rev-parse", "HEAD"], cwd=BASE,
                               capture_output=True, text=True, timeout=5)
            _commit_cache = (r.stdout.strip()[:12] or "unknown")
        except Exception:
            _commit_cache = "unknown"
    return _commit_cache


def _manifest_entries(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    return {k: v for k, v in raw.items() if k != "_schema" and isinstance(v, dict)}


def _read_manifest() -> dict | None:
    """读取 manifest；文件不存在返回 {}，存在但损坏返回 None（调用方不得覆盖）。"""
    if not _MANIFEST.exists():
        return {}
    try:
        return _manifest_entries(json.loads(_MANIFEST.read_text(encoding="utf-8")))
    except Exception as e:
        log(f"[manifest] 读取失败（文件损坏，拒绝覆盖）：{type(e).__name__}: {e}")
        return None


def _write_manifest(entries: dict) -> None:
    payload = {"_schema": _SCHEMA, **entries}
    atomic_write_text(_MANIFEST, json.dumps(payload, ensure_ascii=False, indent=1))


def stamp_collected(key, *, source, collector, freq="D", start=None,
                    collected_at=None, commit=None, **extra):
    """采集写入后登记来源；只写 collected_*，不碰 verified_*。

    collected_at/commit 可显式传入（回填历史数据用）；默认取当前时间与 HEAD。
    失败只告警不拖垮采集。
    """
    try:
        now = collected_at or datetime.now().isoformat(timespec="seconds")
        cmt = commit if commit is not None else _git_commit()
        with _MANIFEST_THREAD_LOCK:
            with _file_lock(_MANIFEST.with_suffix(".lock")):
                entries = _read_manifest()
                if entries is None:
                    log(f"[manifest] {key} 未登记：manifest 损坏，需先人工修复/备份")
                    return
                rec = dict(entries.get(key) or {})
                rec.update(source=source, collector=collector, freq=freq,
                           collected_at=now, collected_commit=cmt, schema=_SCHEMA,
                           # 兼容旧读者：保留 written_at/commit 两个别名
                           written_at=now, commit=cmt, **extra)
                if start:
                    rec["start"] = str(start)
                entries[key] = rec
                _write_manifest(entries)
    except Exception as e:
        log(f"[manifest] {key} 登记失败：{type(e).__name__}: {e}")


def stamp_verified(key, *, verdict, verified_at=None) -> bool:
    """校验器盖章：只写 verified_*。条目不存在时不新建（避免掩盖“出处未知”）。"""
    try:
        now = verified_at or datetime.now().isoformat(timespec="seconds")
        with _MANIFEST_THREAD_LOCK:
            with _file_lock(_MANIFEST.with_suffix(".lock")):
                entries = _read_manifest()
                if entries is None:
                    return False
                rec = entries.get(key)
                if rec is None:
                    return False
                rec.update(verified_at=now, verdict=verdict,
                           verified_commit=_git_commit())
                entries[key] = rec
                _write_manifest(entries)
        return True
    except Exception as e:
        log(f"[manifest] {key} 校验章失败：{type(e).__name__}: {e}")
        return False


def stamp_manifest(key, *, source, collector, freq="D", start=None, **extra):
    """兼容旧接口：等价于 stamp_collected。"""
    stamp_collected(key, source=source, collector=collector, freq=freq,
                    start=start, **extra)

def audit_presence(dates, calendar, *, label: str,
                   expected_start: str | None = None) -> dict:
    """只审计日期覆盖、不插值：给“按最小股票数丢日”的派生序列留证据。

    返回 audit_daily_continuity 的报告，附带 mode=presence-only。
    硬缺口由 raise_on_hard=False 记录，不抛异常；调用方写入审计 json，
    启动器 `_audit_hard_gaps` 会据此判脏。
    """
    idx = pd.to_datetime(list(dates))
    presence = pd.Series(1.0, index=idx)
    presence = presence[~presence.index.duplicated()]
    _, rep = audit_daily_continuity(
        presence, list(calendar), max_gap=7, label=label,
        expected_start=expected_start, raise_on_hard=False)
    # audit_daily_continuity 的窗口止于序列末日，尾部缺失它看不见；这里补尾部硬缺口，
    # 与 verify.check_l2 的尾部检查口径一致。
    end = pd.Timestamp(rep["end"])
    tail = [d for d in calendar if pd.to_datetime(d, format="%Y%m%d") > end]
    if tail:
        rep["hard_gaps"] = list(rep.get("hard_gaps") or []) + [{
            "start": str(pd.to_datetime(tail[0], format="%Y%m%d").date()),
            "end": str(pd.to_datetime(tail[-1], format="%Y%m%d").date()),
            "n": len(tail), "tail": True,
        }]
    rep["mode"] = "presence-only"
    return rep


def audit_daily_continuity(series: pd.Series, calendar: list[str], *,
                           max_gap: int = 7, label: str = "",
                           expected_start: str | None = None,
                           raise_on_hard: bool = True) -> tuple[pd.Series, dict]:
    """对照官方交易日历审计日频序列，返回 (补齐序列, 审计报告)。

    内部短缺口（≤max_gap 个交易日）线性插值并逐日登记；长缺口或边界缺口
    抛 ValueError——绝不静默 interpolate/dropna 把缺失藏掉。
    raise_on_hard=False 供校验器使用：硬缺口不抛出、不插值，仅在报告登记。
    """
    cal = pd.to_datetime(list(calendar), format="%Y%m%d")
    s = series.copy()
    s.index = pd.to_datetime(s.index)
    start = pd.Timestamp(expected_start) if expected_start else s.index.min()
    end = s.index.max()
    window = cal[(cal >= start) & (cal <= end)]
    v = s.reindex(window)
    miss = v.isna().to_numpy()

    runs, i = [], 0
    while i < len(miss):
        if miss[i]:
            j = i
            while j < len(miss) and miss[j]:
                j += 1
            runs.append((i, j))
            i = j
        else:
            i += 1

    hard, interp = [], []
    for a, b in runs:
        days = window[a:b]
        if b - a > max_gap or a == 0 or b == len(miss):
            hard.append({"start": str(days[0].date()), "end": str(days[-1].date()), "n": int(b - a)})
        else:
            interp.extend(str(d.date()) for d in days)
    if hard:
        if raise_on_hard:
            detail = "; ".join(f'{g["start"]}~{g["end"]}({g["n"]}日)' for g in hard)
            raise ValueError(f"[{label}] 交易日历缺口超阈值或位于边界，拒绝静默丢弃: {detail}")
        return v.rename(series.name), {
            "label": label, "start": str(start.date()), "end": str(end.date()),
            "n_calendar": int(len(window)), "n_present": int(v.notna().sum()),
            "interpolated": [], "hard_gaps": hard,
        }

    filled = v.interpolate(method="linear", limit_area="inside")
    if interp:
        log(f"[{label}] 短缺口插值 {len(interp)} 日（已登记）: {interp[0]}~{interp[-1]}")
    report = {
        "label": label, "start": str(start.date()), "end": str(end.date()),
        "n_calendar": int(len(window)), "n_present": int(v.notna().sum()),
        "interpolated": interp, "hard_gaps": hard,
    }
    return filled.rename(series.name), report
