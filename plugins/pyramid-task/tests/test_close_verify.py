"""Replay the same audit and closure pairs on both sides of the continued-validity gate."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_execution_probes as fixtures
from test_execution_probes import EID, NID, PLUGIN, SOURCE, TARGET, core, sha, validate
import pyramid_plan_commands as commands
from pyramid_verification import digest


class ContinuedValidity(unittest.TestCase):
    def setUp(self):
        self.flow = fixtures.ExecutionProbeTests()
        self.flow.setUp()
        self.addCleanup(self.flow.doCleanups)
        self.root = self.flow.root

    def inspect(self, *args, code=0):
        before = self.snapshot()
        run = subprocess.run([sys.executable, "-B", PLUGIN / "scripts/pyramid.py", "close-verify",
                              "--project", self.root, "--json", *args],
                             text=True, capture_output=True, timeout=30)
        self.assertEqual(code, run.returncode, (run.stdout, run.stderr))
        self.assertEqual(before, self.snapshot())
        result = json.loads(run.stdout)
        if code != 2:
            validate(result, "close-verify")
        return result

    def snapshot(self):
        return {path: hashlib.sha256(path.read_bytes()).digest() for path in self.root.rglob("*") if path.is_file()}

    def test_reject_worker_fingerprint_and_record_derived_counts(self):
        f = self.flow
        f.create()
        review = f.review(f.execute())
        before = self.snapshot()
        with self.assertRaisesRegex(core.PyramidError, "proof_gap"):
            f.submit(dict(review, verified_against={"executions": {}}))
        self.assertEqual(before, self.snapshot())
        f.submit(review)
        audit = core.load_project(self.root)[2]["nodes"][NID]["last_audit"]
        validate(audit, "audit-result")
        data = audit["verified_against"]["executions"][EID]
        receipt = json.loads(next(f.store.glob("*.json")).read_text())
        self.assertEqual(sha(receipt["execution"]["raw"]), data["raw_output_sha256"])
        self.assertEqual({"passed": 1, "failed": 0, "skipped": 0}, data["parsed_counts"])
        self.assertEqual([TARGET], data["targets"])
        self.assertNotIn("raw", data)

    def test_audit_cannot_commit_a_probe_that_changed_during_checks(self):
        import pyramid_close_verify as verify
        f = self.flow
        f.create()
        review = f.review(f.execute())
        fingerprint = verify.verified_against

        def change(*args):
            candidate = fingerprint(*args)
            f.source.write_text(SOURCE + "# changed after examination")
            return candidate

        before = self.snapshot()
        with patch.object(verify, "verified_against", side_effect=change):
            with self.assertRaisesRegex(core.PyramidError, "(?i)stale|changed"):
                f.submit(review)
        f.source.write_text(SOURCE)
        self.assertEqual(before, self.snapshot())
        f.submit(review)

    def test_execute_cannot_publish_a_review_or_fingerprint(self):
        f = self.flow
        original = f.case.result

        def forge(*args):
            return dict(original(*args), verified_against={}, upstream_verdicts={}, evidence_bundle=[])

        with patch.object(f.case, "result", side_effect=forge):
            with self.assertRaisesRegex(core.PyramidError, "Execute cannot submit Check evidence"):
                f.create()
        self.assertIsNone(core.load_project(self.root)[2]["nodes"][NID].get("last_result"))

    def test_close_rechecks_final_snapshot_after_report_construction(self):
        f = self.flow
        f.create()
        f.complete()
        original = commands._completion_report

        def drift(*args):
            after = original(*args)
            f.source.write_text(SOURCE + "# later revision")
            return after

        before = self.snapshot()
        with patch.object(commands, "_completion_report", side_effect=drift):
            with self.assertRaisesRegex(core.PyramidError, "(?i)changed|stale"):
                core.close_project(self.root, "owner")
        f.source.write_text(SOURCE)
        self.assertEqual(before, self.snapshot())
        self.assertEqual("completed", core.close_project(self.root, "owner")["status"])

    def test_unrelated_edits_stay_local_and_dependents_do_not_recollect(self):
        f = self.flow
        f.create()
        early = self.inspect(code=1)
        self.assertEqual("unverified", early["nodes"][NID]["status"])
        f.complete()
        preview = self.inspect()
        expected = preview["close_verify_digest"]
        self.assertEqual("Pyramid-Close-Verify: " + expected, preview["commit_trailer"])
        result = core.close_project(self.root, "owner")
        self.assertEqual(expected, result["event"]["payload"]["close_verify_digest"])
        (self.root / "other.txt").write_text("unrelated")
        current = self.inspect("--expect-digest", expected)
        self.assertEqual(expected, current["completion_digest"])
        self.assertTrue(all(row["status"] == "current" for row in current["nodes"].values()))
        self.assertIsNone(self.inspect("--expect-digest", "0"*64, code=1)["commit_trailer"])
        f.source.write_text(SOURCE + "# newer")
        report = self.inspect(code=1)
        self.assertEqual(expected, report["completion_digest"])
        self.assertEqual([NID], [n for n, row in report["nodes"].items() if row["status"] == "stale"])
        self.assertEqual("blocked", report["nodes"]["INTENT-001"]["status"])
        self.assertIsNone(report["commit_trailer"])
        f.source.write_text(SOURCE)
        self.assertEqual(expected, self.inspect()["close_verify_digest"])

    def test_manifest_must_match_completion_event_even_if_redigested(self):
        f = self.flow
        f.create()
        f.complete()
        core.close_project(self.root, "owner")
        self.inspect()
        from pyramid_close_verify import _anchor
        paths, _, state = core.load_project(self.root)
        path = paths["root"] / state["lifecycle"]["completion_report"]
        data = core.load_json(path)
        manifest = data["trust_manifest"]
        manifest["uncovered"] = ["tampered"]
        # Simulate a replaced report after canonical-head validation.
        with patch("pyramid_close_verify.load_json", side_effect=lambda p: data if p == path else core.load_json(p)):
            with self.assertRaisesRegex(core.PyramidError, "digest mismatch"):
                _anchor(paths, state)
            del manifest["close_verify_digest"]
            manifest["close_verify_digest"] = digest(manifest)
            with self.assertRaisesRegex(core.PyramidError, "event"):
                _anchor(paths, state)

    def test_joint_plan_binds_coverage_without_running_it_on_read(self):
        from pyramid_coverage_collect import collect
        from test_coverage_evidence import RUNNER
        f = self.flow
        control = f.case.write("coverage-control", {"hits": 1, "total": 1})
        gate = dict(scope="project", minimum=90, include=["operation.py"], exclude=[], format="lcov",
                    command=[sys.executable, "lines.py", "lcov", "{report}", "{junit}", str(control)])
        f.plan.update(schema_version=3, coverage_gate=gate)
        f.create(extra={"lines.py": RUNNER.replace("src/executor/entry.py", "operation.py")})
        lines = collect(self.root, "collector", None)
        self.assertTrue(lines["current"]["valid"])
        f.complete()
        import pyramid_close_verify as verify
        freshness = verify._freshness
        runner = self.root / "lines.py"
        approved = runner.read_bytes()

        def change(*args):
            rows = freshness(*args)
            runner.write_text("# replaced during inspection")
            return rows

        expected = self.inspect()["close_verify_digest"]
        for lifecycle in ("active", "completed"):
            with patch.object(verify, "_freshness", side_effect=change):
                edited = verify.close_verify(self.root)
            self.assertEqual(lifecycle, edited["lifecycle"])
            self.assertFalse(edited["ready"])
            self.assertIsNone(edited["commit_trailer"])
            self.assertIsNone(edited["close_verify_digest"])
            runner.write_bytes(approved)
            if lifecycle == "active":
                report = Path(core.close_project(self.root, "owner")["report"])
        manifest = json.loads(report.read_text())["trust_manifest"]
        self.assertEqual(lines["current"]["evidence_ref"], manifest["line_coverage_ref"])
        self.assertEqual(expected, self.inspect()["completion_digest"])
        (self.root / "lines.py").write_text("# changed collection program")
        denied = self.inspect(code=1)
        self.assertIn("coverage", str(denied["blockers"]).lower())
        self.assertEqual(["ran"], Path(str(control) + ".log").read_text().splitlines())

    def test_scoping_drift_is_separate_from_failed_verification(self):
        f = self.flow
        f.plan["intent"]["assumptions"][0]["validity"] = {
            "effect": "scoping", "requirement": EID, "linked_nodes": [NID],
            "files": {"service.lock": sha("v1")}}
        f.create(extra={"service.lock": "v1"})
        f.complete()
        self.assertTrue(self.inspect()["ready"])
        (self.root / "service.lock").write_text("v2")
        report = self.inspect()
        self.assertEqual("review_scope", report["nodes"][NID]["status"])
        self.assertTrue(all(row["status"] == "current" for n, row in report["nodes"].items() if n != NID))
        result = core.close_project(self.root, "owner")
        self.assertEqual(report["close_verify_digest"], result["event"]["payload"]["close_verify_digest"])
