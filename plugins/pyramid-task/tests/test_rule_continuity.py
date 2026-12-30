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


class RuleScopeTests(fixtures.RuleFixture):
    def setUp(self):
        super().setUp()
        self.create_legacy()
        self.document()
        self.runner = self.project / "src/executor/runner.py"
        self.runner.parent.mkdir(parents=True)
        self.runner.write_text("run = 1")
        scope = {"level": "component", "components": [], "paths": ["src/executor/**"]}
        self.approve_replan(self.plan_with("approved.json", self.proposal(scope=scope)))

    def inspect(self, target):
        before = self.canonical()
        view = self.cli("inspect", "--rules", target)
        self.assertEqual(before, self.canonical())
        return view["applicability"]

    def test_scoped_queries_preserve_unrelated_work_and_see_input_changes(self):
        unrelated = self.inspect("RESEARCH-101")
        self.assertEqual([], unrelated["current"])
        self.assertEqual("unreported", unrelated["change_information"])
        row, = self.inspect("TASK-201")["current"]
        self.assertIn("planned:src/executor/**", row["matches"])
        self.assertEqual("proof_gap", row["status"])
        self.assertIn(row["id"], {r["id"] for r in self.inspect("INTENT-001")["current"]})
        (self.project / "docs/unrelated.md").write_text("edit")
        self.assertEqual(row, self.inspect("TASK-201")["current"][0])
        self.runner.write_text("run = 2")
        changed, = self.inspect("TASK-201")["current"]
        self.assertNotEqual(row["fingerprint"], changed["fingerprint"])
        self.document(text="superseded")
        self.assertIn("policy source", self.inspect("TASK-201")["blockers"][0])

    def test_unreported_late_edit_binds_after_submit(self):
        task = "RESEARCH-101"
        claim = self.cli("take", "--node", task, "--actor", "worker")["packet"]
        self.assertFalse(self.inspect(task)["current"])
        self.runner.write_text("run = 3")
        self.assertIn("observed-change", self.inspect(task)["current"][0]["matches"])
        self.cli("update", "--node", task, "--actor", "worker", "--status", "implemented",
                 "--result", self.artifact("work.json", self.work_result(claim, task)))
        self.assertIn("observed-change", self.inspect(task)["current"][0]["matches"])

    def test_requirements_and_independent_components_are_exact(self):
        scoped = self.proposal(action="revise", base_revision=1, scope={
            "level": "component", "components": ["REQ-001", "execution-core"], "paths": []})
        self.approve_replan(self.plan_with("updated.json", scoped))
        rows = self.inspect("TASK-201")["current"]
        self.assertIn("TASK-201", {row["node"] for row in rows})
        self.assertIn("CONTRACT-102", {row["node"] for row in rows})
        for row in rows:
            self.assertEqual(["requirement:REQ-001"], row["matches"])

    def test_replan_adds_watch_to_work_already_in_progress(self):
        task = "RESEARCH-101"
        self.cli("take", "--node", task, "--actor", "worker")
        self.document(path="design/late.md")
        extra = self.proposal(id="RULE-NEW", statement="Do not bypass the next executor.",
                              source={"kind": "document", "location": "design/late.md", "quote": fixtures.QUOTE},
                              scope={"level": "component", "components": [], "paths": ["late/**"]})
        self.approve_replan(self.plan_with("watch.json", extra))
        self.assertEqual([], self.inspect(task)["current"])
        (self.project / "late").mkdir()
        (self.project / "late/run.py").write_text("fallback = True")
        row, = self.inspect(task)["current"]
        self.assertEqual("RULE-NEW", row["id"])
        self.assertIn("observed-change", row["matches"])

    def test_restore_refuses_missing_current_plan_before_purge(self):
        archive = self.cli("archive", "--actor", "owner", "--reason", "save")["archive_id"]
        self.start_intent(self.plan_with("next.json", plan_id="NEXT"))
        (self.metadata / "plan.json").unlink()
        before = self.canonical()
        self.cli("restore", "--archive", archive, "--actor", "owner", "--reason", "return", expected=2)
        self.assertEqual(before, self.canonical())

    def test_restore_checks_enrolled_source_before_archiving_current_work(self):
        archive = self.cli("archive", "--actor", "owner", "--reason", "save")["archive_id"]
        self.start_intent(self.plan_with("next.json", plan_id="NEXT"))
        path = self.metadata / "archives" / archive / ".pyramid/state.json"
        state = json.loads(path.read_bytes())
        del state["rules"]
        path.write_text(json.dumps(state))
        before = self.canonical()
        self.cli("restore", "--archive", archive, "--actor", "owner", "--reason", "return", expected=2)
        self.assertEqual(before, self.canonical())
