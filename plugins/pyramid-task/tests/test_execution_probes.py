"""Exact unittest probes through a real V3 project, receipts, audit and close."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

import test_verification as harness

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))

import pyramid_core as core
import pyramid_probe as probe
import pyramid_probe_gate as gate
from pyramid_lean import Checker
from pyramid_probe_spec import probe_errors
from pyramid_verification import digest, VerificationError

NID = "RESEARCH-101"
EID = "EVREQ-101-01"
TARGET = "test_operation.Check.test_both"
TESTS = """import unittest
from operation import supported

class Check(unittest.TestCase):
    def test_both(self):
        self.assertTrue(supported(1))
        self.assertFalse(supported(2))
"""
SOURCE = "def supported(n): return n == 1\n"


def sha(source):
    return hashlib.sha256(source.encode()).hexdigest()


def validate(data, name):
    files = [json.loads((PLUGIN / f"schemas/{key}.schema.json").read_text()) for key in (name, "probe-spec")]
    registry = Registry().with_resources((obj["$id"], Resource.from_contents(obj)) for obj in files)
    Draft202012Validator.check_schema(files[0])
    Draft202012Validator(files[0], registry=registry).validate(data)


class ExecutionProbeTests(unittest.TestCase):
    def setUp(self):
        case = self.case = harness.HarnessTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.root = case.root = case.root.with_name("strict")
        self.store = self.root.with_name("trial-probes")
        env = patch.dict(os.environ, PYRAMID_PROBE_DIR=str(self.store), PYTHONDONTWRITEBYTECODE="1")
        env.start()
        self.addCleanup(env.stop)
        self.plan = case.plan
        self.spec = case.node(NID)["required_evidence"][0]["verification"]
        self.spec.update(method="command", inputs=["operation.py", "test_operation.py"])
        self.source, self.test = self.root / "operation.py", self.root / "test_operation.py"
        self.spec["probe"] = {"adapter": "python-unittest-v1", "targets": [TARGET],
                              "inputs": list(self.spec["inputs"]), "protected": {"test_operation.py": sha(TESTS)}}

    def create(self, tests=TESTS, source=SOURCE, extra=None):
        self.spec["probe"]["protected"] = {"test_operation.py": sha(tests)}
        core.create_project(self.root, self.case.write("strict.json", self.plan), "planner", mode="greenfield")
        self.source.write_text(source)
        self.test.write_text(tests)
        for name, content in (extra or {}).items():
            (self.root / name).write_text(content)
        (self.root / "inputs").mkdir()
        for node in self.plan["nodes"]:
            (self.root / "inputs" / (node["id"] + ".txt")).write_text(node["id"])
        (self.root / "proof-output").mkdir()
        self.case.artifact = self.root / "proof-output/test.txt"
        self.case.artifact.write_text("Compatibility review")
        core.take_task(self.root, "operator", nid=NID)
        core.update_task(self.root, NID, "operator", "implemented",
                         result_path=self.case.write("result.json", self.case.result(NID)))

    def cli(self, *args, expected=0):
        result = subprocess.run([sys.executable, "-B", PLUGIN / "scripts/pyramid.py", "probe", "--project",
                                 self.root, "--node", NID, "--requirement", EID, "--json", *args],
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, expected, (result.stdout, result.stderr))
        return json.loads(result.stdout)

    def execute(self):
        preview = probe.collect(self.root, NID, requirement=EID)
        return probe.collect(self.root, NID, requirement=EID, approve=preview["approval_sha256"])["current"]

    def review(self, result):
        return {"schema": "audit-result-v1", "target": NID, "result": "pass",
                "affected_claims": [NID], "recommended_action": "advance", "evidence_bundle": [
                    {"requirement": EID, "proof_id": result["proof_id"], "reviewer": "checker",
                     "adequacy": "Exercises the accepted operation and rejects the unknown operation."}]}

    def submit(self, audit, actor="checker"):
        return core.audit_node(self.root, NID, actor, "pass", self.case.write("check.json", audit))

    def complete(self):
        self.submit(self.review(self.execute()))
        for nid in ("CONTRACT-102", "TASK-201"):
            self.case.implement(nid)
        for nid in ("GATE-290", "OUTCOME-010", "INTENT-001"):
            reused = core.inspect_project(self.root, harness=nid)["reusable_proofs"][0]
            if nid == "GATE-290":
                self.case.implement(nid, reused)
            else:
                self.case.audit(nid, reused)

    def readiness(self, nid=NID):
        return core.inspect_project(self.root, audit_readiness=nid)

    def test_cli_approval_snapshot_receipt_and_review(self):
        self.create()
        validate(self.plan, "plan")
        self.assertFalse(self.readiness()["ready"])
        preview = self.cli()
        validate(preview, "probe")
        self.assertFalse(self.store.exists())
        self.assertEqual("proof_gap", preview["current"]["status"])
        with patch.object(probe, "_execute", side_effect=AssertionError("ran without approval")):
            with self.assertRaisesRegex(core.PyramidError, "Stale"):
                probe.collect(self.root, NID, requirement=EID, approve="0" * 64)
        self.source.write_text(SOURCE + "# drift")
        self.assertIn("Stale", self.cli("--approve", preview["approval_sha256"], expected=2)["error"])
        self.source.write_text(SOURCE)
        answer = self.cli("--approve", preview["approval_sha256"])
        validate(answer, "probe")
        self.assertEqual("passed", answer["current"]["status"])
        self.assertEqual("passed", self.cli()["current"]["status"])
        self.assertTrue(self.readiness()["ready"])
        receipt = next(self.store.glob("*.json"))
        validate(json.loads(receipt.read_text()), "probe-receipt")
        self.assertIn("Stale", self.cli("--approve", preview["approval_sha256"], expected=2)["error"])
        self.submit(self.review(answer["current"]))
        audit = core.load_project(self.root)[2]["nodes"][NID]["last_audit"]
        validate(audit, "audit-result")
        self.assertEqual(answer["current"]["proof_id"], audit["evidence_bundle"][0]["proof_id"])

    def test_reject_forged_or_insufficient_endorsements_without_publication(self):
        self.create()
        current = self.execute()
        original = self.review(current)
        head = self.root / ".pyramid/head.json"
        before = head.read_bytes()
        for edit in ({"proof_id": "PROBE-" + "0" * 64}, {"adequacy": "TODO"}, {"reviewer": "operator"},
                     {"requirement": "OTHER"}, {"result": "pass"}, {"reviewer": "third-party"}):
            with self.subTest(edit=edit):
                audit = copy.deepcopy(original)
                audit["evidence_bundle"][0].update(edit)
                with self.assertRaisesRegex(core.PyramidError, "proof_gap"):
                    self.submit(audit, "operator" if edit == {"reviewer": "operator"} else "checker")
        for bad in (dict(original, evidence_bundle=[]), dict(original, upstream_verdicts={}),
                    dict(original, evidence_bundle=original["evidence_bundle"] * 2)):
            with self.assertRaises(core.PyramidError):
                self.submit(bad)
        self.assertEqual(before, head.read_bytes())

    def test_input_drift_and_switched_project_are_scoped(self):
        self.create()
        result = self.execute()
        self.submit(self.review(result))
        (self.root / "README.md").write_text("unrelated")
        with patch.object(probe, "_execute", side_effect=AssertionError("read ran a probe")):
            self.assertTrue(self.readiness()["ready"])
            self.source.write_text(SOURCE + "# changed")
            self.assertFalse(self.readiness()["ready"])
            self.source.write_text(SOURCE)
            self.test.write_text(TESTS.replace("assertTrue", "assertFalse"))
            with self.assertRaisesRegex(core.PyramidError, "Protected"):
                self.execute()
            self.test.write_text(TESTS)
            self.assertTrue(self.readiness()["ready"])
            moved = self.root.with_name("copy")
            import shutil
            shutil.copytree(self.root, moved)
            preview = probe.collect(moved, NID, requirement=EID)
            self.assertEqual("proof_gap", preview["current"]["status"])

    def test_two_producers_share_only_one_input_and_jointly_unlock_work(self):
        other, ev = "CONTRACT-102", "EVREQ-102-01"
        for edge in self.plan["edges"]:
            if edge["from"] == other and edge["to"] == NID:
                edge["from"] = "TASK-201"
        self.spec["inputs"].append("shared.py")
        self.spec["probe"]["inputs"].append("shared.py")
        other_tests = TESTS.replace("operation", "other")
        second = self.case.node(other)["required_evidence"][0]["verification"]
        second.update(method="command", inputs=["other.py", "test_other.py", "shared.py"])
        second["probe"] = {"adapter": "python-unittest-v1", "targets": [TARGET.replace("operation", "other")],
                           "inputs": list(second["inputs"]), "protected": {"test_other.py": sha(other_tests)}}
        source = "from shared import supported\n"
        self.create(source=source, extra={"other.py": source, "test_other.py": other_tests, "shared.py": SOURCE})
        self.submit(self.review(self.execute()))
        core.take_task(self.root, "operator", nid=other)
        core.update_task(self.root, other, "operator", "implemented",
                         result_path=self.case.write("other-result.json", self.case.result(other)))

        def renew(node, requirement):
            preview = probe.collect(self.root, node, requirement=requirement)
            run = probe.collect(self.root, node, requirement=requirement, approve=preview["approval_sha256"])
            audit = self.review(run["current"])
            audit.update(target=node, affected_claims=[node], proofs=[self.case.proof(node)])
            audit["evidence_bundle"][0]["requirement"] = requirement
            core.audit_node(self.root, node, "checker", "pass", self.case.write("audit.json", audit))

        renew(other, ev)
        with patch.object(probe, "_execute", side_effect=AssertionError("implicit rerun")):
            (self.root / "other.py").write_text(source + "# B only")
            self.assertTrue(self.readiness()["ready"])
            self.assertFalse(self.readiness(other)["ready"])
            (self.root / "other.py").write_text(source)
            self.assertTrue(self.readiness(other)["ready"])
            (self.root / "shared.py").write_text(SOURCE + "# shared")
            self.assertFalse(self.readiness()["ready"])
            self.assertFalse(self.readiness(other)["ready"])
        renew(other, ev)
        self.assertTrue(self.readiness(other)["ready"])
        with self.assertRaisesRegex(core.PyramidError, "current dependency"):
            core.take_task(self.root, "worker", nid="TASK-201")
        renew(NID, EID)
        self.assertEqual("taken", core.take_task(self.root, "worker", nid="TASK-201")["status"])

    def test_stale_pass_blocks_direct_and_automatic_take(self):
        self.create()
        self.submit(self.review(self.execute()))
        self.source.write_text(SOURCE + "# changed")
        for kwargs in ({"nid": "CONTRACT-102"}, {"take_next": True}):
            with self.subTest(kwargs=kwargs), self.assertRaisesRegex(core.PyramidError, "current dependency"):
                core.take_task(self.root, "worker", **kwargs)
        self.source.write_text(SOURCE)
        self.assertEqual("taken", core.take_task(self.root, "worker", take_next=True)["status"])

    def test_reject_racing_candidate_and_discard_late_attempt(self):
        self.create()
        original = self.execute()
        real = probe._execute

        def drift(request, inputs):
            self.source.write_text(SOURCE + "# race")
            return real(request, inputs)

        with patch.object(probe, "_execute", side_effect=drift):
            with self.assertRaisesRegex(core.PyramidError, "changed during execution"):
                self.execute()
        self.source.write_text(SOURCE)
        self.assertFalse(self.readiness()["ready"])
        with self.assertRaises(core.PyramidError):
            self.submit(self.review(original))
        self.assertNotEqual(original["proof_id"], self.execute()["proof_id"])

    def test_history_rechecks_the_binding_and_never_replaces_the_latest_receipt(self):
        import shutil
        self.create()
        first = self.execute()
        proof = first["proof_id"]
        archive = self.store / "proofs" / (proof + ".json")
        saved = archive.read_bytes()
        self.assertFalse(archive.stat().st_mode & 0o077)
        self.assertFalse(archive.parent.stat().st_mode & 0o077)
        self.source.write_text("def supported(n): return True\n")
        latest = self.execute()
        self.assertEqual("implementation_defect", latest["status"])
        self.assertEqual(saved, archive.read_bytes())
        self.assertEqual(first, self.cli("--proof-id", proof)["historical"])
        self.assertEqual(latest, self.cli("--proof-id", latest["proof_id"])["historical"])
        self.assertEqual(latest, self.cli()["current"])
        copied = shutil.copytree(self.root, self.root.with_name("copied"))
        for project, node, target in ((copied, NID, EID), (self.root, "OTHER", EID), (self.root, NID, "OTHER")):
            with self.assertRaisesRegex(core.PyramidError, "historical"):
                probe.historical(project, node, None, target, proof)
        archive.chmod(0o644)
        self.assertIn("Unsafe", self.cli("--proof-id", proof, expected=2)["error"])
        archive.chmod(0o600)
        for wrong in ("../../escape", "PROBE-" + "0" * 64):
            self.assertIn("historical", self.cli("--proof-id", wrong, expected=2)["error"])
        for field in ("binding", "request", "receipt", "generation"):
            original = json.loads(saved)
            original[field] = {}
            archive.write_text(json.dumps(original))
            with self.subTest(field=field):
                self.assertIn("historical", self.cli("--proof-id", proof, expected=2)["error"])
        archive.write_bytes(saved)
        active = next(self.store.glob("*.json"))
        active.unlink()
        self.assertEqual(first, self.cli("--proof-id", proof)["historical"])
        self.assertEqual("proof_gap", self.cli()["current"]["status"])
        self.assertFalse(active.exists())
        with self.assertRaises(core.PyramidError):
            self.submit(self.review(first))

    def test_failed_archive_publication_cannot_promote_a_pass(self):
        self.create()
        old = self.execute()
        with patch.object(probe.os, "link", side_effect=FileExistsError):
            with self.assertRaises(core.PyramidError):
                self.execute()
        self.assertEqual("interrupted", self.cli()["current"]["status"])
        self.assertEqual(old, self.cli("--proof-id", old["proof_id"])["historical"])
        with self.assertRaises(core.PyramidError):
            self.submit(self.review(old))

    def test_recheck_receipt_and_explicit_binding_during_close(self):
        self.create()
        self.complete()
        receipt = next(self.store.glob("*.json"))
        data = receipt.read_bytes()
        receipt.write_bytes(data.replace(b"passed", b"failed"))
        with self.assertRaisesRegex(core.PyramidError, "Invalid execution receipt"):
            core.close_project(self.root, "owner")
        receipt.write_bytes(data)
        self.execute()
        with self.assertRaisesRegex(core.PyramidError, "exact execution ID"):
            core.close_project(self.root, "owner")

    def test_full_close_manifest_and_no_unrelated_reruns(self):
        self.plan["intent"]["assumptions"][0]["validity"] = {
            "effect": "invalidating", "requirement": EID, "linked_nodes": [NID], "files": {"operation.py": sha(SOURCE)}}
        self.create()
        self.complete()
        with patch.object(probe, "_execute", side_effect=AssertionError("implicit execution")):
            self.source.write_text(SOURCE + "# changed")
            with self.assertRaisesRegex(core.PyramidError, "stale"):
                core.close_project(self.root, "owner")
            self.source.write_text(SOURCE)
            (self.root / "README.md").write_text("unrelated")
            closed = core.close_project(self.root, "owner")
        report = json.loads(Path(closed["report"]).read_text())
        validate(report, "final-report")
        validate(closed["event"], "event")
        manifest = report["trust_manifest"]
        snapshot = manifest.pop("close_verify_digest")
        self.assertEqual(snapshot, digest(manifest))
        self.assertEqual(snapshot, closed["event"]["payload"]["close_verify_digest"])
        self.assertEqual("execution_and_review", manifest["nodes"][NID]["strength"])
        self.assertEqual("review_only", manifest["nodes"]["INTENT-001"]["strength"])
        self.assertEqual("probe_reviewed", manifest["assumptions"][0]["status"])
        self.assertIn(snapshot, Path(closed["report_markdown"]).read_text())
        self.source.write_text(SOURCE + "# post close")
        self.assertFalse(self.readiness()["ready"])
        self.assertEqual(snapshot, json.loads(Path(closed["report"]).read_text())["trust_manifest"]["close_verify_digest"])

    def test_closure_uses_the_exact_manifest_when_a_pin_changes_after_readiness(self):
        import pyramid_plan_commands as commands
        self.plan["intent"]["assumptions"][0]["validity"] = {
            "effect": "invalidating", "requirement": EID, "linked_nodes": [NID],
            "files": {"contract.txt": sha("approved")}}
        self.create(extra={"contract.txt": "approved"})
        self.complete()
        head = self.root / ".pyramid/head.json"
        before = head.read_bytes()
        original = commands._completion_report

        def changed(*args):
            (self.root / "contract.txt").write_text("revised")
            return original(*args)

        with patch.object(commands, "_completion_report", side_effect=changed):
            with self.assertRaisesRegex(core.PyramidError, "invalidating assumption is stale"):
                core.close_project(self.root, "owner")
        self.assertEqual(before, head.read_bytes())
        self.assertFalse(list((self.root / ".pyramid/reports").glob("FINAL-*")))

    def test_intent_owner_probe_includes_all_contributing_implementers(self):
        nid = "INTENT-001"
        requirement = self.case.node(nid)["required_evidence"][0]
        intent_spec = copy.deepcopy(self.spec)
        intent_spec["criteria"] = ["AC-INTENT-01"]
        requirement["verification"] = intent_spec
        self.create()
        self.submit(self.review(self.execute()))
        for key in ("CONTRACT-102", "TASK-201"):
            self.case.implement(key)
        for key in ("GATE-290", "OUTCOME-010"):
            reused = core.inspect_project(self.root, harness=key)["reusable_proofs"][0]
            if key == "GATE-290":
                self.case.implement(key, reused)
            else:
                self.case.audit(key, reused)
        args = {"requirement": requirement["id"]}
        preview = probe.collect(self.root, nid, **args)
        implementation = preview["request"]["implementation"]["contributors"]
        self.assertEqual({NID, "CONTRACT-102", "TASK-201", "GATE-290"}, set(implementation))
        result = probe.collect(self.root, nid, approve=preview["approval_sha256"], **args)["current"]
        audit = self.review(result)
        audit.update(target=nid, affected_claims=[nid], proofs=[self.case.proof(nid)])
        entry, = audit["evidence_bundle"]
        entry.update(requirement=requirement["id"], reviewer="operator")
        with self.assertRaisesRegex(core.PyramidError, "implementer"):
            core.audit_node(self.root, nid, "operator", "pass", self.case.write("self.json", audit))
        entry["reviewer"] = "checker"
        core.audit_node(self.root, nid, "checker", "pass", self.case.write("independent.json", audit))
        self.assertTrue(self.readiness(nid)["ready"])

    def test_prior_parent_review_invalidated_after_child_renewal(self):
        self.create()
        self.complete()
        self.submit(self.review(self.execute()))
        self.assertTrue(self.readiness()["ready"])
        self.assertFalse(self.readiness("CONTRACT-102")["ready"])
        with self.assertRaisesRegex(core.PyramidError, "Stale dependency"):
            core.close_project(self.root, "owner")

    def test_expired_assumptions_cannot_justify_coverage(self):
        self.plan["intent"]["assumptions"][0]["validity"] = {
            "effect": "invalidating", "requirement": EID, "linked_nodes": [NID], "review_by": "2000-01-01T00:00:00Z"}
        self.create()
        self.complete()
        with self.assertRaisesRegex(core.PyramidError, "expired"):
            core.close_project(self.root, "owner")

    def test_unrelated_probe_cannot_mark_an_assumption_valid(self):
        assumption = self.plan["intent"]["assumptions"][0]
        assumption["validity"] = {"effect": "invalidating", "linked_nodes": [NID]}
        self.assertTrue(core.validate_plan(self.plan))
        assumption["validity"]["requirement"] = "OTHER"
        self.assertTrue(core.validate_plan(self.plan))
        assumption.pop("validity")
        self.create()
        self.complete()
        rows = gate.assumptions(self.root, *core.load_project(self.root)[1:])
        self.assertEqual("unverified", rows[0]["status"])
        self.assertFalse(rows[0]["proof_ids"])

    def test_wrong_target_with_matching_totals_is_a_gap(self):
        request = {"targets": ["test_allow", "test_deny"]}
        receipt = {"request_sha256": digest(request), "attempt": "f"*32,
                   "execution": {"exit_code": 0, "raw": json.dumps({
                       "ran": 2, "observations": [["test_allow", "passed"], ["test_help", "passed"]]})}}
        receipt["proof_id"] = "PROBE-" + digest(receipt)
        self.assertEqual("proof_gap", probe._judge(request, receipt)["status"])

    def test_protected_plan_change_requires_owner_replan(self):
        self.create()
        for field in ("probe", "criteria", "assumption"):
            change = copy.deepcopy(self.plan)
            target = next(n for n in change["nodes"] if n["id"] == NID)
            if field == "probe":
                target["required_evidence"][0]["verification"].pop("probe")
            elif field == "criteria":
                target["acceptance_criteria"][0]["description"] = "No longer test the unknown case"
            else:
                change["intent"]["assumptions"] = []
            with self.subTest(field=field), self.assertRaisesRegex(core.PyramidError, "Protected intent"):
                core.replan_project(self.root, self.case.write("new.json", change), "worker", "weaken", True)

    def test_defect_and_missing_evidence_preserve_their_diagnoses(self):
        self.create(source="def supported(n): return True\n")
        result = self.execute()
        self.assertEqual("implementation_defect", result["status"])
        self.assertFalse(self.readiness()["ready"])
        with self.assertRaisesRegex(core.PyramidError, "implementation_defect"):
            self.submit(self.review(result))

        from test_audit_diagnosis import audit, finding
        submission = audit([finding()])
        with self.assertRaisesRegex(core.PyramidError, "implementation_defect requires repair"):
            core.audit_node(self.root, NID, "checker", "fail", self.case.write("fail.json", submission))
        failure = audit([finding("implementation_defect", evidence=[result["proof_id"]])])
        core.audit_node(self.root, NID, "checker", "fail", self.case.write("fail.json", failure))
        self.assertEqual("needs-rework", core.load_project(self.root)[2]["nodes"][NID]["execution"])

    def test_missing_probe_keeps_implemented_work_pending(self):
        from test_audit_diagnosis import audit, finding
        self.create()
        reply = core.audit_node(self.root, NID, "checker", "fail", self.case.write("gap.json", audit([finding()])))
        self.assertEqual(reply["status"], "pending")
        self.assertEqual("implemented", core.load_project(self.root)[2]["nodes"][NID]["execution"])

    def test_failed_and_skipped_subtests_are_never_passing_targets(self):
        self.create(tests=TESTS.replace("self.assertFalse(supported(2))",
                                        "with self.subTest(): self.skipTest('unavailable')"))
        self.assertEqual("proof_gap", self.execute()["status"])

    def test_worker_and_check_session_must_differ(self):
        self.create()
        plan = dict(self.plan, model_policy={})
        event = {"payload": {"model_run": {"observation": {"session": "same"}}}}
        receipt = {"binding": {"role": "check"}, "observation": {"session": "same"}}
        with patch.object(gate, "_workers", return_value=[event]):
            with self.assertRaisesRegex(VerificationError, "fresh session"):
                gate._reviewers(self.root, plan, NID, {"check"}, "owner", receipt)
            receipt["observation"]["session"] = "new"
            gate._reviewers(self.root, plan, NID, {"check"}, "owner", receipt)

    def test_rule_probe_aggregate_review_includes_implementers_without_their_own_rule(self):
        del self.spec["probe"]
        rows = [dict(node=NID, proof_id="PROBE-" + "1" * 64, status="passed")]
        frontier = {key: {"event_id": key} for key in (NID, "CONTRACT-102", "TASK-201", "GATE-290")}

        def event(path):
            return {"actor": "worker-" + path.stem,
                    "payload": {"model_run": {"observation": {"session": "execute-" + path.stem}}}}

        def review(target, reviewer, routed):
            plan = dict(self.plan, model_policy={}) if routed else self.plan
            receipt = ({"binding": {"role": "check"}, "observation": {"session": "execute-" + reviewer}}
                       if routed else None)
            gate.rule_review(self.root, plan, target, rows, actor="worker-" + reviewer, receipt=receipt)

        with patch.object(gate, "implementation_frontier", return_value=frontier), \
                patch.object(gate, "load_json", side_effect=event):
            for routed, reason in ((False, "implementer"), (True, "fresh session")):
                with self.subTest(routed=routed):
                    # Only RESEARCH-101 has a rule. TASK-201 contributes to the
                    # intent but does not implement RESEARCH-101's own claim.
                    review(NID, "TASK-201", routed)
                    with self.assertRaisesRegex(VerificationError, reason):
                        review("INTENT-001", "TASK-201", routed)
                    review("INTENT-001", "independent", routed)

    def test_only_reviewed_rule_executions_require_a_fresh_check_session(self):
        plan = {"model_policy": {}}
        target = "INTENT-001"
        rows = [dict(node=NID, proof_id="PROBE-" + "1" * 64, status="passed")]
        event = {"payload": {"model_run": {"observation": {"session": "same"}}}}
        receipt = {"binding": {"role": "check"}, "observation": {"session": "same"}}
        with patch.object(gate, "_implementations", return_value=[event]) as workers:
            for status in ("advisory", "exception"):
                gate.rule_review(self.root, plan, target, [dict(rows[0], status=status, proof_id=None)],
                                 actor="owner", receipt=None)
            workers.assert_not_called()
            with self.assertRaisesRegex(VerificationError, "independent Check session"):
                gate.rule_review(self.root, plan, target, rows, actor="owner", receipt=None)
            with self.assertRaisesRegex(VerificationError, "fresh session"):
                gate.rule_review(self.root, plan, target, rows, actor="owner", receipt=receipt)
            receipt["observation"]["session"] = "new"
            gate.rule_review(self.root, plan, target, rows, actor="owner", receipt=receipt)
            workers.assert_called_with(self.root, plan, target, NID)

    def test_reject_redirected_and_unsafe_inputs(self):
        for value in (["**"], ["../input.py"], [".pyramid/plan.json"], ["/tmp/x"],
                      ["test_operation.py", "TEST_OPERATION.PY"]):
            with self.subTest(value=value):
                self.assertTrue(probe_errors(dict(self.spec["probe"], inputs=value + ["test_operation.py"])))
        self.create()
        copy_path = self.source.with_name("alternate.py")
        self.source.rename(copy_path)
        self.source.symlink_to(copy_path)
        with self.assertRaisesRegex(core.PyramidError, "non-redirected"):
            self.execute()

    def test_lean_binding_and_premise_consistency(self):
        self.spec["lean_bindings"] = {"x": {"criterion": "AC-101-01", "target": TARGET}}
        self.assertEqual([], core.validate_plan(self.plan))
        self.spec["lean_bindings"]["x"]["target"] = "unexecuted"
        self.assertTrue(core.validate_plan(self.plan))
        checker = Checker({"requirements": {"A": ["yes", [["a"]]], "B": ["no", [["!a"]]]}})
        checker.check("sufficiency pair", ["A", "B"], ["A"])
        self.assertIn("unsatisfiable premises", checker.errors[-1])
