#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""离线数据包：按模块导出 / 检查 / 导入 ``data/`` 快照（W7，见 docs/design/MODULE_ROLLOUT.md）。

用法
----
::

    python tools/data_bundle.py export --modules core,sector --out data_bundle.tar.gz
    python tools/data_bundle.py inspect data_bundle.tar.gz
    python tools/data_bundle.py import data_bundle.tar.gz --verify
    python tools/data_bundle.py import data_bundle.tar.gz --force

包结构（tar.gz）::

    data_bundle/
    ├─ bundle.json          # schema/modules/created_at/git_sha/files[{path,size,sha256}]
    ├─ data/...             # 模块声明 asset + 页面产物，按 data/ 相对路径
    └─ MANIFEST.sha256      # bundle.json 与全部 data 文件的 sha256

规则
----
- 导出只读：只打包 ``pages.MODULES`` 声明的共享 asset 与页面产物；
- 跳过 ``_quarantine``/``*_bad``/``.tmp``/``_runs`` 与 ``*.log`` 运行日志；
- 导入先 ``inspect``：校验 tar 路径安全（拒绝绝对路径/``..``/链接）与全部 sha256，
  再落盘；冲突默认**不覆盖**，``--force`` 才覆盖；
- ``--verify`` 导入后跑 ``python -m workbench.verify --no-network``（不联网）；
- 零网络、零第三方依赖；只写 ``--data-root`` 下的文件（默认仓库 ``data/``）。
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from workbench.pages import BY_KEY as PAGES_BY_KEY  # noqa: E402
from workbench.pages import MODULE_IDS, MODULES_BY_ID  # noqa: E402
from workbench.paths import DATA  # noqa: E402
from workbench.pipeline.build_module_catalog import ASSETS  # noqa: E402
from workbench.products import BY_KEY as PRODUCTS_BY_KEY  # noqa: E402

SCHEMA = "data_bundle/1"
BUNDLE_DIR = "data_bundle"
BUNDLE_JSON = f"{BUNDLE_DIR}/bundle.json"
MANIFEST = f"{BUNDLE_DIR}/MANIFEST.sha256"
DATA_PREFIX = f"{BUNDLE_DIR}/data/"
# 不允许进包的一级/任意级目录与文件后缀（运行态/隔离区/日志）。
EXCLUDE_DIRS = {"_quarantine", "_runs", "_legacy_archive", "__pycache__", ".git"}
EXCLUDE_SUFFIXES = (".log", ".tmp", ".part")


class BundleError(RuntimeError):
    """数据包不合法 / 导入失败；CLI 捕获后返回非 0。"""


# ---------------------------------------------------------------- 通用工具
def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _hash_file(path: Path) -> tuple[int, str]:
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            size += len(chunk)
            h.update(chunk)
    return size, h.hexdigest()


def _brief(value, limit: int = 300) -> str:
    text = str(value)
    return text if len(text) <= limit else text[:limit] + "…"


def _excluded_part(part: str) -> bool:
    low = part.lower()
    if low in EXCLUDE_DIRS or low.startswith(".tmp"):
        return True
    return low.endswith("_bad") or low.startswith("_bad")


def is_excluded(rel: PurePosixPath) -> bool:
    """data/ 相对路径是否要跳过（隔离区/坏缓存/临时/日志）。"""
    if any(_excluded_part(p) for p in rel.parts):
        return True
    name = rel.name.lower()
    if name.endswith(EXCLUDE_SUFFIXES) or ".log." in name:
        return True
    return False


def _safe_member_name(name: str) -> PurePosixPath:
    """校验 tar 成员名：必须在 data_bundle/ 下、无绝对路径/盘符/``..``/反斜杠。"""
    if not name:
        raise BundleError("包内存在空文件名")
    if "\\" in name:
        raise BundleError(f"包内路径含反斜杠（拒绝）：{name!r}")
    if ":" in name:
        raise BundleError(f"包内路径含盘符/协议（拒绝）：{name!r}")
    pure = PurePosixPath(name)
    if pure.is_absolute():
        raise BundleError(f"包内绝对路径（拒绝）：{name!r}")
    if any(part in ("..", "") for part in pure.parts):
        raise BundleError(f"包内路径穿越（拒绝）：{name!r}")
    if not pure.parts or pure.parts[0] != BUNDLE_DIR:
        raise BundleError(f"包内路径不在 {BUNDLE_DIR}/ 下（拒绝）：{name!r}")
    return pure


def _package_rel(name: str) -> str:
    """data_bundle/ 前缀 → 包内相对路径（如 data/a.csv）。"""
    return _safe_member_name(name).as_posix()[len(BUNDLE_DIR) + 1:]


def _parse_modules(raw: str) -> list[str]:
    ids = [part.strip() for part in str(raw or "").split(",") if part.strip()]
    if not ids:
        raise BundleError("--modules 不能为空（例：core,sector）")
    unknown = [mid for mid in ids if mid not in MODULE_IDS]
    if unknown:
        raise BundleError(f"未知模块 {unknown}；可选：{sorted(MODULE_IDS)}")
    # 去重但保持用户顺序
    return list(dict.fromkeys(ids))


def _data_root(value: str | None, *, must_exist: bool = True) -> Path:
    root = Path(value) if value else Path(DATA)
    if root.exists() and not root.is_dir():
        raise BundleError(f"data 根目录不是目录：{root}")
    if must_exist and not root.is_dir():
        raise BundleError(f"data 根目录不存在：{root}")
    return root


# ---------------------------------------------------------------- 模块 → 文件
def _walk_tree(root: Path, data_root: Path) -> list[str]:
    """递归收集 root 下文件（应用排除规则、跳过符号链接）。"""
    out: list[str] = []
    if not root.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not _excluded_part(d)]
        for filename in filenames:
            path = Path(dirpath) / filename
            if path.is_symlink() or not path.is_file():
                continue
            rel = path.relative_to(data_root).as_posix()
            if not is_excluded(PurePosixPath(rel)):
                out.append(rel)
    return sorted(out)


def _asset_paths(key: str, data_root: Path) -> list[str]:
    """一个共享 asset → data/ 相对路径列表（不存在返回空）。"""
    meta = ASSETS[key]
    rel = meta["path"]
    path = data_root / rel
    kind = meta["kind"]
    if kind == "file":
        return [rel] if path.is_file() and not path.is_symlink() else []
    if kind == "glob":
        return sorted(p.relative_to(data_root).as_posix()
                      for p in data_root.glob(rel)
                      if p.is_file() and not p.is_symlink()
                      and not is_excluded(PurePosixPath(p.relative_to(data_root).as_posix())))
    if kind == "dir":
        if not path.is_dir():
            return []
        return sorted(p.relative_to(data_root).as_posix()
                      for p in path.glob("*.csv")
                      if p.is_file() and not p.is_symlink()
                      and not is_excluded(PurePosixPath(p.relative_to(data_root).as_posix())))
    return _walk_tree(path, data_root)


def _product_paths(page_key: str, data_root: Path) -> list[str]:
    """页面主产物（json）与同名 .js 伴侣；只收存在的文件。"""
    out: list[str] = []
    for product_key in PAGES_BY_KEY[page_key].products:
        filename = PRODUCTS_BY_KEY[product_key].file
        candidates = [filename]
        if filename.endswith(".json"):
            candidates.append(filename[:-5] + ".js")
        for rel in candidates:
            path = data_root / rel
            if path.is_file() and not path.is_symlink():
                out.append(rel)
    return out


def module_paths(module_id: str, data_root: Path) -> list[str]:
    """模块 → 应打包的 data/ 相对路径（asset + 页面产物，去重排序）。"""
    spec = MODULES_BY_ID[module_id]
    rels: list[str] = []
    for asset_key in spec.assets:
        rels.extend(_asset_paths(asset_key, data_root))
    for page_key in spec.pages:
        rels.extend(_product_paths(page_key, data_root))
    return sorted(dict.fromkeys(rels))


# ---------------------------------------------------------------- 导出
def _tarinfo(name: str, size: int) -> tarfile.TarInfo:
    info = tarfile.TarInfo(name)
    info.size = int(size)
    info.mtime = 0
    info.mode = 0o644
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def _add_bytes(tf: tarfile.TarFile, name: str, data: bytes) -> None:
    tf.addfile(_tarinfo(name, len(data)), io.BytesIO(data))


def _add_file(tf: tarfile.TarFile, name: str, path: Path) -> None:
    with open(path, "rb") as f:
        tf.addfile(_tarinfo(name, path.stat().st_size), f)


def _git_sha() -> str:
    try:
        proc = subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT),
                              capture_output=True, text=True, timeout=10)
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def export_bundle(modules, out, data_root=None) -> dict:
    """导出模块数据包；返回摘要（同时写入 bundle.json）。"""
    ids = _parse_modules(",".join(modules) if not isinstance(modules, str) else modules)
    root = _data_root(str(data_root) if data_root is not None else None)
    out_path = Path(out)
    if not out_path.name:
        raise BundleError("--out 必须是文件路径")

    rels: list[str] = []
    for module_id in ids:
        rels.extend(module_paths(module_id, root))
    rels = sorted(dict.fromkeys(rels))
    if not rels:
        raise BundleError(f"模块 {ids} 在本机 data/ 下没有任何可打包文件（data-root={root}）")

    files = []
    total_bytes = 0
    for rel in rels:
        path = root / rel
        size, digest = _hash_file(path)
        files.append({"path": f"data/{rel}", "size": size, "sha256": digest})
        total_bytes += size
    bundle = {
        "schema": SCHEMA,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "git_sha": _git_sha(),
        "modules": list(ids),
        "n_files": len(files),
        "total_bytes": total_bytes,
        "files": files,
    }
    bundle_bytes = json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8")
    manifest_lines = [f"{_sha256_bytes(bundle_bytes)}  bundle.json"]
    manifest_lines += [f"{f['sha256']}  {f['path']}" for f in files]
    manifest_bytes = ("\n".join(manifest_lines) + "\n").encode("utf-8")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".data_bundle_", suffix=".tmp",
                                    dir=str(out_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        with tarfile.open(tmp_path, "w:gz") as tf:
            _add_bytes(tf, BUNDLE_JSON, bundle_bytes)
            for rel in rels:
                _add_file(tf, f"{DATA_PREFIX}{rel}", root / rel)
            _add_bytes(tf, MANIFEST, manifest_bytes)
        os.replace(tmp_path, out_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return {
        "out": str(out_path), "modules": list(ids), "n_files": len(files),
        "total_bytes": total_bytes, "bundle": bundle,
    }


# ---------------------------------------------------------------- 检查
def _read_member(tf: tarfile.TarFile, member: tarfile.TarInfo) -> bytes:
    stream = tf.extractfile(member)
    if stream is None:
        raise BundleError(f"无法读取包内文件：{member.name}")
    return stream.read()


def _parse_manifest(data: bytes) -> dict[str, str]:
    out: dict[str, str] = {}
    for lineno, line in enumerate(data.decode("utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        parts = line.split("  ")
        if len(parts) != 2 or len(parts[0]) != 64:
            raise BundleError(f"MANIFEST.sha256 第 {lineno} 行格式非法：{line[:120]!r}")
        digest, rel = parts
        try:
            int(digest, 16)
        except ValueError as e:
            raise BundleError(f"MANIFEST.sha256 第 {lineno} 行 sha256 非法：{line[:120]!r}") from e
        if rel in out:
            raise BundleError(f"MANIFEST.sha256 路径重复：{rel!r}")
        out[rel] = digest
    if not out:
        raise BundleError("MANIFEST.sha256 为空")
    return out


def inspect_bundle(path) -> dict:
    """检查包结构/路径安全/hash/计数；通过返回摘要，否则 ``BundleError``。"""
    bundle_path = Path(path)
    if not bundle_path.is_file():
        raise BundleError(f"数据包不存在：{bundle_path}")
    try:
        tf = tarfile.open(bundle_path, "r:gz")
    except (tarfile.TarError, OSError) as e:
        raise BundleError(f"不是有效的 tar.gz 数据包：{e}") from e
    with tf:
        try:
            raw_members = tf.getmembers()
        except (tarfile.TarError, OSError) as e:
            raise BundleError(f"读取 tar 目录失败：{e}") from e
        names = [member.name for member in raw_members]
        if len(names) != len(set(names)):
            dup = sorted({name for name in names if names.count(name) > 1})
            raise BundleError(f"包内成员名重复（拒绝）：{dup[:5]}")
        members = {member.name: member for member in raw_members}
        for name, member in members.items():
            _safe_member_name(name)
            if not member.isfile():
                raise BundleError(f"包内含非普通文件（拒绝链接/设备）：{name!r}")
        if BUNDLE_JSON not in members:
            raise BundleError(f"包内缺少 bundle.json（{BUNDLE_JSON}）")
        if MANIFEST not in members:
            raise BundleError(f"包内缺少 MANIFEST.sha256（{MANIFEST}）")

        bundle_bytes = _read_member(tf, members[BUNDLE_JSON])
        try:
            meta = json.loads(bundle_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            raise BundleError(f"bundle.json 不是合法 JSON：{e}") from e
        if not isinstance(meta, dict):
            raise BundleError("bundle.json 顶层必须是对象")
        if meta.get("schema") != SCHEMA:
            raise BundleError(f"bundle.json schema 不匹配：{meta.get('schema')!r} != {SCHEMA!r}")
        modules = meta.get("modules")
        if not isinstance(modules, list) or not modules:
            raise BundleError("bundle.json modules 必须是非空列表")
        unknown = [m for m in modules if m not in MODULE_IDS]
        if unknown:
            raise BundleError(f"bundle.json 含未知模块：{unknown}")
        entries = meta.get("files")
        if not isinstance(entries, list) or not entries:
            raise BundleError("bundle.json files 必须是非空列表")
        listed: dict[str, dict] = {}
        for entry in entries:
            if not isinstance(entry, dict) or not {"path", "size", "sha256"} <= set(entry):
                raise BundleError(f"bundle.json files 条目字段不全：{_brief(entry)}")
            rel = entry["path"]
            if not isinstance(rel, str) or not rel.startswith("data/"):
                raise BundleError(f"bundle.json 文件路径必须以 data/ 开头：{rel!r}")
            _safe_member_name(f"{BUNDLE_DIR}/{rel}")
            digest = str(entry["sha256"])
            if len(digest) != 64:
                raise BundleError(f"bundle.json 文件 sha256 非法：{rel!r}")
            try:
                int(digest, 16)
            except ValueError as e:
                raise BundleError(f"bundle.json 文件 sha256 非法：{rel!r}") from e
            if rel in listed:
                raise BundleError(f"bundle.json 文件路径重复：{rel!r}")
            listed[rel] = entry
        if meta.get("n_files") != len(entries):
            raise BundleError(f"bundle.json n_files={meta.get('n_files')!r} != files 条目数 {len(entries)}")
        total = sum(int(entry["size"]) for entry in entries)
        if meta.get("total_bytes") != total:
            raise BundleError(f"bundle.json total_bytes={meta.get('total_bytes')!r} != 文件合计 {total}")

        manifest = _parse_manifest(_read_member(tf, members[MANIFEST]))
        actual = {_package_rel(name) for name in members
                  if name.startswith(DATA_PREFIX) and members[name].isfile()}
        expected_manifest = set(manifest) - {"bundle.json"}
        if actual != set(listed):
            missing = sorted(set(listed) - actual)
            extra = sorted(actual - set(listed))
            raise BundleError(f"包内 data 文件与 bundle.json 不一致：缺 {missing[:5]}，多 {extra[:5]}")
        if actual != expected_manifest:
            missing = sorted(expected_manifest - actual)
            extra = sorted(actual - expected_manifest)
            raise BundleError(f"包内 data 文件与 MANIFEST 不一致：缺 {missing[:5]}，多 {extra[:5]}")
        if manifest.get("bundle.json") != _sha256_bytes(bundle_bytes):
            raise BundleError("MANIFEST.sha256 的 bundle.json 摘要不匹配（包被篡改）")
        allowed_members = {BUNDLE_JSON, MANIFEST} | {f"{BUNDLE_DIR}/{rel}" for rel in listed}
        unexpected = sorted(set(members) - allowed_members)
        if unexpected:
            raise BundleError(f"包内含未登记成员（拒绝）：{unexpected[:5]}")

        for rel in sorted(actual):
            member = members[f"{BUNDLE_DIR}/{rel}"]
            size, digest = _hash_file_member(tf, member)
            if size != int(listed[rel]["size"]):
                raise BundleError(f"文件大小不符：{rel}（{size} != {listed[rel]['size']}）")
            if digest != listed[rel]["sha256"]:
                raise BundleError(f"文件 sha256 不符（包被篡改）：{rel}")
            if manifest.get(rel) != digest:
                raise BundleError(f"MANIFEST.sha256 与文件内容不符：{rel}")

    return {
        "schema": SCHEMA,
        "path": str(bundle_path),
        "modules": list(modules),
        "created_at": meta.get("created_at", ""),
        "git_sha": meta.get("git_sha", ""),
        "n_files": len(entries),
        "total_bytes": total,
        "files": entries,
    }


def _hash_file_member(tf: tarfile.TarFile, member: tarfile.TarInfo) -> tuple[int, str]:
    stream = tf.extractfile(member)
    if stream is None:
        raise BundleError(f"无法读取包内文件：{member.name}")
    h = hashlib.sha256()
    size = 0
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        size += len(chunk)
        h.update(chunk)
    return size, h.hexdigest()


# ---------------------------------------------------------------- 导入
def _run_verify() -> int:
    """导入后验收：python -m workbench.verify --no-network（不联网）。"""
    try:
        return subprocess.run([sys.executable, "-m", "workbench.verify", "--no-network"],
                              cwd=str(ROOT)).returncode
    except (OSError, subprocess.SubprocessError) as e:
        raise BundleError(f"无法执行 workbench.verify：{e}") from e


def _safe_dest(data_root: Path, rel: str) -> Path:
    """data/ 相对路径 → 目标绝对路径；二次校验不越出 data_root。"""
    dest = (data_root / rel).resolve()
    root = data_root.resolve()
    if dest == root or root not in dest.parents:
        raise BundleError(f"导入目标越界（拒绝）：{rel!r}")
    return dest


def import_bundle(path, data_root=None, force: bool = False, verify: bool = False) -> dict:
    """校验后导入数据包；冲突默认跳过，``force=True`` 覆盖。"""
    info = inspect_bundle(path)
    # 新机器还原时 data/ 可能还不存在：允许在写入时创建（不覆盖其他目录）。
    root = _data_root(str(data_root) if data_root is not None else None, must_exist=False)
    bundle_path = Path(path)
    imported = 0
    skipped = 0
    skipped_paths: list[str] = []
    with tarfile.open(bundle_path, "r:gz") as tf:
        for entry in info["files"]:
            pkg_rel = entry["path"]                       # data/<rel>
            rel = pkg_rel[len("data/"):]
            dest = _safe_dest(root, rel)
            if dest.exists() and not force:
                skipped += 1
                skipped_paths.append(rel)
                continue
            member = tf.getmember(f"{DATA_PREFIX}{rel}")
            stream = tf.extractfile(member)
            if stream is None:
                raise BundleError(f"无法读取包内文件：{pkg_rel}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".import_", suffix=".tmp",
                                            dir=str(dest.parent))
            try:
                with os.fdopen(fd, "wb") as out:
                    shutil.copyfileobj(stream, out, length=1024 * 1024)
                os.replace(tmp_name, dest)
            except BaseException:
                Path(tmp_name).unlink(missing_ok=True)
                raise
            imported += 1
    result = {
        "path": str(bundle_path), "modules": info["modules"],
        "imported": imported, "skipped": skipped, "force": bool(force),
        "skipped_paths": skipped_paths, "verify": "skipped",
    }
    if verify:
        rc = _run_verify()
        if rc != 0:
            raise BundleError(f"导入后 workbench.verify 未通过（exit {rc}）")
        result["verify"] = "ok"
    return result


# ---------------------------------------------------------------- CLI
def _cmd_export(args) -> int:
    summary = export_bundle(args.modules, args.out, data_root=args.data_root)
    mb = summary["total_bytes"] / 1048576
    print(f"[data_bundle] 导出 {summary['n_files']} 个文件 / {mb:.1f}MB，"
          f"模块 {summary['modules']} → {summary['out']}")
    return 0


def _cmd_inspect(args) -> int:
    info = inspect_bundle(args.bundle)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
        return 0
    mb = info["total_bytes"] / 1048576
    print(f"[data_bundle] OK schema={info['schema']} 模块 {info['modules']} "
          f"文件 {info['n_files']} / {mb:.1f}MB created_at={info['created_at']} "
          f"git={info['git_sha'][:12]}")
    return 0


def _cmd_import(args) -> int:
    result = import_bundle(args.bundle, data_root=args.data_root,
                           force=args.force, verify=args.verify)
    print(f"[data_bundle] 导入完成：写入 {result['imported']}，"
          f"跳过（已存在）{result['skipped']}，force={result['force']}，"
          f"verify={result['verify']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="data_bundle",
        description="按模块导出/检查/导入 data/ 离线数据包（零网络）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_export = sub.add_parser("export", help="按模块导出 tar.gz")
    p_export.add_argument("--modules", required=True, help="逗号分隔模块 id，如 core,sector")
    p_export.add_argument("--out", required=True, help="输出 tar.gz 路径")
    p_export.add_argument("--data-root", default=None, help="data 根目录（默认仓库 data/）")
    p_export.set_defaults(func=_cmd_export)

    p_inspect = sub.add_parser("inspect", help="检查包结构/路径安全/sha256")
    p_inspect.add_argument("bundle", help="tar.gz 数据包路径")
    p_inspect.add_argument("--json", action="store_true", help="输出完整 JSON 摘要")
    p_inspect.set_defaults(func=_cmd_inspect)

    p_import = sub.add_parser("import", help="校验后导入（冲突默认不覆盖）")
    p_import.add_argument("bundle", help="tar.gz 数据包路径")
    p_import.add_argument("--force", action="store_true", help="覆盖已存在的文件")
    p_import.add_argument("--verify", action="store_true",
                          help="导入后跑 workbench.verify --no-network")
    p_import.add_argument("--data-root", default=None, help="data 根目录（默认仓库 data/）")
    p_import.set_defaults(func=_cmd_import)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except BundleError as e:
        print(f"[data_bundle] 失败：{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
