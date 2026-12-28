"""C04 boundaries: what a reader must refuse, omit or keep visible instead of guessing."""
from __future__ import annotations

import json
import unittest

import test_snapshot as fixture
from pyramid_files import project_lock
from pyramid_publication import compile_project
from pyramid_storage import commit_event, load_project

views = fixture.views
# The fixture class has tests of its own. Reuse only its helpers.
Helpers = type("Helpers", (), {name: value for name, value in vars(fixture.SnapshotTests).items()
                               if not name.startswith(("test_", "__"))})


class SnapshotBoundaryTests(Helpers, unittest.TestCase):
    def test_a_page_across_an_unknown_event_type_is_unsupported(self):
        self.create()
        cursor = self.snapshot()["cursor"]
        paths, _, state = load_project(self.root)
        with project_lock(paths):
            commit_event(paths, state, actor=fixture.MARKER, event_type="plan.future-change", node=None,
                         before=None, after=None, payload={})
        compile_project(self.root)
        self.assertTrue(self.cli("validate")["valid"])
        refused = self.snapshot("--after", cursor, code=2)
        self.assertEqual(("unsupported", "contract"), (refused["state"], refused["reason"]))
        self.assertFalse({"cursor", "events"}.intersection(refused))
        fresh = self.snapshot()
        self.assertEqual("ok", fresh["state"])
        self.assertNotEqual(cursor, fresh["cursor"])
        self.assertFalse(self.snapshot("--after", fresh["cursor"])["events"])

    def test_a_replaced_lock_is_never_reported_as_one_generation(self):
        self.create()
        worker = self.reading()
        lock = self.root / ".pyramid/lock"
        lock.rename(self.home / "lock-of-the-reader")
        lock.touch()
        output, errors = worker.communicate("\n", timeout=30)
        self.assertEqual(2, worker.returncode, errors)
        self.assertEqual("retry", self.checked(json.loads(output))["state"])

    def test_a_repository_minimum_without_a_plan_gate_stays_required(self):
        self.create()
        self.assertEqual("unspecified", self.snapshot()["evidence"]["line_coverage"]["applicability"])
        gate = dict(scope="project", minimum=90, format="lcov", include=["src/**/*.py"], exclude=[],
                    command=[fixture.MARKER, "{junit}", "{report}"])
        (self.root / ".pyramid-coverage.json").write_text(json.dumps({"coverage_gate": gate}))
        coverage = self.snapshot()["evidence"]["line_coverage"]
        self.assertEqual(("required", True), (coverage["applicability"], coverage["repository_blocked"]))
        self.assertFalse(coverage["current"]["valid"])

    def test_a_producer_cannot_claim_validity_without_a_passing_reason_and_evidence(self):
        gate = dict(scope="project", minimum=90)
        proven = dict(valid=True, reason="passed", evidence_ref="sha256:" + "a" * 64, covered=90, total=100)

        def view(**change):
            coverage = dict(schema="pyramid-coverage-status-v1", applicability="required", **gate,
                            current=dict(proven, **change),
                            historical=dict(writer=None, verdict=None, evidence_ref=None))
            return views.coverage_view(dict(coverage_gate=gate), dict(line_coverage=coverage), False)

        self.assertEqual(proven, view()["current"])
        for change in (dict(reason="stale"), dict(evidence_ref=None)):
            with self.subTest(change=change), self.assertRaises(views.Unsupported):
                view(**change)

    def test_an_oversized_group_is_omitted_instead_of_shortened(self):
        self.create()
        snap = self.snapshot()
        status = self.cli("inspect", "--status", "--full")
        parallel = self.cli("inspect", "--parallel-ready")
        group = dict(recommended_subagents=2, isolation="shared-read-only", join_gate=None)
        parallel["groups"] = [dict(group, task_ids=[f"TASK-{i}" for i in range(length)]) for length in (17, 16)]
        values = views.project(status, parallel, [], [], snap["evidence"]["line_coverage"], snap["activity"],
                               snap["revisions"]["evidence"])
        self.assertEqual([16], [len(row["task_ids"]) for row in values["frontier"]["groups"]])
        self.assertEqual(1, values["omitted"]["groups"])
