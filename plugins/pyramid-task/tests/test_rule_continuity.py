"""Project policy survives a new intent and fails closed across partial writes."""
import json
import shutil
import subprocess
import sys
import test_principle_authority as fixtures


class PolicyPublicationTests(fixtures.RuleFixture):
    def test_approval_bound_to_checkout_and_enrollment_to_required_rule_records(self):
        self.create_legacy()
        self.document()
        source = self.plan_with("approved.json", self.proposal())
        digest = self.replan(source)["rules"]["rules_sha256"]
        original = self.project
        self.project = self.box / "other"
        shutil.copytree(original, self.project)
        self.metadata = self.project / ".pyramid"
        self.refuse_replan(source, "does not match", *self.approval(digest), apply=True)
        self.project = original
        self.metadata = self.project / ".pyramid"
        self.replan(source, *self.approval(digest), apply=True)
        self.assertIn("rules_sha256", json.loads((self.metadata / "project.json").read_text()))
        # Simulate lost records, never change the generated task graph.
        state = json.loads((self.metadata / "state.json").read_text())
        del state["rules"]
        (self.metadata / "state.json").write_text(json.dumps(state))
        self.assertIn("Enrolled project rules", self.cli("inspect", "--rules", expected=2)["error"])

    def test_publication_faults_before_and_after_head(self):
        self.create_legacy()
        self.document()
        source = self.plan_with("initial.json", self.proposal())
        digest = self.replan(source)["rules"]["rules_sha256"]
        before = self.canonical()
        # Stop real CLI subprocesses at each file publication boundary.
        launch = """
import os, runpy, sys
from pathlib import Path
target, script = sys.argv[1:3]
real = os.replace
def stop(src, dst):
    real(src, dst)
    if Path(dst).name == target or (target == 'event' and Path(dst).parent.name == 'events'):
        os._exit(78)
os.replace = stop
sys.argv = sys.argv[2:]
sys.path.insert(0, str(Path(script).parent))
runpy.run_path(script, run_name="__main__")
"""
        for target in ("plan.json", "project.json", "event", "state.json", "head.json"):
            with self.subTest(target=target):
                cmd = [sys.executable, "-B", "-c", launch, target, str(fixtures.RUNTIME), "replan",
                       "--project", str(self.project), "--actor", "fixture-planner", "--apply", "--plan",
                       str(source), "--reason", "Publish rule", *self.approval(digest), "--json"]
                run = subprocess.run(cmd, cwd=self.project, env=self.env, capture_output=True, timeout=40)
                self.assertEqual(78, run.returncode, (run.stdout, run.stderr))
                marker = self.metadata / "rule-publication.pending.json"
                interrupted = marker.read_bytes()
                self.assertIn("Interrupted project rule", self.cli("inspect", "--rules", expected=2)["error"])
                self.assertEqual(interrupted, marker.read_bytes())
                self.assertTrue(self.cli("validate")["valid"])
                self.assertFalse(marker.exists())
                if target != "head.json":
                    self.assertEqual(before, self.canonical())
        self.assertEqual([1], [rule["revision"] for rule in self.rules()["rules"]])
        self.assertFalse(self.replan(source)["rules"]["changes"])

    def test_execution_and_exception_fields_require_explicit_owner_permission(self):
        self.create_legacy()
        self.document()
        source = self.plan_with("proposal.json", self.proposal(allow_exception=True))
        self.refuse_replan(source, "owner's approval", apply=True)
        self.approve_replan(source)
        record = self.by_id()[fixtures.RUNNER_RULE]
        self.assertTrue(record["allow_exception"])
        self.assertEqual("owner", record["authorization"]["kind"])
        self.refuse_replan(self.plan_with("invalid.json", self.proposal(probe={"output": "passed"})),
                           "probe requires", apply=True)
