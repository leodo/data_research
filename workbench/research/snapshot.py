# -*- coding: utf-8 -*-
"""研究输入快照：内容寻址的 panel + benchmark + calendar（规范化 gzip CSV）。

设计见 docs/design/RESEARCH_SNAPSHOTS.md。纪律：

* 内容寻址：目录名 = sha256(规范化文本)，同一输入不重复写；
* 规范化文本：列名字典序、日期 ``YYYY-MM-DD``、float 用 ``repr``（最短往返）、
  NaN 写空串、行尾 ``\\n``、UTF-8 无 BOM；
* gzip 确定性：``mtime=0``、``filename=""``，同一文本 → 同一字节；
* 原子写入：同卷临时目录 + ``os.replace``，失败清理，不留半份；
* 加载即校验：manifest 缺字段/hash 不匹配/日历不一致一律拒绝，不静默降级；
* 快照只增不删；``gc`` 只清理由 audit 未引用、且未落在 keep-last 保护区的旧快照。

测试隔离：设置环境变量 ``WORKBENCH_SNAPSHOT_ROOT`` 可把默认根目录指到临时目录
（与 ``WORKBENCH_DATA`` 同思路）；显式传 ``root=`` 优先。零网络。
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import math
import os
import platform
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pandas as pd

from workbench import core
from workbench.paths import DATA
from workbench.research.experiment import git_sha
from workbench.research.panel import Panel
from workbench.research.registry import resolve

SCHEMA = 1
PANEL_FILE = "panel.csv.gz"
BENCHMARK_FILE = "benchmark.csv.gz"
CALENDAR_FILE = "calendar.txt"
MANIFEST_FILE = "manifest.json"
INDEX_FILE = "_index.json"
SOURCE = "Panel.load + align + benchmark"
MANIFEST_FIELDS = ("_schema", "sha256", "panel_sha1", "benchmark_sha1", "as_of",
                   "benchmark", "keys", "rows", "cols", "dtypes", "created_at",
                   "producer", "specs", "source")

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_SHA1 = re.compile(r"^[0-9a-f]{40}$")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.:\-]+$")


class SnapshotError(RuntimeError):
    """快照非法/损坏/校验失败。调用方必须中止，不得静默复用。"""


@dataclass(frozen=True)
class SnapshotRef:
    """内容寻址引用：目录名即 sha256。"""

    sha256: str
    path: Path
    as_of: str = ""

    def __str__(self) -> str:
        return self.sha256


@dataclass
class Snapshot:
    """校验通过后的快照：panel 已对齐，``meta['aligned']=True``。"""

    ref: SnapshotRef
    manifest: dict
    panel: Panel
    benchmark: pd.Series
    calendar: pd.DatetimeIndex


def default_root() -> Path:
    """默认 ``data/research/snapshots``；测试可用环境变量隔离。"""
    raw = os.environ.get("WORKBENCH_SNAPSHOT_ROOT", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return Path(DATA) / "research" / "snapshots"


def _root(root) -> Path:
    return Path(root).expanduser().resolve() if root is not None else default_root()


def _now_local() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def normalize_as_of(as_of) -> str:
    """把 as_of 规范成 ``YYYY-MM-DD``；非法值抛 SnapshotError。"""
    if as_of is None or not str(as_of).strip():
        raise SnapshotError("as_of 不能为空")
    try:
        ts = pd.Timestamp(as_of)
    except (TypeError, ValueError) as e:
        raise SnapshotError(f"as_of 非法：{as_of!r}：{e}") from None
    if pd.isna(ts):
        raise SnapshotError(f"as_of 非法：{as_of!r}")
    return ts.strftime("%Y-%m-%d")


def _as_of_ts(as_of_iso: str) -> pd.Timestamp:
    return pd.Timestamp(as_of_iso)


def validate_sha(sha) -> str:
    """只接受 64 位小写 hex；拒绝 ``..``/路径分隔符/其它一切形状。"""
    if not isinstance(sha, str):
        raise SnapshotError(f"非法快照 sha：{sha!r}")
    s = sha.strip()
    if ".." in s or "/" in s or "\\" in s:
        raise SnapshotError(f"非法快照 sha（禁止路径穿越）：{sha!r}")
    if not _HEX64.fullmatch(s):
        raise SnapshotError(f"非法快照 sha（需 64 位小写 hex）：{sha!r}")
    return s


def _sha_of(value) -> str:
    return validate_sha(value.sha256 if isinstance(value, SnapshotRef) else value)


def _dir(root: Path, sha: str) -> Path:
    s = validate_sha(sha)
    base = Path(root).expanduser().resolve()
    d = (base / s).resolve()
    if d.parent != base:
        raise SnapshotError(f"非法快照路径：{sha!r}")
    return d


def _value_text(value) -> str:
    try:
        v = float(value)
    except (TypeError, ValueError):
        raise SnapshotError(f"panel 含非数值：{value!r}") from None
    if math.isnan(v):
        return ""
    if math.isinf(v):
        raise SnapshotError("panel 含 inf；快照只接受有限值与 NaN")
    return repr(v)


def _sorted_by_date(obj, what: str):
    idx = pd.DatetimeIndex(pd.to_datetime(obj.index, errors="coerce"))
    if idx.isna().any():
        raise SnapshotError(f"{what} 含非法日期（NaT）")
    if idx.has_duplicates:
        raise SnapshotError(f"{what} 含重复日期")
    out = obj.copy()
    out.index = idx
    return out.sort_index()


def _columns(frame: pd.DataFrame, keys) -> list[str]:
    cols = sorted(str(c) for c in (keys if keys is not None else frame.columns))
    if not cols:
        raise SnapshotError("panel 至少一列")
    for c in cols:
        if not _SAFE_NAME.fullmatch(c):
            raise SnapshotError(f"非法列名：{c!r}（只允许字母数字 _ . : -）")
    if len(set(cols)) != len(cols):
        raise SnapshotError("keys 重复")
    missing = [c for c in cols if c not in frame.columns]
    if missing:
        raise SnapshotError(f"panel 缺列：{missing}")
    return cols


def canonical_panel(frame: pd.DataFrame, keys=None, as_of=None) -> str:
    """规范化 panel 文本：列字典序、ISO 日期、repr(float)、NaN 空串、行尾换行。"""
    if not isinstance(frame, pd.DataFrame):
        raise SnapshotError(f"panel 必须是 DataFrame，得到 {type(frame).__name__}")
    cols = _columns(frame, keys)
    if as_of is not None:
        frame = _sorted_by_date(frame, "panel")
        frame = frame.loc[frame.index <= _as_of_ts(normalize_as_of(as_of))]
    else:
        frame = _sorted_by_date(frame, "panel")
    if frame.empty:
        raise SnapshotError("panel 为空")
    try:
        table = frame.loc[:, cols].to_numpy(dtype=float)
    except (TypeError, ValueError) as e:
        raise SnapshotError(f"panel 含非数值列：{e}") from None
    lines = ["date," + ",".join(cols)]
    for ts, row in zip(frame.index, table):
        lines.append(ts.strftime("%Y-%m-%d") + "," + ",".join(_value_text(v) for v in row))
    return "\n".join(lines) + "\n"


def canonical_benchmark(benchmark: pd.Series, as_of=None) -> str:
    """规范化 benchmark 文本：``date,close``，repr(float)、NaN 空串。"""
    if isinstance(benchmark, pd.DataFrame):
        raise SnapshotError("benchmark 必须是 Series")
    series = benchmark if isinstance(benchmark, pd.Series) else pd.Series(benchmark)
    if series.empty:
        raise SnapshotError("benchmark 不能为空")
    series = _sorted_by_date(series, "benchmark")
    if as_of is not None:
        series = series.loc[series.index <= _as_of_ts(normalize_as_of(as_of))]
    if series.empty:
        raise SnapshotError("as_of 之后 benchmark 为空")
    try:
        values = series.to_numpy(dtype=float)
    except (TypeError, ValueError) as e:
        raise SnapshotError(f"benchmark 含非数值：{e}") from None
    lines = ["date,close"]
    for ts, v in zip(series.index, values):
        lines.append(ts.strftime("%Y-%m-%d") + "," + _value_text(v))
    return "\n".join(lines) + "\n"


def canonical_calendar(index) -> str:
    """规范化日历文本：每行一个 ISO 日期，行尾换行。"""
    cal = pd.DatetimeIndex(pd.to_datetime(index, errors="coerce"))
    if cal.isna().any():
        raise SnapshotError("calendar 含非法日期（NaT）")
    if cal.has_duplicates:
        raise SnapshotError("calendar 含重复日期")
    cal = cal.sort_values()
    if not len(cal):
        raise SnapshotError("calendar 不能为空")
    return "".join(ts.strftime("%Y-%m-%d") + "\n" for ts in cal)


def content_hash(panel_text: str, benchmark_text: str, calendar_text: str,
                 as_of: str) -> str:
    """sha256(panel + NUL + benchmark + NUL + calendar + NUL + as_of)。"""
    h = hashlib.sha256()
    h.update(panel_text.encode("utf-8"))
    h.update(b"\0")
    h.update(benchmark_text.encode("utf-8"))
    h.update(b"\0")
    h.update(calendar_text.encode("utf-8"))
    h.update(b"\0")
    h.update(as_of.encode("utf-8"))
    return h.hexdigest()


def _sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def _canonicalize(panel, benchmark, as_of, keys):
    """返回 (as_of_iso, texts, info)；capture/测试共用。"""
    as_of_iso = normalize_as_of(as_of)
    as_of_ts = _as_of_ts(as_of_iso)
    if isinstance(panel, Panel):
        frame = panel.frame
        panel_as_of = pd.Timestamp(panel.as_of).strftime("%Y-%m-%d")
        if panel_as_of != as_of_iso:
            raise SnapshotError(f"panel.as_of={panel_as_of} 与 as_of={as_of_iso} 不一致")
    else:
        frame = panel
    if not isinstance(frame, pd.DataFrame):
        raise SnapshotError(f"panel 必须是 Panel 或 DataFrame，得到 {type(frame).__name__}")
    frame = _sorted_by_date(frame, "panel")
    frame = frame.loc[frame.index <= as_of_ts]
    bench = benchmark if isinstance(benchmark, pd.Series) else pd.Series(benchmark)
    if bench.empty:
        raise SnapshotError("benchmark 不能为空")
    bench = _sorted_by_date(bench, "benchmark")
    bench = bench.loc[bench.index <= as_of_ts]
    if frame.empty or bench.empty:
        raise SnapshotError("as_of 截断后 panel/benchmark 为空")
    calendar = pd.DatetimeIndex(bench.index)
    if not pd.DatetimeIndex(frame.index).equals(calendar):
        raise SnapshotError("panel 与 benchmark 日历不一致：capture 必须在 Panel.align(基准日历) 之后调用")
    cols = _columns(frame, keys)
    try:
        frame = frame.loc[:, cols].astype(float)
    except (TypeError, ValueError) as e:
        raise SnapshotError(f"panel 含非数值列：{e}") from None
    panel_text = canonical_panel(frame, keys=cols)
    bench_text = canonical_benchmark(bench)
    cal_text = canonical_calendar(calendar)
    info = {
        "keys": cols,
        "rows": int(len(frame)),
        "cols": len(cols),
        "dtypes": {"date": "datetime64[ns]",
                   **{c: str(frame[c].dtype) for c in cols}},
    }
    return as_of_iso, {"panel": panel_text, "benchmark": bench_text,
                       "calendar": cal_text}, info


def _build_manifest(sha: str, as_of_iso: str, texts: dict, info: dict,
                    benchmark_name: str, specs) -> dict:
    return {
        "_schema": SCHEMA,
        "sha256": sha,
        "panel_sha1": _sha1_text(texts["panel"]),
        "benchmark_sha1": _sha1_text(texts["benchmark"]),
        "as_of": as_of_iso,
        "benchmark": str(benchmark_name or ""),
        "keys": list(info["keys"]),
        "rows": int(info["rows"]),
        "cols": int(info["cols"]),
        "dtypes": dict(info["dtypes"]),
        "created_at": _now_local(),
        "producer": {"git_sha": git_sha(), "python": platform.python_version()},
        "specs": [str(s) for s in (specs or ())],
        "source": SOURCE,
    }


def gzip_bytes(text: str) -> bytes:
    """确定性 gzip：mtime=0、filename=""，同一文本 → 同一字节。"""
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0, filename="") as gz:
        gz.write(text.encode("utf-8"))
    return buf.getvalue()


def _write_snapshot_dir(tmp: Path, texts: dict, manifest: dict) -> None:
    (tmp / PANEL_FILE).write_bytes(gzip_bytes(texts["panel"]))
    (tmp / BENCHMARK_FILE).write_bytes(gzip_bytes(texts["benchmark"]))
    (tmp / CALENDAR_FILE).write_bytes(texts["calendar"].encode("utf-8"))
    body = json.dumps(manifest, ensure_ascii=False, indent=1, allow_nan=False) + "\n"
    (tmp / MANIFEST_FILE).write_bytes(body.encode("utf-8"))


def capture(panel, benchmark, as_of, keys=None, benchmark_name: str = "",
            specs=(), *, root=None) -> SnapshotRef:
    """对齐后 panel + benchmark → 内容寻址快照；同 sha 去重并校验旧目录。"""
    root_p = _root(root)
    as_of_iso, texts, info = _canonicalize(panel, benchmark, as_of, keys)
    sha = content_hash(texts["panel"], texts["benchmark"], texts["calendar"], as_of_iso)
    dest = _dir(root_p, sha)
    root_p.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        verify(sha, root=root_p)
        return SnapshotRef(sha, dest, as_of_iso)
    manifest = _build_manifest(sha, as_of_iso, texts, info, benchmark_name, specs)
    tmp = root_p / f".tmp-{uuid.uuid4().hex}"
    try:
        tmp.mkdir(parents=False, exist_ok=False)
        _write_snapshot_dir(tmp, texts, manifest)
        try:
            os.replace(tmp, dest)
        except OSError:
            if not dest.exists():
                raise
            # 并发写同一 sha：以先到者为准，校验后复用，绝不覆盖
            verify(sha, root=root_p)
        return SnapshotRef(sha, dest, as_of_iso)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)


def _read_manifest(d: Path) -> dict:
    p = d / MANIFEST_FILE
    if not p.is_file():
        raise SnapshotError(f"快照损坏：缺少 {MANIFEST_FILE}（{d}）")
    try:
        obj = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SnapshotError(f"快照 manifest 不可读：{p}：{type(e).__name__}: {e}") from None
    if not isinstance(obj, dict):
        raise SnapshotError(f"快照 manifest 不是对象：{p}")
    return obj


def _read_texts(d: Path) -> dict:
    texts = {}
    for name in (PANEL_FILE, BENCHMARK_FILE, CALENDAR_FILE):
        p = d / name
        if not p.is_file():
            raise SnapshotError(f"快照损坏：缺少 {name}（{d}）")
        try:
            raw = p.read_bytes()
            if name in (PANEL_FILE, BENCHMARK_FILE):
                texts[name] = gzip.decompress(raw).decode("utf-8")
            else:
                texts[name] = raw.decode("utf-8")
        except (OSError, EOFError, UnicodeDecodeError) as e:
            raise SnapshotError(f"快照文件不可读：{name}：{type(e).__name__}: {e}") from None
    return texts


def _validate_manifest(manifest: dict, sha: str) -> None:
    for key in MANIFEST_FIELDS:
        if key not in manifest:
            raise SnapshotError(f"快照 manifest 缺字段：{key}")
    if manifest["_schema"] != SCHEMA:
        raise SnapshotError(f"不支持的快照 schema：{manifest['_schema']!r}")
    if manifest["sha256"] != sha:
        raise SnapshotError(
            f"manifest.sha256 与目录名不一致：{manifest['sha256']} vs {sha}")
    if normalize_as_of(manifest["as_of"]) != manifest["as_of"]:
        raise SnapshotError(f"manifest.as_of 非规范 ISO 日期：{manifest['as_of']!r}")
    keys = manifest["keys"]
    if not isinstance(keys, list) or not keys:
        raise SnapshotError("manifest.keys 必须是非空数组")
    for k in keys:
        if not isinstance(k, str) or not _SAFE_NAME.fullmatch(k):
            raise SnapshotError(f"manifest.keys 含非法 key：{k!r}")
    if keys != sorted(keys):
        raise SnapshotError("manifest.keys 未按字典序")
    if not isinstance(manifest["rows"], int) or manifest["rows"] <= 0:
        raise SnapshotError(f"manifest.rows 非法：{manifest['rows']!r}")
    if manifest["cols"] != len(keys):
        raise SnapshotError(f"manifest.cols={manifest['cols']} 与 keys 数不一致")
    for field in ("panel_sha1", "benchmark_sha1"):
        if not isinstance(manifest[field], str) or not _SHA1.fullmatch(manifest[field]):
            raise SnapshotError(f"manifest.{field} 不是 40 位 sha1")
    if not isinstance(manifest["dtypes"], dict) or "date" not in manifest["dtypes"]:
        raise SnapshotError("manifest.dtypes 非法")
    if not isinstance(manifest["producer"], dict):
        raise SnapshotError("manifest.producer 非法")
    if not isinstance(manifest["specs"], list):
        raise SnapshotError("manifest.specs 非法")
    if not isinstance(manifest["source"], str):
        raise SnapshotError("manifest.source 非法")


def _text_value(text: str, where: str) -> float:
    if text == "":
        return float("nan")
    try:
        value = float(text)
    except ValueError:
        raise SnapshotError(f"快照数值非法：{where}：{text!r}") from None
    if math.isinf(value):
        raise SnapshotError(f"快照数值非法（inf）：{where}")
    return value


def _parse(manifest: dict, texts: dict):
    """把规范化文本解析回 (frame, benchmark, calendar)；任何不一致都拒绝。"""
    as_of_ts = _as_of_ts(manifest["as_of"])
    keys = list(manifest["keys"])
    rows = int(manifest["rows"])

    panel_lines = texts[PANEL_FILE].splitlines()
    if len(panel_lines) != rows + 1:
        raise SnapshotError(
            f"panel 行数不一致：manifest={rows}，实际={len(panel_lines) - 1}")
    if panel_lines[0].split(",") != ["date", *keys]:
        raise SnapshotError("panel 表头与 manifest.keys 不一致")
    dates, values = [], []
    for i, line in enumerate(panel_lines[1:], start=1):
        parts = line.split(",")
        if len(parts) != 1 + len(keys):
            raise SnapshotError(f"panel 第 {i} 行列数不一致")
        dates.append(parts[0])
        values.append([_text_value(v, f"panel:{i}") for v in parts[1:]])
    index = pd.DatetimeIndex(pd.to_datetime(dates, format="%Y-%m-%d", errors="coerce"))
    if index.isna().any():
        raise SnapshotError("panel 含非法日期")
    if index.has_duplicates or not index.is_monotonic_increasing:
        raise SnapshotError("panel 日期必须严格递增")
    if len(index) and index[-1] > as_of_ts:
        raise SnapshotError(f"panel 含 as_of={manifest['as_of']} 之后的行")
    frame = pd.DataFrame(values, index=index, columns=keys)
    frame.index.name = "date"

    bench_lines = texts[BENCHMARK_FILE].splitlines()
    if len(bench_lines) != rows + 1:
        raise SnapshotError(
            f"benchmark 行数不一致：manifest={rows}，实际={len(bench_lines) - 1}")
    if bench_lines[0] != "date,close":
        raise SnapshotError("benchmark 表头必须是 date,close")
    bdates, bvalues = [], []
    for i, line in enumerate(bench_lines[1:], start=1):
        parts = line.split(",")
        if len(parts) != 2:
            raise SnapshotError(f"benchmark 第 {i} 行列数不一致")
        bdates.append(parts[0])
        bvalues.append(_text_value(parts[1], f"benchmark:{i}"))
    bench_index = pd.DatetimeIndex(pd.to_datetime(bdates, format="%Y-%m-%d", errors="coerce"))
    if bench_index.isna().any():
        raise SnapshotError("benchmark 含非法日期")
    benchmark = pd.Series(bvalues, index=bench_index, name=manifest["benchmark"] or "close")

    cal_lines = texts[CALENDAR_FILE].splitlines()
    if len(cal_lines) != rows:
        raise SnapshotError(f"calendar 行数不一致：manifest={rows}，实际={len(cal_lines)}")
    calendar = pd.DatetimeIndex(pd.to_datetime(cal_lines, format="%Y-%m-%d", errors="coerce"))
    if calendar.isna().any():
        raise SnapshotError("calendar 含非法日期")
    if not frame.index.equals(calendar):
        raise SnapshotError("calendar 与 panel 日期不一致")
    if not benchmark.index.equals(calendar):
        raise SnapshotError("calendar 与 benchmark 日期不一致")
    if len(calendar) and calendar[-1] > as_of_ts:
        raise SnapshotError(f"calendar 含 as_of={manifest['as_of']} 之后的日期")
    return frame, benchmark, calendar


def _verify(sha: str, root_p: Path):
    d = _dir(root_p, sha)
    if not d.is_dir():
        raise SnapshotError(f"快照不存在：{d}")
    manifest = _read_manifest(d)
    _validate_manifest(manifest, sha)
    texts = _read_texts(d)
    actual = content_hash(texts[PANEL_FILE], texts[BENCHMARK_FILE],
                          texts[CALENDAR_FILE], manifest["as_of"])
    if actual != sha:
        raise SnapshotError(
            f"快照 hash 不一致：目录名={sha}，manifest/实际内容={actual}"
            f"（manifest.sha256={manifest['sha256']}）")
    if manifest["panel_sha1"] != _sha1_text(texts[PANEL_FILE]):
        raise SnapshotError("panel_sha1 与 panel.csv.gz 实际内容不一致")
    if manifest["benchmark_sha1"] != _sha1_text(texts[BENCHMARK_FILE]):
        raise SnapshotError("benchmark_sha1 与 benchmark.csv.gz 实际内容不一致")
    _parse(manifest, texts)
    return manifest, texts


def verify(sha, *, root=None) -> dict:
    """校验快照并返回 manifest；任何不一致抛 SnapshotError。"""
    manifest, _texts = _verify(_sha_of(sha), _root(root))
    return manifest


def verify_dir(path) -> dict:
    """按目录路径校验（目录名即 sha256）。"""
    d = Path(path)
    if not d.is_dir():
        raise SnapshotError(f"快照目录不存在：{d}")
    return verify(d.name, root=d.parent)


def load(sha, *, root=None) -> Snapshot:
    """校验并加载快照；返回的 Panel 已对齐（meta['aligned']=True），可直接重跑。"""
    root_p = _root(root)
    sha_v = _sha_of(sha)
    manifest, texts = _verify(sha_v, root_p)
    frame, benchmark, calendar = _parse(manifest, texts)
    specs, unresolved = [], []
    for key in manifest["keys"]:
        try:
            specs.append(resolve(key))
        except KeyError:
            unresolved.append(key)
    panel = Panel(frame=frame, as_of=_as_of_ts(manifest["as_of"]),
                  specs=tuple(specs), missing=(),
                  meta={"aligned": True, "snapshot": sha_v, "n_keys": len(specs),
                        "unresolved_keys": unresolved})
    ref = SnapshotRef(sha_v, _dir(root_p, sha_v), manifest["as_of"])
    return Snapshot(ref=ref, manifest=manifest, panel=panel,
                    benchmark=benchmark, calendar=calendar)


# ---------------------------------------------------------------- 索引与清理
def _list_shas(root_p: Path) -> list[str]:
    if not root_p.is_dir():
        return []
    return sorted(p.name for p in root_p.iterdir()
                  if p.is_dir() and _HEX64.fullmatch(p.name))


def list_snapshots(*, root=None) -> list[dict]:
    """列出快照摘要（损坏目录标 error，不参与校验）。"""
    root_p = _root(root)
    out = []
    for sha in _list_shas(root_p):
        item = {"sha256": sha, "path": str(_dir(root_p, sha))}
        try:
            manifest = _read_manifest(_dir(root_p, sha))
        except SnapshotError as e:
            item["error"] = str(e)
            out.append(item)
            continue
        item.update({k: manifest.get(k) for k in
                     ("as_of", "benchmark", "rows", "cols", "created_at", "specs")})
        out.append(item)
    return out


def _extract_ref_sha(obj) -> str:
    candidates = []
    if isinstance(obj, dict):
        meta = obj.get("meta")
        if isinstance(meta, dict):
            snap = meta.get("snapshot")
            if isinstance(snap, dict):
                candidates.append(snap.get("sha256"))
            candidates.append(meta.get("snapshot_sha256"))
        candidates.append(obj.get("snapshot_sha256"))
    for value in candidates:
        if isinstance(value, str) and _HEX64.fullmatch(value):
            return value
    return ""


def _iter_json_files(dirs) -> list[Path]:
    files: list[Path] = []
    for item in dirs:
        p = Path(item)
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            files.extend(sorted(p.rglob("*.json")))
    return files


def referenced_shas(audit_dirs=None, *, data_root=None) -> set[str]:
    """扫描 audit / run manifest 里引用的快照 sha；只用于 gc，不参与快照校验。"""
    if audit_dirs is None:
        base = Path(data_root or DATA)
        targets: list[Path] = [base / "research" / "audits",
                               base / "research" / "runs"]
        targets.extend(sorted(base.glob("*_audit.json")))
    else:
        targets = [Path(p) for p in audit_dirs]
    refs: set[str] = set()
    for path in _iter_json_files(targets):
        try:
            obj = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise SnapshotError(
                f"gc 无法读取 audit 引用：{path}：{type(e).__name__}: {e}") from None
        sha = _extract_ref_sha(obj)
        if sha:
            refs.add(sha)
    return refs


def rebuild_index(*, root=None) -> dict:
    """重建可选索引 ``_index.json``（不参与校验，可随时重建）。"""
    root_p = _root(root)
    items = []
    for sha in _list_shas(root_p):
        try:
            manifest = _read_manifest(_dir(root_p, sha))
        except SnapshotError as e:
            items.append({"sha256": sha, "error": str(e)})
            continue
        items.append({k: manifest.get(k) for k in
                      ("sha256", "as_of", "benchmark", "rows", "cols",
                       "created_at", "specs")})
    obj = {"_schema": SCHEMA, "generated_at": _now_local(), "snapshots": items}
    core.atomic_write_text(root_p / INDEX_FILE,
                           json.dumps(obj, ensure_ascii=False, indent=1, allow_nan=False) + "\n")
    return obj


def gc(*, root=None, refs=None, audit_dirs=None, keep_last: int | None = None,
       apply: bool = False) -> dict:
    """清理无 audit 引用且不在 keep-last 保护区的快照。

    ``refs`` 显式给出引用集合时优先；否则扫描 ``audit_dirs``（默认 data 下
    research/audits、research/runs 与顶层 *_audit.json）。默认 dry-run，``apply``
    才真正删除；损坏目录不自动删（留给人工处理）。
    """
    root_p = _root(root)
    shas = _list_shas(root_p)
    manifests: dict[str, dict] = {}
    corrupt: list[str] = []
    for sha in shas:
        try:
            manifests[sha] = _read_manifest(_dir(root_p, sha))
        except SnapshotError:
            manifests[sha] = {}
            corrupt.append(sha)
    referenced = set(refs) if refs is not None else referenced_shas(audit_dirs=audit_dirs)
    unreferenced = [s for s in shas if s not in referenced and manifests[s]]

    def _age(sha: str):
        return (str(manifests[sha].get("created_at") or ""),
                _dir(root_p, sha).stat().st_mtime_ns)

    ordered = sorted(unreferenced, key=_age, reverse=True)
    keep = set(ordered[:keep_last]) if keep_last and keep_last > 0 else set()
    delete = [sha for sha in ordered if sha not in keep]
    deleted: list[str] = []
    if apply:
        for sha in delete:
            shutil.rmtree(_dir(root_p, sha))
            deleted.append(sha)
        if deleted:
            rebuild_index(root=root_p)
    return {"root": str(root_p), "total": len(shas), "corrupt": sorted(corrupt),
            "referenced": sorted(referenced), "keep_recent": sorted(keep),
            "delete": delete, "deleted": deleted, "applied": bool(apply)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="研究输入快照（内容寻址）")
    ap.add_argument("--root", default="", help="快照根目录（默认 data/research/snapshots）")
    ap.add_argument("--list", action="store_true", help="列出快照摘要")
    ap.add_argument("--verify", default="", metavar="SHA256", help="校验一个快照")
    ap.add_argument("--index", action="store_true", help="重建 _index.json")
    ap.add_argument("--gc", action="store_true", help="清理无引用的旧快照")
    ap.add_argument("--keep-last", type=int, default=200, help="gc 至少保留最新 N 个")
    ap.add_argument("--apply", action="store_true", help="gc 真正删除（默认 dry-run）")
    args = ap.parse_args(argv)
    root = args.root or None
    if args.verify:
        manifest = verify(args.verify, root=root)
        print(json.dumps(manifest, ensure_ascii=False, indent=1))
        return 0
    if args.gc:
        out = gc(root=root, keep_last=args.keep_last, apply=args.apply)
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0
    if args.index:
        out = rebuild_index(root=root)
        print(f"index snapshots={len(out['snapshots'])} root={_root(root)}")
        return 0
    for item in list_snapshots(root=root):
        print(f"{item['sha256'][:12]}  as_of={item.get('as_of', '?')}  "
              f"rows={item.get('rows', '?')}  cols={item.get('cols', '?')}  "
              f"specs={item.get('specs', [])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
