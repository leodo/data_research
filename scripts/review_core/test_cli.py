"""Tests for review_core.cli status/render (T0.4) and Phase 1 lifecycle."""

import contextlib
import io
import tempfile
import tomllib
import unittest
from datetime import date
from pathlib import Path

from review_core import cli, schema

TODAY = date(2026, 12, 13)

STATE_SYNCED = """schema_version = 1
review_protocol = "deep-v1"
current_round = 25
stage = "reviewing"
last_updated_utc = "2026-12-20T09:00:00Z"
open_counts = { p0 = 0, p1 = 0, p2 = 1, p3 = 1 }
"""

FINDING_OVERDUE = """schema_version = 1
id = "F-357"
round = 25
scope_id = "S01"
domain = "backtest"
severity = "P2"
title = "overdue record-only item"
status = "record-only"
discovered_utc = "2026-12-20T10:00:00Z"
evidence = ["crates/x.rs:1"]
owner_scope = "backtest-maintainers"
review_after = 2026-12-01
disposition_notes = "awaiting owner"
"""

FINDING_FUTURE = """schema_version = 1
id = "F-358"
round = 25
scope_id = "S01"
domain = "docs"
severity = "P3"
title = "not yet due"
status = "record-only"
discovered_utc = "2026-12-20T11:00:00Z"
evidence = ["docs/y.md:2"]
owner_scope = "repository-maintainers"
review_after = 2026-12-31
disposition_notes = "awaiting owner"
"""

REQUEST_V25 = """schema_version = 1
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


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.write("docs/review/state.toml", STATE_SYNCED)
        self.write("docs/review/findings/F-357.toml", FINDING_OVERDUE)
        self.write("docs/review/findings/F-358.toml", FINDING_FUTURE)
        self.write("docs/review/request-round-25.toml", REQUEST_V25)

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path


class StatusTests(CliTestCase):
    def test_status_reports_state_counts_and_overdue_items(self):
        exit_code, text = cli.cmd_status(self.root, today=TODAY)
        self.assertEqual(exit_code, 0)
        self.assertIn("stage: reviewing", text)
        self.assertIn("round: 25", text)
        self.assertIn("2 records, 2 open", text)
        self.assertIn("P2=1, P3=1", text)
        self.assertIn("review-after overdue (1):", text)
        self.assertIn("F-357", text)
        self.assertNotIn("F-358", text.split("review-after overdue")[1])

    def test_status_flags_open_counts_drift(self):
        self.write(
            "docs/review/state.toml",
            STATE_SYNCED.replace("p2 = 1", "p2 = 99"),
        )
        exit_code, text = cli.cmd_status(self.root, today=TODAY)
        self.assertEqual(exit_code, 0)
        self.assertIn("open_counts DRIFT", text)
        self.assertIn("'p2': 1", text)

    def test_status_reports_invalid_records_and_exits_one(self):
        self.write(
            "docs/review/findings/F-359.toml",
            FINDING_OVERDUE.replace('status = "record-only"', "status = \"queued\""),
        )
        exit_code, text = cli.cmd_status(self.root, today=TODAY)
        self.assertEqual(exit_code, 1)
        self.assertIn("F-359.toml", text)
        self.assertIn("done_definition", text)

    def test_status_without_state_toml_is_legacy_friendly(self):
        (self.root / "docs" / "review" / "state.toml").unlink()
        exit_code, text = cli.cmd_status(self.root, today=TODAY)
        self.assertEqual(exit_code, 0)
        self.assertIn("no state.toml", text)


class RenderTests(CliTestCase):
    def test_render_writes_generated_table_with_header(self):
        exit_code, message = cli.cmd_render(self.root, 25)
        self.assertEqual(exit_code, 0)
        target = self.root / "docs" / "review" / "finding-tables" / "round-25.md"
        content = target.read_text(encoding="utf-8")
        self.assertTrue(content.startswith(cli.GENERATED_HEADER))
        self.assertIn("| F-357 | S01 | backtest | P2 | record-only |", content)
        self.assertIn("| F-358 | S01 | docs | P3 | record-only |", content)
        self.assertIn("2026-12-01", content)
        self.assertIn("wrote", message)

    def test_render_is_idempotent(self):
        target = self.root / "docs" / "review" / "finding-tables" / "round-25.md"
        cli.cmd_render(self.root, 25)
        first = target.read_text(encoding="utf-8")
        cli.cmd_render(self.root, 25)
        self.assertEqual(first, target.read_text(encoding="utf-8"))

    def test_render_respects_explicit_output_path(self):
        exit_code, _ = cli.cmd_render(self.root, 25, output=self.root / "out" / "table.md")
        self.assertEqual(exit_code, 0)
        self.assertTrue((self.root / "out" / "table.md").is_file())

    def test_render_summary_fragment_is_deterministic(self):
        records, problems = cli.collect_findings(self.root)
        self.assertEqual(problems, [])
        first = cli.render_summary(records)
        self.assertEqual(first, cli.render_summary(records))
        self.assertIn(cli.GENERATED_HEADER, first)
        self.assertIn("open findings: 2", first)

    def test_render_escapes_pipes_and_newlines(self):
        import re

        record = {
            "id": "F-999",
            "round": 25,
            "scope_id": "S01",
            "domain": "tooling",
            "severity": "P3",
            "title": "pipe | and\nnewline in title",
            "status": "record-only",
            "discovered_utc": "2026-12-13T00:00:00Z",
            "evidence": ["a|b", "c"],
        }
        table = cli.render_finding_table(25, [(None, record)])
        lines = table.splitlines()
        data_rows = [line for line in lines if line.startswith("| F-999")]
        self.assertEqual(len(data_rows), 1)
        # Column count must survive content pipes: split on unescaped pipes only.
        header_cells = len(re.split(r"(?<!\\)\|", lines[4])) - 2
        row_cells = len(re.split(r"(?<!\\)\|", data_rows[0])) - 2
        self.assertEqual(row_cells, header_cells)
        self.assertEqual(header_cells, 8)
        self.assertIn("pipe \\| and<br>newline", data_rows[0])
        self.assertIn("a\\|b; c", data_rows[0])

    def test_render_readme_updates_marker_block(self):
        self.write(
            "docs/review/README.md",
            "# Review control plane\n\n## status\n\n"
            "<!-- review-harness:status-start -->\nold content\n"
            "<!-- review-harness:status-end -->\n\n## history\n\nhandwritten\n",
        )
        exit_code, message = cli.cmd_render(self.root, 25, readme=True)
        self.assertEqual(exit_code, 0, message)
        readme = (self.root / "docs" / "review" / "README.md").read_text(encoding="utf-8")
        self.assertIn("structured round: R25 (stage reviewing)", readme)
        self.assertIn("open findings: 2 (P0=0, P1=0, P2=1, P3=1)", readme)
        self.assertNotIn("old content", readme)
        self.assertIn("handwritten", readme)  # history section untouched
        # Idempotent: a second run produces the same block.
        cli.cmd_render(self.root, 25, readme=True)
        self.assertEqual(
            readme, (self.root / "docs" / "review" / "README.md").read_text(encoding="utf-8")
        )

    def test_render_readme_requires_markers(self):
        self.write("docs/review/README.md", "# Review\n\nno markers here\n")
        exit_code, message = cli.cmd_render(self.root, 25, readme=True)
        self.assertEqual(exit_code, 1)
        self.assertIn("marker block", message)

    def test_render_rejects_legacy_round_without_structured_request(self):
        exit_code, message = cli.cmd_render(self.root, 24)
        self.assertEqual(exit_code, 1)
        self.assertIn("legacy markdown round", message)

    def test_render_rejects_finding_with_undeclared_scope(self):
        self.write(
            "docs/review/findings/F-360.toml",
            FINDING_OVERDUE.replace('id = "F-357"', 'id = "F-360"').replace(
                'scope_id = "S01"', 'scope_id = "S99"'
            ),
        )
        exit_code, message = cli.cmd_render(self.root, 25)
        self.assertEqual(exit_code, 1)
        self.assertIn("F-360", message)
        self.assertIn("must be declared", message)


class InitTests(CliTestCase):
    def test_init_creates_skeleton_in_fresh_root(self):
        fresh = Path(self.enterContext(tempfile.TemporaryDirectory()))
        exit_code, text = cli.cmd_init(fresh)
        self.assertEqual(exit_code, 0, text)
        for sub in (
            "findings", "checkpoints", "logs", "finding-tables", "metrics",
            "ledger", "audits", "journal",
        ):
            self.assertTrue((fresh / "docs" / "review" / sub).is_dir(), sub)
        self.assertEqual(
            schema.validate_file("state", fresh / "docs" / "review" / "state.toml"), []
        )
        state = schema.load_toml(fresh / "docs" / "review" / "state.toml")
        self.assertEqual(state["stage"], "idle")
        self.assertEqual(schema.validate_file("config", fresh / "review.config.toml"), [])
        # Second run is idempotent: everything skipped, exit 0.
        exit_code, text = cli.cmd_init(fresh)
        self.assertEqual(exit_code, 0, text)
        self.assertIn("skipped (10)", text)

    def test_init_never_overwrites_existing_repo(self):
        exit_code, text = cli.cmd_init(self.root)
        self.assertEqual(exit_code, 0, text)
        self.assertIn("skipped (2)", text)  # findings/ and state.toml already exist
        self.assertTrue((self.root / "review.config.toml").is_file())
        # Existing state and findings are untouched.
        state = schema.load_toml(self.root / "docs" / "review" / "state.toml")
        self.assertEqual(state["stage"], "reviewing")


class RoundLifecycleTests(CliTestCase):
    def close_current_round(self):
        self.write(
            "docs/review/state.toml",
            STATE_SYNCED.replace('stage = "reviewing"', 'stage = "closed"')
            + 'closeout_type = "recorded"\n',
        )

    def test_new_round_writes_request_and_moves_state_to_planning(self):
        self.close_current_round()
        exit_code, message = cli.cmd_new_round(
            self.root, "R26", "gate", "phase gate", "adb3fb23", ["S01:gate main path"]
        )
        self.assertEqual(exit_code, 0, message)
        request_path = self.root / "docs" / "review" / "request-round-26.toml"
        self.assertTrue(request_path.is_file())
        self.assertEqual(schema.validate_file("request", request_path), [])
        state = schema.load_toml(self.root / "docs" / "review" / "state.toml")
        self.assertEqual(state["current_round"], 26)
        self.assertEqual(state["stage"], "planning")
        self.assertNotIn("closeout_type", state)

    def test_new_round_rejects_duplicate_and_non_increasing_rounds(self):
        self.close_current_round()
        cli.cmd_new_round(self.root, "R26", "gate", "t", "adb3fb23")
        exit_code, message = cli.cmd_new_round(self.root, "R26", "gate", "t", "adb3fb23")
        self.assertEqual(exit_code, 1)
        self.assertIn("already exists", message)
        exit_code, message = cli.cmd_new_round(self.root, "R24", "gate", "t", "adb3fb23")
        self.assertEqual(exit_code, 1)
        self.assertIn("greater than current_round", message)

    def test_new_round_rejects_while_previous_round_open(self):
        # CliTestCase state: stage reviewing, current_round 25 -> not closed.
        exit_code, message = cli.cmd_new_round(self.root, "R26", "gate", "t", "adb3fb23")
        self.assertEqual(exit_code, 1)
        self.assertIn("not closed", message)

    def test_new_round_requires_state(self):
        (self.root / "docs" / "review" / "state.toml").unlink()
        exit_code, message = cli.cmd_new_round(self.root, "R26", "gate", "t", "adb3fb23")
        self.assertEqual(exit_code, 1)
        self.assertIn("init", message)

    def test_start_and_close_work_package_flow(self):
        self.close_current_round()
        cli.cmd_new_round(self.root, "R26", "gate", "t", "adb3fb23")
        # Without a structured request for R26 the round guard blocks... (it exists now)
        exit_code, message = cli.cmd_start_wp(self.root, "R26-WP01", "S01")
        self.assertEqual(exit_code, 0, message)
        checkpoint_path = self.root / "docs" / "review" / "checkpoints" / "R26" / "R26-WP01.toml"
        self.assertTrue(checkpoint_path.is_file())
        self.assertEqual(schema.validate_file("checkpoint", checkpoint_path), [])
        state = schema.load_toml(self.root / "docs" / "review" / "state.toml")
        self.assertEqual(state["active_work_package"], "R26-WP01")
        self.assertEqual(state["stage"], "reviewing")
        # Single work-package focus.
        exit_code, message = cli.cmd_start_wp(self.root, "R26-WP02", "S01")
        self.assertEqual(exit_code, 1)
        self.assertIn("single work-package focus", message)
        # Close requires evidence and next action.
        exit_code, message = cli.cmd_close_wp(self.root, "R26-WP01")
        self.assertEqual(exit_code, 1)
        exit_code, message = cli.cmd_close_wp(self.root, "R26-WP02", evidence=["x"], next_action="y")
        self.assertEqual(exit_code, 1)
        self.assertIn("not 'R26-WP02'", message)
        exit_code, message = cli.cmd_close_wp(
            self.root, "R26-WP01", evidence=["scope done"], next_action="archive round"
        )
        self.assertEqual(exit_code, 0, message)
        state = schema.load_toml(self.root / "docs" / "review" / "state.toml")
        self.assertIsNone(state.get("active_work_package"))
        self.assertEqual(state["stage"], "intake")
        checkpoint = schema.load_toml(checkpoint_path)
        self.assertEqual(checkpoint["evidence"], ["scope done"])
        self.assertEqual(checkpoint["next_action"], "archive round")

    def test_start_wp_without_request_is_rejected(self):
        self.close_current_round()
        cli.cmd_new_round(self.root, "R26", "gate", "t", "adb3fb23")
        exit_code, message = cli.cmd_start_wp(self.root, "R27-WP01", "S01")
        self.assertEqual(exit_code, 1)
        self.assertIn("no structured request", message)


class FindingLifecycleTests(CliTestCase):
    def test_add_intake_close_flow(self):
        exit_code, message = cli.cmd_add_finding(
            self.root, "S01", "tooling", "P3", "new tooling gap", ["cli.py:1"]
        )
        self.assertEqual(exit_code, 0, message)
        self.assertIn("F-359", message)
        path = self.root / "docs" / "review" / "findings" / "F-359.toml"
        self.assertTrue(path.is_file())
        record = schema.load_toml(path)
        self.assertEqual(record["status"], "found")
        self.assertEqual(record["round"], 25)
        # Intake to queued requires a done definition (schema-enforced).
        exit_code, message = cli.cmd_intake(self.root, "F-359", owner_scope="repository-maintainers")
        self.assertEqual(exit_code, 1)
        self.assertIn("done_definition", message)
        exit_code, message = cli.cmd_intake(
            self.root, "F-359", done_definition="escape fixed and tested",
            owner_scope="repository-maintainers",
        )
        self.assertEqual(exit_code, 0, message)
        record = schema.load_toml(path)
        self.assertEqual(record["status"], "queued")
        # Illegal transition queued -> found.
        exit_code, message = cli.cmd_close_finding(self.root, "F-359", "found")
        self.assertEqual(exit_code, 1)
        self.assertIn("illegal transition", message)
        # Walk the verification chain: queued -> in-progress -> fixed-awaiting-verify
        # -> verified -> closed.
        for step in ("in-progress", "fixed-awaiting-verify", "verified"):
            exit_code, message = cli.cmd_close_finding(self.root, "F-359", step)
            self.assertEqual(exit_code, 0, f"{step}: {message}")
        # Closed requires verification (schema-enforced).
        exit_code, message = cli.cmd_close_finding(self.root, "F-359", "closed")
        self.assertEqual(exit_code, 1)
        self.assertIn("verification", message)
        exit_code, message = cli.cmd_close_finding(
            self.root, "F-359", "closed", verification="re-run review-core-tests"
        )
        self.assertEqual(exit_code, 0, message)
        record = schema.load_toml(path)
        self.assertEqual(record["status"], "closed")
        # Terminal status accepts no further transitions.
        exit_code, message = cli.cmd_close_finding(self.root, "F-359", "queued")
        self.assertEqual(exit_code, 1)
        self.assertIn("illegal transition", message)

    def test_add_finding_requires_round_source(self):
        (self.root / "docs" / "review" / "state.toml").unlink()
        exit_code, message = cli.cmd_add_finding(
            self.root, "S01", "tooling", "P3", "t", ["x:1"]
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("current_round", message)
        # Explicit --round works without state.
        exit_code, message = cli.cmd_add_finding(
            self.root, "S01", "tooling", "P3", "t", ["x:1"], round_number=99
        )
        self.assertEqual(exit_code, 0, message)


class PatrolMetricsTests(CliTestCase):
    def test_patrol_reports_overdue_and_threshold(self):
        exit_code, text = cli.cmd_patrol(self.root, today=TODAY, max_open=1, stale_days=7)
        self.assertEqual(exit_code, 0)
        self.assertIn("review-after overdue (1)", text)
        self.assertIn("F-357", text)
        self.assertIn("above threshold (2 > 1)", text)

    def test_patrol_flags_schema_problems(self):
        self.write(
            "docs/review/findings/F-360.toml",
            FINDING_OVERDUE.replace('id = "F-357"', 'id = "F-360"').replace(
                'status = "record-only"', 'status = "queued"'
            ),
        )
        exit_code, text = cli.cmd_patrol(self.root, today=TODAY)
        self.assertEqual(exit_code, 1)
        self.assertIn("schema problems", text)

    def test_metrics_fragment_is_parseable_and_correct(self):
        exit_code, text = cli.cmd_metrics(self.root, today=TODAY)
        self.assertEqual(exit_code, 0)
        data = tomllib.loads(text)
        self.assertEqual(data["findings_total"], 2)
        self.assertEqual(data["by_severity"]["p2"], 1)
        self.assertEqual(data["by_severity"]["p3"], 1)
        self.assertEqual(data["by_final_status"]["record_only_open"], 2)
        self.assertEqual(data["review_after"]["scheduled"], 2)
        self.assertEqual(data["review_after"]["overdue"], 1)
        self.assertEqual(data["review_after"]["future"], 1)

    def test_metrics_round_filter_and_output(self):
        target = self.root / "docs" / "review" / "metrics" / "round-25.toml"
        exit_code, message = cli.cmd_metrics(
            self.root, round_number=25, output=target, today=TODAY
        )
        self.assertEqual(exit_code, 0, message)
        self.assertTrue(target.is_file())
        data = tomllib.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(data["findings_total"], 2)
        # A round with no structured findings yields zeros, not an error.
        exit_code, message = cli.cmd_metrics(self.root, round_number=99, today=TODAY)
        self.assertEqual(exit_code, 0, message)
        data = tomllib.loads(message)
        self.assertEqual(data["findings_total"], 0)


class CloseCheckWiringTests(CliTestCase):
    """The close-check subcommand wires through review_core.closeout."""

    ROUND_LOG_MIN = """schema_version = 1
round = 25
review_id = "R25"

[[actual_scope_results]]
scope_id = "S01"
result = "done"
evidence = "checkpoint: x"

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

    def test_close_check_subcommand_validates_new_format_round(self):
        self.write("docs/review/logs/round-25.toml", self.ROUND_LOG_MIN)
        self.write(
            "docs/review/state.toml",
            STATE_SYNCED.replace('stage = "reviewing"', 'stage = "closed"')
            + 'closeout_type = "recorded"\n',
        )
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            exit_code = cli.main(["--root", str(self.root), "close-check", "25"])
        self.assertEqual(exit_code, 0)
        self.assertEqual(
            captured.getvalue().strip(),
            "R25 recorded: 2 findings (P0=0, P1=0, P2=1, P3=1), 2 open",
        )

    def test_close_check_requires_new_format_from_r27(self):
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            exit_code = cli.main(["--root", str(self.root), "close-check", "27"])
        self.assertEqual(exit_code, 1)
        self.assertIn("new-format", captured.getvalue())


class DepthCliTests(CliTestCase):
    """v0.2.0 depth lifecycle: inventory, files_reviewed, independent_review."""

    def close_current_round(self):
        self.write(
            "docs/review/state.toml",
            STATE_SYNCED.replace('stage = "reviewing"', 'stage = "closed"')
            + 'closeout_type = "recorded"\n',
        )

    def test_inventory_writes_machine_enumerated_scope_inventory(self):
        self.close_current_round()
        cli.cmd_new_round(self.root, "R26", "gate", "t", "adb3fb23")
        self.write("src/example/a.rs", "fn a() {}\n")
        self.write("src/example/b.rs", "fn b() {}\n// two\n")
        exit_code, message = cli.cmd_inventory(self.root, "S01", ["src/example/*.rs"])
        self.assertEqual(exit_code, 0, message)
        request_path = self.root / "docs" / "review" / "request-round-26.toml"
        self.assertEqual(schema.validate_file("request", request_path), [])
        request = schema.load_toml(request_path)
        inventory = request["scope_map"][0]["inventory"]
        self.assertEqual(inventory["globs"], ["src/example/*.rs"])
        self.assertEqual(inventory["file_count"], 2)
        self.assertEqual(inventory["loc"], 3)

    def test_inventory_rejects_bad_input(self):
        self.close_current_round()
        cli.cmd_new_round(self.root, "R26", "gate", "t", "adb3fb23")
        exit_code, message = cli.cmd_inventory(self.root, "S01", ["src/nothing/*.rs"])
        self.assertEqual(exit_code, 1)
        self.assertIn("zero files", message)
        exit_code, message = cli.cmd_inventory(self.root, "S99", ["src/**/*.rs"])
        self.assertEqual(exit_code, 1)
        self.assertIn("not declared", message)
        exit_code, message = cli.cmd_inventory(self.root, "S01", ["/abs/**/*.rs"])
        self.assertEqual(exit_code, 1)
        self.assertIn("relative", message)

    def test_close_wp_records_files_reviewed(self):
        self.close_current_round()
        cli.cmd_new_round(self.root, "R26", "gate", "t", "adb3fb23")
        cli.cmd_start_wp(self.root, "R26-WP01", "S01")
        self.write("src/example.rs", "fn a() {}\n")
        exit_code, message = cli.cmd_close_wp(
            self.root,
            "R26-WP01",
            evidence=["done"],
            next_action="next",
            files_reviewed=["src/example.rs"],
        )
        self.assertEqual(exit_code, 0, message)
        checkpoint = schema.load_toml(
            self.root / "docs" / "review" / "checkpoints" / "R26" / "R26-WP01.toml"
        )
        self.assertEqual(checkpoint["files_reviewed"], ["src/example.rs"])

    def test_close_finding_records_independent_review(self):
        exit_code, message = cli.cmd_add_finding(
            self.root, "S01", "tooling", "P3", "gap", ["cli.py:1"]
        )
        self.assertEqual(exit_code, 0, message)
        exit_code, message = cli.cmd_close_finding(
            self.root,
            "F-359",
            "record-only",
            review_after="2026-12-31",
            reviewer="reviewer-session",
            review_conclusion="CONFIRMED",
        )
        self.assertEqual(exit_code, 0, message)
        record = schema.load_toml(
            self.root / "docs" / "review" / "findings" / "F-359.toml"
        )
        self.assertEqual(record["status"], "record-only")
        independent = record["independent_review"]
        self.assertEqual(independent["reviewer"], "reviewer-session")
        self.assertEqual(independent["conclusion"], "CONFIRMED")
        self.assertTrue(independent["at_utc"])
        exit_code, message = cli.cmd_close_finding(
            self.root, "F-359", "record-only", review_conclusion="x"
        )
        self.assertEqual(exit_code, 1)
        self.assertIn("--reviewer", message)


if __name__ == "__main__":
    unittest.main()
