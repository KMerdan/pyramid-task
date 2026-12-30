"""Independent V3 inventory acceptance through the CLI, with simulated host replies."""
import json
import os
import shutil
import unittest
from unittest.mock import patch

import test_model_routing as routing
from test_recovery_status import RecoveryCLI, TASK, fixture, snapshot


class InventoryQualification(RecoveryCLI, unittest.TestCase):
    def linked(self):
        main = self.box / "main"
        self.git("init", "-q", main)
        self.git("-C", main, "commit", "--allow-empty", "-qm", "initial")
        self.git("-C", main, "worktree", "add", "-q", "--detach", self.root)
        return main

    def warning(self, main):
        outputs = (self.local("lifecycle", root=main),
                   self.local("new-intent", "--preview", "--mode", "greenfield", "--plan", fixture.PLAN,
                              "--actor", "planner", "--reason", "independent", root=main))
        for response in outputs:
            hint, = response["warnings"]
            self.assertIn("1 paused task", hint)
            self.assertIn("Last known", hint)
            for secret in (str(self.root), "hidden draft", "private action", "PLAN-001", TASK):
                self.assertNotIn(secret, hint)
        return outputs[1]["new_intent_sha256"]

    def test_recheck_when_a_disappears_and_b_restarts_without_its_path(self):
        main = self.linked()
        self.paused()
        selector = self.run_cli("intents")["rows"][0]["selector"]
        before = self.warning(main)
        moved = self.box / "moved"
        self.git("-C", main, "worktree", "move", self.root, moved)
        original = snapshot(moved)
        self.assertEqual(before, self.warning(main))
        cached, = self.run_cli("intents", "show", selector, "--task", TASK)["rows"]
        self.assertEqual("last_known", cached["freshness"])
        task, = cached["tasks"]
        self.assertEqual("paused", task["execution"])
        self.assertEqual("unknown", task["recovery"]["handoff"]["status"])
        handoff = task["active_handoff_id"]
        self.assertFalse(self.root.exists())
        for place, destination, checkpoint in ((self.root, moved, "unavailable"), (moved, self.root, "available")):
            if place == moved:
                self.git("-C", main, "worktree", "move", place, destination)
            row, = self.run_cli("intents", "discover", "--root", main, "--linked")["rows"]
            self.assertEqual((selector, "moved", str(destination)), (row["selector"], row["location"], row["path"]))
            args = ("intents", "relink", selector, "--to", destination)
            digest = self.run_cli(*args, "--preview")["expected"]
            self.assertTrue(self.run_cli(*args, "--apply", "--expected", digest)["applied"])
            row, = self.run_cli("intents", "show", selector, "--task", TASK)["rows"]
            task, = row["tasks"]
            self.assertEqual(handoff, task["active_handoff_id"])
            self.assertEqual("verified", task["recovery"]["handoff"]["status"])
            self.assertEqual(checkpoint, task["recovery"]["checkpoint"]["status"])
            self.assertNotIn("hidden draft", json.dumps(row))
            self.assertFalse(place.exists())
            self.assertEqual(before, self.warning(main))
            # The worktree's Git registration may change its .git pointer.
            after = snapshot(destination)
            for path, value in original.items():
                if path.parts[0] == ".pyramid":
                    self.assertEqual(value, after[path])

    def test_denied_parent_and_partial_index_never_convert_uncertainty_to_loss(self):
        parent = self.box / "gate"
        parent.mkdir()
        self.root = parent / "project"
        self.paused()
        owner = self.run_cli("intents")["rows"][0]["tasks"][0]["paused_by"]
        old_tree = snapshot(parent)
        parent.chmod(0)
        try:
            if os.access(parent, os.R_OK):
                self.skipTest("Requires filesystem permission checks")
            result = self.run_cli("intents", "doctor")
            self.assertFalse(result["coverage"]["complete"])
            row, = result["rows"]
            self.assertEqual(("last_known", False, False), (row["freshness"], row["active"], row["possible_orphan"]))
            self.assertEqual(owner, row["tasks"][0]["paused_by"])
        finally:
            parent.chmod(0o700)
        self.assertEqual(old_tree, snapshot(parent))
        self.create(root=self.box / "second")
        shutil.rmtree(self.root)
        result = self.run_cli("intents", "--orphans", "--check-limit", "1")
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(0, result["total"])
        orphan, = self.run_cli("intents", "--orphans")["rows"]
        self.assertEqual("locate-source-or-backup", orphan["next_action"])
        self.assertFalse(self.root.exists())

    def test_scoped_host_prompts_and_synthetic_drafts_exclude_the_other_checkout(self):
        # Both host selection paths use the actual CLI packet and disclosure code.
        # Only provider calls are simulated. No account, service or editor is required.
        main = self.linked()
        self.paused()
        self.warning(main)
        private = [str(self.root), "hidden draft", "private action",
                   self.run_cli("intents")["rows"][0]["selector"],
                   self.local("lifecycle")["paused"][0]["handoff_id"]]
        for host in ("codex", "claude"):
            with self.subTest(host=host):
                adapter = routing.RoutingTests()
                adapter.root = main if host == "codex" else self.box / "second-host"
                if host == "claude":
                    self.git("-C", main, "worktree", "add", "-q", "--detach", adapter.root)
                adapter.files = self.box / ("answers-" + host)
                adapter.files.mkdir()
                adapter.count = 0
                adapter.policy_file = self.write("policy-" + host, {
                    "host": host, "roles": dict.fromkeys(routing.ROLES, "model"),
                    **({"resolved": dict.fromkeys(routing.ROLES, "model-1")} if host == "claude" else {})})
                adapter.input = adapter.files / "goal"
                adapter.input.write_text("Use one synthetic example.")
                plan = dict(fixture.load(fixture.PLAN), plan_id="PLAN-PUBLIC")
                out, _ = adapter.worker(plan, "plan", host=host)
                adapter.cli("create", "--plan", out, "--actor", "planner", "--mode", "greenfield")
                adapter.cli("take", "--node", TASK, "--actor", "other")
                common = ("--host", host, "--operation", "work", "--node", TASK)
                with patch.object(routing.models, "run_worker", side_effect=AssertionError("unexpected call")):
                    views = [adapter.cli("models", "context", *common),
                             adapter.cli("models", "preflight", *common, "--input", adapter.input,
                                         "--context-profile", "minimal", "--recipient", "synthetic.local",
                                         "--data-class", "synthetic", "--show-prompt")]
                self.assertEqual("PLAN-PUBLIC", views[0]["plan_id"])
                self.assertEqual(0, views[1]["disclosure"]["prompt_local_paths"])
                self.assertNotIn(TASK, views[1]["draft_prompt"])
                for secret in private:
                    self.assertNotIn(secret, json.dumps(views))
                self.assertNotIn("Last known in other checkouts", json.dumps(views))

    def test_interleaved_legacy_and_current_writers_reconcile_without_changing_history(self):
        writer = fixture.InventoryCLI()
        writer.setUp()
        self.addCleanup(writer.doCleanups)
        old = writer.release_cli("v5.3.0")
        writer.create(script=old)
        seen, = self.run_cli("intents", "discover", "--root", writer.root, "--apply")["rows"]
        writer.take()
        args = ("intents", "dismiss", seen["selector"])
        digest = self.run_cli(*args)["expected"]
        last_known = writer.record_file().read_bytes()
        writer.pause(script=old)
        self.assertEqual(last_known, writer.record_file().read_bytes())
        before = snapshot(writer.root)
        self.run_cli(*args, "--apply", "--expected", digest, code=2)
        current, = self.run_cli("intents", "show", seen["selector"], "--task", TASK)["rows"]
        self.assertEqual(("verified", "paused"), (current["freshness"], current["tasks"][0]["execution"]))
        self.assertEqual(before, snapshot(writer.root))
        self.assertEqual(1, self.run_cli("intents", "discover", "--root", writer.root, "--apply")["published"])
        writer.assert_matches()
        writer.cli("resume", "--node", TASK, "--actor", "worker")
        writer.cli("update", "--node", TASK, "--actor", "worker", "--status", "release")
        writer.assert_matches()

    def test_linked_discovery_respects_the_selected_component(self):
        main = self.linked()
        for base in (main, self.root):
            for component in ("public", "private"):
                self.create(root=base / component)
        before = snapshot(self.box)
        scan = self.run_cli("intents", "discover", "--root", main / "public", "--linked")
        self.assertTrue(scan["coverage"]["complete"], scan["coverage"])
        self.assertEqual({str(base / "public") for base in (main, self.root)}, {r["path"] for r in scan["rows"]})
        self.assertNotIn(str(main / "private"), json.dumps(scan))
        self.assertNotIn(str(self.root / "private"), json.dumps(scan))
        # Check what the CLI opens as well as what it renders.
        import pyramid_intent_sources as sources
        args = ["intents", "discover", "--root", str(main / "public"), "--linked"]
        with patch.object(sources, "current", wraps=sources.current) as reads:
            _, status = fixture.pyramid.run(fixture.pyramid.build_parser().parse_args(args))
        self.assertEqual(0, status)
        self.assertEqual({main / "public", self.root / "public"},
                         {call.args[0] for call in reads.call_args_list})
        self.assertEqual(before, snapshot(self.box))

    def test_previous_writer_switch_requires_scoped_reconciliation_guidance(self):
        writer = fixture.InventoryCLI()
        writer.setUp()
        self.addCleanup(writer.doCleanups)
        old = writer.release_cli("v5.3.0")
        writer.create()
        writer.cli("archive", "--actor", "owner", "--reason", "discontinue", script=old)
        plan = writer.write("new-plan.json", dict(fixture.load(fixture.PLAN), plan_id="PLAN-NEW"))
        writer.cli("reset", "--actor", "owner", "--reason", "new", "--plan", plan, script=old)
        before = snapshot(writer.root)
        view = self.run_cli("intents", "--all")
        self.assertEqual({"PLAN-NEW", "PLAN-001"}, {r["plan_id"] for r in view["rows"]})
        self.assertEqual(1, sum(r["active"] for r in view["rows"]))
        for row in view["rows"]:
            message = self.run_cli("intents", "show", row["selector"], code=2)["error"]
            self.assertIn("discover", message)
            self.assertIn("--apply", message)
            selected, = self.run_cli("intents", "show", row["selector"], "--root", writer.root)["rows"]
            self.assertEqual(row["plan_id"], selected["plan_id"])
        repaired = self.run_cli("intents", "discover", "--root", writer.root, "--apply")
        self.assertEqual(1, repaired["published"])
        for row in view["rows"]:
            current, = self.run_cli("intents", "show", row["selector"])["rows"]
            self.assertEqual(row["plan_id"], current["plan_id"])
        self.assertEqual(before, snapshot(writer.root))

    def test_live_discovery_counts_cycles_and_incomplete_archive_once(self):
        writer = fixture.InventoryCLI()
        writer.setUp()
        self.addCleanup(writer.doCleanups)
        writer.create()
        writer.finish()
        writer.cli("reopen", "--actor", "owner", "--node", "GATE-290", "--reason", "new verification")
        writer.cli("take", "--actor", "worker", "--node", "GATE-290")
        result = {"schema": "agent-result-v1", "task": "GATE-290", "outcome": "implemented",
                  "changed_files": [], "checks": [{"command": "fixture", "result": "passed"}],
                  "acceptance_evidence": [{"criterion": "AC-290-01", "result": "passed", "reference": "fixture"}],
                  "discovered_risks": [], "suggested_graph_changes": []}
        writer.cli("update", "--actor", "worker", "--node", "GATE-290", "--status", "implemented",
                   "--result", writer.write("cycle-2.json", result))
        for node in ("GATE-290", "OUTCOME-010", "INTENT-001"):
            audit = {"schema": "audit-result-v1", "target": node, "result": "pass",
                     "checks": [{"id": "SECOND", "result": "passed", "evidence": ["second"]}],
                     "affected_claims": [node], "recommended_action": "advance"}
            writer.cli("audit", "--actor", "auditor", "--node", node, "--result", "pass",
                       "--evidence", writer.write("audit-2.json", audit))
        ready, = self.run_cli("intents")["rows"]
        self.assertTrue(ready["active"])
        self.assertTrue(ready["closure_ready"])
        self.assertEqual("review-close", ready["next_action"])
        writer.cli("close", "--actor", "owner")
        archived = writer.box / "stopped"
        writer.create(root=archived)
        writer.cli("archive", "--actor", "owner", "--reason", "incomplete", root=archived)
        before = snapshot(writer.box)
        identities = []
        for _ in range(2):
            view = self.run_cli("intents", "discover", "--root", writer.root, "--root", archived)
            self.assertTrue(view["coverage"]["complete"])
            self.assertEqual(2, view["total"])
            self.assertEqual(0, sum(row["active"] for row in view["rows"]))
            self.assertEqual({"completed": 2, "archived": 1},
                             {r["lifecycle"]: r["closure_cycles"] for r in view["rows"]})
            identities.append([r["selector"] for r in view["rows"]])
        self.assertEqual(identities[0], identities[1])
        self.assertEqual(before, snapshot(writer.box))

    def test_an_expired_claim_is_still_owned(self):
        from dataclasses import replace
        from datetime import datetime
        from pyramid_task_commands import default_ports, take_task

        class OldClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2001, 1, 1, tzinfo=tz)

        self.create()
        take_task(self.root, "worker", nid=TASK, ports=replace(default_ports(), date_type=OldClock))
        before = snapshot(self.root)
        row, = self.run_cli("intents", "doctor")["rows"]
        self.assertFalse(row["possible_orphan"])
        self.assertEqual("inspect-lease", row["next_action"])
        task = next(t for t in row["tasks"] if t["id"] == TASK)
        self.assertEqual("worker", task["owner"])
        self.assertTrue(task["lease_expires_at"].startswith("2001"))
        self.assertEqual(before, snapshot(self.root))

    def test_unavailable_index_cannot_retire_a_mandatory_project_rule(self):
        import test_principle_authority as rules
        case = rules.PrincipleAuthorityTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        broken = case.box / "not-an-inventory"
        broken.write_bytes(b"unavailable")
        case.env["PYRAMID_INVENTORY_DIR"] = str(broken)
        case.create_legacy()
        case.document()
        case.approve_replan(case.plan_with("initial.json", case.proposal()))
        rule = case.by_id(full=True)[rules.RUNNER_RULE]
        self.assertEqual("mandatory", rule["authority"])
        proposal = case.proposal()
        request = case.plan_with("retire.json", {
            "id": rules.RUNNER_RULE, "action": "retire", "base_revision": 1,
            "source": proposal["source"], "decision": proposal["decision"], "reason": "withdraw the rule"})
        case.refuse_replan(request, "needs the owner's approval", apply=True)
        self.assertEqual(rule, case.by_id(full=True)[rules.RUNNER_RULE])
        self.assertEqual(b"unavailable", broken.read_bytes())

    def test_cold_rebuild_preserves_the_only_live_source_alongside_its_backup(self):
        scan = self.box / "scan"
        live, backup, example = scan / "main", scan / "backup", scan / "examples" / "sample"
        self.create(root=live)
        shutil.copytree(live, backup)
        shutil.copytree(live, example)
        shutil.rmtree(self.index)
        before = snapshot(scan)
        for step in ("preview", "apply", "list", "repeat"):
            if step == "list":
                view = self.run_cli("intents", "--all")
            else:
                apply = ("--apply",) if step == "apply" else ()
                view = self.run_cli("intents", "discover", "--root", scan, *apply)
            with self.subTest(step=step):
                self.assertTrue(view["coverage"]["complete"])
                self.assertEqual(3, view["total"])
                rows = {r["path"]: r for r in view["rows"]}
                self.assertEqual("backup", rows[str(backup)]["role"])
                self.assertEqual("example", rows[str(example)]["role"])
                self.assertEqual([str(live)], [path for path, row in rows.items() if row["active"]])
                self.assertIn("matching-copy", rows[str(live)]["reasons"])
                self.assertEqual(before, snapshot(scan))
