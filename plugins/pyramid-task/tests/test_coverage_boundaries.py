"""C03 boundaries: what ends a measurement's validity, and which decisions become history."""
from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

import test_coverage_evidence as fixture
from pyramid_core import PyramidError, audit_node, close_project, load_project
import pyramid_plan_commands as closing
import pyramid_task_commands as commands
from pyramid_coverage_io import coverage_status
from pyramid_files import write_json

GATE = fixture.GATE
# The fixture class has tests of its own. Reuse only its helpers.
Helpers = type("Helpers", (), {name: value for name, value in vars(fixture.CoverageEvidenceTests).items()
                               if not name.startswith(("test_", "__"))})


class CoverageBoundaryTests(Helpers, unittest.TestCase):
    def runner(self, extra):
        (self.root / "tests/runner.py").write_text(fixture.RUNNER + extra)

    def test_a_raised_minimum_needs_a_new_measurement_even_when_the_old_one_reaches_it(self):
        self.prepare()
        self.assertTrue(self.collect(hits=95)["current"]["valid"])
        self.policy.update(minimum=95)
        write_json(self.candidate, self.gated)
        self.cli("replan", "--plan", self.candidate, "--actor", "planner", "--reason", "raise the minimum", "--apply")
        current = self.cli("coverage")["current"]
        self.assertEqual((False, "stale"), (current["valid"], current["reason"]))
        self.assertTrue(self.collect(hits=95)["current"]["valid"])

    def test_a_state_change_during_the_run_rejects_publication(self):
        self.prepare()
        take = [sys.executable, str(fixture.PLUGIN / "scripts/pyramid.py"), "take", "--node", "RESEARCH-101",
                "--actor", "another-worker", "--project", str(self.root)]
        self.runner(f"\nimport subprocess\nsubprocess.run({take!r}, check=True, capture_output=True)\n")
        write_json(self.control, {})
        refused = self.cli("coverage", "--collect", "--actor", "collector", expected=2)
        self.assertIn("changed during coverage collection", refused["error"])
        self.assertEqual("task.taken", self.latest()["type"])
        self.assertEqual("missing", self.cli("coverage")["current"]["reason"])

    def test_audit_cannot_publish_an_obsolete_measurement_after_examination(self):
        self.prepare()
        self.joint()
        self.collect()
        approved = self.latest()
        examine = commands.examine
        data = dict(schema="audit-result-v1", target=GATE, result="pass",
                    affected_claims=[GATE], recommended_action="advance")
        evidence = self.fixture.write("audit.json", data)

        def change(*args, **kwargs):
            result = examine(*args, **kwargs)
            self.runner("\n# revised between the first check and publication\n")
            return result

        with patch.object(commands, "examine", side_effect=change):
            with self.assertRaisesRegex(PyramidError, "coverage changed during audit"):
                audit_node(self.root, GATE, "reviewer", "pass", evidence)
        self.assertEqual(approved, self.latest())
        self.assertEqual("stale", self.cli("coverage")["current"]["reason"])
        self.runner("")  # Restore the submitted proof's inputs before recollecting.
        self.collect()
        self.audit(GATE)
        self.assertEqual("audit.pass", self.latest()["type"])

    def test_new_repository_floor_during_close_blocks_an_ungated_plan(self):
        runner = self.harness(self.plan)
        self.cli_create(self.plan)
        runner.complete()
        before = self.snapshot()
        make_report = closing._completion_report

        def add_floor(*args, **kwargs):
            report = make_report(*args, **kwargs)
            fixture.planning.CoveragePlanningTests.repository_floor(self, self.policy)
            return report

        with patch.object(closing, "_completion_report", side_effect=add_floor):
            with self.assertRaisesRegex(PyramidError, "coverage changed during close"):
                close_project(self.root, "owner")
        self.assertEqual(before, self.snapshot())
        self.assertEqual("policy_mismatch", self.cli("coverage")["current"]["reason"])

    def test_a_linked_report_is_not_evidence(self):
        self.prepare()
        for link in ("symlink", "link"):
            with self.subTest(link=link):
                self.runner(f"\nimport os\nkept = control + '.{link}'\n"
                            f"os.replace(report, kept)\nos.{link}(kept, report)\n")
                self.assertEqual("incomplete", self.collect(expected=1)["current"]["reason"])

    def test_changed_scope_without_any_executable_line_is_empty(self):
        self.prepare("coverage-json", changed=True)
        current = self.collect(hits=0, total=0, expected=1)["current"]
        self.assertEqual((False, "empty"), (current["valid"], current["reason"]))

    def test_only_applicable_decisions_of_a_known_writer_are_history(self):
        self.prepare()
        self.joint()
        self.collect()
        self.audit(GATE)
        passed = self.cli("coverage")["historical"]
        self.assertEqual("pass", passed["verdict"])
        self.audit("OUTCOME-010")
        self.assertNotIn("line_coverage", self.latest()["payload"])
        self.assertEqual(passed, self.cli("coverage")["historical"])
        with patch("pyramid_coverage_io.WRITER", "another-writer"):
            status = coverage_status(*load_project(self.root))
        self.assertEqual(dict.fromkeys(("writer", "verdict", "evidence_ref")), status["historical"])
        self.assertEqual("invalid", status["current"]["reason"])
