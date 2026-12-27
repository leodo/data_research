"""Positive and negative tests for review_core.schema (T0.2, FROZEN v1)."""

import copy
import tempfile
import unittest
from datetime import date
from pathlib import Path

from review_core import schema


def valid_state():
    return {
        "schema_version": 1,
        "review_protocol": "deep-v1",
        "current_round": 25,
        "stage": "reviewing",
        "closeout_type": None,
        "active_work_package": "R25-WP02",
        "last_updated_utc": "2026-12-20T09:00:00Z",
        "open_counts": {"p0": 0, "p1": 1, "p2": 6, "p3": 41},
    }


def valid_request():
    return {
        "schema_version": 1,
        "review_id": "R25",
        "created_utc": "2026-12-20T09:00:00Z",
        "trigger": "phase gate review",
        "review_type": "gate",
        "baseline": "adb3fb23",
        "scope_map": [
            {
                "scope_id": "S01",
                "description": "gate main path",
                "entry_criteria": "state recorded",
                "exit_criteria": "closeout recorded",
                "required_commands": ["just test"],
                "risk_level": "low",
                "status": "done",
            }
        ],
        "closeout_policy": {"allow_open_items": True, "archive": True},
    }


def valid_finding():
    return {
        "schema_version": 1,
        "id": "F-357",
        "round": 25,
        "scope_id": "S01",
        "domain": "backtest",
        "severity": "P2",
        "title": "example finding",
        "status": "record-only",
        "discovered_utc": "2026-12-20T10:00:00Z",
        "evidence": ["crates/apex-backtest/src/lib.rs:1"],
        "owner_scope": "backtest-maintainers",
        "review_after": date(2026, 12, 31),
        "disposition_notes": "awaiting owner",
    }


def valid_checkpoint():
    return {
        "schema_version": 1,
        "work_package_id": "R25-WP02",
        "review_id": "R25",
        "stage": "reviewing",
        "scope_id": "S01",
        "time_budget_utc": "2026-12-20T09:00:00Z/2026-12-20T11:00:00Z",
        "in_scope": ["S01 main path"],
        "out_of_scope": ["live CTP"],
        "evidence": ["docs/review/logs/round-25.md:3"],
        "unverified": [],
        "next_action": "intake F-357",
    }


def valid_round_log():
    return {
        "schema_version": 1,
        "round": 25,
        "review_id": "R25",
        "actual_scope_results": [
            {"scope_id": "S01", "result": "done", "evidence": "checkpoint RS:5"}
        ],
        "command_results": [
            {"command": "just test", "result": "passed", "evidence": "log:1"}
        ],
        "closeout": {
            "type": "recorded",
            "closed_utc": "2026-12-20T12:00:00Z",
            "deferred_items": [],
            "reasons": "record-only round; fixes await owner authorization",
        },
    }


def valid_config():
    return {
        "schema_version": 1,
        "project": "apextrade",
        "gate_commands": {"close": ["just docs-check"]},
        "checklist_refs": ["docs/plans/project-review-prompt.md"],
        "reviewer_roles": [{"role": "repository-maintainers", "sessions": "independent"}],
        "authorization": {"remediation_requires": "owner"},
        "gate_policy": {"complete_requires": ["all-scopes-done", "p0p1-terminal"]},
    }


HAPPY = {
    "state": valid_state,
    "request": valid_request,
    "finding": valid_finding,
    "checkpoint": valid_checkpoint,
    "round-log": valid_round_log,
    "config": valid_config,
}


class HappyPathTests(unittest.TestCase):
    def test_every_kind_accepts_its_valid_record(self):
        for kind, factory in HAPPY.items():
            with self.subTest(kind=kind):
                self.assertEqual(schema.validate(kind, factory()), [])

    def test_unknown_kind_is_rejected(self):
        self.assertTrue(schema.validate("ledger", {}))

    def test_non_table_is_rejected(self):
        for kind in HAPPY:
            with self.subTest(kind=kind):
                self.assertTrue(schema.validate(kind, ["not", "a", "table"]))


class FailClosedTests(unittest.TestCase):
    def assertRejected(self, kind, record, message):
        errors = schema.validate(kind, record)
        self.assertTrue(
            any(message in error for error in errors),
            f"expected {message!r} in {errors}",
        )

    def test_wrong_schema_version_is_rejected(self):
        for kind, factory in HAPPY.items():
            record = factory()
            record["schema_version"] = 99
            with self.subTest(kind=kind):
                self.assertRejected(kind, record, "schema_version")

    def test_v3_records_are_supported(self):
        for kind, factory in HAPPY.items():
            record = factory()
            record["schema_version"] = 3
            with self.subTest(kind=kind):
                self.assertEqual(schema.validate(kind, record), [])

    def test_v1_records_remain_supported(self):
        # All HAPPY factories emit schema_version = 1 and stay valid.
        for kind, factory in HAPPY.items():
            with self.subTest(kind=kind):
                self.assertEqual(factory()["schema_version"], 1)
                self.assertEqual(schema.validate(kind, factory()), [])

    def test_v2_state_closeout_requires_closed_stage(self):
        record = valid_state()
        record["schema_version"] = 2
        record["stage"] = "reviewing"
        record["closeout_type"] = "recorded"
        self.assertRejected("state", record, "v2 non-null closeout_type requires stage closed")
        # The same combination stays legal under v1.
        record["schema_version"] = 1
        self.assertEqual(schema.validate("state", record), [])

    def test_v2_round_log_requires_nonempty_command_results(self):
        record = valid_round_log()
        record["schema_version"] = 2
        record["command_results"] = []
        self.assertRejected("round-log", record, "v2 command_results must not be empty")
        record["schema_version"] = 1
        self.assertEqual(schema.validate("round-log", record), [])

    def test_unknown_key_is_rejected(self):
        record = valid_state()
        record["dashboard_url"] = "x"
        self.assertRejected("state", record, "unknown keys")

    def test_state_invalid_stage_and_open_counts(self):
        record = valid_state()
        record["stage"] = "reviewing-forever"
        self.assertRejected("state", record, "stage must be one of")
        record = valid_state()
        record["open_counts"] = {"p0": 0, "p1": 1}
        self.assertRejected("state", record, "open_counts")
        record = valid_state()
        record["open_counts"]["p2"] = -1
        self.assertRejected("state", record, "nonnegative")

    def test_state_closed_requires_closeout_type(self):
        record = valid_state()
        record["stage"] = "closed"
        self.assertRejected("state", record, "closeout_type")

    def test_state_negative_round_is_rejected(self):
        record = valid_state()
        record["current_round"] = 0
        self.assertRejected("state", record, "current_round")

    def test_request_bad_review_id_and_baseline(self):
        record = valid_request()
        record["review_id"] = "round-25"
        self.assertRejected("request", record, "review_id")
        record = valid_request()
        record["baseline"] = "not-hex!"
        self.assertRejected("request", record, "baseline")

    def test_request_empty_scope_map_and_duplicate_scope(self):
        record = valid_request()
        record["scope_map"] = []
        self.assertRejected("request", record, "nonempty")
        record = valid_request()
        record["scope_map"].append(dict(record["scope_map"][0]))
        self.assertRejected("request", record, "duplicate scope_map scope_id S01")

    def test_request_scope_row_missing_fields(self):
        record = valid_request()
        del record["scope_map"][0]["exit_criteria"]
        record["scope_map"][0]["risk_level"] = "urgent"
        self.assertRejected("request", record, "exit_criteria")
        self.assertRejected("request", record, "risk_level")

    def test_request_closeout_policy_shape(self):
        record = valid_request()
        record["closeout_policy"] = {"allow_open_items": "yes"}
        self.assertRejected("request", record, "closeout_policy")

    def test_finding_id_and_severity(self):
        record = valid_finding()
        record["id"] = "finding-357"
        self.assertRejected("finding", record, "id must match")
        record = valid_finding()
        record["severity"] = "P9"
        self.assertRejected("finding", record, "severity")

    def test_finding_empty_evidence_is_rejected(self):
        record = valid_finding()
        record["evidence"] = []
        self.assertRejected("finding", record, "evidence")

    def test_finding_queued_requires_done_definition(self):
        record = valid_finding()
        record["status"] = "queued"
        self.assertRejected("finding", record, "done_definition")
        record["done_definition"] = "fixed and verified"
        self.assertEqual(schema.validate("finding", record), [])

    def test_finding_closed_requires_verification(self):
        record = valid_finding()
        record.update(status="closed", done_definition="d")
        self.assertRejected("finding", record, "verification")

    def test_finding_record_only_requires_toml_date(self):
        record = valid_finding()
        record["review_after"] = "2026-12-31"
        self.assertRejected("finding", record, "review_after")

    def test_finding_wontfix_requires_notes(self):
        record = valid_finding()
        record.update(status="wontfix", review_after=None)
        del record["disposition_notes"]
        self.assertRejected("finding", record, "disposition_notes")

    def test_finding_independent_review_shape(self):
        record = valid_finding()
        record["independent_review"] = {"reviewer": "x"}
        self.assertRejected("finding", record, "independent_review")

    def test_checkpoint_work_package_pattern(self):
        record = valid_checkpoint()
        record["work_package_id"] = "WP02"
        self.assertRejected("checkpoint", record, "work_package_id")

    def test_checkpoint_empty_evidence_and_missing_next_action(self):
        record = valid_checkpoint()
        record["evidence"] = []
        self.assertRejected("checkpoint", record, "evidence")
        record = valid_checkpoint()
        del record["next_action"]
        self.assertRejected("checkpoint", record, "next_action")

    def test_round_log_result_enums(self):
        record = valid_round_log()
        record["actual_scope_results"][0]["result"] = "finished"
        self.assertRejected("round-log", record, "done or deferred")
        record = valid_round_log()
        record["command_results"][0]["result"] = "ok"
        self.assertRejected("round-log", record, "passed, failed, or not-run")

    def test_round_log_recorded_requires_reasons(self):
        record = valid_round_log()
        del record["closeout"]["reasons"]
        self.assertRejected("round-log", record, "requires reasons")

    def test_config_gate_commands_shape(self):
        record = valid_config()
        record["gate_commands"] = {"close": "just docs-check"}
        self.assertRejected("config", record, "gate_commands")

    def test_mutation_does_not_leak_between_validations(self):
        first = valid_request()
        schema.validate("request", first)
        second = copy.deepcopy(first)
        self.assertEqual(schema.validate("request", second), [])


class FileTests(unittest.TestCase):
    def write(self, name, text):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = directory / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_validate_file_reports_prefixed_errors(self):
        path = self.write(
            "state.toml",
            'schema_version = 2\nreview_protocol = "deep-v1"\n',
        )
        errors = schema.validate_file("state", path)
        self.assertTrue(errors)
        self.assertTrue(all(error.startswith("state.toml:") for error in errors))

    def test_validate_file_rejects_broken_toml(self):
        path = self.write("finding.toml", "schema_version = 1\n[[broken\n")
        errors = schema.validate_file("finding", path)
        self.assertTrue(any("finding.toml:" in error for error in errors))

    def test_load_toml_parses_dates(self):
        path = self.write(
            "finding.toml",
            "schema_version = 1\nreview_after = 2026-12-31\n",
        )
        self.assertEqual(schema.load_toml(path)["review_after"], date(2026, 12, 31))


class DepthFieldTests(unittest.TestCase):
    """v0.2.0 additive depth fields: optional, fail-closed, enums untouched."""

    def assertValid(self, kind, record):
        self.assertEqual(schema.validate(kind, record), [])

    def assertRejected(self, kind, record, needle):
        problems = schema.validate(kind, record)
        self.assertTrue(problems, f"expected rejection containing {needle!r}")
        self.assertIn(needle, "\n".join(problems))

    def test_depth_fields_absent_stays_valid(self):
        self.assertValid("request", valid_request())
        self.assertValid("round-log", valid_round_log())
        self.assertValid("checkpoint", valid_checkpoint())
        self.assertValid("config", valid_config())

    def test_scope_inventory_valid(self):
        request = valid_request()
        request["scope_map"][0]["inventory"] = {
            "globs": ["src/example/**/*.rs"],
            "file_count": 3,
            "loc": 400,
        }
        self.assertValid("request", request)

    def test_scope_inventory_empty_globs_rejected(self):
        request = valid_request()
        request["scope_map"][0]["inventory"] = {
            "globs": [],
            "file_count": 0,
            "loc": 0,
        }
        self.assertRejected("request", request, "globs")

    def test_scope_inventory_negative_count_rejected(self):
        request = valid_request()
        request["scope_map"][0]["inventory"] = {
            "globs": ["src/**/*.rs"],
            "file_count": -1,
            "loc": 0,
        }
        self.assertRejected("request", request, "file_count")

    def test_scope_inventory_unknown_key_rejected(self):
        request = valid_request()
        request["scope_map"][0]["inventory"] = {"globs": ["src/**/*.rs"], "total": 5}
        self.assertRejected("request", request, "unknown keys")

    def test_checkpoint_files_reviewed_must_be_list(self):
        checkpoint = valid_checkpoint()
        checkpoint["files_reviewed"] = "src/example.rs"
        self.assertRejected("checkpoint", checkpoint, "files_reviewed")

    def test_round_log_depth_fields(self):
        log = valid_round_log()
        log["actual_scope_results"][0]["files_reviewed"] = ["src/a.rs"]
        log["actual_scope_results"][0]["citations"] = ["src/a.rs:1"]
        self.assertValid("round-log", log)
        log["actual_scope_results"][0]["citations"] = "src/a.rs:1"
        self.assertRejected("round-log", log, "citations")

    def test_depth_policy_valid(self):
        config = valid_config()
        config["depth_policy"] = {
            "enabled": True,
            "from_round": 2,
            "min_scope_file_coverage_percent": 60,
            "min_citations_per_scope": 5,
            "require_independent_review": True,
        }
        self.assertValid("config", config)

    def test_depth_policy_enabled_must_be_bool(self):
        config = valid_config()
        config["depth_policy"] = {"enabled": "yes"}
        self.assertRejected("config", config, "enabled")

    def test_depth_policy_percent_range(self):
        config = valid_config()
        config["depth_policy"] = {
            "enabled": True,
            "min_scope_file_coverage_percent": 150,
        }
        self.assertRejected("config", config, "min_scope_file_coverage_percent")

    def test_depth_policy_negative_citations_rejected(self):
        config = valid_config()
        config["depth_policy"] = {"enabled": True, "min_citations_per_scope": -1}
        self.assertRejected("config", config, "min_citations_per_scope")

    def test_depth_policy_unknown_key_rejected(self):
        config = valid_config()
        config["depth_policy"] = {"enabled": True, "vibes": "high"}
        self.assertRejected("config", config, "unknown keys")


if __name__ == "__main__":
    unittest.main()
