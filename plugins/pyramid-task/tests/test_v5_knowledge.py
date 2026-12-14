import unittest
import jsonschema
import test_v5_storage as base
import pyramid_knowledge as k
from pyramid_files import load_json
from pyramid_errors import PyramidError


class Knowledge(unittest.TestCase):
    setUp = base.StorageTests.setUp

    def test_rebuild_and_budget(self):
        before = base.snapshot(self.root)
        first = k.view(self.root)
        self.assertEqual(first, k.view(self.root))
        small = k.view(self.root, budget=450)
        self.assertGreater(small["omitted"], 0)
        self.assertLessEqual(k.size(small), 450)
        self.assertEqual(before, base.snapshot(self.root))

    def test_scoped_notes(self):
        ctx = k.view(self.root)["context"]["id"]
        n = dict(kind="lesson", text="Private observation", scope=["TASK-201"],
                 evidence=["EV-001"], supersedes=[])
        jsonschema.validate(n, load_json(base.rt.PLUGIN_ROOT / "schemas/knowledge-proposal.schema.json"))
        with self.assertRaises(PyramidError):
            k.record(self.root, "worker", ctx, dict(n, evidence=["EV-999"]))
        receipt = k.record(self.root, "worker", ctx, n)
        with self.assertRaises(PyramidError):
            k.view(self.root, expected=ctx)
        self.assertNotIn(n["text"], str(k.view(self.root, "execute", "RESEARCH-101")))
        ctx = receipt["context"]["id"]
        with self.assertRaises(PyramidError):
            k.record(self.root, "worker", ctx, n)
        k.record(self.root, "worker", ctx, dict(n, text="Correction", supersedes=[receipt["id"]]))
        self.assertIn("superseded", str(k.view(self.root, "check", "TASK-201")))

    def test_historical_requires_revalidation(self):
        ctx = k.view(self.root)["context"]["id"]
        k.record(self.root, "worker", ctx, dict(kind="lesson", text="Old lesson", scope=["TASK-201"],
                                               evidence=["EV-001"], supersedes=[]))
        base.core.archive_project(self.root, "owner", "old plan")
        self.assertTrue(any(i["text"] == "Old lesson" and i["validity"] == "revalidate"
                            for i in k.view(self.root, historical=True)["items"]))
        self.assertIn("revalidate", str(k.view(self.root, historical=True)))

    def test_changed_baseline_is_stale(self):
        _, plan, state = base.core.load_project(self.root)
        note = dict(kind="fact", text="ledger checked", scope=["TASK-201"],
                    evidence=["EV-001"], supersedes=[])
        k.record(self.root, "lead", state["context_id"], note)
        paths, plan, _ = base.core.load_project(self.root)
        rows = list(k.entries(paths, plan, {"revision": 2}, k.events(paths), False))
        self.assertIn("stale", [r[4] for r in rows if r[2] == "ledger checked"])

    def test_opposing_decisions_remain_visible(self):
        from pyramid_plan_commands import replan_project
        _, plan, _ = base.core.load_project(self.root)
        first = plan["decisions"][0]
        plan["decisions"].append(dict(first, id="DECISION-002", choice="Only at the caller"))
        replan_project(self.root, self.fx.write_json("choice.json", plan), "planner", "Conflicting evidence", True)
        options = {v["text"] for v in k.view(self.root, focus="EV-001")["items"] if v["kind"] == "decision"}
        self.assertEqual({first["choice"], "Only at the caller"}, options)
