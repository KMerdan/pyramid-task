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

    def bound(self):
        import test_verification
        case = test_verification.HarnessTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.root = case.root
        return case

    def node_status(self, node):
        result = inspect_project(self.root, status_view=node, status_full=True)
        jsonschema.validate(result, json.loads((rt.PLUGIN_ROOT / "schemas/status.schema.json").read_text()))
        self.assertEqual(result["focus"], inspect_project(self.root, audit_readiness=node))
        return result

    def test_current_proof_refresh_and_unaffected_branch(self):
        case = self.bound()
        self.assertEqual(self.node_status(audit.NODE)["evidence"][0]["action"], "collect")
        case.complete()
        self.assertTrue(self.status()["closure_ready"])
        row = self.node_status("GATE-290")["evidence"][0]
        self.assertEqual(row["action"], "reuse")
        self.assertEqual(row["owner"], "TASK-201/EVREQ-201-01")
        self.assertEqual(row["audited_runs"], row["runs"])
        self.assertTrue(row["runs"])
        path = self.root / "inputs/TASK-201.txt"
        path.write_text("changed")
        report = self.status()
        self.assertFalse(report["closure_ready"])
        self.assertTrue(report["closure_blockers"])
        self.assertIn("candidate inputs changed", render_status(report))
        self.assertEqual(self.node_status(audit.NODE)["evidence"][0]["action"], "reuse")
        for node in ("TASK-201", "GATE-290", "INTENT-001"):
            invalid = self.node_status(node)["evidence"][0]
            self.assertEqual(invalid["action"], "refresh")
            self.assertFalse(invalid["runs"])
            self.assertFalse(invalid["audited_runs"])
        path.unlink()
        data = self.node_status("GATE-290")
        self.assertTrue(data["setup_blockers"])
        self.assertEqual(data["evidence"][0]["action"], "blocked")

    def test_legacy_and_recorded_hold(self):
        self.fixture()
        rt.take_task(self.root, "worker", nid=audit.NODE)
        rt.update_task(self.root, audit.NODE, "worker", "blocked", reason="Device disconnected")
        report = self.node_status(audit.NODE)
        self.assertEqual(report["evidence"][0]["action"], "unknown")
        self.assertIn("Device disconnected", render_status(report))
        with self.assertRaises(rt.PyramidError):
            inspect_project(self.root, status_view="UNKNOWN")

    def test_diagnosis_action_requires_recorded_class(self):
        for kind, expected in (("implementation_defect", "Repair"), ("external_prerequisite", "Restore"),
                               ("proof_gap", "Supply"), (None, "Inspect")):
            with self.subTest(kind=kind):
                case = audit.DiagnosisTests()
                case.setUp()
                self.addCleanup(case.doCleanups)
                self.root = case.root
                case.implement()
                check = audit.finding(kind) if kind else dict(id="other", result="failed", evidence=["obs"])
                case.record(audit.audit([check]))
                report = self.status()
                self.assertEqual(report["diagnoses"][0]["reason"], kind or "unclassified")
                self.assertIn("Next: " + expected, render_status(report))

    def test_legacy_unclassified_fields_preserve_status(self):
        case = audit.DiagnosisTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.root = case.root
        case.implement()
        case.record(audit.audit([
            dict(id="legacy", result="failed", evidence=["obs"], missing_facts=None),
            dict(id="extra", result="failed", evidence=["obs"], missing_facts=[1, "details"],
                 resume_when={"old": True}),
        ]))
        before = case.state()
        compact = inspect_project(self.root, status_view=audit.NODE)
        jsonschema.validate(compact, json.loads((rt.PLUGIN_ROOT/"schemas/node-status.schema.json").read_text()))
        for report in (self.status(), compact, self.node_status(audit.NODE)):
            self.assertEqual([row["missing"] for row in report["diagnoses"]], [[], ["details"]])
            self.assertIn("unclassified", render_status(report))
            self.assertIsNone(report["diagnoses"][1]["resume"])
        self.assertEqual(before, case.state())

    def test_cli_target_and_changed_artifact(self):
        case = self.bound()
        case.implement(audit.NODE)
        cmd = [sys.executable, "-B", rt.PLUGIN_ROOT / "scripts/pyramid.py", "inspect",
               "--project", self.root, "--status", audit.NODE, "--full", "--json"]
        before = json.loads(subprocess.check_output(cmd, text=True))
        self.assertEqual(before, self.node_status(audit.NODE))
        case.artifact.write_text("modified")
        self.assertEqual(before, self.node_status(audit.NODE))
        from pyramid_verification import ARTIFACT_DIR
        next((self.root / ARTIFACT_DIR).iterdir()).write_text("corrupt test copy")
        failed = subprocess.run(cmd, text=True, capture_output=True)
        self.assertEqual(failed.returncode, 2)
        self.assertIn("canonical files do not match", json.loads(failed.stdout)["error"].lower())

    def test_closed_plan_has_no_live_decisions(self):
        case = self.bound()
        case.complete()
        audit.core.close_project(self.root, "coordinator")
        report = self.status()
        self.assertEqual(report["lifecycle"], "completed")
        self.assertIsNone(report["focus"])
        self.assertFalse(report["closure_ready"])
        self.assertFalse(report["evidence"] or report["closure_blockers"])
        with self.assertRaises(rt.PyramidError):
            inspect_project(self.root, status_view=audit.NODE)

    def test_implementation_run_is_not_a_passing_audit(self):
        case = self.bound()
        rt.take_task(self.root, "worker", nid=audit.NODE)
        rt.update_task(self.root, audit.NODE, "worker", "implemented",
                       result_path=case.write("work.json", case.result(audit.NODE)))
        report = self.node_status(audit.NODE)
        row = report["evidence"][0]
        self.assertTrue(row["runs"])
        self.assertFalse(row["audited_runs"])
        self.assertFalse(report["closure_ready"])

    def test_pause_does_not_turn_into_a_repair(self):
        case = self.fixture()
        rt.take_task(self.root, "worker", nid=audit.NODE)
        rt.pause_task(self.root, audit.NODE, "worker", "Wait for review", case.handoff_for())
        report = self.status()
        self.assertIn(audit.NODE, report["paused"])
        self.assertFalse(report["diagnoses"])
        self.assertNotIn(audit.NODE, report["ready"])

    def test_compact_node_uses_existing_decisions_without_project_scan(self):
        case = self.bound()
        case.implement(audit.NODE)
        full = self.node_status(audit.NODE)
        with mock.patch("pyramid_queries.build_parallel_frontier", side_effect=AssertionError), \
             mock.patch("pyramid_queries.completion_errors", side_effect=AssertionError):
            node = inspect_project(self.root, status_view=audit.NODE)
        jsonschema.validate(node, json.loads((rt.PLUGIN_ROOT / "schemas/node-status.schema.json").read_text()))
        for key, value in node["focus"].items():
            self.assertEqual(value, full["focus"][key])
        self.assertEqual(node["evidence"], full["evidence"])
        self.assertLess(len(json.dumps(node)), len(json.dumps(full)) * .65)
        cmd = [sys.executable, "-B", rt.PLUGIN_ROOT / "scripts/pyramid.py", "inspect",
               "--project", self.root, "--status", audit.NODE]
        self.assertIn("REUSE", subprocess.check_output(cmd, text=True))
        self.assertEqual(node, json.loads(subprocess.check_output(cmd + ["--json"], text=True)))

    def test_compact_diagnosis_is_local_and_truncation_explicit(self):
        from pyramid_status import node_status
        record = dict(execution="implemented", verification="pending",
                      last_audit=dict(checks=[audit.finding(id=str(i)) for i in range(10)]))
        summary = dict(target=audit.NODE, ready=False, blockers=["blocked"], audit_guard="guard",
                       refresh_inspection_ids=[], omitted_fields={"blockers": 2}, context={})
        result = node_status({"id": audit.NODE}, {audit.NODE: record}, summary,
                             dict(contracts=[], proof_templates=[], setup_blockers=[]))
        self.assertEqual(result["omitted"], {"blockers": 2, "diagnoses": 2})
        self.assertEqual(len(result["diagnoses"]), 8)
        self.assertIn("--full", result["details_query"])
        self.assertIn("manifest digest", render_status(result))
