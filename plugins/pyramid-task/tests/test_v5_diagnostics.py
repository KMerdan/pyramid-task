import unittest
import jsonschema
import test_v5_storage as base
from pyramid_diagnosis import criterion_errors
from pyramid_projection import _report_markdown, _completion_report
from pyramid_storage import load_project
from pyramid_errors import PyramidError
from pyramid_files import load_json


class Diagnosis(unittest.TestCase):
    setUp = base.StorageTests.setUp
    node = "RESEARCH-101"

    def test_hana_mixed(self):
        core = base.core
        n = self.node
        core.take_task(self.root, "worker", nid=n)
        core.update_task(self.root, n, "worker", "implemented",
                         result_path=self.fx.result_for(n, ["AC-101-01"]))
        audit = load_json(self.fx.audit_for(n, "fail"))
        audit["checks"] = [
            dict(id="card", result="passed", evidence=["candidate"]),
            dict(id="live", result="unrun", evidence=["grant-log"], criterion="AC-101-01",
                 failure_class="external_prerequisite", missing_facts=["delivery"],
                 source="grant-log", resume_when="signer assigned")]
        audit["recommended_action"] = "block"
        jsonschema.validate(audit, load_json(base.rt.PLUGIN_ROOT / "schemas/audit-result.schema.json"))
        def submit(data):
            return core.audit_node(self.root, n, "check", data["result"], self.fx.write_json("audit.json", data))
        self.assertEqual("pending", submit(audit)["status"])
        item = load_project(self.root)[2]["nodes"][n]
        self.assertEqual(("implemented", "pending"), (item["execution"], item["verification"]))
        for bad in (audit, dict(audit, result="pass", checks=audit["checks"][:1])):
            with self.assertRaises(PyramidError):
                submit(bad)
        audit["checks"][1] = dict(id="live", result="passed", evidence=["live-run"])
        self.assertEqual("pass", submit(dict(audit, result="pass", recommended_action="advance"))["status"])

    def test_witness_and_report(self):
        self.assertTrue(criterion_errors(dict(kind="axiom", witness_pos="login", witness_neg="login")))
        _, plan, state = load_project(self.root)
        plan["decisions"][0]["deferral"] = dict(obligation="restart and delivery", scope="specialist",
                                               owner="release lead", reason="grant", recheck="grant issued")
        report = _completion_report(plan, state, "planner", "now")
        self.assertIn("restart and delivery", _report_markdown(report))
