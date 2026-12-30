"""Project policy survives a new intent and fails closed across partial writes."""
import json
import shutil
import subprocess
import sys
import test_principle_authority as fixtures


class PolicyPublicationTests(fixtures.RuleFixture):
    def test_unrelated_rules_preserve_only_the_original_independent_claim(self):
        self.create_legacy()
        self.document()
        task = "RESEARCH-101"
        packet = self.cli("take", "--node", task, "--actor", "worker")["packet"]
        for version in (1, 2):
            rule = self.proposal(action="record" if version == 1 else "revise", base_revision=version - 1,
                                 statement=f"Keep the executor independent, revision {version}.",
                                 scope={"level": "component", "components": ["TASK-201"], "paths": ["src/executor/**"]})
            self.approve_replan(self.plan_with("policy.json", rule))
        self.assertTrue(self.cli("validate")["valid"])
        from jsonschema import Draft202012Validator
        from pyramid_state import validate_state
        state = json.loads((self.metadata / "state.json").read_text())
        plan = json.loads((self.metadata / "plan.json").read_text())
        spec = json.loads((fixtures.PLUGIN / "schemas/state.schema.json").read_text())
        validator = Draft202012Validator(spec["properties"]["rule_guard_bindings"])
        bindings = state["rule_guard_bindings"]
        self.assertEqual({task}, set(bindings))
        self.assertEqual(packet["mutation_guard"], bindings[task]["issued"])
        validator.validate(bindings)
        bindings[task]["current"] = "corrupt"
        self.assertFalse(validator.is_valid(bindings))
        self.assertIn("Invalid task guard bindings after a rule change", validate_state(plan, state))
        work = self.artifact("worker.json", self.work_result(packet, task))
        args = ("update", "--node", task, "--actor", "worker", "--expected-guard", packet["mutation_guard"],
                "--status", "implemented", "--result", work)
        self.cli(*args)
        before = self.canonical()
        self.assertIn("Stale task guard", self.cli(*args, expected=2)["error"])
        self.assertEqual(before, self.canonical())

    def test_a_new_obligation_still_invalidates_the_workers_guard(self):
        self.create_legacy()
        self.document()
        task = "RESEARCH-101"
        packet = self.cli("take", "--node", task, "--actor", "worker")["packet"]
        rule = self.proposal(scope={"level": "component", "components": [task], "paths": []})
        self.approve_replan(self.plan_with("policy.json", rule))
        before = self.canonical()
        work = self.artifact("worker.json", self.work_result(packet, task))
        refusal = self.cli("update", "--node", task, "--actor", "worker", "--expected-guard", packet["mutation_guard"],
                           "--status", "implemented", "--result", work, expected=2)
        self.assertIn("Stale task guard", refusal["error"])
        self.assertEqual(before, self.canonical())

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

    def interrupt(self, target, *args):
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
        command = [sys.executable, "-B", "-c", launch, target, str(fixtures.RUNTIME), *map(str, args),
                   "--project", str(self.project), "--json"]
        run = subprocess.run(command, cwd=self.project, env=self.env, capture_output=True, timeout=40)
        self.assertEqual(78, run.returncode, (run.stdout, run.stderr))
        marker = self.metadata / "rule-publication.pending.json"
        interrupted = marker.read_bytes()
        self.assertIn("Interrupted project rule", self.cli("inspect", "--rules", expected=2)["error"])
        self.assertEqual(interrupted, marker.read_bytes())
        self.assertTrue(self.cli("validate")["valid"])
        self.assertFalse(marker.exists())

    def test_reset_and_restore_recover_the_prior_archived_generation(self):
        def committed():
            # Archive refresh regenerates the disposable history index.
            files = self.canonical()
            files.pop("history/index.json", None)
            return files

        self.create_legacy()
        self.document()
        self.approve_replan(self.plan_with("initial.json", self.proposal()))
        archive = self.cli("archive", "--actor", "owner", "--reason", "Switch")["archive_id"]
        new_text = "Require separate executor identity."
        self.document(path="design/new.md", text=new_text)
        rule = self.proposal(action="revise", base_revision=1, statement=new_text,
                             source={"kind": "document", "location": "design/new.md", "quote": new_text})
        source = self.plan_with("next.json", rule, plan_id="PLAN-SECOND")
        command = ("new-intent", "--actor", "planner", "--reason", "Switch", "--plan", source)
        preview = self.cli(*command, "--preview")
        switch = (*command, "--apply", "--approved-new-intent-sha256", preview["new_intent_sha256"],
                  *self.approval(preview["rules"]["rules_sha256"]))
        before = committed()
        self.interrupt("state.json", *switch)
        self.assertEqual(before, committed())
        self.assertEqual(1, self.by_id()[fixtures.RUNNER_RULE]["revision"])
        self.cli(*switch)
        self.cli("archive", "--actor", "owner", "--reason", "Restore")
        restore = ("restore", "--archive", archive, "--actor", "owner", "--reason", "Revisit")
        before = committed()
        self.interrupt("state.json", *restore)
        self.assertEqual(before, committed())
        self.assertEqual(2, self.by_id()[fixtures.RUNNER_RULE]["revision"])
        self.cli(*restore)
        self.assertEqual(2, self.by_id()[fixtures.RUNNER_RULE]["revision"])

    def test_publication_faults_before_and_after_head(self):
        self.create_legacy()
        self.document()
        source = self.plan_with("initial.json", self.proposal())
        digest = self.replan(source)["rules"]["rules_sha256"]
        before = self.canonical()
        for target in ("plan.json", "project.json", "event", "state.json", "head.json"):
            with self.subTest(target=target):
                self.interrupt(target, "replan", "--actor", "fixture-planner", "--apply", "--plan", source,
                               "--reason", "Publish rule", *self.approval(digest))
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


class ManagedCheckout(fixtures.RuleFixture):
    def test_coordinator_rules_travel_in_the_task_packet_only(self):
        import os
        from unittest.mock import patch
        if not shutil.which("git"):
            self.skipTest("Requires Git for the sparse worktree host")
        sys.path.insert(0, str(fixtures.PLUGIN / "hosts"))
        sys.path.insert(0, str(fixtures.PLUGIN / "scripts"))
        import git_worktree as host

        def git(*args):
            return subprocess.run(["git", "-C", self.project, "-c", "user.name=Fixture",
                                   "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false", *args],
                                  check=True, env=self.env, capture_output=True, text=True, timeout=20).stdout.strip()

        git("init", "--quiet")
        (self.project / ".gitignore").write_text("/.pyramid/\n/docs/tasks/\n")
        (self.project / "code").write_text("coordinator input")
        git("add", ".")
        git("commit", "--quiet", "-m", "Worker input")
        self.create_legacy()
        self.document()
        node = "RESEARCH-101"
        rule = self.proposal(scope={"level": "component", "components": [node], "paths": []})
        self.approve_replan(self.plan_with("durable.json", rule))
        packet = self.cli("take", "--node", node, "--actor", "worker")["packet"]
        self.assertEqual([fixtures.RUNNER_RULE], [row["id"] for row in packet["project_rules"]])
        base = self.box / "managed"
        base.mkdir()
        with patch.dict(os.environ, self.env):
            host.create(self.project, base, "worker", node, "host", git("rev-parse", "HEAD"), inputs=["code"])
        checkout = base / "worker"
        self.assertTrue((checkout / "code").exists())
        self.assertFalse((checkout / ".pyramid").exists())
        root, self.project = self.project, checkout
        try:
            self.assertEqual("no-project", self.cli("inspect", "--identity")["status"])
            self.cli("inspect", "--rules", node, expected=2)
            self.assertFalse((checkout / ".pyramid").exists())
        finally:
            self.project = root

        self.document(text="The new matrix applies.\n")
        updated = dict(rule, base_revision=1, action="revise", statement="The new matrix applies.",
                       source={"kind": "document", "location": fixtures.SOURCE, "quote": "The new matrix applies."})
        self.approve_replan(self.plan_with("revision.json", updated))
        result = self.artifact("old.json", self.work_result(packet, node))
        before = self.canonical()
        rejected = self.cli("update", "--node", node, "--actor", "worker", "--status", "implemented",
                            "--expected-guard", packet["mutation_guard"], "--result", result, expected=2)
        self.assertIn("Stale task guard", rejected["error"])
        self.assertEqual(before, self.canonical())
        self.assertEqual(2, self.by_id()[fixtures.RUNNER_RULE]["revision"])


class RuleDependencies(fixtures.RuleFixture):
    def test_stale_authorization_does_not_start_a_dependent_task(self):
        import hashlib
        self.create_legacy()
        self.document()
        self.env["PYRAMID_PROBE_DIR"] = str(self.box / "receipts")
        data = self.project / "task.txt"
        data.write_text("current")
        test = self.project / "test_contract.py"
        test.write_text("from pathlib import Path\nimport unittest\n"
                        "class Check(unittest.TestCase):\n"
                        "    def test_value(self):\n"
                        "        self.assertEqual(Path('task.txt').read_text(), 'current')\n")
        producer, consumer = "RESEARCH-101", "CONTRACT-102"
        rule = self.proposal(scope={"level": "component", "components": [producer], "paths": []},
                             probe={"adapter": "python-unittest-v1", "targets": ["test_contract.Check.test_value"],
                                    "inputs": [test.name, data.name],
                                    "protected": {test.name: hashlib.sha256(test.read_bytes()).hexdigest()}})
        self.approve_replan(self.plan_with("rule.json", rule))
        packet = self.cli("take", "--node", producer, "--actor", "worker")["packet"]
        self.cli("update", "--node", producer, "--actor", "worker", "--status", "implemented",
                 "--result", self.artifact("result.json", self.work_result(packet, producer)))
        probe = ("probe", "--node", producer, "--rule", rule["id"])
        self.cli(*probe, "--approve", self.cli(*probe)["approval_sha256"])
        guard = self.cli("inspect", "--audit-readiness", producer)["audit_guard"]
        self.cli("audit", "--node", producer, "--actor", "checker", "--result", "pass",
                 "--evidence", self.artifact("check.json", self.review_result(producer)), "--expected-guard", guard)
        before = self.canonical()
        data.write_text("changed")
        command = ("take", "--node", consumer, "--actor", "worker")
        self.assertIn("proof_gap", self.cli(*command, expected=2)["error"])
        self.assertNotIn(consumer, self.cli("inspect", "--summary")["ready"])
        self.assertNotIn(consumer, {row["task"] for row in self.cli("inspect", "--ready")["tasks"]})
        blocked = {row["task"]: row for row in self.cli("inspect", "--blocked")["nodes"]}
        self.assertIn("proof_gap", blocked[consumer]["blocker"])
        self.assertEqual(before, self.canonical())
        data.write_text("current")
        self.assertEqual("passed", self.cli(*command)["packet"]["project_rules"][0]["evidence"][0]["status"])

    def test_replaced_metadata_directory_invalidates_an_approval_at_the_same_path(self):
        self.create_legacy()
        self.document()
        source = self.plan_with("proposal.json", self.proposal())
        digest = self.replan(source)["rules"]["rules_sha256"]
        moved = self.box / "metadata"
        self.metadata.rename(moved)
        shutil.copytree(moved, self.metadata)
        self.refuse_replan(source, "does not match", *self.approval(digest), apply=True)


class ParallelRulePublication(fixtures.RuleFixture):
    def test_competing_writers_publish_only_one_revision(self):
        self.create_legacy()
        self.document()
        self.approve_replan(self.plan_with("initial.json", self.proposal()))
        candidates = []
        for index in range(2):
            wording = f"Revised executor boundary {index}."
            path = f"design/revision-{index}.md"
            self.document(path=path, text=wording)
            source = self.plan_with(f"revision-{index}.json", self.proposal(
                action="revise", base_revision=1, statement=wording,
                source={"kind": "document", "location": path, "quote": wording}))
            digest = self.replan(source)["rules"]["rules_sha256"]
            candidates.append([sys.executable, "-B", str(fixtures.RUNTIME), "replan", "--apply",
                               "--project", str(self.project), "--actor", "coordinator", "--reason", "Race",
                               "--plan", str(source), *self.approval(digest), "--json"])
        before = self.canonical()
        writers = [subprocess.Popen(command, cwd=self.project, env=self.env,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                   for command in candidates]
        replies = [worker.communicate(timeout=40) for worker in writers]
        self.assertEqual([0, 2], sorted(worker.returncode for worker in writers), replies)
        winner = next(i for i, worker in enumerate(writers) if not worker.returncode)
        published = self.by_id()[fixtures.RUNNER_RULE]
        self.assertEqual((2, f"Revised executor boundary {winner}."), (published["revision"], published["statement"]))
        added = set(self.canonical()) - set(before)
        self.assertEqual(1, len([f for f in added if f.startswith("events/")]))
        self.assertFalse((self.metadata / "rule-publication.pending.json").exists())
        self.assertTrue(self.cli("validate")["valid"])

    def test_compact_limits_never_omit_a_mandatory_rule_silently(self):
        self.create_legacy()
        node = "RESEARCH-101"
        for batch, ids in enumerate((range(40), range(40, 65))):
            proposals = []
            for number in ids:
                wording = f"Keep obligation {number}."
                proposals.append(self.proposal(
                    id=f"RULE-{number}", statement=wording,
                    scope={"level": "component", "components": [node], "paths": []},
                    source={"kind": "owner", "location": f"decision-{number}", "quote": wording}))
            self.approve_replan(self.plan_with(f"batch-{batch}.json", *proposals))
        before = self.canonical()
        compact = self.cli("inspect", "--rules", node)["applicability"]
        full = self.cli("inspect", "--rules", node, "--full")["applicability"]
        self.assertEqual((64, 1, 1), (len(compact["current"]), compact["omitted"], compact["blockers_omitted"]))
        self.assertIn("--full", compact["next_action"])
        self.assertEqual((65, 0), (len(full["current"]), full["omitted"]))
        self.assertEqual(before, self.canonical())
        packet = self.cli("take", "--node", node, "--actor", "worker")["packet"]
        self.assertEqual(1, packet["project_rules_omitted"])
        self.assertIn("--full", packet["project_rules_next_action"])
