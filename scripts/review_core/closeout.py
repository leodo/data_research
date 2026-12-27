"""Generic new-format closeout validation (review-harness core).

Extracted verbatim from ApexTrade ``scripts/check_review_closeout.py``
(Phase 3; owner approved the standalone repo location 2026-12-13).
Domain-agnostic: validates one structured round (request-round-N.toml +
logs/round-N.toml + findings/ + state.toml + review.config.toml) against
the frozen schema and the Phase 1 hardening rules (owner approval
2026-12-13, fixes F-357/F-358): bidirectional scope coverage, state
cross-checks, adapter-config gate enforcement, non-empty command_results.

Consumers that still carry legacy markdown rounds keep their legacy
validation consumer-side and pass it to :func:`check_round_generic`.

Contract: review_core.schema (v1/v2); origin-repo design doc §4/§5.

v0.2.0 depth enforcement (owner approval 2026-12-13, after the stock_trade_stat
R1 depth gap): when ``review.config.toml`` carries ``depth_policy`` with
``enabled = true`` and the checked round is at/after ``from_round``, closeout
additionally enforces measurable review depth: per-scope file inventory vs
``files_reviewed`` coverage, citation existence/line-bound checks against the
``min_citations_per_scope`` floor, and per-finding ``independent_review``
records when ``require_independent_review`` is set. All depth rules are
additive: with the policy absent or disabled, behavior is unchanged.
"""

from __future__ import annotations

import datetime
import re
from collections import Counter
from pathlib import Path

from review_core import depth, schema

ENFORCE_NEW_FORMAT_FROM = 27  # owner ruling Q2: legacy markdown rounds end at R26
CONFIG_RELPATH = "review.config.toml"
CITATION_PATTERN = re.compile(r"([A-Za-z0-9_][A-Za-z0-9_./\\-]*\.[A-Za-z0-9]+):(\d+)")


def load_new_format_record(path, kind, errors):
    """Validate one new-format TOML record; returns the parsed table or None."""
    problems = schema.validate_file(kind, path)
    errors.extend(problems)
    if problems:
        return None
    return schema.load_toml(path)


def check_round_new_format(root, number):
    """Validate a new-format round (request-round-N.toml present).

    Cross-record rules (Phase 1 hardening per owner approval 2026-12-13,
    fixes F-357/F-358): scope coverage is enforced bidirectionally against
    the request; state.toml is cross-checked when it describes this round;
    adapter-config close gates must be reported as passed; command_results
    must not be empty. Legacy-equivalent rules retained: open findings block
    `complete`, `snapshot` needs an actual gap, and `recorded`/`snapshot`
    require reasons (schema level).
    """
    root = Path(root)
    base = root / "docs" / "review"
    errors = []
    request = load_new_format_record(
        base / f"request-round-{number}.toml", "request", errors
    )
    round_log = load_new_format_record(
        base / "logs" / f"round-{number}.toml", "round-log", errors
    )
    state = None
    state_path = base / "state.toml"
    if state_path.is_file():
        state = load_new_format_record(state_path, "state", errors)
    config = None
    config_path = root / CONFIG_RELPATH
    if config_path.is_file():
        config = load_new_format_record(config_path, "config", errors)

    all_records = []
    findings = []
    findings_dir = base / "findings"
    if findings_dir.is_dir():
        for path in sorted(findings_dir.glob("F-*.toml")):
            record = load_new_format_record(path, "finding", errors)
            if record is not None:
                all_records.append(record)
                if record.get("round") == number:
                    findings.append(record)

    counts = Counter()
    open_count = 0
    outcome = None
    if request is not None and round_log is not None:
        if request.get("review_id") != f"R{number}":
            errors.append("request: review_id does not match the requested round")
        if round_log.get("review_id") != request.get("review_id"):
            errors.append("round-log: review_id mismatch with request")
        declared = {
            row.get("scope_id")
            for row in request.get("scope_map", [])
            if isinstance(row, dict)
        }
        for record in findings:
            if record.get("scope_id") not in declared:
                errors.append(f"{record.get('id')}: finding scope must be declared in request")
            severity = record.get("severity")
            if severity in ("P0", "P1", "P2", "P3"):
                counts[severity] += 1
            if record.get("status") in schema.OPEN_FINDING_STATUSES:
                open_count += 1
        closeout_block = round_log.get("closeout") or {}
        outcome = closeout_block.get("type")
        scope_results = round_log.get("actual_scope_results", [])
        command_results = round_log.get("command_results", [])

        # F-357: bidirectional scope coverage against the request.
        reported = {
            row.get("scope_id")
            for row in scope_results
            if isinstance(row, dict)
        }
        for scope_id in sorted(declared - reported):
            errors.append(f"closeout: scope {scope_id} declared in request but not reported")
        for scope_id in sorted(reported - declared):
            errors.append(f"closeout: scope {scope_id} reported but not declared in request")

        # F-357: gates must actually have been run and passed.
        if not command_results:
            errors.append("closeout: command_results must not be empty")
        passed_commands = {
            row.get("command")
            for row in command_results
            if isinstance(row, dict) and row.get("result") == "passed"
        }
        if config is not None:
            config_gates = [
                gate
                for gate in (config.get("gate_commands") or {}).get("close", [])
                if isinstance(gate, str)
            ]
            for gate in config_gates:
                if gate not in passed_commands:
                    errors.append(f"closeout: config gate not reported as passed: {gate}")

        if outcome == "complete":
            if open_count:
                errors.append("closeout: open finding prevents complete closure")
            if any(row.get("result") != "done" for row in scope_results):
                errors.append("closeout: complete requires every scope done")
            if any(row.get("result") != "passed" for row in command_results):
                errors.append("closeout: complete requires every gate passed")
        elif outcome == "snapshot":
            if not (
                open_count
                or any(row.get("result") == "deferred" for row in scope_results)
                or any(row.get("result") != "passed" for row in command_results)
            ):
                errors.append(
                    "closeout: snapshot requires an actual open finding, scope, or gate"
                )

        # F-358: cross-check state.toml when it describes this round.
        if state is not None and state.get("current_round") == number:
            if state.get("closeout_type") != outcome:
                errors.append("state: closeout_type does not match the round-log closeout type")
            if state.get("stage") != "closed":
                errors.append("state: stage must be closed when the current round closes")
            cached = state.get("open_counts") or {}
            computed = {"p0": 0, "p1": 0, "p2": 0, "p3": 0}
            for record in all_records:
                if record.get("status") in schema.OPEN_FINDING_STATUSES:
                    severity = record.get("severity")
                    if severity in ("P0", "P1", "P2", "P3"):
                        computed[severity.lower()] += 1
            if any(cached.get(key) != value for key, value in computed.items()):
                errors.append(
                    f"state: open_counts drift (cached {cached} != computed {computed})"
                )

        # v0.2.0: config-gated depth enforcement (no-op when policy is off).
        check_depth(root, number, request, round_log, config, findings, errors)

    if errors:
        return 1, "\n".join(errors)
    totals = ", ".join(f"{level}={counts[level]}" for level in ("P0", "P1", "P2", "P3"))
    return 0, f"R{number} {outcome}: {sum(counts.values())} findings ({totals}), {open_count} open"


def _depth_policy_for(config, number):
    """Return the active depth policy for ``number``, or None (policy off)."""
    if config is None:
        return None
    policy = config.get("depth_policy")
    if not isinstance(policy, dict) or policy.get("enabled") is not True:
        return None
    from_round = policy.get("from_round", 1)
    if type(from_round) is not int or number < from_round:
        return None
    return policy


def _enumerate_inventory(root, globs):
    """Machine-enumerate the scope inventory: relative POSIX paths of matched files."""
    files = set()
    for pattern in globs:
        for path in root.glob(pattern):
            if path.is_file():
                files.add(path.relative_to(root).as_posix())
    return files


def _file_line_count(root, rel_path):
    path = root / rel_path
    if not path.is_file():
        return None
    try:
        with open(path, "rb") as handle:
            return sum(1 for _ in handle)
    except OSError:
        return None


def check_depth(root, number, request, round_log, config, findings, errors):
    """v0.2.0 depth rules; no-ops when the config policy is absent/disabled."""
    policy = _depth_policy_for(config, number)
    if policy is None:
        return
    prefix = "depth"
    min_coverage = policy.get("min_scope_file_coverage_percent", 0)
    min_citations = policy.get("min_citations_per_scope", 0)
    require_review = policy.get("require_independent_review", False)
    scope_rows = {
        row.get("scope_id"): row
        for row in request.get("scope_map", [])
        if isinstance(row, dict)
    }
    result_rows = {
        row.get("scope_id"): row
        for row in round_log.get("actual_scope_results", [])
        if isinstance(row, dict)
    }
    for scope_id, scope in sorted(scope_rows.items()):
        result = result_rows.get(scope_id)
        if result is None:
            continue  # bidirectional coverage already reported the gap
        inventory = scope.get("inventory")
        if not isinstance(inventory, dict) or not inventory.get("globs"):
            errors.append(
                f"{prefix}: scope {scope_id} has no inventory "
                f"(run: cli inventory --scope {scope_id} --globs <patterns>)"
            )
            continue
        reviewed = result.get("files_reviewed")
        if not schema._is_str_list(reviewed) or not reviewed:
            errors.append(
                f"{prefix}: scope {scope_id} actual_scope_results missing files_reviewed"
            )
            continue
        inventory_files = _enumerate_inventory(root, inventory["globs"])
        if not inventory_files:
            errors.append(
                f"{prefix}: scope {scope_id} inventory globs matched zero files"
            )
            continue
        for rel in reviewed:
            if rel not in inventory_files:
                errors.append(
                    f"{prefix}: scope {scope_id} files_reviewed path not in inventory "
                    f"or missing on disk: {rel}"
                )
        covered = len(set(reviewed) & inventory_files)
        percent = covered * 100 / len(inventory_files)
        if min_coverage and percent < min_coverage:
            errors.append(
                f"{prefix}: scope {scope_id} file coverage {percent:.1f}% "
                f"< required {min_coverage}%"
            )
        if min_citations:
            cited_files = set()
            texts = list(result.get("citations") or []) + [result.get("evidence") or ""]
            for text in texts:
                for match in CITATION_PATTERN.finditer(text):
                    rel = match.group(1).replace("\\", "/")
                    line = int(match.group(2))
                    total = _file_line_count(root, rel)
                    if total is None:
                        errors.append(
                            f"{prefix}: scope {scope_id} citation file not found: {rel}"
                        )
                    elif line > total:
                        errors.append(
                            f"{prefix}: scope {scope_id} citation {rel}:{line} "
                            f"beyond EOF ({total} lines)"
                        )
                    else:
                        cited_files.add(rel)
            if len(cited_files) < min_citations:
                errors.append(
                    f"{prefix}: scope {scope_id} distinct cited files "
                    f"{len(cited_files)} < required {min_citations}"
                )
    if require_review:
        for record in findings:
            independent = record.get("independent_review")
            finding_id = record.get("id")
            if not isinstance(independent, dict):
                errors.append(
                    f"{prefix}: finding {finding_id} missing independent_review "
                    "(depth_policy.require_independent_review)"
                )
                continue
            for key in ("reviewer", "conclusion"):
                value = independent.get(key)
                if not isinstance(value, str) or not value.strip():
                    errors.append(
                        f"{prefix}: finding {finding_id} independent_review.{key} "
                        "must be nonempty text"
                    )
            at_utc = independent.get("at_utc")
            if not isinstance(at_utc, (datetime.datetime, datetime.date)) and not (
                isinstance(at_utc, str) and at_utc.strip()
            ):
                errors.append(
                    f"{prefix}: finding {finding_id} independent_review.at_utc missing"
                )

    # v0.3.0: angle plan, evidence ledger, quota, sampled audit, structured
    # independent review.  No-ops unless the policy carries a v0.3 knob.
    depth.check_depth_v3(root, number, request, round_log, config, policy, findings, errors)


def check_round_generic(root, number, legacy_validator=None):
    """Dispatch one round: new format when the structured request exists.

    ``legacy_validator`` (optional) is a callable ``(root, number) ->
    (exit_code, message)`` used for rounds below ENFORCE_NEW_FORMAT_FROM
    that have no structured request; consumers keep their legacy markdown
    validation there. Without a legacy validator, such rounds fail with an
    explicit "no structured request" error.
    """
    root = Path(root)
    base = root / "docs" / "review"
    if (base / f"request-round-{number}.toml").is_file():
        return check_round_new_format(root, number)
    if number >= ENFORCE_NEW_FORMAT_FROM:
        return 1, (
            f"R{number}: new-format request-round-{number}.toml is required "
            f"(owner ruling Q2: legacy markdown rounds end at R{ENFORCE_NEW_FORMAT_FROM - 1})"
        )
    if legacy_validator is None:
        return 1, (
            f"R{number}: no structured request at "
            f"{base / f'request-round-{number}.toml'} "
            "(new-format only; legacy dispatch is consumer-side)"
        )
    return legacy_validator(root, number)
