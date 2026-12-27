"""Schema validation for review-harness instance artifacts (FROZEN v1).

Validates structure, enums, and cross-field rules for six record kinds:
state / request / finding / checkpoint / round-log / config.

The module is deliberately domain-agnostic: it never executes commands,
never reads project-specific semantics, and never imports ApexTrade modules.
Fail-closed: unknown keys, wrong types, missing required fields, and invalid
enum values are all errors. Validation returns a list of error strings;
an empty list means the record is valid.

Contract: docs/designs/review_system_generalization_design.md §4.
Version history:
- v1 (FROZEN, owner ruling 2026-12-13): initial five-record schema.
- v2 (owner approval 2026-12-13, Phase 1, fixes F-357/F-358): v1 records stay
  readable; v2 adds (a) state: non-null closeout_type requires stage "closed";
  (b) round-log: command_results must not be empty. New records use v2.
- v2 additive depth fields (owner approval 2026-12-13, harness v0.2.0, after
  the stock_trade_stat R1 depth gap): optional scope inventory, per-scope
  files_reviewed/citations, checkpoint files_reviewed, config depth_policy.
  All additive and optional: frozen enums and every existing record stay valid.
- v3 (review-harness v0.3.0, 2026-12-27, deep long-haul review): additive
  angle plan/result, angle_catalog, ledger atom + audit records, structured
  independent_review fields, checkpoint angle_id and depth_policy v3 keys.
  v1/v2 records stay readable; frozen enums are unchanged.
"""

from __future__ import annotations

import datetime
import re
import tomllib
from pathlib import Path

SCHEMA_VERSION = 3
SUPPORTED_SCHEMA_VERSIONS = frozenset({1, 2, 3})

STAGES = frozenset(
    {
        "idle",
        "planning",
        "preflight",
        "reviewing",
        "intake",
        "remediation",
        "verification",
        "archiving",
        "closed",
    }
)
CLOSEOUT_TYPES = frozenset({"complete", "recorded", "snapshot"})
SEVERITIES = frozenset({"P0", "P1", "P2", "P3"})
FINDING_STATUSES = frozenset(
    {
        "found",
        "intake-pending",
        "queued",
        "in-progress",
        "fixed-awaiting-verify",
        "verified",
        "closed",
        "wontfix",
        "accepted-risk",
        "record-only",
        "stale",
    }
)
# Statuses that still count as open work for closeout cross-checks.
# "verified" / "stale" / terminal decisions are not open.
OPEN_FINDING_STATUSES = frozenset(
    {
        "found",
        "intake-pending",
        "queued",
        "in-progress",
        "fixed-awaiting-verify",
        "record-only",
    }
)
REVIEW_TYPES = frozenset({"full", "gate", "reassessment", "pre-release", "special"})
RISK_LEVELS = frozenset({"low", "medium", "high"})
SCOPE_ROW_STATUSES = frozenset({"pending", "in-progress", "done", "deferred"})
REVIEW_MODES = frozenset(
    {"readonly", "readonly+build-test", "linked-smoke", "real-env"}
)
REVIEW_ID_PATTERN = re.compile(r"R\d+")
FINDING_ID_PATTERN = re.compile(r"F-\d+")
WORK_PACKAGE_PATTERN = re.compile(r"R\d+-WP\d+")
COMMIT_PATTERN = re.compile(r"[0-9a-f]{7,40}")

_STATE_KEYS = {
    "schema_version",
    "review_protocol",
    "current_round",
    "stage",
    "closeout_type",
    "active_work_package",
    "last_updated_utc",
    "open_counts",
}
_REQUEST_KEYS = {
    "schema_version",
    "review_id",
    "created_utc",
    "trigger",
    "review_type",
    "baseline",
    "scope_map",
    "angle_plan",
    "closeout_policy",
    "preflight",
}
_SCOPE_ROW_KEYS = {
    "scope_id",
    "description",
    "entry_criteria",
    "exit_criteria",
    "required_commands",
    "risk_level",
    "status",
    "inventory",
}
_INVENTORY_KEYS = {
    "globs",
    "file_count",
    "loc",
}
_PREFLIGHT_KEYS = {
    "branch",
    "git_status_digest",
    "review_mode",
    "documents_read",
    "commands_planned",
    "unverified_initial",
}
_FINDING_KEYS = {
    "schema_version",
    "id",
    "round",
    "scope_id",
    "domain",
    "severity",
    "title",
    "status",
    "discovered_utc",
    "done_definition",
    "verification",
    "owner_scope",
    "resume_checkpoint",
    "review_after",
    "contract_impact",
    "evidence",
    "disposition_notes",
    "independent_review",
}
_CHECKPOINT_KEYS = {
    "schema_version",
    "work_package_id",
    "review_id",
    "stage",
    "scope_id",
    "time_budget_utc",
    "in_scope",
    "out_of_scope",
    "evidence",
    "unverified",
    "next_action",
    "handoff",
    "files_reviewed",
    "angle_id",
}
_ROUND_LOG_KEYS = {
    "schema_version",
    "round",
    "review_id",
    "actual_scope_results",
    "actual_angle_results",
    "command_results",
    "closeout",
    "metrics_ref",
}
_CONFIG_KEYS = {
    "schema_version",
    "project",
    "gate_commands",
    "checklist_refs",
    "reviewer_roles",
    "authorization",
    "gate_policy",
    "scope_map_seed",
    "depth_policy",
    "angle_catalog",
}
_DEPTH_POLICY_KEYS = {
    "enabled",
    "from_round",
    "min_scope_file_coverage_percent",
    "min_citations_per_scope",
    "require_independent_review",
    "angle_plan_required",
    "ledger_required",
    "audit_required",
    "structured_independent_review",
    "min_deep_read_loc_percent",
    "top_n_deep_read",
    "top_file_deep_read_percent",
    "audit_sample_size",
}

ANGLE_QUOTA_FIELDS = (
    "atoms",
    "scopes",
    "deep_read_lines",
    "recomputations",
    "falsifications",
    "negatives",
)
ANGLE_PLAN_KEYS = {"angle_id", "name", "question", "scope_ids", "quota"}
ANGLE_CATALOG_KEYS = {"id", "name", "question", "probe_hint", "default_quota"}
ANGLE_RESULT_KEYS = {
    "angle_id",
    "result",
    "conclusion",
    "residual_risks",
    "what_would_change_mind",
    "evidence",
}
ANGLE_RESULT_STATUSES = frozenset({"done", "deferred"})

LEDGER_ATOM_KINDS = frozenset(
    {"deep_read", "recompute", "command", "falsification", "negative"}
)
_ATOM_BASE_KEYS = {
    "schema_version",
    "id",
    "round",
    "angle_id",
    "scope_id",
    "kind",
    "at_utc",
    "note",
}
_ATOM_KIND_KEYS = {
    "deep_read": {"target", "quote"},
    "recompute": {"claim", "method", "expected", "actual"},
    "command": {"command", "exit_code"},
    "falsification": {"hypothesis", "attempt", "outcome"},
    "negative": {"question", "checked", "result"},
}
FALSIFICATION_OUTCOMES = frozenset({"refuted", "survived", "inconclusive"})
ATOM_ID_PATTERN = re.compile(r"^\S+$")

INDEPENDENT_REVIEW_VERDICTS = frozenset(
    {"confirmed", "partially-confirmed", "rejected"}
)

_AUDIT_KEYS = {"schema_version", "round", "sample_size", "sample"}
_AUDIT_SAMPLE_KEYS = {"atom_id", "verdict", "reviewer", "note", "at_utc"}
AUDIT_VERDICTS = frozenset({"verified", "wrong"})


def _is_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_timestamp(value) -> bool:
    if isinstance(value, (datetime.datetime, datetime.date)):
        return True
    return _is_text(value)


def _is_str_list(value) -> bool:
    return isinstance(value, list) and all(_is_text(item) for item in value)


def _check_common(data: dict, errors: list, label: str) -> None:
    if not isinstance(data, dict):
        errors.append(f"{label}: record must be a TOML table")
        return
    if data.get("schema_version") not in SUPPORTED_SCHEMA_VERSIONS:
        errors.append(
            f"{label}: schema_version must be one of "
            f"{sorted(SUPPORTED_SCHEMA_VERSIONS)} (current: {SCHEMA_VERSION})"
        )


def _reject_unknown(data: dict, allowed: set, label: str, errors: list) -> None:
    unknown = set(data) - allowed
    if unknown:
        errors.append(f"{label}: unknown keys: {', '.join(sorted(unknown))}")


def _require_text(data: dict, field: str, label: str, errors: list) -> None:
    if not _is_text(data.get(field)):
        errors.append(f"{label}: missing {field}")


def _require_timestamp(data: dict, field: str, label: str, errors: list) -> None:
    if not _is_timestamp(data.get(field)):
        errors.append(f"{label}: {field} must be a TOML timestamp or nonempty string")


def _require_choice(data: dict, field: str, choices: frozenset, label: str, errors: list) -> None:
    value = data.get(field)
    if value not in choices:
        errors.append(f"{label}: {field} must be one of {sorted(choices)}, got {value!r}")


def _validate_scope_row(row, label: str, errors: list) -> None:
    if not isinstance(row, dict):
        errors.append(f"{label}: scope_map row must be a table")
        return
    _reject_unknown(row, _SCOPE_ROW_KEYS, label, errors)
    if not _is_text(row.get("scope_id")):
        errors.append(f"{label}: scope_map row missing scope_id")
    for field in ("description", "entry_criteria", "exit_criteria"):
        if not _is_text(row.get(field)):
            errors.append(f"{label}: scope_map row missing {field}")
    commands = row.get("required_commands")
    if not isinstance(commands, list) or not all(_is_text(item) for item in commands):
        errors.append(f"{label}: scope_map row required_commands must be an array of strings")
    _require_choice(row, "risk_level", RISK_LEVELS, label, errors)
    _require_choice(row, "status", SCOPE_ROW_STATUSES, label, errors)
    inventory = row.get("inventory")
    if inventory is not None:
        if not isinstance(inventory, dict):
            errors.append(f"{label}: scope_map row inventory must be a table")
        else:
            _reject_unknown(inventory, _INVENTORY_KEYS, label, errors)
            globs = inventory.get("globs")
            if not _is_str_list(globs) or not globs:
                errors.append(
                    f"{label}: scope inventory globs must be a nonempty array of strings"
                )
            for key in ("file_count", "loc"):
                if key in inventory and (
                    type(inventory[key]) is not int or inventory[key] < 0
                ):
                    errors.append(
                        f"{label}: scope inventory {key} must be a nonnegative integer"
                    )


def _validate_quota(value, label, errors):
    if not isinstance(value, dict):
        errors.append(f"{label}: quota must be a table")
        return
    unknown = set(value) - set(ANGLE_QUOTA_FIELDS)
    if unknown:
        errors.append(f"{label}: unknown quota keys: {', '.join(sorted(unknown))}")
    for key, val in value.items():
        if key in ANGLE_QUOTA_FIELDS and (type(val) is not int or val < 0):
            errors.append(f"{label}: quota {key} must be a nonnegative integer")


def _validate_angle_plan_row(row, label, errors):
    if not isinstance(row, dict):
        errors.append(f"{label}: angle_plan row must be a table")
        return
    _reject_unknown(row, ANGLE_PLAN_KEYS, label, errors)
    _require_text(row, "angle_id", label, errors)
    if "name" in row and not _is_text(row["name"]):
        errors.append(f"{label}: angle_plan name must be nonempty text")
    _require_text(row, "question", label, errors)
    if not _is_str_list(row.get("scope_ids")) or not row.get("scope_ids"):
        errors.append(f"{label}: angle_plan scope_ids must be a nonempty array of strings")
    if "quota" in row:
        _validate_quota(row["quota"], label, errors)


def _validate_angle_catalog_row(row, label, errors):
    if not isinstance(row, dict):
        errors.append(f"{label}: angle_catalog row must be a table")
        return
    _reject_unknown(row, ANGLE_CATALOG_KEYS, label, errors)
    _require_text(row, "id", label, errors)
    _require_text(row, "name", label, errors)
    _require_text(row, "question", label, errors)
    if "probe_hint" in row and not _is_text(row["probe_hint"]):
        errors.append(f"{label}: angle_catalog probe_hint must be nonempty text")
    if "default_quota" in row:
        _validate_quota(row["default_quota"], label, errors)


def _validate_angle_result_row(row, label, errors):
    if not isinstance(row, dict):
        errors.append(f"{label}: actual_angle_results row must be a table")
        return
    _reject_unknown(row, ANGLE_RESULT_KEYS, label, errors)
    _require_text(row, "angle_id", label, errors)
    _require_choice(row, "result", ANGLE_RESULT_STATUSES, label, errors)
    if not _is_text(row.get("evidence")):
        errors.append(f"{label}: actual_angle_results row missing evidence")
    if row.get("result") == "done" and not _is_text(row.get("conclusion")):
        errors.append(f"{label}: actual_angle_results done requires conclusion")
    if "conclusion" in row and not _is_text(row["conclusion"]):
        errors.append(f"{label}: actual_angle_results conclusion must be nonempty text")
    if "residual_risks" in row and not _is_str_list(row["residual_risks"]):
        errors.append(f"{label}: actual_angle_results residual_risks must be an array of strings")
    if "what_would_change_mind" in row and not _is_text(row["what_would_change_mind"]):
        errors.append(
            f"{label}: actual_angle_results what_would_change_mind must be nonempty text"
        )


def validate_state(data) -> list:
    errors = []
    _check_common(data, errors, "state")
    if not isinstance(data, dict):
        return errors
    _reject_unknown(data, _STATE_KEYS, "state", errors)
    _require_text(data, "review_protocol", "state", errors)
    round_value = data.get("current_round")
    if round_value is not None and (type(round_value) is not int or round_value < 1):
        errors.append("state: current_round must be a positive integer or null")
    _require_choice(data, "stage", STAGES, "state", errors)
    closeout_type = data.get("closeout_type")
    if closeout_type is not None and closeout_type not in CLOSEOUT_TYPES:
        errors.append(f"state: closeout_type must be one of {sorted(CLOSEOUT_TYPES)} or null")
    if data.get("stage") == "closed" and closeout_type is None:
        errors.append("state: closed stage requires closeout_type")
    if data.get("schema_version", 1) >= 2 and closeout_type is not None and data.get("stage") != "closed":
        errors.append("state: v2 non-null closeout_type requires stage closed")
    work_package = data.get("active_work_package")
    if work_package is not None and not _is_text(work_package):
        errors.append("state: active_work_package must be a nonempty string or null")
    _require_timestamp(data, "last_updated_utc", "state", errors)
    counts = data.get("open_counts")
    if not isinstance(counts, dict) or set(counts) != {"p0", "p1", "p2", "p3"}:
        errors.append("state: open_counts must have exactly keys p0, p1, p2, p3")
    elif not all(type(value) is int and value >= 0 for value in counts.values()):
        errors.append("state: open_counts values must be nonnegative integers")
    return errors


def validate_request(data) -> list:
    errors = []
    _check_common(data, errors, "request")
    if not isinstance(data, dict):
        return errors
    _reject_unknown(data, _REQUEST_KEYS, "request", errors)
    review_id = data.get("review_id")
    if not _is_text(review_id) or not REVIEW_ID_PATTERN.fullmatch(review_id):
        errors.append("request: review_id must match R<number>")
    _require_timestamp(data, "created_utc", "request", errors)
    _require_text(data, "trigger", "request", errors)
    _require_choice(data, "review_type", REVIEW_TYPES, "request", errors)
    baseline = data.get("baseline")
    if not _is_text(baseline) or not COMMIT_PATTERN.fullmatch(baseline):
        errors.append("request: baseline must be a 7-40 char lowercase hex identifier")
    scope_map = data.get("scope_map")
    if not isinstance(scope_map, list) or not scope_map:
        errors.append("request: scope_map must be a nonempty array")
    else:
        seen = set()
        for row in scope_map:
            _validate_scope_row(row, "request", errors)
            scope_id = row.get("scope_id") if isinstance(row, dict) else None
            if _is_text(scope_id):
                if scope_id in seen:
                    errors.append(f"request: duplicate scope_map scope_id {scope_id}")
                seen.add(scope_id)
    angle_plan = data.get("angle_plan")
    if angle_plan is not None:
        if not isinstance(angle_plan, list) or not angle_plan:
            errors.append("request: angle_plan must be a nonempty array of tables")
        else:
            seen_angles = set()
            for row in angle_plan:
                _validate_angle_plan_row(row, "request angle_plan", errors)
                angle_id = row.get("angle_id") if isinstance(row, dict) else None
                if _is_text(angle_id):
                    if angle_id in seen_angles:
                        errors.append(f"request: duplicate angle_plan angle_id {angle_id}")
                    seen_angles.add(angle_id)
    policy = data.get("closeout_policy")
    if not isinstance(policy, dict) or set(policy) != {"allow_open_items", "archive"}:
        errors.append("request: closeout_policy must have exactly allow_open_items and archive")
    elif not all(type(value) is bool for value in policy.values()):
        errors.append("request: closeout_policy values must be booleans")
    preflight = data.get("preflight")
    if preflight is not None:
        if not isinstance(preflight, dict):
            errors.append("request: preflight must be a table")
        else:
            _reject_unknown(preflight, _PREFLIGHT_KEYS, "request preflight", errors)
            _require_choice(preflight, "review_mode", REVIEW_MODES, "request preflight", errors)
            for field in ("documents_read", "commands_planned", "unverified_initial"):
                if field in preflight and not _is_str_list(preflight[field]):
                    errors.append(f"request preflight: {field} must be an array of strings")
    return errors


def validate_finding(data) -> list:
    errors = []
    label = "finding"
    _check_common(data, errors, label)
    if not isinstance(data, dict):
        return errors
    _reject_unknown(data, _FINDING_KEYS, label, errors)
    finding_id = data.get("id")
    if not _is_text(finding_id) or not FINDING_ID_PATTERN.fullmatch(finding_id):
        errors.append(f"{label}: id must match F<number>")
    round_value = data.get("round")
    if type(round_value) is not int or round_value < 1:
        errors.append(f"{label}: round must be a positive integer")
    _require_text(data, "scope_id", label, errors)
    _require_text(data, "domain", label, errors)
    _require_choice(data, "severity", SEVERITIES, label, errors)
    _require_text(data, "title", label, errors)
    _require_choice(data, "status", FINDING_STATUSES, label, errors)
    _require_timestamp(data, "discovered_utc", label, errors)
    evidence = data.get("evidence")
    if not _is_str_list(evidence) or not evidence:
        errors.append(f"{label}: evidence must be a nonempty array of strings")
    status = data.get("status")
    if status in ("queued", "in-progress", "fixed-awaiting-verify", "verified", "closed"):
        if not _is_text(data.get("done_definition")):
            errors.append(f"{label}: status {status} requires done_definition")
    if status == "closed" and not _is_text(data.get("verification")):
        errors.append("finding: status closed requires verification")
    if status in ("wontfix", "accepted-risk") and not _is_text(data.get("disposition_notes")):
        errors.append(f"{label}: status {status} requires disposition_notes")
    review_after = data.get("review_after")
    if status == "record-only":
        if not isinstance(review_after, datetime.date) or isinstance(review_after, datetime.datetime):
            errors.append("finding: status record-only requires review_after as a TOML date")
    elif review_after is not None and not isinstance(review_after, datetime.date):
        errors.append("finding: review_after must be a TOML date or null")
    for field in ("contract_impact",):
        if field in data and not _is_str_list(data[field]):
            errors.append(f"{label}: {field} must be an array of strings")
    independent = data.get("independent_review")
    if independent is not None:
        required = {"reviewer", "at_utc", "conclusion"}
        allowed = required | {"verdict", "method", "rechecks", "objections"}
        if (
            not isinstance(independent, dict)
            or not required <= set(independent)
            or set(independent) - allowed
        ):
            errors.append(
                f"{label}: independent_review must have reviewer, at_utc, conclusion "
                "(optional: verdict, method, rechecks, objections)"
            )
        else:
            _require_text(independent, "reviewer", f"{label} independent_review", errors)
            _require_timestamp(independent, "at_utc", f"{label} independent_review", errors)
            _require_text(independent, "conclusion", f"{label} independent_review", errors)
            verdict = independent.get("verdict")
            if verdict is not None and verdict not in INDEPENDENT_REVIEW_VERDICTS:
                errors.append(
                    f"{label} independent_review: verdict must be one of "
                    f"{sorted(INDEPENDENT_REVIEW_VERDICTS)}"
                )
            if "method" in independent and not _is_text(independent["method"]):
                errors.append(f"{label} independent_review: method must be nonempty text")
            if "objections" in independent and not _is_str_list(independent["objections"]):
                errors.append(
                    f"{label} independent_review: objections must be an array of strings"
                )
            if "rechecks" in independent:
                rechecks = independent["rechecks"]
                if not isinstance(rechecks, list):
                    errors.append(f"{label} independent_review: rechecks must be an array")
                else:
                    for row in rechecks:
                        if not isinstance(row, dict) or set(row) != {"claim", "how", "result"}:
                            errors.append(
                                f"{label} independent_review: rechecks rows need exactly "
                                "claim, how, result"
                            )
                            continue
                        for field in ("claim", "how", "result"):
                            _require_text(
                                row, field, f"{label} independent_review recheck", errors
                            )
    return errors


def validate_checkpoint(data) -> list:
    errors = []
    label = "checkpoint"
    _check_common(data, errors, label)
    if not isinstance(data, dict):
        return errors
    _reject_unknown(data, _CHECKPOINT_KEYS, label, errors)
    work_package = data.get("work_package_id")
    if not _is_text(work_package) or not WORK_PACKAGE_PATTERN.fullmatch(work_package):
        errors.append(f"{label}: work_package_id must match R<number>-WP<number>")
    review_id = data.get("review_id")
    if not _is_text(review_id) or not REVIEW_ID_PATTERN.fullmatch(review_id):
        errors.append(f"{label}: review_id must match R<number>")
    _require_choice(data, "stage", STAGES, label, errors)
    _require_text(data, "scope_id", label, errors)
    for field in ("in_scope", "out_of_scope"):
        if field in data and not _is_str_list(data[field]):
            errors.append(f"{label}: {field} must be an array of strings")
    evidence = data.get("evidence")
    if not _is_str_list(evidence) or not evidence:
        errors.append(f"{label}: evidence must be a nonempty array of strings")
    if "unverified" in data and not _is_str_list(data["unverified"]):
        errors.append(f"{label}: unverified must be an array of strings")
    if "files_reviewed" in data and not _is_str_list(data["files_reviewed"]):
        errors.append(f"{label}: files_reviewed must be an array of strings")
    if "angle_id" in data and not _is_text(data["angle_id"]):
        errors.append(f"{label}: angle_id must be nonempty text")
    _require_text(data, "next_action", label, errors)
    return errors


def validate_round_log(data) -> list:
    errors = []
    label = "round-log"
    _check_common(data, errors, label)
    if not isinstance(data, dict):
        return errors
    _reject_unknown(data, _ROUND_LOG_KEYS, label, errors)
    round_value = data.get("round")
    if type(round_value) is not int or round_value < 1:
        errors.append(f"{label}: round must be a positive integer")
    review_id = data.get("review_id")
    if not _is_text(review_id) or not REVIEW_ID_PATTERN.fullmatch(review_id):
        errors.append(f"{label}: review_id must match R<number>")
    scope_results = data.get("actual_scope_results")
    if not isinstance(scope_results, list) or not scope_results:
        errors.append(f"{label}: actual_scope_results must be a nonempty array")
    else:
        seen = set()
        for row in scope_results:
            if not isinstance(row, dict) or not _is_text(row.get("scope_id")):
                errors.append(f"{label}: actual_scope_results row missing scope_id")
                continue
            if row["scope_id"] in seen:
                errors.append(f"{label}: duplicate actual_scope_results row {row['scope_id']}")
            seen.add(row["scope_id"])
            if row.get("result") not in ("done", "deferred"):
                errors.append(f"{label}: actual_scope_results {row['scope_id']} result must be done or deferred")
            if not _is_text(row.get("evidence")):
                errors.append(f"{label}: actual_scope_results {row['scope_id']} missing evidence")
            for field in ("files_reviewed", "citations"):
                if field in row and not _is_str_list(row[field]):
                    errors.append(
                        f"{label}: actual_scope_results {row['scope_id']} {field} "
                        "must be an array of strings"
                    )
    angle_results = data.get("actual_angle_results")
    if angle_results is not None:
        if not isinstance(angle_results, list):
            errors.append(f"{label}: actual_angle_results must be an array")
        else:
            seen_angles = set()
            for row in angle_results:
                _validate_angle_result_row(row, f"{label} actual_angle_results", errors)
                angle_id = row.get("angle_id") if isinstance(row, dict) else None
                if _is_text(angle_id):
                    if angle_id in seen_angles:
                        errors.append(
                            f"{label}: duplicate actual_angle_results angle_id {angle_id}"
                        )
                    seen_angles.add(angle_id)
    command_results = data.get("command_results")
    if not isinstance(command_results, list):
        errors.append(f"{label}: command_results must be an array")
    elif data.get("schema_version", 1) >= 2 and not command_results:
        errors.append(f"{label}: v2 command_results must not be empty (F-357)")
    else:
        for row in command_results:
            if not isinstance(row, dict) or not _is_text(row.get("command")):
                errors.append(f"{label}: command_results row missing command")
                continue
            if row.get("result") not in ("passed", "failed", "not-run"):
                errors.append(
                    f"{label}: command_results {row['command']} result must be passed, failed, or not-run"
                )
            if not _is_text(row.get("evidence")):
                errors.append(f"{label}: command_results {row['command']} missing evidence")
    closeout = data.get("closeout")
    if not isinstance(closeout, dict):
        errors.append(f"{label}: missing closeout table")
    else:
        closeout_type = closeout.get("type")
        if closeout_type not in CLOSEOUT_TYPES:
            errors.append(
                f"{label}: closeout type must be one of {sorted(CLOSEOUT_TYPES)}, got {closeout_type!r}"
            )
        if closeout_type in ("recorded", "snapshot") and not _is_text(closeout.get("reasons")):
            errors.append(f"{label}: closeout {closeout_type} requires reasons")
        if "deferred_items" in closeout and not _is_str_list(closeout["deferred_items"]):
            errors.append(f"{label}: closeout deferred_items must be an array of strings")
    return errors


def validate_config(data) -> list:
    errors = []
    label = "config"
    _check_common(data, errors, label)
    if not isinstance(data, dict):
        return errors
    _reject_unknown(data, _CONFIG_KEYS, label, errors)
    _require_text(data, "project", label, errors)
    gate_commands = data.get("gate_commands")
    if gate_commands is not None:
        if not isinstance(gate_commands, dict) or not all(
            _is_text(key) and _is_str_list(value) for key, value in gate_commands.items()
        ):
            errors.append(f"{label}: gate_commands must map names to arrays of strings")
    for field in ("checklist_refs",):
        if field in data and not _is_str_list(data[field]):
            errors.append(f"{label}: {field} must be an array of strings")
    roles = data.get("reviewer_roles")
    if roles is not None:
        if not isinstance(roles, list):
            errors.append(f"{label}: reviewer_roles must be an array")
        else:
            for row in roles:
                if not isinstance(row, dict) or not _is_text(row.get("role")):
                    errors.append(f"{label}: reviewer_roles row missing role")
    authorization = data.get("authorization")
    if authorization is not None:
        if not isinstance(authorization, dict) or not all(
            _is_text(value) or type(value) is bool for value in authorization.values()
        ):
            errors.append(f"{label}: authorization values must be strings or booleans")
    gate_policy = data.get("gate_policy")
    if gate_policy is not None:
        if not isinstance(gate_policy, dict):
            errors.append(f"{label}: gate_policy must be a table")
        else:
            for key, value in gate_policy.items():
                if not _is_str_list(value):
                    errors.append(f"{label}: gate_policy {key} must be an array of strings")
    seed = data.get("scope_map_seed")
    if seed is not None and not isinstance(seed, list):
        errors.append(f"{label}: scope_map_seed must be an array")
    depth = data.get("depth_policy")
    if depth is not None:
        if not isinstance(depth, dict):
            errors.append(f"{label}: depth_policy must be a table")
        else:
            _reject_unknown(depth, _DEPTH_POLICY_KEYS, label, errors)
            if "enabled" in depth and type(depth["enabled"]) is not bool:
                errors.append(f"{label}: depth_policy.enabled must be a boolean")
            if "from_round" in depth and (
                type(depth["from_round"]) is not int or depth["from_round"] < 1
            ):
                errors.append(
                    f"{label}: depth_policy.from_round must be a positive integer"
                )
            percent = depth.get("min_scope_file_coverage_percent")
            if percent is not None and (
                type(percent) is not int or not 0 <= percent <= 100
            ):
                errors.append(
                    f"{label}: depth_policy.min_scope_file_coverage_percent "
                    "must be an integer 0-100"
                )
            citations = depth.get("min_citations_per_scope")
            if citations is not None and (
                type(citations) is not int or citations < 0
            ):
                errors.append(
                    f"{label}: depth_policy.min_citations_per_scope "
                    "must be a nonnegative integer"
                )
            if "require_independent_review" in depth and type(
                depth["require_independent_review"]
            ) is not bool:
                errors.append(
                    f"{label}: depth_policy.require_independent_review must be a boolean"
                )
            for key in (
                "angle_plan_required",
                "ledger_required",
                "audit_required",
                "structured_independent_review",
            ):
                if key in depth and type(depth[key]) is not bool:
                    errors.append(f"{label}: depth_policy.{key} must be a boolean")
            for key in ("min_deep_read_loc_percent", "top_file_deep_read_percent"):
                value = depth.get(key)
                if value is not None and (
                    type(value) is not int or not 0 <= value <= 100
                ):
                    errors.append(
                        f"{label}: depth_policy.{key} must be an integer 0-100"
                    )
            for key in ("top_n_deep_read", "audit_sample_size"):
                value = depth.get(key)
                if value is not None and (type(value) is not int or value < 0):
                    errors.append(
                        f"{label}: depth_policy.{key} must be a nonnegative integer"
                    )
    catalog = data.get("angle_catalog")
    if catalog is not None:
        if not isinstance(catalog, list):
            errors.append(f"{label}: angle_catalog must be an array")
        else:
            seen_catalog = set()
            for row in catalog:
                _validate_angle_catalog_row(row, f"{label} angle_catalog", errors)
                cid = row.get("id") if isinstance(row, dict) else None
                if _is_text(cid):
                    if cid in seen_catalog:
                        errors.append(f"{label}: duplicate angle_catalog id {cid}")
                    seen_catalog.add(cid)
    return errors


def validate_ledger_atom(data) -> list:
    """Validate one JSONL evidence atom (v0.3.0 depth ledger)."""
    errors = []
    label = "ledger-atom"
    _check_common(data, errors, label)
    if not isinstance(data, dict):
        return errors
    kind = data.get("kind")
    if kind not in LEDGER_ATOM_KINDS:
        errors.append(f"{label}: kind must be one of {sorted(LEDGER_ATOM_KINDS)}")
        return errors
    _reject_unknown(data, _ATOM_BASE_KEYS | _ATOM_KIND_KEYS[kind], label, errors)
    atom_id = data.get("id")
    if not _is_text(atom_id) or not ATOM_ID_PATTERN.fullmatch(atom_id):
        errors.append(f"{label}: id must be a token without whitespace")
    if type(data.get("round")) is not int or data["round"] < 1:
        errors.append(f"{label}: round must be a positive integer")
    _require_text(data, "angle_id", label, errors)
    _require_text(data, "scope_id", label, errors)
    if "at_utc" in data and not _is_timestamp(data["at_utc"]):
        errors.append(f"{label}: at_utc must be a timestamp or nonempty string")
    if "note" in data and not _is_text(data["note"]):
        errors.append(f"{label}: note must be nonempty text")
    for field in sorted(_ATOM_KIND_KEYS[kind]):
        if field not in data:
            errors.append(f"{label}: {kind} atom missing {field}")
    if kind == "deep_read":
        for field in ("target", "quote"):
            if field in data and not _is_text(data[field]):
                errors.append(f"{label}: deep_read {field} must be nonempty text")
    elif kind == "recompute":
        for field in ("claim", "method", "expected", "actual"):
            if field in data and not _is_text(data[field]):
                errors.append(f"{label}: recompute {field} must be nonempty text")
    elif kind == "command":
        if "command" in data and not _is_text(data["command"]):
            errors.append(f"{label}: command must be nonempty text")
        if "exit_code" in data and type(data["exit_code"]) is not int:
            errors.append(f"{label}: exit_code must be an integer")
    elif kind == "falsification":
        for field in ("hypothesis", "attempt"):
            if field in data and not _is_text(data[field]):
                errors.append(f"{label}: falsification {field} must be nonempty text")
        if "outcome" in data and data["outcome"] not in FALSIFICATION_OUTCOMES:
            errors.append(
                f"{label}: outcome must be one of {sorted(FALSIFICATION_OUTCOMES)}"
            )
    elif kind == "negative":
        for field in ("question", "checked", "result"):
            if field in data and not _is_text(data[field]):
                errors.append(f"{label}: negative {field} must be nonempty text")
    return errors


def validate_audit(data) -> list:
    """Validate one sampled-audit record (v0.3.0)."""
    errors = []
    label = "audit"
    _check_common(data, errors, label)
    if not isinstance(data, dict):
        return errors
    _reject_unknown(data, _AUDIT_KEYS, label, errors)
    round_value = data.get("round")
    if type(round_value) is not int or round_value < 1:
        errors.append(f"{label}: round must be a positive integer")
    size = data.get("sample_size")
    if type(size) is not int or size < 0:
        errors.append(f"{label}: sample_size must be a nonnegative integer")
    sample = data.get("sample")
    if not isinstance(sample, list):
        errors.append(f"{label}: sample must be an array")
        return errors
    if type(size) is int and size != len(sample):
        errors.append(f"{label}: sample_size must equal len(sample)")
    seen = set()
    for row in sample:
        if not isinstance(row, dict):
            errors.append(f"{label}: sample row must be a table")
            continue
        _reject_unknown(row, _AUDIT_SAMPLE_KEYS, f"{label} sample", errors)
        atom_id = row.get("atom_id")
        if not _is_text(atom_id):
            errors.append(f"{label} sample: missing atom_id")
        elif atom_id in seen:
            errors.append(f"{label}: duplicate sample atom_id {atom_id}")
        else:
            seen.add(atom_id)
        verdict = row.get("verdict")
        if verdict is not None:
            if verdict not in AUDIT_VERDICTS:
                errors.append(
                    f"{label}: verdict must be one of {sorted(AUDIT_VERDICTS)}"
                )
            _require_text(row, "reviewer", f"{label} sample", errors)
            _require_timestamp(row, "at_utc", f"{label} sample", errors)
        if "reviewer" in row and not _is_text(row["reviewer"]):
            errors.append(f"{label} sample: reviewer must be nonempty text")
        if "note" in row and not _is_text(row["note"]):
            errors.append(f"{label} sample: note must be nonempty text")
        if "at_utc" in row and not _is_timestamp(row["at_utc"]):
            errors.append(f"{label} sample: at_utc must be a timestamp or nonempty string")
    return errors


VALIDATORS = {
    "state": validate_state,
    "request": validate_request,
    "finding": validate_finding,
    "checkpoint": validate_checkpoint,
    "round-log": validate_round_log,
    "config": validate_config,
    "ledger-atom": validate_ledger_atom,
    "audit": validate_audit,
}


def validate(kind: str, data) -> list:
    """Validate one parsed record; returns a list of error strings."""
    validator = VALIDATORS.get(kind)
    if validator is None:
        return [f"unknown schema kind: {kind}"]
    return validator(data)


def load_toml(path):
    with open(path, "rb") as handle:
        return tomllib.load(handle)


def validate_file(kind: str, path) -> list:
    """Load and validate one TOML file; returns prefixed error strings."""
    try:
        data = load_toml(path)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return [f"{Path(path).name}: {exc}"]
    return [f"{Path(path).name}: {error}" for error in validate(kind, data)]
