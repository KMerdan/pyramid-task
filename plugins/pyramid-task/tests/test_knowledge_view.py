"""Bounded context is optional, local and independent of acceptance."""
import json
import subprocess
import sys
import unittest

import jsonschema
import test_runtime as rt
import pyramid_core as core
from pyramid_knowledge import knowledge, LIMIT, MAX_ITEMS
from pyramid_state import canonical_sha256


class KnowledgeViewTests(unittest.TestCase):
    def setUp(self):
        self.fx = rt.PyramidRuntimeTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.addCleanup(self.fx.tearDown)
        self.root = self.fx.root
        self.schema = core.load_json(rt.PLUGIN_ROOT / "schemas/knowledge.schema.json")

    def cli(self, *args):
        cmd = [sys.executable, rt.PLUGIN_ROOT / "scripts/pyramid.py", "inspect",
               "--project", self.root, *args, "--json"]
        return json.loads(subprocess.check_output(cmd, text=True))

    def snapshot(self):
        return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def test_only_relevant_sources_no_writer_or_prompt_injection(self):
        before = self.snapshot()
        summary = self.cli("--summary")
        view = self.cli("--knowledge", "RESEARCH-101")
        self.assertEqual(view, self.cli("--knowledge", "RESEARCH-101", "--full"))
        jsonschema.validate(view, self.schema)
        self.assertEqual(view["authority"], "reference_only")
        self.assertEqual({e["kind"] for e in view["items"]}, {"decision", "evidence", "assumption"})
        for entry in view["items"]:
            self.assertEqual(entry["sha256"], canonical_sha256(entry["value"]))
        self.assertEqual(self.cli("--knowledge", "GATE-290")["items"], [])
        self.assertEqual(self.cli("--summary"), summary)
        self.assertEqual(self.snapshot(), before)

    def test_note_is_a_lead_even_after_reopening_and_is_never_shared(self):
        nid = "RESEARCH-101"
        core.take_task(self.root, "executor", nid=nid)
        data = core.load_json(self.fx.result_for(nid, ["AC-101-01"]))
        data["continuation_notes"] = ["Compare input changes with the previous baseline."]
        core.update_task(self.root, nid, "executor", "implemented",
                         result_path=self.fx.write_json("noted.json", data))
        first = self.cli("--knowledge", nid)
        core.reopen_node(self.root, nid, "reviewer", "Changed baseline")
        later = self.cli("--knowledge", nid)
        self.assertNotEqual(first["context"], later["context"])
        self.assertEqual(later["verification"], "failed")
        note = next(e for e in later["items"] if e["kind"] == "note")
        self.assertEqual(note["freshness"], "recheck")
        self.assertEqual(note["value"], data["continuation_notes"][0])
        self.assertNotIn(note["value"], json.dumps(self.cli("--knowledge", "CONTRACT-102")))

    def test_oversized_and_excess_sources_are_counted(self):
        _, plan, state = core.load_project(self.root)
        ev = plan["evidence"][0]
        plan["evidence"] += [dict(ev, id="EV-999", claim="長" * LIMIT)]
        plan["evidence"] += [dict(ev, id=f"EV-{i}") for i in range(100, 145)]
        view = knowledge(plan, state, "RESEARCH-101")
        self.assertLessEqual(len(view["items"]), MAX_ITEMS)
        self.assertEqual(view["omitted"] + len(view["items"]), len(plan["evidence"]) + 2)
        self.assertLessEqual(len((json.dumps(view, ensure_ascii=False, indent=2) + "\n").encode()), LIMIT)
        jsonschema.validate(view, self.schema)

    def test_untyped_blocker_payload_is_not_a_worker_note(self):
        nid = "RESEARCH-101"
        core.take_task(self.root, "executor", nid=nid)
        data = {"continuation_notes": None, "debug": "private diagnostics"}
        core.update_task(self.root, nid, "executor", "blocked", reason="Missing local fixture",
                         result_path=self.fx.write_json("diagnostic.json", data))
        view = self.cli("--knowledge", nid)
        self.assertNotIn("private diagnostics", json.dumps(view))
        self.assertIn("blocker", {e["kind"] for e in view["items"]})

    def test_unknown_node_is_an_error(self):
        _, plan, state = core.load_project(self.root)
        with self.assertRaisesRegex(core.PyramidError, "Unknown knowledge target"):
            knowledge(plan, state, "UNRELATED-888")
