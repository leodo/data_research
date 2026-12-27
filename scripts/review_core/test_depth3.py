"""v0.3.0 depth-ledger / angle / audit / longevity CLI tests."""

import contextlib
import io
import json
import re
import tempfile
import tomllib
import unittest
from pathlib import Path

from review_core import cli, closeout, schema

A_PY = (
    "def alpha():\n    x = 1\n    y = 2\n    return x + y\n\n"
    "def beta():\n    return 3\n\nALPHA = alpha()\nBETA = beta()\n"
)
B_PY = "def gamma():\n    return 4\n\nGAMMA = gamma()\n"
C_PY = "c = 1\nd = 2\n\ne = 3\n"

REQUEST_V3 = '''schema_version = 3
review_id = "R25"
created_utc = "2026-12-20T09:00:00Z"
trigger = "v0.3 depth test"
review_type = "gate"
baseline = "adb3fb23"

[[scope_map]]
scope_id = "S01"
description = "example domain"
entry_criteria = "state recorded"
exit_criteria = "closeout recorded"
required_commands = []
risk_level = "low"
status = "done"
inventory = { globs = ["src/example/*.py", "src/example/sub/*.py"], file_count = 3, loc = 18 }

[[angle_plan]]
angle_id = "A01"
name = "correctness"
question = "Are the computations correct?"
scope_ids = ["S01"]
quota = { atoms = 6, scopes = 1, deep_read_lines = 13, recomputations = 1, falsifications = 1, negatives = 1 }

[closeout_policy]
allow_open_items = true
archive = true
'''

ROUND_LOG_V3 = '''schema_version = 3
round = 25
review_id = "R25"

[[actual_scope_results]]
scope_id = "S01"
result = "done"
evidence = "ledger round-25"
files_reviewed = ["src/example/a.py", "src/example/b.py", "src/example/sub/c.py"]
citations = ["src/example/a.py:1"]

[[actual_angle_results]]
angle_id = "A01"
result = "done"
conclusion = "All checked."
residual_risks = ["small sample"]
what_would_change_mind = "a counterexample"
evidence = "ledger round-25"

[[command_results]]
command = "python -m unittest"
result = "passed"
evidence = "exit 0"

[closeout]
type = "recorded"
closed_utc = "2026-12-20T12:00:00Z"
deferred_items = []
reasons = "v0.3 tests"
'''

CONFIG_V3 = '''schema_version = 3
project = "example"

[gate_commands]
close = []

[depth_policy]
enabled = true
from_round = 1
angle_plan_required = true
ledger_required = true
min_deep_read_loc_percent = 50
top_n_deep_read = 1
top_file_deep_read_percent = 50
'''

STATE_V3 = '''schema_version = 3
review_protocol = "deep-v1"
current_round = 25
stage = "reviewing"
last_updated_utc = "2026-12-20T09:00:00Z"
open_counts = { p0 = 0, p1 = 0, p2 = 0, p3 = 0 }
'''


def _atom(atom_id, kind, **fields):
    atom = {
        "schema_version": 3,
        "id": atom_id,
        "round": 25,
        "angle_id": "A01",
        "scope_id": "S01",
        "kind": kind,
        "at_utc": "2026-12-20T10:00:00Z",
    }
    atom.update(fields)
    return atom


def atoms_v3():
    return [
        _atom("A01-0001", "deep_read", target="src/example/a.py:1-4", quote="def alpha():"),
        _atom("A01-0002", "deep_read", target="src/example/a.py:6-10", quote="def beta():"),
        _atom("A01-0003", "deep_read", target="src/example/b.py:1-4", quote="def gamma():"),
        _atom("A01-0004", "negative", question="Any wrong number?", checked="a.py lines 1-10", result="none"),
        _atom("A01-0005", "falsification", hypothesis="alpha is unused", attempt="searched ALPHA", outcome="survived"),
        _atom("A01-0006", "recompute", claim="alpha returns 3", method="x+y", expected="3", actual="3"),
    ]


FINDING_V3 = '''schema_version = 3
id = "F-357"
round = 25
scope_id = "S01"
domain = "example"
severity = "P2"
title = "example finding"
status = "found"
discovered_utc = "2026-12-20T10:00:00Z"
evidence = ["src/example/a.py:1"]
'''


class V3Fixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.write("src/example/a.py", A_PY)
        self.write("src/example/b.py", B_PY)
        self.write("src/example/sub/c.py", C_PY)
        self.write("docs/review/request-round-25.toml", REQUEST_V3)
        self.write("docs/review/logs/round-25.toml", ROUND_LOG_V3)
        self.write("review.config.toml", CONFIG_V3)
        self.write_ledger(atoms_v3())

    def write(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def read(self, relative):
        return (self.root / relative).read_text(encoding="utf-8")

    def write_ledger(self, atoms):
        path = self.root / "docs" / "review" / "ledger" / "round-25.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(a, ensure_ascii=False) + "\n" for a in atoms), encoding="utf-8")

    def read_ledger(self):
        path = self.root / "docs" / "review" / "ledger" / "round-25.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def assert_pass(self):
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 0, message)

    def assert_fail(self, fragment):
        status, message = closeout.check_round_generic(self.root, 25)
        self.assertEqual(status, 1, message)
        self.assertIn(fragment, message)
        return message


class SchemaV3Tests(unittest.TestCase):
    def test_ledger_atom_shape_and_kind_fields(self):
        self.assertEqual(schema.validate("ledger-atom", atoms_v3()[0]), [])
        atom = atoms_v3()[0]
        atom.pop("quote")
        self.assertTrue(any("missing quote" in e for e in schema.validate("ledger-atom", atom)))
        atom = atoms_v3()[1]
        atom["bad_key"] = "x"
        self.assertTrue(any("unknown keys" in e for e in schema.validate("ledger-atom", atom)))
        atom = atoms_v3()[4]
        atom["outcome"] = "maybe"
        self.assertTrue(any("outcome must be" in e for e in schema.validate("ledger-atom", atom)))

    def test_angle_plan_and_angle_result_shape(self):
        request = schema.load_toml(self._write_toml(REQUEST_V3))
        self.assertEqual(schema.validate("request", request), [])
        request["angle_plan"][0]["quota"]["bogus"] = 1
        self.assertTrue(any("unknown quota keys" in e for e in schema.validate("request", request)))
        log = schema.load_toml(self._write_toml(ROUND_LOG_V3))
        self.assertEqual(schema.validate("round-log", log), [])
        log["actual_angle_results"][0].pop("conclusion")
        self.assertTrue(any("done requires conclusion" in e for e in schema.validate("round-log", log)))
        log = schema.load_toml(self._write_toml(ROUND_LOG_V3))
        log["actual_angle_results"][0]["result"] = "maybe"
        self.assertTrue(schema.validate("round-log", log))

    def _write_toml(self, text):
        import tempfile as _tempfile
        path = Path(_tempfile.mkdtemp()) / "record.toml"
        path.write_text(text, encoding="utf-8")
        return path

    def test_structured_independent_review_shape(self):
        record = schema.load_toml(self._write_toml(FINDING_V3))
        record["independent_review"] = {
            "reviewer": "r", "at_utc": "2026-12-20T11:00:00Z", "conclusion": "ok",
            "verdict": "confirmed", "method": "m",
            "rechecks": [{"claim": "c", "how": "h", "result": "r"}],
            "objections": [],
        }
        self.assertEqual(schema.validate("finding", record), [])
        record["independent_review"]["verdict"] = "bogus"
        self.assertTrue(schema.validate("finding", record))

    def test_audit_shape(self):
        data = {"schema_version": 3, "round": 25, "sample_size": 1, "sample": [{"atom_id": "A01-0001"}]}
        self.assertEqual(schema.validate("audit", data), [])
        data["sample"][0]["verdict"] = "verified"
        self.assertTrue(schema.validate("audit", data))  # reviewer + at_utc required
        data["sample"][0].update({"reviewer": "r", "at_utc": "2026-12-20T11:00:00Z"})
        self.assertEqual(schema.validate("audit", data), [])


class DepthV3CloseoutTests(V3Fixture):
    def test_v3_happy_path_passes(self):
        self.assert_pass()

    def test_v3_knobs_absent_restores_v2_behavior(self):
        config = self.read("review.config.toml")
        for line in (
            "angle_plan_required = true\n",
            "ledger_required = true\n",
            "min_deep_read_loc_percent = 50\n",
            "top_n_deep_read = 1\n",
            "top_file_deep_read_percent = 50\n",
        ):
            config = config.replace(line, "")
        self.write("review.config.toml", config)
        (self.root / "docs" / "review" / "ledger" / "round-25.jsonl").unlink()
        self.assert_pass()

    def test_angle_plan_required(self):
        request = re.sub(r"\[\[angle_plan\]\][\s\S]*?(?=\[closeout_policy\])", "", self.read("docs/review/request-round-25.toml"))
        self.write("docs/review/request-round-25.toml", request)
        self.assert_fail("angle_plan_required but request has no angle_plan")

    def test_missing_angle_result(self):
        log = re.sub(r"\[\[actual_angle_results\]\][\s\S]*?(?=\[\[command_results\]\])", "", self.read("docs/review/logs/round-25.toml"))
        self.write("docs/review/logs/round-25.toml", log)
        self.assert_fail("angle A01 has no actual_angle_results row")

    def test_quota_unmet_when_atoms_short(self):
        self.write("docs/review/logs/round-25.toml", self.read("docs/review/logs/round-25.toml").replace("atoms = 6", "atoms = 7"))
        self.write("docs/review/request-round-25.toml", self.read("docs/review/request-round-25.toml").replace("atoms = 6", "atoms = 7"))
        self.assert_fail("angle A01 quota unmet: atoms 6/7")

    def test_deep_read_quote_must_exist_in_range(self):
        atoms = atoms_v3()
        atoms[0]["quote"] = "def omega():"
        self.write_ledger(atoms)
        self.assert_fail("quote not found in src/example/a.py:1-4")

    def test_deep_read_range_beyond_eof(self):
        atoms = atoms_v3()
        atoms[0]["target"] = "src/example/a.py:1-40"
        self.write_ledger(atoms)
        self.assert_fail("outside 1..10")

    def test_duplicate_atom_id_rejected(self):
        atoms = atoms_v3()
        atoms.append(dict(atoms[0]))
        self.write_ledger(atoms)
        self.assert_fail("duplicate atom id A01-0001")

    def test_atom_scope_must_be_declared(self):
        atoms = atoms_v3()
        atoms[0]["scope_id"] = "S99"
        self.write_ledger(atoms)
        self.assert_fail("scope 'S99' not in request.scope_map")

    def test_atom_angle_must_be_in_angle_plan(self):
        atoms = atoms_v3()
        atoms[0]["angle_id"] = "A99"
        self.write_ledger(atoms)
        self.assert_fail("not in request.angle_plan")

    def test_scope_coverage_below_floor(self):
        self.write("review.config.toml", self.read("review.config.toml").replace("min_deep_read_loc_percent = 50", "min_deep_read_loc_percent = 90"))
        self.assert_fail("deep-read line coverage")

    def test_top_file_coverage_below_floor(self):
        self.write("review.config.toml", self.read("review.config.toml").replace("top_file_deep_read_percent = 50", "top_file_deep_read_percent = 100"))
        self.assert_fail("top file src/example/a.py")

    def test_missing_ledger_file(self):
        (self.root / "docs" / "review" / "ledger" / "round-25.jsonl").unlink()
        self.assert_fail("ledger_required but missing")

    def test_deferred_angle_allowed_when_not_complete(self):
        log = self.read("docs/review/logs/round-25.toml").replace("result = \"done\"", "result = \"deferred\"")
        self.write("docs/review/logs/round-25.toml", log)
        self.assert_pass()

    def test_complete_requires_angles_done(self):
        log = self.read("docs/review/logs/round-25.toml").replace("result = \"done\"", "result = \"deferred\"")
        log = log.replace("type = \"recorded\"", "type = \"complete\"")
        self.write("docs/review/logs/round-25.toml", log)
        self.assert_fail("closeout complete requires angle A01 done")

    def test_negative_quota_requires_negative_atom(self):
        atoms = [a for a in atoms_v3() if a["kind"] != "negative"]
        self.write_ledger(atoms)
        self.assert_fail("negatives 0/1")


class AuditTests(V3Fixture):
    def setUp(self):
        super().setUp()
        self.write("review.config.toml", self.read("review.config.toml") + "audit_required = true\naudit_sample_size = 2\n")

    def test_audit_required_missing_file(self):
        self.assert_fail("audit_required but missing")

    def test_audit_draw_then_record_verified_passes(self):
        code, text = cli.cmd_audit_draw(self.root, 25)
        self.assertEqual(code, 0, text)
        audit = schema.load_toml(self.root / "docs" / "review" / "audits" / "round-25.toml")
        self.assertEqual(audit["sample_size"], 2)
        self.assert_fail("has no verdict yet")
        for row in audit["sample"]:
            code, text = cli.cmd_audit_record(self.root, 25, row["atom_id"], "verified", "reviewer-b")
            self.assertEqual(code, 0, text)
        self.assert_pass()

    def test_audit_wrong_verdict_blocks(self):
        cli.cmd_audit_draw(self.root, 25)
        audit = schema.load_toml(self.root / "docs" / "review" / "audits" / "round-25.toml")
        for row in audit["sample"]:
            cli.cmd_audit_record(self.root, 25, row["atom_id"], "verified", "reviewer-b")
        cli.cmd_audit_record(self.root, 25, audit["sample"][0]["atom_id"], "wrong", "reviewer-b")
        self.assert_fail("was judged wrong")

    def test_tampered_sample_is_rejected(self):
        cli.cmd_audit_draw(self.root, 25)
        path = self.root / "docs" / "review" / "audits" / "round-25.toml"
        data = schema.load_toml(path)
        ids = [a["id"] for a in atoms_v3()]
        data["sample"] = [{"atom_id": ids[0], "verdict": "verified", "reviewer": "r", "at_utc": "2026-12-20T11:00:00Z"}, {"atom_id": ids[1], "verdict": "verified", "reviewer": "r", "at_utc": "2026-12-20T11:00:00Z"}]
        path.write_text(cli.dump_toml(data), encoding="utf-8")
        self.assert_fail("does not match the deterministic draw")

    def test_audit_draw_is_deterministic(self):
        cli.cmd_audit_draw(self.root, 25)
        first = self.read("docs/review/audits/round-25.toml")
        cli.cmd_audit_draw(self.root, 25)
        self.assertEqual(first, self.read("docs/review/audits/round-25.toml"))

    def test_main_parser_wires_audit_commands(self):
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            code = cli.main(["--root", str(self.root), "audit", "draw", "--round", "25"])
        self.assertEqual(code, 0, captured.getvalue())
        audit = schema.load_toml(self.root / "docs" / "review" / "audits" / "round-25.toml")
        atom_id = audit["sample"][0]["atom_id"]
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            code = cli.main([
                "--root", str(self.root), "audit", "record", "--round", "25",
                "--atom-id", atom_id, "--verdict", "verified", "--reviewer", "reviewer-b",
            ])
        self.assertEqual(code, 0, captured.getvalue())
        audit = schema.load_toml(self.root / "docs" / "review" / "audits" / "round-25.toml")
        self.assertEqual(audit["sample"][0]["verdict"], "verified")


class StructuredReviewTests(V3Fixture):
    def setUp(self):
        super().setUp()
        self.write("review.config.toml", self.read("review.config.toml") + "structured_independent_review = true\n")
        self.write("docs/review/findings/F-357.toml", FINDING_V3)

    def test_missing_structured_review_blocks(self):
        self.assert_fail("missing structured independent_review")

    def test_conclusion_only_is_not_enough(self):
        self.write("docs/review/findings/F-357.toml", FINDING_V3 + "\n[independent_review]\nreviewer = \"r\"\nat_utc = \"2026-12-20T11:00:00Z\"\nconclusion = \"ok\"\n")
        message = self.assert_fail("independent_review.verdict missing")
        self.assertIn("independent_review.method is required", message)
        self.assertIn("independent_review.rechecks is required", message)

    def test_structured_review_fields_pass(self):
        finding = FINDING_V3 + (
            "\n[independent_review]\n"
            "reviewer = \"independent-reviewer\"\n"
            "at_utc = \"2026-12-20T11:00:00Z\"\n"
            "conclusion = \"CONFIRMED\"\n"
            "verdict = \"confirmed\"\n"
            "method = \"re-read source and re-ran the check\"\n"
            "rechecks = [{ claim = \"alpha returns 3\", how = \"recomputed x+y\", result = \"3 == 3\" }]\n"
        )
        self.write("docs/review/findings/F-357.toml", finding)
        self.assert_pass()


class V3CliTests(V3Fixture):
    def test_atom_add_rejects_bad_quote_and_writes_nothing(self):
        code, text = cli.cmd_atom_add(
            self.root, "A01", "S01", "deep_read",
            {"target": "src/example/a.py:1-4", "quote": "def nope():"},
            note="bad", number=25,
        )
        self.assertEqual(code, 1)
        self.assertIn("quote not found", text)
        self.assertEqual(len(self.read_ledger()), 6)
        self.assertEqual([json.loads(line) for line in self.read("docs/review/ledger/round-25.jsonl").splitlines()], atoms_v3())

    def test_atom_add_auto_id_and_validation(self):
        code, text = cli.cmd_atom_add(
            self.root, "A01", "S01", "deep_read",
            {"target": "src/example/sub/c.py:1-4", "quote": "c = 1\nd = 2"},
            note="checked c", number=25,
        )
        self.assertEqual(code, 0, text)
        self.assertIn("A01-0007", text)
        self.assertEqual(len(self.read_ledger()), 7)
        last = self.read_ledger()[-1]
        self.assertEqual(last["id"], "A01-0007")
        self.assertEqual(last["kind"], "deep_read")

    def test_atom_add_rejects_unknown_angle(self):
        code, text = cli.cmd_atom_add(self.root, "A99", "S01", "negative", {"question": "q", "checked": "c", "result": "r"}, number=25)
        self.assertEqual(code, 1)
        self.assertIn("not in request.angle_plan", text)

    def test_progress_marks_met_then_gap(self):
        code, text = cli.cmd_progress(self.root, 25)
        self.assertEqual(code, 0)
        self.assertIn("A01 [MET]", text)
        self.write("docs/review/request-round-25.toml", self.read("docs/review/request-round-25.toml").replace("atoms = 6", "atoms = 99"))
        code, text = cli.cmd_progress(self.root, 25)
        self.assertIn("GAP", text)
        self.assertIn("atoms 6/99", text)

    def test_next_recommends_scope_and_start_wp(self):
        self.write("docs/review/request-round-25.toml", self.read("docs/review/request-round-25.toml").replace("atoms = 6", "atoms = 99"))
        code, text = cli.cmd_next(self.root, 25)
        self.assertEqual(code, 0, text)
        self.assertIn("quota deficits: atoms 6/99", text)
        self.assertIn("suggested: review-core start-wp", text)
        self.assertIn("--angle A01", text)
        self.assertIn("candidate: src/example/a.py", text)

    def test_journal_and_resume(self):
        code, text = cli.cmd_journal_append(self.root, did="read a.py", next_step="read b.py", left="c.py", questions=["why 3?"], number=25)
        self.assertEqual(code, 0, text)
        code, text = cli.cmd_resume(self.root, number=25)
        self.assertEqual(code, 0, text)
        self.assertIn("did: read a.py", text)
        self.assertIn("next: read b.py", text)
        self.assertIn("why 3?", text)
        self.assertIn("A01 [MET]", text)

    def test_start_wp_with_angle_and_close_wp_quota_gate(self):
        self.write("docs/review/state.toml", STATE_V3)
        self.write("docs/review/request-round-25.toml", self.read("docs/review/request-round-25.toml").replace("atoms = 6", "atoms = 99"))
        code, text = cli.cmd_start_wp(self.root, "R25-WP01", "S01", angle_id="A01")
        self.assertEqual(code, 0, text)
        cp = schema.load_toml(self.root / "docs" / "review" / "checkpoints" / "R25" / "R25-WP01.toml")
        self.assertEqual(cp["angle_id"], "A01")
        code, text = cli.cmd_close_wp(self.root, "R25-WP01", evidence=["x"], next_action="y")
        self.assertEqual(code, 1)
        self.assertIn("quota unmet", text)
        self.write("docs/review/request-round-25.toml", self.read("docs/review/request-round-25.toml").replace("atoms = 99", "atoms = 6"))
        code, text = cli.cmd_close_wp(self.root, "R25-WP01", evidence=["x"], next_action="y")
        self.assertEqual(code, 0, text)

    def test_start_wp_unknown_angle_rejected(self):
        self.write("docs/review/state.toml", STATE_V3)
        code, text = cli.cmd_start_wp(self.root, "R25-WP01", "S01", angle_id="A99")
        self.assertEqual(code, 1)
        self.assertIn("not in request-round-25.toml angle_plan", text)

    def test_close_finding_structured_review_is_recorded(self):
        self.write("docs/review/findings/F-357.toml", FINDING_V3)
        code, text = cli.cmd_close_finding(
            self.root, "F-357", "record-only", review_after="2026-12-31",
            reviewer="reviewer-b", review_conclusion="CONFIRMED",
            review_verdict="confirmed", review_method="re-read a.py",
            review_rechecks=["alpha returns 3 | recomputed x+y | 3 == 3"],
            review_objections=["limited sample"],
        )
        self.assertEqual(code, 0, text)
        record = schema.load_toml(self.root / "docs" / "review" / "findings" / "F-357.toml")
        independent = record["independent_review"]
        self.assertEqual(independent["verdict"], "confirmed")
        self.assertEqual(independent["rechecks"][0]["how"], "recomputed x+y")
        self.assertEqual(independent["objections"], ["limited sample"])

    def test_main_parser_wires_progress(self):
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            code = cli.main(["--root", str(self.root), "progress", "--round", "25"])
        self.assertEqual(code, 0)
        self.assertIn("A01 [MET]", captured.getvalue())

    def test_main_parser_wires_atom_add(self):
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            code = cli.main([
                "--root", str(self.root), "atom", "add", "--angle", "A01",
                "--scope", "S01", "--kind", "negative", "--question", "any?",
                "--checked", "c.py", "--result", "none", "--round", "25",
            ])
        self.assertEqual(code, 0, captured.getvalue())
        self.assertEqual(len(self.read_ledger()), 7)

    def test_main_parser_wires_journal_resume_next_and_start_wp(self):
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            code = cli.main([
                "--root", str(self.root), "journal", "append", "--round", "25",
                "--did", "read a.py", "--next", "read b.py",
            ])
        self.assertEqual(code, 0, captured.getvalue())
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            code = cli.main(["--root", str(self.root), "resume", "--round", "25"])
        self.assertEqual(code, 0)
        self.assertIn("did: read a.py", captured.getvalue())
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            code = cli.main(["--root", str(self.root), "next", "--round", "25"])
        self.assertEqual(code, 0)
        self.assertIn("next: R25", captured.getvalue())
        self.write("docs/review/state.toml", STATE_V3)
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            code = cli.main([
                "--root", str(self.root), "start-wp", "--id", "R25-WP01",
                "--scope", "S01", "--angle", "A01",
            ])
        self.assertEqual(code, 0, captured.getvalue())

    def test_patrol_reports_angle_gaps(self):
        self.write("docs/review/state.toml", STATE_V3)
        self.write("docs/review/request-round-25.toml", self.read("docs/review/request-round-25.toml").replace("atoms = 6", "atoms = 99"))
        code, text = cli.cmd_patrol(self.root)
        self.assertEqual(code, 0, text)
        self.assertIn("angle gaps:", text)
        self.assertIn("A01 [GAP", text)

    def test_metrics_deep_review_section(self):
        code, text = cli.cmd_metrics(self.root, round_number=25)
        self.assertEqual(code, 0, text)
        data = tomllib.loads(text)
        self.assertEqual(data["deep_review"]["angles_total"], 1)
        self.assertEqual(data["deep_review"]["angles_met"], 1)
        self.assertEqual(data["deep_review"]["ledger_atoms"], 6)


if __name__ == "__main__":
    unittest.main()
