"""review-harness v0.3.0 depth ledger: angles, evidence atoms, quotas, audit.

Design: docs/design/v0.3-deep-longhaul.md.

v0.2.0 counted self-reported files and citations at closeout.  v0.3.0 adds an
append-only evidence ledger that the validator can re-measure:

* every ``deep_read`` atom names a file + line range and a quote that must
  actually occur in that range;
* per-angle quotas (atoms, scopes, deep_read_lines, recomputations,
  falsifications, negatives) are computed from the ledger, never self-reported;
* the scope denominator is line weighted (union of deep_read line ranges /
  real inventory line count), with optional mandatory top-N file coverage;
* a deterministic, seeded audit sample must be independently verified before
  close-check succeeds;
* a journal + ``resume``/``next`` pair keeps a long review campaign resumable
  across sessions.

The module is domain-agnostic: it knows only TOML artifacts in docs/review/*,
the request/round-log/config schema and repository files named by atoms.
"""
from __future__ import annotations

import hashlib
import json
import random
import re
from pathlib import Path

from review_core import schema

LEDGER_DIR = ("docs", "review", "ledger")
AUDIT_DIR = ("docs", "review", "audits")
JOURNAL_DIR = ("docs", "review", "journal")
TARGET_RE = re.compile(r"^(.+):(\d+)-(\d+)$")
AUDIT_SEED_SALT = "review-harness-v0.3-audit-sample"
DEFAULT_AUDIT_SAMPLE_SIZE = 10
MIN_QUOTE_CHARS = 8


def ledger_path(root, number):
    return Path(root).joinpath(*LEDGER_DIR) / f"round-{number}.jsonl"


def audit_path(root, number):
    return Path(root).joinpath(*AUDIT_DIR) / f"round-{number}.toml"


def journal_path(root, number):
    return Path(root).joinpath(*JOURNAL_DIR) / f"round-{number}.jsonl"


def normalize_ws(text):
    return " ".join(str(text).split())


def _read_lines(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None


def enumerate_inventory(root, globs):
    files = set()
    for pattern in globs or []:
        for path in Path(root).glob(pattern):
            if path.is_file():
                files.add(path.relative_to(root).as_posix())
    return files


# --------------------------------------------------------------------------- ledger


def load_ledger(root, number):
    """Read docs/review/ledger/round-N.jsonl -> (atoms, errors). Missing = empty."""
    path = ledger_path(root, number)
    if not path.is_file():
        return [], []
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:  # pragma: no cover - defensive
        return [], [f"ledger round-{number}: cannot read: {exc}"]
    atoms = []
    errors = []
    for lineno, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        try:
            atom = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"ledger round-{number} line {lineno}: invalid JSON: {exc}")
            continue
        problems = schema.validate("ledger-atom", atom)
        if problems:
            errors.extend(
                f"ledger round-{number} line {lineno}: {problem}" for problem in problems
            )
            continue
        atoms.append(atom)
    return atoms, errors


def parse_target(text):
    """'path:start-end' -> (path, start, end), or None when malformed."""
    match = TARGET_RE.match(text or "")
    if not match:
        return None
    return match.group(1).replace("\\", "/"), int(match.group(2)), int(match.group(3))


def deep_read_errors(root, atom):
    """Check that a deep_read atom's line range exists and its quote is real."""
    aid = atom.get("id", "?")
    parsed = parse_target(atom.get("target", ""))
    if parsed is None:
        return [f"ledger atom {aid}: deep_read target must be path:start-end"]
    rel, start, end = parsed
    if Path(rel).is_absolute() or ".." in Path(rel).parts:
        return [f"ledger atom {aid}: deep_read target must be repo-relative without '..': {rel}"]
    lines = _read_lines(Path(root) / rel)
    if lines is None:
        return [f"ledger atom {aid}: target file not found: {rel}"]
    if start < 1 or end < start or end > len(lines):
        return [
            f"ledger atom {aid}: target {rel}:{start}-{end} is outside 1..{len(lines)}"
        ]
    quote = normalize_ws(atom.get("quote", ""))
    window = normalize_ws("\n".join(lines[start - 1 : end]))
    if len(quote) < MIN_QUOTE_CHARS:
        return [
            f"ledger atom {aid}: quote must be at least {MIN_QUOTE_CHARS} non-whitespace chars"
        ]
    if quote not in window:
        return [f"ledger atom {aid}: quote not found in {rel}:{start}-{end}"]
    return []


def atom_context_errors(root, number, request, atom):
    """Cross-record checks for one schema-valid atom. Returns error strings."""
    errors = []
    aid = atom.get("id", "?")
    if atom.get("round") != number:
        errors.append(f"ledger atom {aid}: round {atom.get('round')} != checked round {number}")
    scope_ids = {
        row.get("scope_id")
        for row in request.get("scope_map", [])
        if isinstance(row, dict)
    }
    if atom.get("scope_id") not in scope_ids:
        errors.append(f"ledger atom {aid}: scope {atom.get('scope_id')!r} not in request.scope_map")
    plan = {
        row.get("angle_id"): row
        for row in (request.get("angle_plan") or [])
        if isinstance(row, dict)
    }
    if plan:
        row = plan.get(atom.get("angle_id"))
        if row is None:
            errors.append(
                f"ledger atom {aid}: angle {atom.get('angle_id')!r} not in request.angle_plan"
            )
        elif atom.get("scope_id") not in (row.get("scope_ids") or []):
            errors.append(
                f"ledger atom {aid}: scope {atom.get('scope_id')} is not declared for angle "
                f"{atom.get('angle_id')}"
            )
    if atom.get("kind") == "deep_read":
        errors.extend(deep_read_errors(root, atom))
    return errors


# --------------------------------------------------------------------------- quotas


def quota_for(plan_row, config=None):
    """Effective quota: angle_catalog.default_quota overlaid by angle_plan.quota."""
    quota = {}
    for row in (config or {}).get("angle_catalog") or []:
        if isinstance(row, dict) and row.get("id") == plan_row.get("angle_id"):
            quota.update(row.get("default_quota") or {})
            break
    quota.update(plan_row.get("quota") or {})
    return quota


def _actual_of(stats):
    return {
        "atoms": stats.get("atoms", 0),
        "scopes": len(stats.get("scopes") or []),
        "deep_read_lines": stats.get("deep_read_lines", 0),
        "recomputations": stats.get("recomputations", 0),
        "falsifications": stats.get("falsifications", 0),
        "negatives": stats.get("negatives", 0),
    }


def quota_deficits(quota, stats):
    """Human-readable unmet quota items: ['atoms 3/8', ...]. Empty = met."""
    actual = _actual_of(stats)
    deficits = []
    for field in schema.ANGLE_QUOTA_FIELDS:
        need = (quota or {}).get(field) or 0
        have = actual.get(field, 0)
        if need and have < need:
            deficits.append(f"{field} {have}/{need}")
    return deficits


def _new_stats():
    return {
        "atoms": 0,
        "scopes": [],
        "deep_read_lines": 0,
        "recomputations": 0,
        "falsifications": 0,
        "negatives": 0,
        "commands": 0,
        "_scope_set": set(),
        "_lines": set(),
    }


def evaluate(root, number, request, config=None):
    """Compute ledger-derived depth facts (no gate decisions).

    Returns a report dict; report['errors'] holds ledger/context errors.  Callers
    may display the report (progress/next/resume) or extend their error list with
    it (closeout.check_depth_v3).
    """
    root = Path(root)
    errors = []
    raw_atoms, load_errors = load_ledger(root, number)
    errors.extend(load_errors)
    plan = [row for row in (request.get("angle_plan") or []) if isinstance(row, dict)]
    plan_ids = [row.get("angle_id") for row in plan]
    seen = set()
    atoms = []
    for atom in raw_atoms:
        if atom["id"] in seen:
            errors.append(f"ledger: duplicate atom id {atom['id']}")
            continue
        seen.add(atom["id"])
        problems = atom_context_errors(root, number, request, atom)
        errors.extend(problems)
        if not problems:
            atoms.append(atom)
    if atoms and not plan:
        errors.append("ledger: atoms present but request has no angle_plan")

    stats = {aid: _new_stats() for aid in plan_ids if isinstance(aid, str)}
    for atom in atoms:
        st = stats.get(atom["angle_id"])
        if st is None:
            continue  # context error already recorded when a plan exists
        st["atoms"] += 1
        st["_scope_set"].add(atom["scope_id"])
        kind = atom["kind"]
        if kind == "deep_read":
            parsed = parse_target(atom["target"])
            if parsed is not None:
                rel, start, end = parsed
                for lineno in range(start, end + 1):
                    st["_lines"].add((rel, lineno))
        elif kind == "recompute":
            st["recomputations"] += 1
        elif kind == "falsification":
            st["falsifications"] += 1
        elif kind == "negative":
            st["negatives"] += 1
        elif kind == "command":
            st["commands"] += 1

    covered_by_file = {}
    for atom in atoms:
        if atom["kind"] != "deep_read":
            continue
        parsed = parse_target(atom["target"])
        if parsed is None:
            continue
        rel, start, end = parsed
        covered_by_file.setdefault(rel, set()).update(range(start, end + 1))

    scope_stats = {}
    for row in request.get("scope_map", []):
        if not isinstance(row, dict) or not isinstance(row.get("scope_id"), str):
            continue
        sid = row["scope_id"]
        inventory = row.get("inventory") or {}
        globs = inventory.get("globs") or []
        files = sorted(enumerate_inventory(root, globs)) if globs else []
        file_rows = []
        total = 0
        covered = 0
        for rel in files:
            lines = _read_lines(root / rel) or []
            n = len(lines)
            c = len(covered_by_file.get(rel, set())) if n else 0
            c = min(c, n)
            row_pct = (c * 100 / n) if n else 0.0
            file_rows.append({"path": rel, "lines": n, "covered": c, "pct": round(row_pct, 1)})
            total += n
            covered += c
        scope_stats[sid] = {
            "file_count": len(files),
            "loc": total,
            "covered_lines": covered,
            "coverage_pct": round(covered * 100 / total, 1) if total else 0.0,
            "files": file_rows,
        }

    out_stats = {}
    for aid, st in stats.items():
        out_stats[aid] = {
            "atoms": st["atoms"],
            "scopes": sorted(st["_scope_set"]),
            "deep_read_lines": len(st["_lines"]),
            "recomputations": st["recomputations"],
            "falsifications": st["falsifications"],
            "negatives": st["negatives"],
            "commands": st["commands"],
        }

    quotas = {
        row.get("angle_id"): quota_for(row, config)
        for row in plan
        if isinstance(row.get("angle_id"), str)
    }
    return {
        "atoms": atoms,
        "stats": out_stats,
        "quota": quotas,
        "scope": scope_stats,
        "errors": errors,
    }


# --------------------------------------------------------------------------- audit


def canonical_audit_sample(atoms, baseline, number, size):
    """Deterministic, seeded audit sample from validated ledger atoms.

    Stratified: one negative/falsification atom per angle (when one exists),
    then random fill.  The sample is a pure function of (atoms, baseline,
    number, size) so close-check can re-derive it and reject a cherry-picked
    audit file.
    """
    ids = sorted(a["id"] for a in atoms)
    k = min(size or 0, len(ids))
    if k <= 0:
        return []
    seed_bytes = f"{baseline}|{number}|{AUDIT_SEED_SALT}".encode()
    seed = int.from_bytes(hashlib.sha256(seed_bytes).digest()[:8], "big")
    rng = random.Random(seed)
    by_angle = {}
    for atom in atoms:
        by_angle.setdefault(atom["angle_id"], []).append(atom)
    chosen = []
    for angle in sorted(by_angle):
        candidates = sorted(
            a["id"] for a in by_angle[angle] if a["kind"] in ("negative", "falsification")
        )
        if candidates:
            chosen.append(rng.choice(candidates))
    chosen = list(dict.fromkeys(chosen))
    if len(chosen) > k:
        chosen = rng.sample(sorted(chosen), k)
    elif len(chosen) < k:
        taken = set(chosen)
        rest = [atom_id for atom_id in ids if atom_id not in taken]
        chosen.extend(rng.sample(rest, k - len(chosen)))
    return sorted(chosen)


def expected_audit_size(policy, atom_count):
    size = (policy or {}).get("audit_sample_size") or DEFAULT_AUDIT_SAMPLE_SIZE
    return min(size, atom_count)


def _check_audit(root, number, request, policy, report, errors):
    import tomllib

    path = audit_path(root, number)
    if not path.is_file():
        errors.append(
            f"depth: audit_required but missing docs/review/audits/round-{number}.toml"
        )
        return
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        errors.append(f"depth: audit round-{number} cannot be read: {exc}")
        return
    problems = schema.validate("audit", data)
    if problems:
        errors.extend(f"depth: audit round-{number}: {problem}" for problem in problems)
        return
    if data.get("round") != number:
        errors.append(
            f"depth: audit round {data.get('round')} != checked round {number}"
        )
    atoms = report["atoms"]
    by_id = {atom["id"]: atom for atom in atoms}
    expected_size = expected_audit_size(policy, len(atoms))
    sample_rows = data.get("sample") or []
    if len(sample_rows) != expected_size:
        errors.append(
            f"depth: audit sample size {len(sample_rows)} != required {expected_size}"
        )
    expected = canonical_audit_sample(
        atoms, request.get("baseline", ""), number, expected_size
    )
    got = [row.get("atom_id") for row in sample_rows]
    if set(got) != set(expected):
        errors.append(
            "depth: audit sample does not match the deterministic draw; re-run audit draw"
        )
    for row in sample_rows:
        atom_id = row.get("atom_id")
        if atom_id not in by_id:
            errors.append(f"depth: audit sample atom {atom_id} is not in the ledger")
            continue
        verdict = row.get("verdict")
        if verdict is None:
            errors.append(f"depth: audit atom {atom_id} has no verdict yet")
        elif verdict == "wrong":
            errors.append(f"depth: audit atom {atom_id} was judged wrong")
        elif verdict != "verified":
            errors.append(f"depth: audit atom {atom_id} verdict {verdict!r} is not verified")


# --------------------------------------------------------------------------- gates


def check_depth_v3(root, number, request, round_log, config, policy, findings, errors):
    """v0.3.0 deep long-haul gates; no-ops when no v0.3 knob is configured."""
    active = any(
        [
            policy.get("angle_plan_required"),
            policy.get("ledger_required"),
            policy.get("audit_required"),
            policy.get("structured_independent_review"),
            policy.get("min_deep_read_loc_percent"),
            policy.get("top_n_deep_read"),
        ]
    )
    if not active:
        return
    plan = [row for row in (request.get("angle_plan") or []) if isinstance(row, dict)]
    if policy.get("angle_plan_required") and not plan:
        errors.append("depth: angle_plan_required but request has no angle_plan")

    report = evaluate(root, number, request, config)
    errors.extend(report["errors"])

    if policy.get("ledger_required") and not ledger_path(root, number).is_file():
        errors.append(
            f"depth: ledger_required but missing docs/review/ledger/round-{number}.jsonl"
        )

    plan_ids = [row.get("angle_id") for row in plan]
    results = {
        row.get("angle_id"): row
        for row in (round_log.get("actual_angle_results") or [])
        if isinstance(row, dict)
    }
    declared_scopes = {
        row.get("scope_id")
        for row in request.get("scope_map", [])
        if isinstance(row, dict)
    }
    outcome = (round_log.get("closeout") or {}).get("type")
    for row in plan:
        aid = row.get("angle_id")
        quota = report["quota"].get(aid) or {}
        if not quota:
            errors.append(
                f"depth: angle {aid} has no quota "
                "(set angle_plan.quota or angle_catalog.default_quota)"
            )
        for sid in row.get("scope_ids") or []:
            if sid not in declared_scopes:
                errors.append(
                    f"depth: angle {aid} references scope {sid} not declared in scope_map"
                )
        res = results.get(aid)
        if res is None:
            errors.append(f"depth: angle {aid} has no actual_angle_results row")
            continue
        if res.get("result") == "done" and quota:
            deficits = quota_deficits(quota, report["stats"].get(aid) or {})
            if deficits:
                errors.append(f"depth: angle {aid} quota unmet: " + ", ".join(deficits))
        if outcome == "complete" and res.get("result") != "done":
            errors.append(
                f"depth: closeout complete requires angle {aid} done "
                f"(got {res.get('result')!r})"
            )
    for aid in results:
        if aid not in plan_ids:
            errors.append(
                f"depth: actual_angle_results angle {aid} not in request.angle_plan"
            )

    min_pct = policy.get("min_deep_read_loc_percent") or 0
    if min_pct:
        for sid, st in report["scope"].items():
            if st["loc"] and st["coverage_pct"] < min_pct:
                errors.append(
                    f"depth: scope {sid} deep-read line coverage "
                    f"{st['coverage_pct']:.1f}% < required {min_pct}%"
                )
    top_n = policy.get("top_n_deep_read") or 0
    if top_n:
        top_pct = policy.get("top_file_deep_read_percent", 50)
        for sid, st in report["scope"].items():
            ranked = sorted(st["files"], key=lambda row: (-row["lines"], row["path"]))[:top_n]
            for f in ranked:
                if f["lines"] and f["pct"] < top_pct:
                    errors.append(
                        f"depth: scope {sid} top file {f['path']} deep-read coverage "
                        f"{f['pct']:.1f}% < required {top_pct}%"
                    )

    if policy.get("structured_independent_review"):
        for record in findings:
            fid = record.get("id")
            ind = record.get("independent_review")
            if not isinstance(ind, dict):
                errors.append(
                    f"depth: finding {fid} missing structured independent_review"
                )
                continue
            if ind.get("verdict") not in schema.INDEPENDENT_REVIEW_VERDICTS:
                errors.append(
                    f"depth: finding {fid} independent_review.verdict missing or invalid"
                )
            if not isinstance(ind.get("method"), str) or not ind["method"].strip():
                errors.append(
                    f"depth: finding {fid} independent_review.method is required"
                )
            rechecks = ind.get("rechecks")
            if not isinstance(rechecks, list) or not rechecks:
                errors.append(
                    f"depth: finding {fid} independent_review.rechecks is required"
                )

    if policy.get("audit_required"):
        _check_audit(root, number, request, policy, report, errors)


# --------------------------------------------------------------------------- journal


def read_journal(root, number):
    path = journal_path(root, number)
    if not path.is_file():
        return [], []
    entries = []
    errors = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f"journal round-{number} line {lineno}: invalid JSON: {exc}")
            continue
        if not isinstance(entry, dict):
            errors.append(f"journal round-{number} line {lineno}: entry must be a JSON object")
            continue
        entries.append(entry)
    return entries, errors


def append_journal(root, number, entry):
    path = journal_path(root, number)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False, sort_keys=True) + "\n")
    return path

