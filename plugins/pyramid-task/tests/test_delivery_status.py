"""Verify the current-intent read model against authoritative queries."""
import json
import subprocess
import sys
import unittest
from unittest import mock

import jsonschema
import test_runtime as rt
import test_parallel
import test_audit_diagnosis as audit
from pyramid_queries import inspect_project
from pyramid_status import render_status


class DeliveryStatusTests(unittest.TestCase):
    def fixture(self, cls=rt.PyramidRuntimeTests):
        case = cls()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.addCleanup(case.tearDown)
        self.root = case.root
        return case

    def status(self, **options):
        report = inspect_project(self.root, status_view=True, **options)
        jsonschema.validate(report, json.loads((rt.PLUGIN_ROOT / "schemas/status.schema.json").read_text()))
        return report

    def test_read_only_parallel_suggestion_and_limits(self):
        case = self.fixture(test_parallel.ParallelRuntimeTests)
        before = case.canonical_snapshot()
        with mock.patch("pyramid_stage_runner.pending_checks", side_effect=AssertionError):
            data = self.status(max_agents=2)
            self.assertIsNone(self.status(max_agents=1)["suggested_batch"])
        batch = inspect_project(self.root, parallel_ready=True, max_agents=2)["groups"][0]
        self.assertEqual(data["suggested_batch"]["task_ids"], batch["task_ids"])
        self.assertIn("not dispatched", render_status(data))
        self.assertEqual(before, case.canonical_snapshot())

    def test_status_matches_readiness_and_summary(self):
        self.fixture()
        data = self.status(status_full=True)
        self.assertEqual(data["focus"], inspect_project(self.root, audit_readiness="GATE-290"))
        self.assertEqual(data["acceptance_criteria"][0]["id"], "AC-290-01")
        self.assertIn("EVREQ-290-01", render_status(data))
        summary = inspect_project(self.root)
        for key in ("ready", "context", "blocked", "closure_ready"):
            self.assertEqual(data[key], summary[key])
        self.assertNotIn("focus", summary)
        self.assertEqual(data["progress"]["primary"], summary["summary"]["primary_nodes"])

    def test_gate_then_outcome_then_intent(self):
        case = self.fixture()
        for name, ids in (("RESEARCH-101", ["AC-101-01"]), ("CONTRACT-102", ["AC-102-01"]),
                          ("TASK-201", ["AC-201-01", "AC-201-02"]), ("GATE-290", ["AC-290-01"])):
            case.complete_and_audit(name, ids)
        self.assertEqual(self.status()["focus"]["target"], "OUTCOME-010")
        for name in ("OUTCOME-010", "INTENT-001"):
            self.assertEqual(self.status()["focus"]["target"], name)
            rt.audit_node(self.root, name, "auditor", "pass", case.audit_for(name))
        data = self.status()
        self.assertIsNone(data["focus"])
        self.assertTrue(data["closure_ready"])

    def test_gap_is_not_a_new_implementation(self):
        case = audit.DiagnosisTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.root = case.root
        case.implement()
        case.record(audit.audit([audit.finding()]))
        data = self.status()
        self.assertEqual(data["progress"]["implemented"], 1)
        self.assertEqual(data["diagnoses"][0]["reason"], "proof_gap")
        self.assertIn("manifest digest matches", render_status(data))
        self.assertNotIn(audit.NODE, data["ready"])
        case.record(audit.resolution())
        self.assertFalse(self.status()["diagnoses"])

    def test_cli(self):
        self.fixture()
        cmd = [sys.executable, "-B", rt.PLUGIN_ROOT / "scripts/pyramid.py", "inspect",
               "--project", self.root, "--status"]
        self.assertIn("GATE-290", subprocess.check_output(cmd, text=True))
        self.assertEqual(json.loads(subprocess.check_output(cmd + ["--json"], text=True)), self.status())
        self.assertNotEqual(subprocess.run(cmd + ["--summary"], capture_output=True).returncode, 0)
