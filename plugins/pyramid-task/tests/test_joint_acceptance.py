"""Exercise merged line coverage, owner-approved rule evidence and commit-time checks."""
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_coverage_evidence as coverage
import test_rule_evidence as rules
import pyramid_plan_commands as commands
from pyramid_errors import PyramidError

fixture = rules.fixture


class CombinedEvidence(unittest.TestCase):
    setUp = rules.ExecutedRules.setUp
    submit = rules.ExecutedRules.submit
    validate = rules.ExecutedRules.validate

    def test_line_coverage_and_responsibility_are_separate_at_the_publication_boundary(self):
        case = self.case
        source = case.root / "src/runner.py"
        runner = case.root / "tests/lines.py"
        runner.parent.mkdir()
        runner.write_text(coverage.RUNNER.replace("src/executor/entry.py", "src/runner.py"))
        control = fixture.write_json(case.directory / "control", {"total": 1, "hits": 1})
        gate = dict(scope="project", minimum=90, include=["src/runner.py"], exclude=[], format="lcov",
                    command=[sys.executable, "tests/lines.py", "lcov", "{report}", "{junit}", str(control)])
        original_plan = fixture.plan

        def gated(*args, **kwargs):
            return dict(original_plan(*args, **kwargs), schema_version=3, coverage_gate=gate)

        with patch.object(fixture, "plan", gated):
            rules.enroll(case)
        result = self.submit("A", "candidate")
        _, lines = case.cli("coverage", "--collect", "--actor", "collector")
        self.assertTrue(lines["current"]["valid"])
        denied = case.close("A", "ASSET-RUNNER", result, observe_refusal=True)
        self.assertEqual("audit:TASK-A", denied["stage"])
        self.assertIn("proof_gap", denied["error"])
        proof = rules.collect(case, "TASK-A")
        self.assertEqual("passed", proof["current"]["status"])
        original_cli = case.cli
        build = commands._completion_report

        def close_after_drift(*args, **kwargs):
            if args[0] != "close":
                return original_cli(*args, **kwargs)
            before = case.canonical()
            saved = runner.read_bytes()

            def changed(*params):
                report = build(*params)
                runner.write_bytes(saved + b"\n# measurement no longer matches\n")
                return report

            try:
                with patch.dict(os.environ, case.env), patch.object(commands, "_completion_report", changed):
                    with self.assertRaisesRegex(PyramidError, "coverage"):
                        commands.close_project(case.root, "owner")
                self.assertEqual(before, case.canonical())
                self.assertEqual("passed", original_cli("probe", "--node", "TASK-A", "--rule",
                                                       rules.RULE_ID)[1]["current"]["status"])
            finally:
                runner.write_bytes(saved)
            return original_cli(*args, **kwargs)

        with patch.object(case, "cli", side_effect=close_after_drift):
            final = case.close("A", "ASSET-RUNNER", result)
        report = fixture.read_json(case.meta / "reports" / Path(final["report"]).name)
        self.validate("final-report", report)
        self.assertTrue(report["line_coverage"]["current"]["valid"])
        self.assertEqual(proof["current"]["proof_id"], report["rule_decisions"][0]["proof_id"])
