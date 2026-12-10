# -*- coding: utf-8 -*-
"""预登记锁：``specs/registry.json``（append-only，随 git 提交）。

设计见 docs/design/RESEARCH_INTEGRITY.md §5.1/§5.2/§7。纪律：

* registry 是预登记的**唯一事实源**；条目只追加，不修改、不删除；
* 同一 ``name`` 可以有多个历史条目；有效锁 = 最新的、非 ``legacy`` 条目
  （``legacy`` 是迁移进来的旧 audit，只能作为历史证据，不能授权新的 confirmatory 跑批）；
* ``spec_sha1`` 是 spec 身份；hash 变化必须 ``--relock --reason`` 或 ``--exploratory``；
* ``preregistered_at`` 为空或晚于锁时间 → 拒绝 confirmatory（只能 exploratory）；
* registry 损坏一律拒绝，恢复方式 ``git checkout specs/registry.json``；
* 本模块不跑检验、不写 ``data/``；exploratory 不写 registry。

CLI：
    python -m workbench.research.lock --spec specs/odds_2026Q4.json --author lead
    python -m workbench.research.lock --spec ... --relock --reason "修正 min_effect"
    python -m workbench.research.lock --import-audits --data-dir /tmp/fixture-data
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from workbench import core
from workbench.paths import DATA, ROOT
from workbench.research import experiment as X

SCHEMA = 1
MODES = ("confirmatory", "exploratory", "legacy")
SOURCES = ("lock", "relock", "legacy")
REQUIRED_ENTRY_FIELDS = ("name", "spec_sha1", "locked_at", "mode")

_SHA1 = re.compile(r"^[0-9a-f]{40}$")
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.:\-]+$")


class RegistryError(RuntimeError):
    """registry 不可读/损坏/schema 不符；调用方必须中止，不得当作空 registry。"""


class LockError(RuntimeError):
    """用户操作被拒绝（无锁、hash 变更、缺 reason 等）；消息必须可操作。"""


# ---------------------------------------------------------------- 路径与时间
def default_registry_path() -> Path:
    """默认 ``specs/registry.json``；``WORKBENCH_SPEC_REGISTRY`` 可指到别处（测试隔离）。"""
    raw = os.environ.get("WORKBENCH_SPEC_REGISTRY", "").strip()
    if raw:
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (ROOT / p)
    return ROOT / "specs" / "registry.json"


def resolve_path(path=None) -> Path:
    return (Path(path).expanduser().resolve() if path is not None
            else default_registry_path().resolve())


def now_iso() -> str:
    """带本机时区的 ISO 时间；registry 的可读时间戳，不用 UTC 缩写。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _parse_ts(value, where: str) -> datetime:
    try:
        ts = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise RegistryError(f"{where} 时间戳非法：{value!r}") from None
    if ts.tzinfo is None:                    # 历史手写条目可能不带时区，按本地时间处理
        ts = ts.astimezone()
    return ts


def _sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def entry_sha1(entry: dict) -> str:
    """预登记条目的稳定指纹（不含 git_sha/note 等易变字段）。"""
    keys = ("name", "spec_sha1", "registered_at", "locked_at", "author",
            "mode", "source", "supersedes")
    return X.sha1_of({k: entry.get(k) for k in keys})


# ---------------------------------------------------------------- 读取与校验
def _validate_entry(entry, where: str) -> dict:
    if not isinstance(entry, dict):
        raise RegistryError(f"{where} 不是对象")
    for key in REQUIRED_ENTRY_FIELDS:
        if key not in entry:
            raise RegistryError(f"{where} 缺字段 {key}")
    name = entry["name"]
    if not isinstance(name, str) or not _SAFE_NAME.fullmatch(name):
        raise RegistryError(f"{where}.name 非法：{name!r}")
    sha = entry["spec_sha1"]
    if not isinstance(sha, str) or not _SHA1.fullmatch(sha):
        raise RegistryError(f"{where}.spec_sha1 不是 40 位 sha1：{sha!r}")
    if entry["mode"] not in MODES:
        raise RegistryError(f"{where}.mode 非法：{entry['mode']!r}")
    if entry.get("source") is not None and entry["source"] not in SOURCES:
        raise RegistryError(f"{where}.source 非法：{entry['source']!r}")
    _parse_ts(entry["locked_at"], f"{where}.locked_at")
    if entry.get("registered_at"):
        _parse_ts(entry["registered_at"], f"{where}.registered_at")
    supersedes = entry.get("supersedes")
    if supersedes is not None and (not isinstance(supersedes, str)
                                   or not _SHA1.fullmatch(supersedes)):
        raise RegistryError(f"{where}.supersedes 不是 40 位 sha1：{supersedes!r}")
    out = dict(entry)
    out.setdefault("source", "lock")
    out.setdefault("author", "")
    out.setdefault("note", "")
    out.setdefault("supersedes", None)
    return out


def load_registry(path=None) -> dict:
    """读 registry；缺失返回空 registry，损坏/schema 不符抛 RegistryError。

    损坏绝不降级为空 registry：那会静默丢掉全部预登记历史。
    """
    p = resolve_path(path)
    if not p.exists():
        return {"_schema": SCHEMA, "entries": []}
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise RegistryError(
            f"registry 不可读：{p}：{type(e).__name__}: {e}；"
            "请 git checkout specs/registry.json") from None
    try:
        obj = json.loads(text)
    except ValueError as e:
        raise RegistryError(
            f"registry 损坏（JSON 非法）：{p}：{e}；"
            "请 git checkout specs/registry.json 后重跑") from None
    if not isinstance(obj, dict):
        raise RegistryError(f"registry 顶层必须是对象：{p}；请 git checkout specs/registry.json")
    if obj.get("_schema") != SCHEMA:
        raise RegistryError(
            f"registry._schema 不支持：{obj.get('_schema')!r}（期望 {SCHEMA}）；"
            "请 git checkout specs/registry.json")
    entries = obj.get("entries")
    if not isinstance(entries, list):
        raise RegistryError(f"registry.entries 必须是数组：{p}；请 git checkout specs/registry.json")
    clean = [_validate_entry(e, f"entries[{i}]") for i, e in enumerate(entries)]
    reg: dict = {"_schema": SCHEMA}
    note = obj.get("_note")
    if isinstance(note, str) and note:
        reg["_note"] = note
    reg["entries"] = clean
    return reg


def registry_sha1(path=None) -> str:
    """registry 文件字节的 sha1（写进 audit meta，离线可核对）；缺失返回空串。"""
    p = resolve_path(path)
    if not p.exists():
        return ""
    try:
        return _sha1_text(p.read_text(encoding="utf-8"))
    except OSError as e:
        raise RegistryError(
            f"registry 不可读：{p}：{type(e).__name__}: {e}；"
            "请 git checkout specs/registry.json") from None


def _latest(entries: list[dict], name: str, *, include_legacy: bool) -> dict | None:
    rows = [e for e in entries
            if e["name"] == name and (include_legacy or e["mode"] != "legacy")]
    if not rows:
        return None
    best = max(range(len(rows)),
               key=lambda i: (_parse_ts(rows[i]["locked_at"], "locked_at"), i))
    return rows[best]


def latest_lock(name: str, *, registry_path=None) -> dict | None:
    """原始最新条目（含 legacy）；主要用于展示/迁移。"""
    return _latest(load_registry(registry_path)["entries"], name, include_legacy=True)


def effective_lock(name: str, *, registry_path=None) -> dict | None:
    """当前有效锁：最新非 legacy 条目；legacy 不能授权 confirmatory 跑批。"""
    return _latest(load_registry(registry_path)["entries"], name, include_legacy=False)


# ---------------------------------------------------------------- 写入
def _save(reg: dict, path) -> Path:
    p = resolve_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(reg, ensure_ascii=False, indent=1, allow_nan=False) + "\n"
    core.atomic_write_text(p, text)
    return p


def _entry(spec: X.ExperimentSpec, *, mode: str, source: str, author: str,
           note: str, supersedes: str | None) -> dict:
    locked = now_iso()
    return {
        "name": spec.name,
        "spec_sha1": spec.sha1(),
        "registered_at": spec.preregistered_at or locked,
        "locked_at": locked,
        "author": author or spec.author,
        "git_sha": X.git_sha(),
        "mode": mode,
        "source": source,
        "note": note,
        "supersedes": supersedes,
    }


def lock(spec: X.ExperimentSpec, *, author: str = "", note: str = "",
         registry_path=None) -> dict:
    """首次锁定；同 hash 再调用视为“确认”，不追加重复条目。

    返回 ``{"action": "locked"|"confirmed", "entry": {...}}``；hash 已变更且未
    ``--relock`` 时抛 LockError（提示 relock/exploratory）。
    """
    reg = load_registry(registry_path)
    prev = _latest(reg["entries"], spec.name, include_legacy=False)
    sha = spec.sha1()
    if prev is not None:
        if prev["spec_sha1"] == sha:
            return {"action": "confirmed", "entry": prev}
        raise LockError(
            f"{spec.name} 已锁定 {prev['spec_sha1'][:12]}，当前 spec {sha[:12]} 已变更；"
            f"确认改结论请 `--relock --reason ...`，只探索请 `--exploratory --reason ...`")
    entry = _entry(spec, mode="confirmatory", source="lock", author=author,
                   note=note or "首次锁定", supersedes=None)
    reg["entries"].append(entry)
    _save(reg, registry_path)
    return {"action": "locked", "entry": entry}


def append_relock(spec: X.ExperimentSpec, *, reason: str, author: str = "",
                  note: str = "", registry_path=None) -> dict:
    """追加新锁并 ``supersedes`` 指向上一条有效锁；旧条目保留。"""
    if not str(reason).strip():
        raise LockError("--relock 必须带 --reason（写进 registry，作为改口径的公开理由）")
    reg = load_registry(registry_path)
    prev = _latest(reg["entries"], spec.name, include_legacy=False)
    if prev is None:
        raise LockError(f"{spec.name} 还没有有效锁，不能 --relock；请先 lock --spec ...")
    if prev["spec_sha1"] == spec.sha1():
        raise LockError(
            f"{spec.name} 的 spec 与当前锁一致（{spec.sha1()[:12]}），无需 relock")
    entry = _entry(spec, mode="confirmatory", source="relock", author=author,
                   note=str(reason).strip() if not note else f"{note}｜{reason}",
                   supersedes=prev["spec_sha1"])
    reg["entries"].append(entry)
    _save(reg, registry_path)
    return entry


# ---------------------------------------------------------------- 迁移（只读 data/）
def _audit_meta(path: Path) -> dict:
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    meta = obj.get("meta") if isinstance(obj, dict) else None
    return meta if isinstance(meta, dict) else {}


def _audit_files(data: Path) -> list[Path]:
    """顶层 audit 产物：同时覆盖 ``odds_audit.json`` 与 ``odds_audit_alt.json`` 变体。"""
    return sorted(set(data.glob("*_audit.json")) | set(data.glob("*_audit_*.json")))


def import_audits(data_dir=None, *, registry_path=None, author: str = "") -> list[dict]:
    """从现有 ``<data>/*_audit.json`` 的 ``meta`` 导入 legacy 条目。

    只读 audit、不重跑、不改数字；去重键 ``(name, spec_sha1)`` 已存在则跳过。
    必须在显式 data 目录（测试 fixture / 临时目录）上运行。
    """
    data = Path(data_dir or DATA).expanduser().resolve()
    if not data.is_dir():
        raise LockError(f"--import-audits 的 data 目录不存在：{data}")
    reg = load_registry(registry_path)
    seen = {(e["name"], e["spec_sha1"]) for e in reg["entries"]}
    added: list[dict] = []
    for path in _audit_files(data):
        meta = _audit_meta(path)
        name = str(meta.get("experiment") or "").strip()
        sha = str(meta.get("spec_sha1") or "").strip()
        if not name or not _SAFE_NAME.fullmatch(name):
            core.log(f"[lock] 跳过无 experiment 的 audit：{path.name}")
            continue
        if not _SHA1.fullmatch(sha):
            core.log(f"[lock] 跳过无合法 spec_sha1 的 audit：{path.name}")
            continue
        if (name, sha) in seen:
            core.log(f"[lock] 已存在条目，跳过：{name} {sha[:12]}")
            continue
        locked = str(meta.get("generated_at") or "").strip()
        if not locked:
            as_of = str(meta.get("as_of") or "").strip()
            locked = f"{as_of}T23:59:59+08:00" if as_of else now_iso()
        entry = {
            "name": name, "spec_sha1": sha, "registered_at": locked,
            "locked_at": locked, "author": author or "legacy",
            "git_sha": X.git_sha(), "mode": "legacy", "source": "legacy",
            "note": f"从 {path.name} 迁移：旧 audit 证据，不能授权新 confirmatory 跑批",
            "supersedes": None,
        }
        _validate_entry(entry, f"legacy:{path.name}")
        reg["entries"].append(entry)
        seen.add((name, sha))
        added.append(entry)
    if added:
        _save(reg, registry_path)
    return added


# ---------------------------------------------------------------- 运行前检查
@dataclass(frozen=True)
class RunMode:
    """一次跑批的诚信上下文；audit meta 直接取这些字段。"""

    mode: str
    entry: dict | None = None
    registry_sha1: str = ""
    exploratory_reason: str = ""
    relocked: bool = False
    detail: str = ""

    def preregistered_sha1(self) -> str:
        return entry_sha1(self.entry) if self.entry else ""

    def spec_sha1(self) -> str:
        return str(self.entry.get("spec_sha1") or "") if self.entry else ""


def _require_preregistered(spec: X.ExperimentSpec, locked_at: str,
                           *, action: str) -> None:
    if not spec.preregistered:
        raise LockError(
            f"{spec.name} 的 preregistered_at 为空，不能 {action}；"
            "请先在 spec 里写预登记时间，或只用 --exploratory")
    prereg = _parse_ts(spec.preregistered_at, "spec.preregistered_at")
    locked = _parse_ts(locked_at, "locked_at")
    if prereg > locked:
        raise LockError(
            f"{spec.name} 的 preregistered_at={spec.preregistered_at} 晚于 "
            f"locked_at={locked_at}，属于事后预登记，不能 {action}；"
            "只能 --exploratory --reason ...")


def ensure_run_allowed(spec: X.ExperimentSpec, *, exploratory: bool = False,
                       relock: bool = False, reason: str = "",
                       registry_path=None) -> RunMode:
    """confirmatory 跑批的强制检查；拒绝时抛 ``SystemExit``（消息可操作）。

    失败即拒绝，绝不降级为 exploratory：调用方想探索必须显式 ``--exploratory``。
    """
    if exploratory and relock:
        raise SystemExit("--exploratory 与 --relock 互斥：探索不写 registry，relock 是正式改口径")
    try:
        reg_sha = registry_sha1(registry_path)
        if exploratory:
            if not str(reason).strip():
                raise SystemExit(
                    "--exploratory 必须带 --reason（写进 audit/trial_log，说明为什么是探索）")
            return RunMode("exploratory", None, reg_sha, str(reason).strip())
        if relock:
            if not str(reason).strip():
                raise SystemExit("--relock 必须带 --reason")
            _require_preregistered(spec, now_iso(), action="relock")
            entry = append_relock(spec, reason=reason, registry_path=registry_path)
            return RunMode("confirmatory", entry, registry_sha1(registry_path),
                           relocked=True, detail="new registry entry appended")
        entry = effective_lock(spec.name, registry_path=registry_path)
        if entry is None:
            raise SystemExit(
                f"{spec.name} 未锁定：confirmatory 跑批必须先预登记。\n"
                f"  正式锁定：python -m workbench.research.lock --spec <spec.json> --author <you>\n"
                f"  仅探索：  python -m workbench.research.runner --spec <spec.json> "
                f"--exploratory --reason \"...\"")
        if entry["spec_sha1"] != spec.sha1():
            raise SystemExit(
                f"{spec.name} 的 spec 已变更（锁定 {entry['spec_sha1'][:12]} vs 当前 "
                f"{spec.sha1()[:12]}）。\n"
                f"  确认要改结论：python -m workbench.research.lock --spec <spec.json> "
                f"--relock --reason \"...\"\n"
                f"  只是探索：    python -m workbench.research.runner --spec <spec.json> "
                f"--exploratory --reason \"...\"")
        _require_preregistered(spec, entry["locked_at"], action="confirmatory")
        return RunMode("confirmatory", entry, reg_sha)
    except RegistryError as e:
        raise SystemExit(
            f"{e}\n（registry 损坏请 git checkout specs/registry.json；"
            "恢复后再按提示 lock/relock）") from None
    except LockError as e:
        raise SystemExit(str(e)) from None


def probe_run_mode(spec: X.ExperimentSpec, *, exploratory: bool = False,
                   reason: str = "", registry_path=None) -> RunMode:
    """只读诊断（``--no-write``）用的宽松判定：不改 registry、不因锁拒绝。

    能确定是 confirmatory 就返回 confirmatory（replay 需要同一套 verdict gate），
    否则返回 exploratory 并说明原因。真正发布产物必须走 ``ensure_run_allowed``。
    """
    try:
        reg_sha = registry_sha1(registry_path)
        entry = effective_lock(spec.name, registry_path=registry_path)
    except RegistryError as e:
        return RunMode("exploratory", None, "", "registry_error", detail=str(e))
    if exploratory:
        return RunMode("exploratory", None, reg_sha, str(reason).strip(),
                       detail="readonly")
    if entry is None:
        return RunMode("exploratory", None, reg_sha, "", detail="readonly：未锁定")
    if entry["spec_sha1"] != spec.sha1():
        return RunMode("exploratory", None, reg_sha, "", detail="readonly：spec 已变更")
    if not spec.preregistered:
        return RunMode("exploratory", None, reg_sha, "", detail="readonly：未预登记")
    if _parse_ts(spec.preregistered_at, "spec.preregistered_at") > \
            _parse_ts(entry["locked_at"], "locked_at"):
        return RunMode("exploratory", None, reg_sha, "", detail="readonly：预登记晚于锁")
    return RunMode("confirmatory", entry, reg_sha, "", detail="readonly")


def ensure_snapshot_allowed(spec: X.ExperimentSpec, mode: str,
                            *, no_snapshot: bool) -> None:
    """confirmatory 强制快照；无快照只能 exploratory（W2 约束）。"""
    if mode == "confirmatory" and no_snapshot:
        raise SystemExit(
            f"{spec.name} 是 confirmatory 跑批，必须生成输入快照（W2）。\n"
            "  敏感性/调试请加 --exploratory --reason \"...\"，"
            "audit 会标 snapshot=null 且不可 verified")


def relock(spec: X.ExperimentSpec, *, reason: str, author: str = "",
           note: str = "", registry_path=None) -> dict:
    """``--relock`` 的公开入口（等价 :func:`append_relock`）。"""
    return append_relock(spec, reason=reason, author=author, note=note,
                         registry_path=registry_path)


# ---------------------------------------------------------------- CLI
def _print_entry(prefix: str, entry: dict) -> None:
    sup = entry.get("supersedes")
    print(f"{prefix} {entry['name']} spec={entry['spec_sha1'][:12]} "
          f"mode={entry['mode']} locked_at={entry['locked_at']}"
          + (f" supersedes={str(sup)[:12]}" if sup else ""))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="研究预登记锁（specs/registry.json，append-only）")
    ap.add_argument("--spec", default="", help="实验 spec JSON 路径")
    ap.add_argument("--author", default="", help="锁定人（默认取 spec.author）")
    ap.add_argument("--note", default="", help="备注（relock 时 reason 会写进 note）")
    ap.add_argument("--relock", action="store_true", help="spec 变更后追加新锁")
    ap.add_argument("--reason", default="", help="relock 的公开理由（必填）")
    ap.add_argument("--import-audits", action="store_true",
                    help="从 data_dir/*_audit.json 导入 legacy 条目（不重跑、不改数字）")
    ap.add_argument("--data-dir", default="",
                    help="迁移时读取 audit 的目录；默认 data/，测试必须显式指到临时目录")
    ap.add_argument("--registry", default="", help="registry 路径（默认 specs/registry.json）")
    args = ap.parse_args(argv)
    registry_path = args.registry or None
    try:
        if args.import_audits:
            entries = import_audits(args.data_dir or None, registry_path=registry_path,
                                    author=args.author)
            print(f"迁移 legacy 条目 {len(entries)} 条 → {resolve_path(registry_path)}")
            for entry in entries:
                _print_entry("-", entry)
            return 0
        if not args.spec:
            ap.error("--spec 必填（或 --import-audits）")
        spec = X.ExperimentSpec.from_json(args.spec)
        if args.relock:
            entry = relock(spec, reason=args.reason, author=args.author,
                           note=args.note, registry_path=registry_path)
            _print_entry("relock 追加：", entry)
            return 0
        out = lock(spec, author=args.author, note=args.note,
                   registry_path=registry_path)
        _print_entry("已锁定：" if out["action"] == "locked" else "已确认：",
                     out["entry"])
        return 0
    except (RegistryError, LockError) as e:
        print(f"[lock] 拒绝：{e}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
