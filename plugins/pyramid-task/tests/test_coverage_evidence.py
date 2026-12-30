"""C03: real CLI and runner processes with synthetic line and JUnit observations."""
from __future__ import annotations

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import jsonschema
import test_coverage_planning as planning
from pyramid_files import load_json, write_json

PLUGIN = planning.PLUGIN
GATE = "GATE-290"
FINAL = "INTENT-001"

# The controller and invocation log are outside the disposable checkout. The
# runner itself is a project test input. There is no import/report-only path.
RUNNER = r'''
import json
from pathlib import Path
import sys
fmt, report, junit, control = sys.argv[1:]
with Path(control + ".log").open("a") as log:
    log.write("ran\n")
options = json.loads(Path(control).read_text())
covered, count = options.get("hits", 90), options.get("total", 100)
mode = options.get("mode")
name = "src/executor/entry.py"
if mode == "edit":
    Path(name).write_text("edited during collection\n")
if mode == "exit":
    sys.exit(23)
if mode != "missing-junit":
    case = {"skip": "<skipped/>", "fail": "<failure/>", "error": "<error/>"}.get(mode, "")
    xml = f'<testsuite tests="1"><testcase name="probe">{case}</testcase></testsuite>'
    Path(junit).write_text(options.get("xml", xml))
if mode != "missing-report":
    if fmt == "lcov":
        body = f"SF:{name}\n" + "".join(
            f"DA:{i},{int(i <= covered)}\n" for i in range(1, count+1)) + "end_of_record\n"
    else:
        body = json.dumps({"files": {name: {
            "executed_lines": list(range(1, covered+1)), "missing_lines": list(range(covered+1, count+1))}}})
    Path(report).write_text(options.get("report", body))
'''


class CoverageEvidenceTests(unittest.TestCase):
    setUp = planning.CoveragePlanningTests.setUp
    cli = planning.CoveragePlanningTests.cli
    cli_create = planning.CoveragePlanningTests.cli_create
    snapshot = planning.CoveragePlanningTests.snapshot
    git = planning.CoveragePlanningTests.git
    harness = planning.CoveragePlanningTests.harness

    def prepare(self, fmt="lcov", *, changed=False, total=100):
        self.control = self.files / "control"
        self.marker = self.files / "control.log"
        self.policy.update(format=fmt, command=[
            sys.executable, "tests/runner.py", fmt, "{report}", "{junit}", str(self.control)])
        self.fixture = self.harness(self.gated)
        self.source = self.root / "src/executor/entry.py"
        self.source.write_text("x = 1\n" * total)
        (self.root / "tests/runner.py").write_text(RUNNER)
        if changed:
            self.git("init", "-q")
            self.git("add", "src")
            self.git("commit", "-q", "-m", "approved base")
            self.policy.update(scope="changed", base=self.git("rev-parse", "HEAD"))
        self.cli_create(self.gated)

    def joint(self):
        for node in ("RESEARCH-101", "CONTRACT-102", "TASK-201"):
            self.fixture.implement(node)
        self.cli("take", "--node", GATE, "--actor", "worker")
        proof = self.cli("inspect", "--harness", GATE)["reusable_proofs"][0]
        result = self.fixture.write("result.json", self.fixture.result(GATE, proof))
        self.cli("update", "--node", GATE, "--actor", "worker", "--status", "implemented",
                 "--result", result)

    def collect(self, *, expected=0, **options):
        write_json(self.control, options)
        status = self.cli("coverage", "--collect", "--actor", "collector", expected=expected)
        self.check_schema("coverage-status", status)
        version = load_json(self.root / ".pyramid/head.json")["context"]["graph_version"]
        self.assertEqual(version, status.pop("graph_version"))
        return status

    def test_cli_explicit_collection(self):
        self.prepare()
        self.assertEqual("passed", self.collect()["current"]["reason"])
        self.assertEqual("ran\n", self.marker.read_text())

    def test_inventory_follows_committed_measurements_only(self):
        index = self.files / "inventory"
        with patch.dict(os.environ, PYRAMID_INVENTORY_DIR=str(index)):
            self.prepare()
            shard, = index.glob("*.json")
            for hits, code in ((90, 0), (89, 1)):
                with self.subTest(hits=hits):
                    result = self.collect(hits=hits, expected=code)
                    self.assertNotIn("event", result)
                    latest = self.latest()
                    self.assertEqual("coverage.collected", latest["type"])
                    revision = load_json(shard)["observation"]["revision"]
                    self.assertEqual(latest["id"], revision["event"]["id"])
                    self.assertEqual(latest["graph_version"], revision["graph_version"])
            before = shard.read_bytes(), shard.stat().st_mtime_ns
            self.cli("coverage")
            self.cli("coverage", "--collect", expected=2)
            self.assertEqual(before, (shard.read_bytes(), shard.stat().st_mtime_ns))

    def test_missing_evidence_action(self):
        self.prepare()
        self.joint()
        result = self.cli("inspect", "--audit-readiness", GATE)
        self.assertFalse(result["ready"])
        self.assertIn("coverage --collect", " ".join(result["blockers"]))
        self.assertFalse(self.marker.exists())

    def check_schema(self, name, result):
        jsonschema.validate(result, load_json(PLUGIN / f"schemas/{name}.schema.json"))

    def latest(self):
        head = load_json(self.root / ".pyramid/head.json")
        event = load_json(self.root / ".pyramid/events" / (head["event"]["id"] + ".json"))
        self.check_schema("event", event)
        if event["type"] == "coverage.collected":
            self.check_schema("coverage-evidence", event["payload"]["coverage_evidence"])
        return event

    def audit(self, node, *, expected=0, result="pass"):
        data = dict(schema="audit-result-v1", target=node, result=result,
                    affected_claims=[node], recommended_action="advance")
        if result == "fail":
            data.update(recommended_action="repair", checks=[
                dict(id="fixture", result="failed", evidence=["test observation"])])
        elif node != GATE:
            data["proofs"] = [self.cli("inspect", "--harness", node)["reusable_proofs"][0]]
        return self.cli("audit", "--actor", "reviewer", "--node", node, "--result", result,
                        "--evidence", self.fixture.write("audit.json", data), expected=expected)

    def assert_denied(self, target, reason):
        before = self.snapshot()
        status = self.cli("inspect", "--audit-readiness", target)
        self.assertFalse(status["ready"])
        self.assertEqual(reason, status["line_coverage"]["current"]["reason"])
        self.assertIn(reason, self.audit(target, expected=2)["error"])
        self.assertIn(reason, self.cli("close", "--actor", "owner", expected=2)["error"])
        self.assertEqual(before, self.snapshot())

    def matrix(self, fmt):
        self.prepare(fmt)
        self.joint()
        self.assert_denied(GATE, "missing")
        rows = []
        for hits in (89, 90, 91):
            code = int(hits < 90)
            status = self.collect(expected=code, hits=hits)
            self.check_schema("coverage-status", status)
            current = status["current"]
            self.assertEqual((hits, 100), (current["covered"], current["total"]))
            self.assertEqual(hits >= 90, current["valid"])
            event = self.latest()
            self.assertEqual("coverage.collected", event["type"])
            readiness = self.cli("inspect", "--audit-readiness", GATE)
            self.assertEqual(hits >= 90, readiness["ready"], readiness["blockers"])
            self.assertEqual(status, readiness["line_coverage"])
            rows.append(dict(format=fmt, collect_exit=code, ready=readiness["ready"],
                             current=current, event=event["payload"]["coverage_evidence"]))
            if hits == 89:
                self.assert_denied(GATE, "below_minimum")
            if hits == 90:
                self.audit(GATE)
                self.assertEqual(current["evidence_ref"], self.latest()["payload"]["line_coverage"]["evidence_ref"])
                self.audit("OUTCOME-010")
        self.collect(hits=89, expected=1)
        self.assert_denied(FINAL, "below_minimum")
        final = self.collect(hits=90)
        # A valid measurement does not satisfy the separate harness proof.
        pending = self.cli("inspect", "--audit-readiness", FINAL)
        self.assertTrue(pending["line_coverage"]["current"]["valid"])
        self.assertIn("proof entries", " ".join(pending["blockers"]))
        self.audit(FINAL)
        self.assertTrue(self.cli("inspect", "--audit-readiness", FINAL)["ready"])
        self.assertEqual("pass", self.latest()["payload"]["line_coverage"]["verdict"])
        self.assertTrue(self.cli("lifecycle")["closure_ready"])
        # A test input outside both the source glob and harness changes without a graph write.
        before = self.snapshot()
        extra = self.root / "test_entry.py"
        extra.write_text("assert False\n")
        stale = self.cli("coverage")
        self.assertEqual("pass", stale["historical"]["verdict"])
        self.assertEqual(final["current"]["evidence_ref"], stale["historical"]["evidence_ref"])
        self.assertEqual("stale", stale["current"]["reason"])
        for args in (("inspect", "--status"), ("inspect", "--summary"), ("lifecycle",)):
            view = self.cli(*args)
            self.assertFalse(view["closure_ready"])
            self.assertEqual(stale, view["line_coverage"])
        self.assertIn("stale", self.cli("close", "--actor", "owner", expected=2)["error"])
        self.assertEqual(before, self.snapshot())
        fresh = self.collect(hits=91)
        self.assertTrue(self.cli("lifecycle")["closure_ready"])
        finished = self.cli("close", "--actor", "owner")
        report = load_json(Path(finished["report"]))
        self.check_schema("final-report", report)
        proof = report["line_coverage"]
        self.assertEqual(proof["historical"], self.latest()["payload"]["line_coverage"])
        self.assertEqual(proof["current"], fresh["current"])
        self.assertEqual(proof, self.cli("inspect", "--status", "--full")["line_coverage"])
        self.assertIn("91/100", Path(finished["report_markdown"]).read_text())
        self.assertTrue(self.cli("validate")["valid"])
        before = self.snapshot()
        self.source.write_text("z = 1\n" * 100)
        closed = self.cli("inspect", "--status", "--full")["line_coverage"]
        self.assertEqual(proof["historical"], closed["historical"])
        self.assertEqual("stale", closed["current"]["reason"])
        self.cli("coverage", "--collect", "--actor", "reviewer", expected=2)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(6, self.marker.read_text().count("ran"))
        return dict(rows=rows, final_report=proof, closed_after_source_edit=closed,
                    before_fresh_collection=stale, application_audit=final)

    def test_lcov_matrix_and_finalization(self):
        self.matrix("lcov")

    def test_coverage_json_matrix_and_finalization(self):
        self.matrix("coverage-json")

    def test_failure_supersedes_pass_and_failed_audit_remains_available(self):
        self.prepare()
        self.joint()
        self.collect()
        for mode, reason in (("exit", "command_failed"), ("skip", "tests_skipped"),
                             ("fail", "tests_failed"), ("error", "tests_failed"),
                             ("missing-report", "incomplete"), ("missing-junit", "incomplete")):
            with self.subTest(mode=mode):
                status = self.collect(expected=1, mode=mode)
                self.assertEqual(reason, status["current"]["reason"])
                self.check_schema("coverage-status", status)
                self.assertEqual(reason, self.latest()["payload"]["coverage_evidence"]["reason"])
                self.assert_denied(GATE, reason)
        self.audit(GATE, result="fail")
        self.assertEqual("fail", self.cli("coverage")["historical"]["verdict"])
        self.assertEqual("audit.fail", self.latest()["type"])
        self.assertFalse(self.cli("inspect", "--audit-readiness", GATE)["ready"])

    def test_no_run_during_reads_or_refusals(self):
        self.prepare()
        self.cli("coverage", "--collect", expected=2)
        self.cli("coverage", "--collect", "--actor", "a", "--expected-version", "88", expected=2)
        self.assertFalse(self.marker.exists())
        status = self.collect()
        before = self.snapshot()
        for args in (("inspect", "--summary"), ("inspect", "--status"),
                     ("inspect", "--status", GATE), ("inspect", "--audit-readiness", GATE),
                     ("inspect", "--audit-readiness", GATE, "--readiness-summary"), ("lifecycle",)):
            view = self.cli(*args)
            self.assertEqual(status, view["line_coverage"])
        self.assertEqual(status, self.cli("coverage"))
        self.assertEqual("ran\n", self.marker.read_text())
        self.assertEqual(before, self.snapshot())

    def test_scope_completeness_empty_and_no_rounding(self):
        self.prepare("coverage-json", total=1001)
        self.assertEqual("below_minimum", self.collect(hits=900, total=1001, expected=1)["current"]["reason"])
        self.assertEqual("empty", self.collect(hits=0, total=0, expected=1)["current"]["reason"])
        extra = self.root / "src/extra.py"
        extra.write_text("required\n")
        self.assertEqual("incomplete", self.collect(expected=1)["current"]["reason"])
        extra.unlink()
        self.source.unlink()
        self.assertEqual("empty", self.collect(report='{"files": {}}', expected=1)["current"]["reason"])

    def test_changed_scope_requires_success_even_without_applicable_lines(self):
        self.prepare(changed=True)
        self.assertEqual("tests_skipped", self.collect(mode="skip", expected=1)["current"]["reason"])
        current = self.collect()["current"]
        self.assertEqual(("no_applicable_lines", 0, 0), (current["reason"], current["covered"], current["total"]))
        self.source.write_text("x = 1\n" * 99 + "x = 2\n")
        self.assertEqual("stale", self.cli("coverage")["current"]["reason"])
        current = self.collect(expected=1)["current"]
        self.assertEqual((0, 1), (current["covered"], current["total"]))
        self.assertEqual("passed", self.collect(hits=100)["current"]["reason"])
        self.git("add", "src")
        self.git("commit", "-q", "-m", "a later branch head")
        self.assertTrue(self.cli("coverage")["current"]["valid"])
        (self.root / ".git").rename(self.files / "disconnected")
        self.assertEqual("baseline_unavailable", self.cli("coverage")["current"]["reason"])
        self.cli("coverage", "--collect", "--actor", "collector", expected=2)
        self.assertEqual(4, self.marker.read_text().count("ran"))

    def test_runner_must_not_change_project_inputs(self):
        self.prepare()
        self.assertEqual("stale", self.collect(mode="edit", expected=1)["current"]["reason"])
        self.source.write_text("x = 1\n" * 100)
        self.assertFalse(self.cli("coverage")["current"]["valid"])

    def test_failed_audit_without_measurement_does_not_become_a_pass(self):
        self.prepare()
        self.joint()
        self.audit(GATE, result="fail")
        failure = self.latest()
        historical = dict(writer="pyramid-coverage-v1", verdict="fail", evidence_ref=None)
        self.assertEqual(historical, failure["payload"]["line_coverage"])
        before = self.cli("inspect", "--status")["line_coverage"]
        self.assertEqual("missing", before["current"]["reason"])
        self.assertEqual(historical, before["historical"])
        after = self.collect()
        self.assertTrue(after["current"]["valid"])
        self.assertEqual(historical, after["historical"])
        self.check_schema("coverage-status", after)
        with self.assertRaises(jsonschema.ValidationError):
            self.check_schema("coverage-status", dict(after, historical=dict(historical, verdict="pass")))
        with self.assertRaises(jsonschema.ValidationError):
            self.check_schema("event", dict(failure, payload={"line_coverage": dict(historical, verdict="pass")}))

    def test_unrelated_dependency_links_and_unsupported_inputs(self):
        self.prepare()
        bindir = self.root / "node_modules/.bin"
        bindir.mkdir(parents=True)
        (bindir / "tool").symlink_to("../tool")
        self.assertTrue(self.collect()["current"]["valid"])
        (self.root / "src/link.py").symlink_to(self.source)
        self.assertEqual("invalid", self.cli("coverage")["current"]["reason"])
        self.cli("coverage", "--collect", "--actor", "worker", expected=2)
        self.assertEqual("ran\n", self.marker.read_text())

    def test_policy_and_test_edits_require_fresh_collection(self):
        self.prepare()
        evidence = self.collect()
        tests = self.root / "tests/runner.py"
        tests.write_text(RUNNER + "\n# revised checks\n")
        self.assertEqual("stale", self.cli("coverage")["current"]["reason"])
        tests.write_text(RUNNER)
        self.assertEqual(evidence, self.cli("coverage"))
        floor = self.root / ".pyramid-coverage.json"
        write_json(floor, {"coverage_gate": dict(self.policy, minimum=95)})
        self.assertEqual("policy_mismatch", self.cli("coverage")["current"]["reason"])
        self.cli("coverage", "--collect", "--actor", "collector", expected=2)
        self.assertEqual("ran\n", self.marker.read_text())
        write_json(self.candidate, dict(self.gated, coverage_gate=dict(self.policy, minimum=95)))
        self.cli("replan", "--plan", self.candidate, "--actor", "planner",
                 "--reason", "adopt the increased minimum", "--apply")
        self.assertEqual("stale", self.cli("coverage")["current"]["reason"])
        self.assertEqual("below_minimum", self.collect(expected=1)["current"]["reason"])
        self.assertTrue(self.collect(hits=95)["current"]["valid"])
