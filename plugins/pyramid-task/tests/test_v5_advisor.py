import unittest
import test_v5_storage as base
from pyramid_advisor import signals, record_advice, digests
from pyramid_knowledge import events
from pyramid_errors import PyramidError
from pyramid_storage import load_project


class Advisor(unittest.TestCase):
    setUp = base.StorageTests.setUp

    def test_unchanged_and_correction(self):
        self.assertFalse(signals(self.root)["signals"])
        self.fx.complete_and_audit("RESEARCH-101", ["AC-101-01"])
        self.assertFalse(signals(self.root)["signals"])
        paths, candidate, state = load_project(self.root)
        advice = dict(decision="replan", scope=["TASK-201"], evidence=[events(paths)[-1]["id"]],
                      alternatives="keep", stop="coverage", benefit="compatibility", cost="test", requirement="REQ-001")
        review = dict(digests(advice, candidate), verdict="correct", reason="missing consumer")
        for expected in ("correct", "reject"):
            entry = record_advice(self.root, "lead", state["context_id"], advice, review, candidate)
            self.assertEqual(expected, entry["disposition"])
            _, _, state = load_project(self.root)
        with self.assertRaises(PyramidError):
            record_advice(self.root, "lead", state["context_id"], advice, review, candidate)
        self.assertEqual(len(signals(self.root)["recent"]), 2)

    def test_graph_signal_consumed_once(self):
        core = base.core
        nid = "RESEARCH-101"
        core.take_task(self.root, "worker", nid=nid)
        result = base.rt.load_json(self.fx.result_for(nid, ["AC-101-01"]))
        result["suggested_graph_changes"] = ["Check the dependent gate"]
        core.update_task(self.root, nid, "worker", "implemented", result_path=self.fx.write_json("r.json", result))
        signal = signals(self.root)
        advice = dict(decision="continue", scope=["TASK-201"], evidence=[signal["signals"][0]["event"]],
                      alternatives="simplify", stop="covered", benefit="reuse", cost="none", requirement="REQ-001")
        record_advice(self.root, "lead", signal["context"]["id"], advice)
        self.assertFalse(signals(self.root)["signals"])

    def test_hold_resume_and_completion_do_not_request_advice(self):
        core = base.core
        node = "RESEARCH-101"
        core.take_task(self.root, "worker", nid=node)
        core.pause_task(self.root, node, "worker", "suspend", self.fx.handoff_for(), mode="hold", resume_minutes=60)
        core.resume_task(self.root, node, "worker")
        self.assertEqual([], signals(self.root)["signals"])
        core.update_task(self.root, node, "worker", "implemented",
                         result_path=self.fx.result_for(node, ["AC-101-01"]))
        core.audit_node(self.root, node, "checker", "pass", self.fx.audit_for(node))
        self.assertFalse(signals(self.root)["signals"])

    def test_completed_is_terminal(self):
        self.fx.complete_graph()
        base.core.close_project(self.root, "owner")
        context = signals(self.root)
        self.assertEqual([], context["signals"])
        with self.assertRaisesRegex(PyramidError, "completed"):
            record_advice(self.root, "lead", context["context"]["id"], {})
