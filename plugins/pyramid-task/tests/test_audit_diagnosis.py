"""Regression coverage for a failed observation versus a missing proof."""
import json
import subprocess
import sys
import unittest

import jsonschema
import test_runtime as rt
import test_verification as harness
import pyramid_core as core
from pyramid_diagnosis import CLASSES

NODE = "RESEARCH-101"


def finding(kind="proof_gap", **updates):
    check = dict(id="manifest", result="failed", evidence=["missing-link"],
                 failure_class=kind, source="reviewer", criterion="AC-101-01",
                 missing_facts=["input binding"], resume_when="manifest digest matches")
    check.update(updates)
    return check


def audit(checks, result="fail"):
    return dict(schema="audit-result-v1", target=NODE, result=result, checks=checks,
                affected_claims=[NODE], recommended_action="advance" if result == "pass" else "repair")


def resolution(ref="bound-manifest"):
    return audit([dict(id="manifest", result="passed", evidence=[ref])], "pass")


class DiagnosisTests(unittest.TestCase):
    def setUp(self):
        self.fx = rt.PyramidRuntimeTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.addCleanup(self.fx.tearDown)
        self.root = self.fx.root
        self.schema = core.load_json(rt.PLUGIN_ROOT / "schemas/audit-result.schema.json")

    def implement(self):
        core.take_task(self.root, "worker", nid=NODE)
        core.update_task(self.root, NODE, "worker", "implemented",
                         result_path=self.fx.result_for(NODE, ["AC-101-01"]))

    def state(self):
        return core.load_project(self.root)[2]

    def record(self, payload):
        path = self.fx.write_json("audit.json", payload)
        return core.audit_node(self.root, NODE, "reviewer", payload["result"], path)

    def test_cli_recheck_retains_implementation_and_prevents_retake(self):
        self.implement()
        prior = self.state()["nodes"][NODE]["last_result"]

        def cli(data):
            path = self.fx.write_json("audit-cli.json", data)
            cmd = [sys.executable, rt.PLUGIN_ROOT / "scripts/pyramid.py", "audit", "--project",
                   self.root, "--actor", "reviewer", "--node", NODE, "--result", data["result"],
                   "--evidence", path, "--json"]
            return json.loads(subprocess.check_output(cmd, text=True))

        data = audit([finding()])
        jsonschema.validate(data, self.schema)
        response = cli(data)
        self.assertEqual(response["status"], "pending")
        self.assertEqual(response["event"]["type"], "audit.pending")
        item = self.state()["nodes"][NODE]
        self.assertEqual((item["execution"], item["verification"]), ("implemented", "pending"))
        self.assertEqual(item["last_result"], prior)
        self.assertIsNone(item["owner"])
        with self.assertRaises(core.PyramidError):
            core.take_task(self.root, "worker", nid=NODE)
        with self.assertRaises(core.PyramidError):
            core.close_project(self.root, "owner")
        self.assertEqual(cli(resolution())["status"], "pass")
        self.assertEqual(self.state()["nodes"][NODE]["last_result"], prior)

    def test_old_and_mixed_product_failures_still_require_repair(self):
        self.implement()
        failed = {"id": "product", "result": "failed", "evidence": ["probe"]}
        result = self.record(audit([finding(), failed]))
        self.assertEqual(result["status"], "fail")
        self.assertEqual(self.state()["nodes"][NODE]["execution"], "needs-rework")
        self.implement()
        with self.assertRaisesRegex(core.PyramidError, "unresolved check product"):
            self.record(resolution())
        resolved = dict(id="product", result="passed", evidence=["fixed"])
        result = self.record(audit([finding("implementation_defect"), resolved]))
        self.assertEqual(result["event"]["type"], "audit.fail")
        self.assertEqual(self.state()["nodes"][NODE]["execution"], "needs-rework")

    def test_missing_or_replayed_evidence_does_not_advance(self):
        self.implement()
        self.record(audit([finding()]))
        before = self.state()
        for bad in (audit([finding()]), resolution("missing-link"),
                    audit([{"id": "other", "result": "passed", "evidence": ["x"]}], "pass")):
            with self.assertRaises(core.PyramidError):
                self.record(bad)
            self.assertEqual(self.state(), before)

    def test_invalid_or_premature_diagnosis_is_rejected(self):
        with self.assertRaises(core.PyramidError):
            self.record(audit([finding()]))
        self.implement()
        before = self.state()
        for check in (finding("unknown"), finding(missing_facts=[]), finding(source=" "),
                      finding(resume_when=""), finding(result="passed")):
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(audit([check]), self.schema)
            with self.assertRaises(core.PyramidError):
                self.record(audit([check]))
        with self.assertRaisesRegex(core.PyramidError, "criterion"):
            self.record(audit([finding(criterion="other")]))
        self.assertEqual(self.state(), before)

    def test_contract_or_prerequisite_does_not_self_dispatch(self):
        self.implement()
        for kind in CLASSES:
            if kind != "implementation_defect":
                result = self.record(audit([finding(kind)]))
                self.assertEqual(result["status"], "pending")
                self.assertIn(kind, self.state()["nodes"][NODE]["blocker"])
        self.assertEqual(core.load_project(self.root)[1]["revision"], 1)

    def test_regression_invalidates_passed_consumers(self):
        self.fx.complete_graph()
        self.record(audit([finding()]))
        nodes = self.state()["nodes"]
        self.assertNotEqual(nodes["INTENT-001"]["verification"], "passed")
        self.assertEqual(nodes[NODE]["execution"], "implemented")

    def test_bound_proof_cannot_hide_the_gap_or_ignore_drift(self):
        fx = harness.HarnessTests()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        fx.implement(NODE)

        def send(data):
            return core.audit_node(fx.root, NODE, "checker", data["result"], fx.write("diag.json", data))

        send(audit([finding(id="EVREQ-101-01")]))
        with self.assertRaisesRegex(core.PyramidError, "unresolved check"):
            fx.audit(NODE)
        path = fx.root / "inputs" / (NODE + ".txt")
        original = path.read_bytes()
        path.write_text("changed")
        passed = resolution()
        passed["checks"][0]["id"] = "EVREQ-101-01"
        with self.assertRaisesRegex(core.PyramidError, "proof"):
            send(passed)
        path.write_bytes(original)
        self.assertEqual(send(passed)["status"], "pass")
