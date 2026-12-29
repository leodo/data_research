# -*- coding: utf-8 -*-
"""stock_daily 的 DuckDB 读侧加速层（派生产物，非源头）

定位：
- 源头仍是 ``data/stock_daily/<code>.csv``（date,close,amount,volume 四列），
  保持 ``workbench.stockcache`` 的原子写 / 只增不减 / 盖章纪律不变。
- 本模块把全部逐股 CSV 物化为 ``data/stock_daily.duckdb``，供全市场扫描类
  构建（breadth / crowding / arms / rsi_breadth / sector_crowding）一次 SQL
  读取，避免逐个打开 5,587 个文件（实测逐文件读约 12s，物化后毫秒级）。
- 体积实测：CSV 332.9 MB → .duckdb 111.3 MB（约 1/3）；与 gzip CSV 相近，
  优势在查询速度与单文件管理，不只是压缩。

刷新策略：
- ``_files(code, mtime, size, n_rows)`` 记录每个 CSV 的指纹；
  ``refresh()`` 只重插指纹变化或新增的文件，删除已消失的 code。
- 写入用单个事务；``refresh()`` 与读操作假定构建顺序执行（start_site
  调度器串行），不做并发写锁。
- ``read_code`` 返回格式与 ``stockcache.read`` 对齐：列 date,close,amount,
  volume，date 为 ``YYYY-MM-DD`` 字符串、按日期升序。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from workbench.core import DATA
from workbench.stockcache import COLUMNS

try:
    import duckdb
except ImportError:  # pragma: no cover - 依赖缺失时给出明确提示
    duckdb = None  # type: ignore[assignment]

DB_NAME = "stock_daily.duckdb"


def _require_duckdb() -> None:
    if duckdb is None:
        raise ImportError(
            "duckdb 未安装：python -m pip install duckdb==1.5.2 "
            "（见 requirements.txt）")


def db_path(data_dir=None) -> Path:
    return Path(data_dir or DATA) / DB_NAME


def _csv_files(data_dir: Path) -> dict[str, Path]:
    d = data_dir / "stock_daily"
    if not d.is_dir():
        return {}
    return {p.stem: p for p in sorted(d.glob("*.csv")) if p.is_file()}


def _fingerprint(p: Path) -> tuple[float, int]:
    st = p.stat()
    return st.st_mtime, st.st_size


def _ensure_tables(con) -> None:
    con.execute(
        "CREATE TABLE IF NOT EXISTS stock_daily ("
        "code VARCHAR, date DATE, close DOUBLE, amount DOUBLE, volume DOUBLE)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS _files ("
        "code VARCHAR PRIMARY KEY, mtime DOUBLE, size BIGINT, n_rows BIGINT)")


def _load_csv(p: Path) -> pd.DataFrame:
    """读单个逐股 CSV，补齐四列、去重、按日期排序（与 stockcache._norm 同口径）。"""
    df = pd.read_csv(p)
    for c in COLUMNS:
        if c not in df.columns:
            df[c] = pd.NA
    df = df[list(COLUMNS)].copy()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    df = (df.dropna(subset=["date"])
          .drop_duplicates("date", keep="last")
          .sort_values("date"))
    for c in ("close", "amount", "volume"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    return df.reset_index(drop=True)


def refresh(data_dir=None, *, force: bool = False) -> dict:
    """把 stock_daily/*.csv 增量物化进 .duckdb。返回统计 dict。"""
    _require_duckdb()
    data_dir = Path(data_dir or DATA)
    path = db_path(data_dir)
    files = _csv_files(data_dir)
    con = duckdb.connect(str(path))
    try:
        _ensure_tables(con)
        stored: dict[str, tuple[float, int]] = {}
        if not force:
            for code, mtime, size in con.execute(
                    "SELECT code, mtime, size FROM _files").fetchall():
                stored[code] = (mtime, size)
        updated: list[str] = []
        for code, p in files.items():
            fp = _fingerprint(p)
            if not force and stored.get(code) == fp:
                continue
            df = _load_csv(p)
            con.execute("DELETE FROM stock_daily WHERE code = ?", [code])
            if len(df):
                con.register("_one", df[["date", "close", "amount", "volume"]]
                             .rename(columns={"date": "date"}))
                con.execute(
                    "INSERT INTO stock_daily SELECT ?, date, close, amount, volume "
                    "FROM _one", [code])
                con.unregister("_one")
            con.execute(
                "INSERT OR REPLACE INTO _files VALUES (?, ?, ?, ?)",
                [code, fp[0], fp[1], len(df)])
            updated.append(code)
        for code in set(stored) - set(files):
            con.execute("DELETE FROM stock_daily WHERE code = ?", [code])
            con.execute("DELETE FROM _files WHERE code = ?", [code])
        con.execute("CHECKPOINT")
        n_rows = con.execute("SELECT count(*) FROM stock_daily").fetchone()[0]
        n_codes = con.execute("SELECT count(*) FROM _files").fetchone()[0]
        return {"path": str(path), "n_codes": int(n_codes),
                "n_rows": int(n_rows), "updated": sorted(updated),
                "n_files": len(files)}
    finally:
        con.close()


def is_fresh(data_dir=None) -> bool:
    """是否已物化且每个 CSV 指纹与 _files 一致。"""
    _require_duckdb()
    data_dir = Path(data_dir or DATA)
    path = db_path(data_dir)
    if not path.exists():
        return False
    try:
        con = duckdb.connect(str(path), read_only=True)
    except Exception:
        return False
    try:
        if not con.execute(
                "SELECT count(*) FROM duckdb_tables() "
                "WHERE table_name IN ('stock_daily', '_files')").fetchone()[0] == 2:
            return False
        stored = {code: (mtime, size) for code, mtime, size in
                  con.execute("SELECT code, mtime, size FROM _files").fetchall()}
    except Exception:
        return False
    finally:
        con.close()
    files = _csv_files(data_dir)
    if set(files) != set(stored):
        return False
    return all(_fingerprint(p) == stored[code] for code, p in files.items())


def _connect(data_dir: Path, *, auto_refresh: bool):
    if auto_refresh and not is_fresh(data_dir):
        refresh(data_dir)
    return duckdb.connect(str(db_path(data_dir)), read_only=True)


def read_code(code: str, data_dir=None, *, auto_refresh: bool = True) -> pd.DataFrame:
    """读单只股票，与 stockcache.read 输出对齐（date 为 YYYY-MM-DD 字符串）。"""
    _require_duckdb()
    data_dir = Path(data_dir or DATA)
    empty = pd.DataFrame(columns=list(COLUMNS))
    if not db_path(data_dir).exists() and not auto_refresh:
        return empty
    con = _connect(data_dir, auto_refresh=auto_refresh)
    try:
        df = con.execute(
            "SELECT date, close, amount, volume FROM stock_daily "
            "WHERE code = ? ORDER BY date", [code]).fetchdf()
    finally:
        con.close()
    if not len(df):
        return empty
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    return df[list(COLUMNS)].reset_index(drop=True)


def load_all(data_dir=None) -> dict[str, pd.DataFrame] | None:
    """一次性加载全部逐股数据，返回 {code: DataFrame}；不可用时返回 None。

    未就绪先增量 refresh（只重插指纹变化的文件）；仅 stock_daily 源可用。
    输出与 stockcache.read 对齐：date 为 YYYY-MM-DD 字符串、升序、四列。
    调用方拿 None 时回退逐文件 stockcache.read。
    """
    try:
        from workbench.stockcache import source
        if source() != "stock_daily":
            return None
        _require_duckdb()
        data_dir = Path(data_dir or DATA)
        if not is_fresh(data_dir):
            refresh(data_dir)
        if not is_fresh(data_dir):
            return None
        raw = scan("SELECT code, date, close, amount, volume FROM stock_daily "
                   "ORDER BY code, date", data_dir=data_dir, auto_refresh=False)
    except Exception:
        return None
    raw["date"] = pd.to_datetime(raw["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    out: dict[str, pd.DataFrame] = {}
    for code, grp in raw.groupby("code", sort=True):
        d = (grp.dropna(subset=["date"])
                .drop_duplicates("date", keep="last")
                .sort_values("date"))
        out[code] = d[list(COLUMNS)].reset_index(drop=True)
    return out


def scan(sql: str, params: list[Any] | None = None, data_dir=None, *,
         auto_refresh: bool = True) -> pd.DataFrame:
    """执行只读 SQL（可查 stock_daily 表），返回 DataFrame。"""
    _require_duckdb()
    data_dir = Path(data_dir or DATA)
    if not db_path(data_dir).exists() and not auto_refresh:
        raise FileNotFoundError(f"未物化：{db_path(data_dir)}，先调 refresh()")
    con = _connect(data_dir, auto_refresh=auto_refresh)
    try:
        return con.execute(sql, params or []).fetchdf()
    finally:
        con.close()


def codes(data_dir=None) -> list[str]:
    _require_duckdb()
    data_dir = Path(data_dir or DATA)
    if not db_path(data_dir).exists():
        return []
    con = duckdb.connect(str(db_path(data_dir)), read_only=True)
    try:
        return [r[0] for r in con.execute(
            "SELECT code FROM _files ORDER BY code").fetchall()]
    finally:
        con.close()


def stats(data_dir=None) -> dict:
    _require_duckdb()
    data_dir = Path(data_dir or DATA)
    path = db_path(data_dir)
    if not path.exists():
        return {"exists": False, "path": str(path)}
    con = duckdb.connect(str(path), read_only=True)
    try:
        n_rows = con.execute("SELECT count(*) FROM stock_daily").fetchone()[0]
        n_codes = con.execute("SELECT count(*) FROM _files").fetchone()[0]
        dmin, dmax = con.execute(
            "SELECT min(date), max(date) FROM stock_daily").fetchone()
    finally:
        con.close()
    return {"exists": True, "path": str(path),
            "size_mb": round(path.stat().st_size / 1048576, 1),
            "n_codes": int(n_codes), "n_rows": int(n_rows),
            "date_min": str(dmin) if dmin else None,
            "date_max": str(dmax) if dmax else None,
            "fresh": is_fresh(data_dir)}
