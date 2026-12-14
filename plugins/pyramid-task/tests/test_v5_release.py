import unittest
import test_v5_storage as base
from pyramid_progress import progress, canonical_sha256
from pyramid_projection import _report_markdown, _completion_report
from pyramid_storage import load_project


class Release(unittest.TestCase):
    setUp = base.StorageTests.setUp

    def test_candidate_compatibility(self):
        self.fx.complete_graph()
        _, plan, state = load_project(self.root)
        self.assertEqual(progress(plan, state, None, True)["release_readiness"], "unknown")
        current = {"baseline_id": "BASE-001", "revision": 2}
        prior = dict(current, revision=1)
        gate = next(n for n in plan["nodes"] if n["id"] == "GATE-290")
        criterion = gate["acceptance_criteria"][0]
        criterion["baseline_compatibility"] = True
        check = state["nodes"]["GATE-290"]["last_audit"]["checks"][0]
        check.update(criterion=criterion["id"], baseline_sha256=canonical_sha256(prior))
        self.assertEqual(progress(plan, state, current, True)["release_readiness"], "blocked")
        check["baseline_sha256"] = canonical_sha256(current)
        self.assertEqual(progress(plan, state, current, True)["baseline_compatibility"], "verified")
        self.assertEqual(progress(plan, state, current, False)["release_readiness"], "blocked")

    def test_report_matches_summary(self):
        self.fx.complete_graph()
        _, plan, state = load_project(self.root)
        report = _completion_report(plan, state, "owner", "today")
        summary = base.core.inspect_project(self.root, summary=True)
        self.assertEqual(summary["progress"], report["progress"])
        text = _report_markdown(report)
        self.assertIn("Release readiness: unknown", text)
        self.assertIn("Verification: 6/6", text)
