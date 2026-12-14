import copy
import unittest
import jsonschema
import test_v5_storage as base
from pyramid_adaptation import canonical_sha256
from pyramid_errors import PyramidError
from pyramid_knowledge import events
from pyramid_plan_commands import replan_project
from pyramid_storage import load_project


class Intent(unittest.TestCase):
    setUp = base.StorageTests.setUp

    def test_drift_and_authority(self):
        _, plan, _ = load_project(self.root)
        for field in ("statement", "constraints", "non_goals", "success_evidence"):
            new = copy.deepcopy(plan)
            if field == "statement":
                new["intent"][field] += " broaden"
            elif field == "success_evidence":
                new["intent"][field][0]["description"] = "relax"
            else:
                new["intent"][field].append("extra")
            path = self.fx.write_json("plan.json", new)
            before = base.snapshot(self.root)
            for apply in (False, True):
                with self.assertRaisesRegex(PyramidError, "Protected"):
                    replan_project(self.root, path, "agent", "edit", apply)
                self.assertEqual(base.snapshot(self.root), before)
        result = replan_project(self.root, path, "owner", "owner decision 1", True, True)
        self.assertIn("authorization", result["event"]["payload"])
        new["intent"]["assumptions"][0]["confidence"] = "high"
        path = self.fx.write_json("plan.json", new)
        replan_project(self.root, path, "agent", "observed", True)

    def test_replay(self):
        self.fx.complete_and_audit("RESEARCH-101", ["AC-101-01"])
        paths, old, state = load_project(self.root)
        candidate = copy.deepcopy(old)
        candidate["nodes"][-1]["summary"] += " Verify persistence."
        advice = dict(evidence=[events(paths)[-1]["id"]], scope=["GATE-290"], requirement="REQ-001",
                      decision="replan", benefit="coverage", alternatives="continue", cost="one check", stop="verified")
        def run(plan, context, apply):
            package = dict(advice=advice, review=dict(candidate=canonical_sha256(plan),
                           advice=canonical_sha256(advice), verdict="accept", reason="preserved"))
            jsonschema.validate(package, base.rt.load_json(base.rt.PLUGIN_ROOT / "schemas/advice.schema.json"))
            return replan_project(self.root, self.fx.write_json("p.json", plan), "planner", "gate", apply,
                                  expected_version={"context_id": context},
                                  advice_path=self.fx.write_json("a.json", package))
        preview = run(candidate, state["context_id"], False)
        result = run(candidate, state["context_id"], True)
        self.assertEqual(preview["invalidated_claims"], result["event"]["payload"]["invalidated_claims"])
        self.assertEqual(preview["stale_inspections"], result["stale_inspections"])
        with self.assertRaisesRegex(PyramidError, "Stale"):
            run(old, state["context_id"], True)
        with self.assertRaisesRegex(PyramidError, "consumed"):
            run(old, load_project(self.root)[2]["context_id"], True)
