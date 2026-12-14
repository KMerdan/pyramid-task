"""Exercise direct replans through the same publication paths as 4.4."""
import copy
import unittest

import jsonschema
import test_runtime as rt
import pyramid_core as core


class IntentProtectionTests(unittest.TestCase):
    def setUp(self):
        self.fx = rt.PyramidRuntimeTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.addCleanup(self.fx.tearDown)
        self.root = self.fx.root
        self.plan = core.load_json(self.fx.example)

    def revise(self, plan, apply, *, owner=False, reason="verified change", guard=None):
        return core.replan_project(self.root, self.fx.write_json("next.json", plan),
                                   "lead", reason, apply, owner, guard)

    def test_same_id_edit_rejected_before_publication(self):
        initial = core.load_project(self.root)[1:]
        for field, value in (("statement", "Something else"), ("constraints", []),
                             ("non_goals", []), ("success_evidence", [
                                 dict(req, description="Always succeeds")
                                 for req in self.plan["intent"]["success_evidence"]])):
            plan = copy.deepcopy(self.plan)
            plan["intent"][field] = value
            for apply in (False, True):
                with self.subTest(field=field, apply=apply):
                    with self.assertRaisesRegex(core.PyramidError, "Protected intent"):
                        self.revise(plan, apply)
                    self.assertEqual(initial, core.load_project(self.root)[1:])

    def test_assumption_and_scoped_edit_keep_other_proofs_and_stale_guard(self):
        self.fx.complete_graph()
        self.plan["intent"]["assumptions"][0]["statement"] = "Revised hypothesis"
        preview = self.revise(self.plan, False)
        self.assertEqual(preview["invalidated_claims"], [])
        guard = {"context_id": preview["context"]["id"]}
        task = next(n for n in self.plan["nodes"] if n["id"] == "TASK-201")
        task["acceptance_criteria"][0]["description"] += " using the new validated path"
        preview = self.revise(self.plan, False, guard=guard)
        applied = self.revise(self.plan, True, guard=guard)
        self.assertEqual(preview["invalidated_claims"], applied["event"]["payload"]["invalidated_claims"])
        self.assertEqual(preview["stale_inspections"], applied["stale_inspections"])
        self.assertIn("INTENT-001", preview["invalidated_claims"])
        self.assertNotIn("RESEARCH-101", preview["invalidated_claims"])
        self.assertEqual(core.load_project(self.root)[2]["nodes"]["RESEARCH-101"]["verification"], "passed")
        with self.assertRaises(core.PyramidError):
            self.revise(self.plan, True, guard=guard)

    def test_owner_edit_is_recorded_and_requires_new_acceptance(self):
        self.fx.complete_graph()
        self.plan["intent"]["success_evidence"][1]["description"] += " and retry twice"
        with self.assertRaisesRegex(core.PyramidError, "approval"):
            self.revise(self.plan, False, owner=True, reason="  ")
        preview = self.revise(self.plan, False, owner=True)
        applied = self.revise(self.plan, True, owner=True)
        event = applied["event"]
        jsonschema.validate(event, core.load_json(rt.PLUGIN_ROOT / "schemas/event.schema.json"))
        change = event["payload"]["intent_change"]
        self.assertEqual(change, preview["intent_change"])
        self.assertEqual(change["fields"], ["success_evidence"])
        self.assertNotEqual(change["before_sha256"], change["after_sha256"])
        state = core.load_project(self.root)[2]["nodes"]
        self.assertEqual(state["RESEARCH-101"]["verification"], "passed")
        self.assertNotEqual(state["INTENT-001"]["verification"], "passed")
        with self.assertRaises(core.PyramidError):
            core.close_project(self.root, "lead")

    def test_intent_alone_cannot_be_its_own_coverage(self):
        for node in self.plan["nodes"]:
            if node["kind"] != "intent":
                node["source_requirements"] = ["REQ-001"]
        with self.assertRaisesRegex(core.PyramidError, "active requirement coverage"):
            self.revise(self.plan, False)

    def test_owner_scope_change_clears_global_verification(self):
        self.fx.complete_graph()
        self.plan["intent"]["constraints"].append("Newly authorized offline requirement")
        self.revise(self.plan, True, owner=True)
        state = core.load_project(self.root)[2]["nodes"]
        self.assertFalse(any(x["verification"] == "passed" for x in state.values()))
