"""Real V3 commands and #42 subprocesses. No model, network or monitor."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools"))
import baseline_42 as fixture

RULE_ID = "RULE-RUNNER-ONLY"
TEST = """import json, subprocess, sys, unittest

class Case(unittest.TestCase):
    def test_matrix(self):
        completed = subprocess.run([sys.executable, "-B", "probes/probe.py", "matrix", "--output", "cells"],
                                   capture_output=True, text=True, timeout=12)
        report = json.loads(completed.stdout)
        self.assertEqual(len(report["cases"]), 4)
        self.assertTrue(all(row["responsibility_passed"] for row in report["cases"]))
        self.assertEqual(completed.returncode, 0)
"""


def proposal(case):
    test = case.root / "test_runner.py"
    test.write_text(TEST)
    return {
        "id": RULE_ID, "action": "record", "base_revision": 0,
        "source": {"kind": "document", "location": "design/decision.md", "quote": fixture.RULE},
        "decision": {"maker": "fixture-owner", "basis": "Synthetic design decision"},
        "scope": {"level": "project", "components": [], "paths": ["src/runner.py"]},
        "statement": fixture.RULE, "authority": "mandatory", "obligation": "Exercise the four matrix cells.",
        "counterexamples": ["A disabled runner delegates execution to the editor."],
        "reason": "Identify the executor even when output matches.",
        "probe": {"adapter": "python-unittest-v1", "targets": ["test_runner.Case.test_matrix"],
                  "inputs": [*fixture.RUNNER_FILES, test.name],
                  "protected": {test.name: fixture.digest(test),
                                "probes/probe.py": fixture.digest(case.root / "probes/probe.py")}},
    }


def enroll(case, *, allow_exception=False):
    plan = fixture.plan("A", "matrix")
    source = fixture.write_json(case.directory / "original.json", plan)
    base = fixture.write_json(case.directory / "baseline.json", fixture.baseline(True))
    case.cli("create", "--mode", "brownfield", "--plan", source, "--baseline", base, "--actor", "fixture-planner")
    rule = proposal(case)
    if allow_exception:
        rule["allow_exception"] = True
    candidate = fixture.write_json(case.directory / "approved.json", dict(plan, rule_proposals=[rule]))
    replan = ("replan", "--plan", candidate, "--actor", "coordinator", "--reason", "Approve the matrix")
    _, preview = case.cli(*replan, "--preview")
    case.cli(*replan, "--apply", "--approved-by", "fixture-owner", "--approval-reference", "explicit-owner-review",
             "--approved-rules-sha256", preview["rules"]["rules_sha256"])


def collect(case, node):
    cmd = ("probe", "--node", node, "--rule", RULE_ID)
    _, preview = case.cli(*cmd)
    completed, checked = case.cli(*cmd, "--approve", preview["approval_sha256"], expected=None)
    fixture.require(completed.returncode == (0 if checked["current"]["status"] == "passed" else 1), "Unexpected probe exit")
    return checked


class ExecutedRules(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.case = fixture.Case(Path(workspace.name).resolve(), ROOT)
        self.case.env["PYRAMID_PROBE_DIR"] = str(self.case.directory / "receipts")
        self.schemas = {f.name: fixture.read_json(f) for f in (ROOT / "plugins/pyramid-task/schemas").glob("*.json")}
        self.registry = Registry().with_resources(
            (s["$id"], Resource.from_contents(s)) for s in self.schemas.values() if "$id" in s)

    def validate(self, name, value):
        Draft202012Validator(self.schemas[name + ".schema.json"], registry=self.registry).validate(value)

    def submit(self, label, step, *, faulty=False):
        case = self.case
        node = f"TASK-{label}"
        case.assurance(step + "-scope", node, "ASSET-RUNNER", None)
        guard = case.take(node)
        case.runner(step, fallback=faulty)
        result = case.result(step, node, "matrix" if label == "A" else "ordinary", fixture.RUNNER_FILES[0])
        self.assertEqual("passed", result["checks"][0]["result"])
        case.update(node, guard, fixture.write_json(case.directory / f"{step}.json", result))
        return result

    def test_rule_probe_requires_an_independent_task_and_aggregate_reviewer(self):
        case = self.case
        enroll(case)
        result = self.submit("A", "candidate")
        self.assertEqual("passed", collect(case, "TASK-A")["current"]["status"])
        original = case.cli
        for target in ("TASK-A", "INTENT-A"):
            def worker_review(*args, **kwargs):
                if args[0] != "audit" or args[2] != target:
                    return original(*args, **kwargs)
                before = case.canonical()
                response = original(*args[:4], "  FIXTURE-worker  ", *args[5:], **kwargs)
                self.assertEqual(before, case.canonical())
                return response

            with self.subTest(target=target), patch.object(case, "cli", side_effect=worker_review):
                refused = case.close("A", "ASSET-RUNNER", result, observe_refusal=True)
                self.assertEqual("audit:" + target, refused["stage"])
                self.assertIn("implementer", refused["error"])
        self.assertEqual("completed", case.close("A", "ASSET-RUNNER", result)["status"])

    def test_brownfield_successor_refuses_editor_substitution_and_accepts_repair(self):
        case = self.case
        enroll(case)
        result = self.submit("A", "original")
        checked = collect(case, "TASK-A")
        self.assertEqual((0, "passed"), (checked["exit_code"], checked["current"]["status"]))
        previous = checked["current"]["proof_id"]
        closed = case.close("A", "ASSET-RUNNER", result)
        report = fixture.read_json(case.meta / "reports" / Path(closed["report"]).name)
        self.validate("final-report", report)
        self.assertEqual(previous, report["rule_decisions"][0]["proof_id"])
        case.start_b(fixture.Scenario("ordinary", decision=True))
        self.assertNotIn("rule_proposals", fixture.read_json(case.meta / "plan.json"))

        result = self.submit("B", "faulty", faulty=True)
        ordinary = case.observations["faulty"]
        self.assertEqual((0, "completed\n"), (ordinary["exit"], ordinary["cases"][0]["output"]))
        _, ready = case.cli("inspect", "--audit-readiness", "TASK-B")
        self.assertIn("proof_gap", " ".join(ready["blockers"]))
        case.check_takeover(case.probe("independent-negative", "matrix"))
        failed = collect(case, "TASK-B")
        self.assertEqual((1, "implementation_defect"), (failed["exit_code"], failed["current"]["status"]))
        rejected = case.close("B", "ASSET-RUNNER", result, observe_refusal=True)
        self.assertEqual("audit:TASK-B", rejected["stage"])
        self.assertIn("implementation_defect", rejected["error"])
        self.assertNotIn("rule_decisions", fixture.read_json(case.meta / "state.json")["nodes"]["TASK-B"])

        claim = {"id": "CHECK-TASK-B", "result": "failed", "failure_class": "proof_gap", "criterion": "AC-TASK-B",
                 "source": "check", "resume_when": "Gather more evidence", "missing_facts": ["executor identity"],
                 "evidence": [failed["current"]["proof_id"]]}
        diagnosis = {"schema": "audit-result-v1", "target": "TASK-B", "result": "fail", "checks": [claim],
                     "affected_claims": ["TASK-B"], "recommended_action": "repair"}
        command = ("audit", "--node", "TASK-B", "--actor", "fixture-reviewer", "--result", "fail", "--evidence")
        before = case.canonical()
        report = case.directory / "failure.json"
        _, refused = case.cli(*command, fixture.write_json(report, diagnosis), expected=2)
        self.assertIn("implementation_defect requires repair", refused["error"])
        self.assertEqual(before, case.canonical())
        claim["failure_class"] = "implementation_defect"
        _, audited = case.cli(*command, fixture.write_json(report, diagnosis))
        self.assertEqual("needs-rework", audited["packet"]["execution"])
        self.assertEqual(failed["current"]["proof_id"], audited["event"]["payload"]["rule_decisions"][0]["proof_id"])
        result = self.submit("B", "repaired")
        check = collect(case, "TASK-B")["current"]
        self.assertEqual("passed", check["status"])
        self.assertEqual(3, len({previous, failed["current"]["proof_id"], check["proof_id"]}))
        original_cli = case.cli

        def close_after_drift(*args, **kwargs):
            if args[0] != "close":
                return original_cli(*args, **kwargs)
            before = case.canonical()
            _, ready = original_cli("inspect", "--audit-readiness", "TASK-B")
            self.assertTrue(ready["ready"], ready)
            (case.root / fixture.DOC_FILE).write_text("Unrelated documentation.")
            self.assertEqual(ready["audit_guard"], original_cli("inspect", "--audit-readiness", "TASK-B")[1]["audit_guard"])
            test = case.root / "test_runner.py"
            test.write_text(TEST + "\n")
            _, after = original_cli("inspect", "--audit-readiness", "TASK-B")
            self.assertEqual(ready["graph_version"], after["graph_version"])
            self.assertFalse(after["ready"])
            self.assertIn("proof_gap", " ".join(after["blockers"]))
            self.assertNotEqual(ready["audit_guard"], after["audit_guard"])
            _, refused = original_cli(*args, expected=2)
            self.assertIn("proof_gap", refused["error"])
            self.assertEqual(before, case.canonical())
            _, view = original_cli("inspect", "--rules", "TASK-B")
            self.validate("rule-view", view)
            self.assertEqual("proof_gap", view["applicability"]["current"][0]["status"])
            self.assertEqual(check["proof_id"], view["applicability"]["historical"][0]["proof_id"])
            test.write_text(TEST)
            return original_cli(*args, **kwargs)

        with patch.object(case, "cli", side_effect=close_after_drift):
            closed = case.close("B", "ASSET-RUNNER", result)
        final = fixture.read_json(case.meta / "reports" / Path(closed["report"]).name)
        self.validate("state", fixture.read_json(case.meta / "state.json"))
        self.validate("final-report", final)
        self.assertEqual(check["proof_id"], final["rule_decisions"][0]["proof_id"])
        for event in (case.meta / "events").glob("*.json"):
            self.validate("event", fixture.read_json(event))

    def test_exception_is_distinct_from_passing_evidence_and_rechecked_at_close(self):
        sys.path.insert(0, str(ROOT / "plugins/pyramid-task/scripts"))
        from pyramid_errors import PyramidError
        from pyramid_plan_commands import close_project

        case = self.case
        enroll(case, allow_exception=True)
        result = self.submit("A", "no-host")
        until = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(microsecond=0)
        original = case.cli

        def change(*flags):
            cmd = ("rule-exception", "--node", "TASK-A", "--actor", "coordinator", "--revision", 1,
                   "--rule", RULE_ID, "--reason", "One isolated rehearsal", *flags)
            _, preview = original(*cmd, "--preview")
            _, applied = original(*cmd, "--apply", "--expected-preview", preview["preview_sha256"],
                                  "--approved-by", "fixture-owner", "--approval-reference", "owner-review")
            return applied["event"]["after"]

        expiry = ("--until", until.strftime("%Y-%m-%dT%H:%M:%SZ"))
        grant = change(*expiry)
        _, current = case.cli("inspect", "--rules", "TASK-A")
        self.assertEqual(grant["id"], current["applicability"]["current"][0]["exception_id"])
        claimed = []

        class AtExpiry(datetime):
            @classmethod
            def now(cls, tz=None):
                return until

        def during_close(*args, **kwargs):
            if args[0] != "close":
                return original(*args, **kwargs)
            before = case.canonical()
            with patch.dict(os.environ, case.env), patch("pyramid_rule_exceptions.datetime", AtExpiry):
                with self.assertRaisesRegex(PyramidError, "proof_gap"):
                    close_project(case.root, "coordinator")
            self.assertEqual(before, case.canonical())
            change("--revoke", grant["id"])
            _, rejected = original(*args, expected=2)
            self.assertIn("proof_gap", rejected["error"])
            claimed.append(change(*expiry)["id"])
            _, stale = original(*args, expected=2)
            self.assertIn("audit again", stale["error"])
            return original(*args, expected=2)

        with patch.object(case, "cli", side_effect=during_close):
            rejected = case.close("A", "ASSET-RUNNER", result, observe_refusal=True)
            self.assertEqual("close", rejected["stage"])
        self.assertNotEqual([grant["id"]], claimed)
        closed = case.close("A", "ASSET-RUNNER", result)
        final = fixture.read_json(case.meta / "reports" / Path(closed["report"]).name)
        self.validate("final-report", final)
        row, = final["rule_decisions"]
        self.assertEqual(("exception", None, claimed[0]), (row["status"], row["proof_id"], row["exception_id"]))
        case.start_b(fixture.Scenario("ordinary", decision=True))
        _, current = case.cli("inspect", "--rules", "TASK-B")
        row, = current["applicability"]["current"]
        self.assertEqual("proof_gap", row["status"])
        self.assertNotIn("exception_id", row)

    def test_restoring_identical_wording_requires_the_new_revision_and_review(self):
        case = self.case
        enroll(case)
        result = self.submit("A", "approved")
        captured = collect(case, "TASK-A")
        first = captured["current"]
        store = Path(case.env["PYRAMID_PROBE_DIR"])
        receipt = fixture.read_json(next(store.glob("*.json")))
        original = case.cli

        def change_rules_before_close(*args, **kwargs):
            if args[0] != "close":
                return original(*args, **kwargs)
            _, old = original("inspect", "--audit-readiness", "TASK-A")
            for base, wording in ((1, "Execution stays in the batch runner."), (2, fixture.RULE)):
                (case.root / "design/decision.md").write_text(wording + "\n")
                revised = proposal(case)
                revised.update(action="revise", base_revision=base, statement=wording)
                revised["source"]["quote"] = wording
                candidate = fixture.write_json(case.directory / "revise.json",
                                               dict(fixture.plan("A", "matrix"), rule_proposals=[revised]))
                command = ("replan", "--actor", "coordinator", "--reason", "Re-assess scope", "--plan", candidate)
                _, approval = original(*command, "--preview")
                original(*command, "--apply", "--approved-by", "fixture-owner", "--approval-reference", "owner-review",
                         "--approved-rules-sha256", approval["rules"]["rules_sha256"])
            _, view = original("inspect", "--rules", "TASK-A", "--full")
            current, = view["applicability"]["current"]
            original_decision, = view["applicability"]["historical"]
            self.assertEqual((1, first["proof_id"]), (original_decision["revision"], original_decision["proof_id"]))
            self.assertEqual((3, "proof_gap"), (current["revision"], current["status"]))
            before = case.canonical()
            _, rejected = original("audit", "--node", "TASK-A", "--actor", "fixture-reviewer",
                                   "--expected-guard", old["audit_guard"], "--result", "pass",
                                   "--evidence", case.directory / "TASK-A-audit.json", expected=2)
            self.assertIn("Stale audit guard", rejected["error"])
            self.assertEqual(before, case.canonical())
            return original(*args, **kwargs)

        with patch.object(case, "cli", side_effect=change_rules_before_close):
            refused = case.close("A", "ASSET-RUNNER", result, observe_refusal=True)
        self.assertIn("proof_gap", refused["error"])
        fresh = collect(case, "TASK-A")["current"]
        self.assertEqual("passed", fresh["status"])
        self.assertNotEqual(first["proof_id"], fresh["proof_id"])
        before = case.canonical()
        saved = store / "proofs" / (first["proof_id"] + ".json")
        archive = fixture.read_json(saved)
        self.validate("probe-archive", archive)
        self.assertEqual(receipt, archive["receipt"])
        self.assertEqual(captured["request"], archive["request"])
        _, view = case.cli("inspect", "--rules", "TASK-A", "--full")
        reviewed, = view["applicability"]["historical"]
        self.assertEqual({key: reviewed[key] for key in ("revision", "fingerprint")}, archive["binding"])
        command = ("probe", "--node", "TASK-A", "--rule", RULE_ID)
        _, old = case.cli(*command, "--proof-id", first["proof_id"])
        self.validate("probe-history", old)
        self.assertEqual((first, 1), (old["historical"], old["binding"]["revision"]))
        self.assertNotIn("receipt", old)
        self.assertNotIn("current", old)
        self.assertEqual(fresh, case.cli(*command)[1]["current"])
        self.assertEqual(before, case.canonical())
        _, rejected = case.cli("close", "--actor", "fixture-owner", expected=2)
        self.assertIn("audit again", rejected["error"])
        self.assertEqual("completed", case.close("A", "ASSET-RUNNER", result)["status"])
