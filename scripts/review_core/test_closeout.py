"""Tests for review_core.closeout (generic new-format closeout validation).

Ported from the origin repo's test_check_review_closeout.py (Phase 3
extraction); legacy deep-v1 markdown cases stay consumer-side.
"""

import re
import tempfile
import unittest
from pathlib import Path

from review_core import closeout

REQUEST_V2 = """schema_version = 1
review_id = "R25"
created_utc = "2026-12-20T09:00:00Z"
trigger = "phase gate review"
review_type = "gate"
baseline = "adb3fb23"

[[scope_map]]
scope_id = "S01"
description = "gate main path"
entry_criteria = "state recorded"
exit_criteria = "closeout recorded"
required_commands = ["just test"]
risk_level = "low"
status = "done"

[closeout_policy]
allow_open_items = true
archive = true
"""

ROUND_LOG_V2 = """schema_version = 1
round = 25
review_id = "R25"

[[actual_scope_results]]
scope_id = "S01"
result = "done"
evidence = "checkpoint RS-20261220-01:5"

[[command_results]]
command = "just test"
result = "passed"
evidence = "log:1"

[closeout]
type = "recorded"
closed_utc = "2026-12-20T12:00:00Z"
deferred_items = []
reasons = "record-only round"
"""

FINDING_V2 = """schema_version = 1
id = "F-357"
round = 25
scope_id = "S01"
domain = "backtest"
severity = "P2"
title = "example"
status = "record-only"
discovered_utc = "2026-12-20T10:00:00Z"
evidence = ["crates/x.rs:1"]
owner_scope = "backtest-maintainers"
review_after = 2026-12-31
disposition_notes = "awaiting owner"
"""


class CloseoutTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.write("docs/review/request-round-25.toml", REQUEST_V2)
        self.write("docs/review/logs/round-25.toml", ROUND_LOG_V2)
        self.write("docs/review/findings/F-357.toml", FINDING_V2)

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def read(self, relative):
        return (self.root / relative).read_text(encoding="utf-8")

    def test_recorded_round_derives_counts(self):
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 0)
        self.assertEqual(
            message, "R25 recorded: 1 findings (P0=0, P1=0, P2=1, P3=0), 1 open"
        )

    def test_r27_requires_new_format(self):
        status, message = closeout.check_round_generic(self.root, 27)
        self.assertEqual(status, 1)
        self.assertIn("new-format", message)
        self.assertIn("R26", message)

    def test_r26_without_legacy_validator_reports_missing_request(self):
        status, message = closeout.check_round_generic(self.root, 26)
        self.assertEqual(status, 1)
        self.assertIn("no structured request", message)

    def test_legacy_validator_receives_dispatch(self):
        status, message = closeout.check_round_generic(
            self.root,
            26,
            legacy_validator=lambda root, number: (0, f"legacy {number}"),
        )
        self.assertEqual(status, 0)
        self.assertEqual(message, "legacy 26")

    def test_unreported_declared_scope_blocks_closeout(self):
        request = self.read("docs/review/request-round-25.toml")
        self.write(
            "docs/review/request-round-25.toml",
            request
            + """
[[scope_map]]
scope_id = "S02"
description = "second scope"
entry_criteria = "e"
exit_criteria = "x"
required_commands = ["just test"]
risk_level = "low"
status = "done"
""",
        )
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("scope S02 declared in request but not reported", message)

    def test_reported_scope_must_be_declared(self):
        log = self.read("docs/review/logs/round-25.toml")
        self.write(
            "docs/review/logs/round-25.toml",
            log.replace(
                'scope_id = "S01"\nresult = "done"',
                'scope_id = "S99"\nresult = "done"',
            ),
        )
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("S99 reported but not declared in request", message)

    def test_empty_command_results_blocks_closeout(self):
        self.write(
            "docs/review/logs/round-25.toml",
            """schema_version = 1
round = 25
review_id = "R25"
command_results = []

[[actual_scope_results]]
scope_id = "S01"
result = "done"
evidence = "checkpoint: x"

[closeout]
type = "recorded"
closed_utc = "2026-12-20T12:00:00Z"
deferred_items = []
reasons = "record-only round"
""",
        )
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("command_results must not be empty", message)

    def test_state_cross_check_mismatches_are_rejected(self):
        self.write(
            "docs/review/state.toml",
            """schema_version = 1
review_protocol = "deep-v1"
current_round = 25
stage = "closed"
closeout_type = "complete"
last_updated_utc = "2026-12-20T12:00:00Z"
open_counts = { p0 = 0, p1 = 0, p2 = 0, p3 = 0 }
""",
        )
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("closeout_type does not match", message)
        self.assertIn("open_counts drift", message)

    def test_state_cross_check_passes_when_consistent(self):
        self.write(
            "docs/review/state.toml",
            """schema_version = 1
review_protocol = "deep-v1"
current_round = 25
stage = "closed"
closeout_type = "recorded"
last_updated_utc = "2026-12-20T12:00:00Z"
open_counts = { p0 = 0, p1 = 0, p2 = 1, p3 = 0 }
""",
        )
        status, _ = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 0)

    def test_config_gate_must_be_reported_passed(self):
        self.write(
            "review.config.toml",
            """schema_version = 2
project = "example"

[gate_commands]
close = ["just some-missing-gate"]
""",
        )
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn(
            "config gate not reported as passed: just some-missing-gate", message
        )

    def test_config_gate_satisfied_by_command_results(self):
        self.write(
            "review.config.toml",
            """schema_version = 2
project = "example"

[gate_commands]
close = ["just test"]
""",
        )
        status, _ = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 0)


REQUEST_DEPTH = """schema_version = 2
review_id = "R25"
created_utc = "2026-12-20T09:00:00Z"
trigger = "depth test"
review_type = "gate"
baseline = "adb3fb23"

[[scope_map]]
scope_id = "S01"
description = "example domain"
entry_criteria = "state recorded"
exit_criteria = "closeout recorded"
required_commands = ["just test"]
risk_level = "low"
status = "done"
inventory = { globs = ["src/example/*.rs"], file_count = 2, loc = 5 }

[closeout_policy]
allow_open_items = true
archive = true
"""

ROUND_LOG_DEPTH = """schema_version = 2
round = 25
review_id = "R25"

[[actual_scope_results]]
scope_id = "S01"
result = "done"
evidence = "checkpoint reference"
files_reviewed = ["src/example/a.rs", "src/example/b.rs"]
citations = ["src/example/a.rs:1", "src/example/b.rs:2"]

[[command_results]]
command = "just test"
result = "passed"
evidence = "log:1"

[closeout]
type = "recorded"
closed_utc = "2026-12-20T12:00:00Z"
deferred_items = []
reasons = "record-only round"
"""

FINDING_DEPTH = """schema_version = 2
id = "F-357"
round = 25
scope_id = "S01"
domain = "example"
severity = "P2"
title = "example"
status = "record-only"
discovered_utc = "2026-12-20T10:00:00Z"
evidence = ["src/example/a.rs:1"]
owner_scope = "example-maintainers"
review_after = 2026-12-31
disposition_notes = "awaiting owner"

[independent_review]
reviewer = "reviewer-session"
at_utc = "2026-12-20T11:00:00Z"
conclusion = "CONFIRMED"
"""

DEPTH_CONFIG = """schema_version = 2
project = "example"

[gate_commands]
close = ["just test"]

[depth_policy]
enabled = true
min_scope_file_coverage_percent = 60
min_citations_per_scope = 2
require_independent_review = true
"""


class DepthPolicyTests(unittest.TestCase):
    """v0.2.0 config-gated depth enforcement (closeout.check_depth)."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.write("src/example/a.rs", "fn a() {}\n// line two\n// line three\n")
        self.write("src/example/b.rs", "fn b() {}\n// line two\n")
        self.write("docs/review/request-round-25.toml", REQUEST_DEPTH)
        self.write("docs/review/logs/round-25.toml", ROUND_LOG_DEPTH)
        self.write("docs/review/findings/F-357.toml", FINDING_DEPTH)
        self.write("review.config.toml", DEPTH_CONFIG)

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def read(self, relative):
        return (self.root / relative).read_text(encoding="utf-8")

    def test_depth_happy_path_passes(self):
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 0, message)

    def test_policy_disabled_restores_legacy_behavior(self):
        self.write(
            "review.config.toml",
            self.read("review.config.toml").replace("enabled = true", "enabled = false"),
        )
        log = self.read("docs/review/logs/round-25.toml")
        log = log.replace(
            'files_reviewed = ["src/example/a.rs", "src/example/b.rs"]\n', ""
        )
        self.write("docs/review/logs/round-25.toml", log)
        status, _ = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 0)

    def test_from_round_defers_enforcement(self):
        self.write(
            "review.config.toml",
            self.read("review.config.toml").replace(
                "enabled = true", "enabled = true\nfrom_round = 26"
            ),
        )
        log = self.read("docs/review/logs/round-25.toml")
        for field in (
            'files_reviewed = ["src/example/a.rs", "src/example/b.rs"]\n',
            'citations = ["src/example/a.rs:1", "src/example/b.rs:2"]\n',
        ):
            log = log.replace(field, "")
        self.write("docs/review/logs/round-25.toml", log)
        status, _ = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 0)

    def test_missing_inventory_rejected(self):
        request = re.sub(r"inventory = \{[^\n]*\n", "", self.read("docs/review/request-round-25.toml"))
        self.write("docs/review/request-round-25.toml", request)
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("has no inventory", message)

    def test_missing_files_reviewed_rejected(self):
        log = self.read("docs/review/logs/round-25.toml")
        log = log.replace(
            'files_reviewed = ["src/example/a.rs", "src/example/b.rs"]\n', ""
        )
        self.write("docs/review/logs/round-25.toml", log)
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("missing files_reviewed", message)

    def test_coverage_below_threshold_rejected(self):
        log = self.read("docs/review/logs/round-25.toml")
        log = log.replace(
            'files_reviewed = ["src/example/a.rs", "src/example/b.rs"]',
            'files_reviewed = ["src/example/a.rs"]',
        )
        self.write("docs/review/logs/round-25.toml", log)
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("file coverage 50.0% < required 60%", message)

    def test_files_reviewed_outside_inventory_rejected(self):
        self.write("src/other.rs", "fn other() {}\n")
        log = self.read("docs/review/logs/round-25.toml")
        log = log.replace(
            'files_reviewed = ["src/example/a.rs", "src/example/b.rs"]',
            'files_reviewed = ["src/example/a.rs", "src/other.rs"]',
        )
        self.write("docs/review/logs/round-25.toml", log)
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("src/other.rs", message)
        self.assertIn("not in inventory or missing on disk", message)

    def test_citation_beyond_eof_rejected(self):
        log = self.read("docs/review/logs/round-25.toml")
        log = log.replace(
            'citations = ["src/example/a.rs:1", "src/example/b.rs:2"]',
            'citations = ["src/example/b.rs:9"]',
        )
        self.write("docs/review/logs/round-25.toml", log)
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("beyond EOF", message)

    def test_citation_missing_file_rejected(self):
        log = self.read("docs/review/logs/round-25.toml")
        log = log.replace(
            'citations = ["src/example/a.rs:1", "src/example/b.rs:2"]',
            'citations = ["src/nope.rs:1", "src/example/a.rs:2"]',
        )
        self.write("docs/review/logs/round-25.toml", log)
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("citation file not found: src/nope.rs", message)

    def test_min_citations_rejected(self):
        log = self.read("docs/review/logs/round-25.toml")
        log = log.replace(
            'citations = ["src/example/a.rs:1", "src/example/b.rs:2"]',
            'citations = ["src/example/a.rs:1", "src/example/a.rs:2"]',
        )
        self.write("docs/review/logs/round-25.toml", log)
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("distinct cited files 1 < required 2", message)

    def test_missing_independent_review_rejected(self):
        finding = re.sub(r"\n\[independent_review\][\s\S]*", "\n", self.read("docs/review/findings/F-357.toml"))
        self.write("docs/review/findings/F-357.toml", finding)
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("F-357 missing independent_review", message)

    def test_independent_review_empty_conclusion_rejected(self):
        self.write(
            "docs/review/findings/F-357.toml",
            self.read("docs/review/findings/F-357.toml").replace(
                'conclusion = "CONFIRMED"', 'conclusion = ""'
            ),
        )
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1)
        self.assertIn("missing conclusion", message)


if __name__ == "__main__":
    unittest.main()
