import unittest
from unittest.mock import patch

import test_v5_storage as base
from pyramid_adaptation import review_change
from pyramid_advisor import digests
from pyramid_errors import PyramidError
from pyramid_knowledge import events
from pyramid_model_receipts import record_run, run_binding
from pyramid_storage import load_project
from pyramid_stage_runner import run_check
from pyramid_state import canonical_sha256


class HostTests(unittest.TestCase):
    setUp = base.StorageTests.setUp

    def test_three_sessions_and_bound_reviews(self):
        self.fx.complete_and_audit("RESEARCH-101", ["AC-101-01"])
        paths, plan, state = load_project(self.root)
        plan["model_policy"] = {"host": "codex", "roles": dict.fromkeys(("advise","plan","check","execute"), "x")}
        log = events(paths)
        candidate = dict(plan, title="Check migration compatibility")
        advice = dict(scope=["TASK-201"], requirement="REQ-001", evidence=[log[-1]["id"]],
                      decision="replan", alternatives="keep", benefit="avoid drift", cost="one test", stop="verified")
        review = dict(digests(advice, candidate), reason="scope preserved", verdict="accept")
        package = dict(advice=advice, review=review)
        def validate():
            return review_change(paths, plan, state, candidate, package, log)
        def publish(op, artifact, session):
            binding = run_binding(plan, op, guard=state["context_id"])
            record_run(paths, binding, artifact, dict(requested="x", effective="x", session=session, turn="1"))
        with self.assertRaises(PyramidError):
            validate()
        publish("advise", advice, "advisor")
        publish("review", review, "advisor")
        publish("replan", candidate, "planner")
        with self.assertRaisesRegex(PyramidError, "Independent"):
            validate()
        publish("review", review, "checker")
        self.assertEqual(validate()["disposition"], "accept")
        review["reason"] = "edited"
        with self.assertRaises(PyramidError):
            validate()

    def test_missing_grant_does_not_dispatch(self):
        paths, plan, state = load_project(self.root)
        node = "RESEARCH-101"
        plan["model_policy"] = {"host": "codex"}
        state["nodes"][node].update(execution="implemented", verification="pending", blocker="grant",
            last_audit={"checks": [{"failure_class": "external_prerequisite"}]})
        with patch("pyramid_stage_runner.load_project", return_value=(paths, plan, state)), \
             patch("pyramid_stage_runner.active_binding") as launch:
            for _ in range(2):
                self.assertEqual(run_check(paths, plan["plan_id"], canonical_sha256(plan["model_policy"]),
                                           node, 8192)["status"], "waiting")
            launch.assert_not_called()
