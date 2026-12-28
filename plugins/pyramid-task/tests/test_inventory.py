"""Committed, reference-only private inventory, with real V3 CLI processes."""
from __future__ import annotations

from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError
from referencing import Registry, Resource


PLUGIN = Path(__file__).resolve().parents[1]
CLI = PLUGIN / "scripts/pyramid.py"
ASSETS = PLUGIN / "assets"
PLAN = ASSETS / "example-plan.json"
DRAFT = ASSETS / "example-handoff-draft.json"
TASK = "RESEARCH-101"
sys.path.insert(0, str(CLI.parent))
import pyramid
import pyramid_inventory as inventory
import pyramid_inventory_io as store
from pyramid_errors import PyramidError
from pyramid_identity_io import observe
from pyramid_project_queries import inspect_lifecycle, validate_project


def load(path):
    return json.loads(path.read_bytes())


IDENTITY = load(PLUGIN / "schemas/identity-observation.schema.json")
SCHEMA = Draft202012Validator(
    load(PLUGIN / "schemas/inventory-record.schema.json"),
    registry=Registry().with_resource(IDENTITY["$id"], Resource.from_contents(IDENTITY)),
    format_checker=Draft202012Validator.FORMAT_CHECKER)


class InventoryCLI(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.box = Path(temp.name).resolve()
        self.root = self.box / "project"
        self.meta = self.root / ".pyramid"
        self.index = self.box / "inventory"
        self.home = self.box / "home"
        self.home.mkdir()
        sandbox = patch.dict(os.environ, {
            "HOME": str(self.home), "XDG_STATE_HOME": str(self.home / "state"),
            "CODEX_HOME": str(self.home / ".codex"), "CLAUDE_CONFIG_DIR": str(self.home / ".claude"),
            "PYRAMID_INVENTORY_DIR": str(self.index),
            "PYRAMID_CHECKPOINT_DIR": str(self.home / "drafts"),
            "PYRAMID_USAGE": "off", "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
        })
        sandbox.start()
        self.addCleanup(sandbox.stop)

    def cli(self, *args, script=CLI, code=0, degraded=False, root=None):
        result = subprocess.run(
            [sys.executable, "-B", script, *args, "--project", root or self.root, "--json"],
            capture_output=True, text=True, cwd=self.box, timeout=30)
        self.assertEqual(code, result.returncode, result.stdout + result.stderr)
        if degraded:
            self.assertEqual(store.WARNING, result.stderr.strip())
        else:
            self.assertNotIn("inventory", result.stderr.lower())
        data = json.loads(result.stdout)
        if not code and not degraded and script == CLI and root is None:
            if data.get("event") or data.get("status") == "started":
                self.assert_matches()
        return data

    def write(self, name, value):
        path = self.box / name
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def assert_matches(self):
        validation = validate_project(self.root)
        self.assertTrue(validation["valid"], validation)
        current = inspect_lifecycle(self.root)
        record = inventory.check(load(self.record_file()))
        SCHEMA.validate(record)
        seen = record["observation"]
        self.assertEqual(observe(self.root)[0]["guard"], seen["guard"])
        self.assertEqual(current["graph_version"], seen["revision"]["graph_version"])
        self.assertEqual(current["lifecycle"]["status"], seen["revision"]["lifecycle"])
        self.assertEqual(current["plan_id"], seen["identities"]["intent"]["plan_id"])
        self.assertEqual(str(self.root), seen["path"])
        plan, state = load(self.meta / "plan.json"), load(self.meta / "state.json")
        self.assertEqual(plan["title"], record["title"])
        self.assertEqual(state["updated_at"], record["last_activity"])
        self.assertEqual(record["validated_at"], seen["observed_at"])
        for name in ("archive_id", "restored_from"):
            self.assertEqual(current["lifecycle"][name], record[name])
        head = self.meta / "history/head.json"
        refs = load(head)["entries"] if head.exists() else []
        self.assertEqual([dict(record_id=r["record_id"], record_type=r["record_type"],
                               plan_id=r["plan_id"], sha256=r["sha256"]) for r in refs], record["history"])
        tasks = {n["id"]: state["nodes"][n["id"]] for n in plan["nodes"]
                 if n["selection"] == "primary" and n["kind"] in {
                     "research", "contract", "implementation", "integration", "risk-control", "audit"}
                 and state["nodes"][n["id"]]["verification"] != "passed"}
        self.assertEqual(sorted(tasks), [t["id"] for t in record["unfinished"]])
        for row in record["unfinished"]:
            item = tasks[row["id"]]
            for key in ("execution", "verification", "owner", "paused_by", "active_handoff_id",
                        "pause_mode", "lease_expires_at"):
                self.assertEqual(item.get(key), row[key])
            last = item.get("last_handoff") or {}
            self.assertEqual(last.get("id"), row["last_handoff_id"])
            self.assertEqual(last.get("paused_by"), row["last_paused_by"])
        return record

    def assert_record_excludes_text(self, record, *markers):
        observation = dict(record["observation"])
        self.assertEqual(str(self.root), observation.pop("path"))
        payload = json.dumps(dict(record, observation=observation))
        for marker in markers:
            self.assertNotIn(marker, payload)

    def create(self, **kwargs):
        return self.cli("create", "--mode", "greenfield", "--plan", PLAN, "--actor", "planner", **kwargs)

    def take(self, **kwargs):
        return self.cli("take", "--node", TASK, "--actor", "worker", **kwargs)

    def pause(self, mode="handoff", **kwargs):
        return self.cli("pause", "--node", TASK, "--actor", "worker", "--reason", "pause",
                        "--mode", mode, "--handoff", DRAFT, **kwargs)

    def record_file(self):
        files = list(self.index.glob("*.json"))
        self.assertEqual(1, len(files), "Expected one private inventory record")
        return files[0]

    def test_create_publishes_a_private_record(self):
        self.create()
        self.assertTrue(self.cli("validate")["valid"])
        self.assertEqual("pyramid-inventory-record-v1", load(self.record_file())["schema"])

    def test_default_storage_and_future_version_isolation(self):
        with patch.dict(os.environ):
            del os.environ["PYRAMID_INVENTORY_DIR"]
            self.index = self.home / "state/pyramid-task/inventory-v1"
            self.create()
            path = self.record_file()
            future = b'{"schema":"pyramid-inventory-record-v99"}'
            path.write_bytes(future)
            self.take(degraded=True)
            self.assertEqual(future, path.read_bytes())
            self.assertTrue(self.cli("validate")["valid"])
            del os.environ["XDG_STATE_HOME"]
            self.index = self.home / ".local/state/pyramid-task/inventory-v1"
            self.pause()
            self.assert_matches()

    def test_pause_survives_restart_as_last_known(self):
        self.create()
        self.take()
        self.pause()
        self.assertTrue(self.cli("validate")["valid"])
        current = self.cli("lifecycle")
        self.assertEqual([TASK], current["active_claims"])
        record = load(self.record_file())
        self.assertEqual("last_known", record["freshness"])
        paused = next(row for row in record["unfinished"] if row["id"] == TASK)
        self.assertEqual(current["paused"][0]["handoff_id"], paused["active_handoff_id"])
        self.assertEqual(("paused", None, "worker"),
                         (paused["execution"], paused["owner"], paused["paused_by"]))

    def test_hold_handoff_release_and_resource_consumers_are_distinct(self):
        self.create()
        for action, values in [
            ("register", dict(kind="docker.container", scope="task", task=TASK,
                              ownership="created-exclusive", reason="test", recovery="disposable")),
            ("hold", {"identity": "a" * 64}),
        ]:
            request = dict(operation_id=action, expected=self.cli("resources", "inspect")["expected"],
                           actor="host-one", resource_id="r1", values=values)
            self.cli("resources", action, "--request", self.write(action + ".json", request))
        self.take()
        self.pause("hold")
        saved = self.record_file().read_bytes()
        self.cli("resume", "--node", TASK, "--actor", "other", "--takeover", code=2)
        self.cli("archive", "--actor", "other", "--reason", "active hold", code=2)
        self.assertEqual(saved, self.record_file().read_bytes())
        self.cli("resume", "--node", TASK, "--actor", "worker")
        self.pause()
        self.cli("resume", "--node", TASK, "--actor", "successor")
        row = next(r for r in self.assert_matches()["unfinished"] if r["id"] == TASK)
        self.assertEqual(("successor", None, "worker"),
                         (row["owner"], row["paused_by"], row["last_paused_by"]))
        self.cli("update", "--node", TASK, "--actor", "successor", "--status", "release")
        resource = self.cli("resources", "inspect")["claims"]["resources"][0]
        self.assertEqual(["host-one"], resource["consumers"])
        self.assert_record_excludes_text(load(self.record_file()), "host-one")

    def test_planning_previews_rejections_and_read_only_queries(self):
        candidate = load(PLAN)
        candidate["nodes"][2]["title"] = "New title"
        path = self.write("candidate.json", candidate)
        common = ["--plan", path, "--actor", "planner", "--reason", "plan"]
        self.cli("new-intent", *common, "--preview")
        self.assertFalse(self.index.exists())
        self.cli("new-intent", *common, "--apply")
        before = self.record_file().read_bytes()
        self.cli("inspect", "--identity")
        self.cli("lifecycle")
        self.cli("validate")
        self.cli("history")
        self.cli("replan", "--plan", PLAN, "--actor", "planner", "--reason", "revise", "--preview")
        self.cli("take", "--node", TASK, "--actor", "worker", "--expected-version", "9", code=2)
        self.assertEqual(before, self.record_file().read_bytes())
        self.cli("replan", "--plan", PLAN, "--actor", "planner", "--reason", "revise", "--apply")
        self.assertEqual(2, self.assert_matches()["observation"]["revision"]["plan_revision"])

    def test_archive_nested_switches_and_restore_keep_newer_history(self):
        self.create()
        args = ["--actor", "planner", "--reason", "switch"]
        archive = self.cli("archive", *args)["archive_id"]
        before = self.assert_matches()
        self.assertEqual(archive, before["archive_id"])
        candidate = dict(load(PLAN), plan_id="PLAN-002")
        # Make the historical ready task distinguishable after the switch.
        second = self.write("second.json", json.loads(json.dumps(candidate).replace(TASK, "RESEARCH-777")))
        switch = ["new-intent", *args, "--plan", second]
        preview = self.cli(*switch, "--preview")
        self.cli(*switch, "--apply", "--approved-by", "owner", "--approval-reference", "fixture",
                 "--approved-new-intent-sha256", "0" * 64, code=2)
        self.assertEqual(before, load(self.record_file()))
        self.cli(*switch, "--apply", "--approved-by", "owner", "--approval-reference", "fixture",
                 "--approved-new-intent-sha256", preview["new_intent_sha256"])
        self.assertNotIn(TASK, json.dumps(self.cli("inspect", "--ready")))
        third = self.write("third.json", dict(load(PLAN), plan_id="PLAN-003"))
        self.cli("reset", *args, "--plan", third)
        history = self.assert_matches()["history"]
        self.cli("restore", *args, "--archive", archive)
        after = self.assert_matches()
        self.assertEqual(history, after["history"][:len(history)])
        self.assertEqual({"PLAN-001", "PLAN-002", "PLAN-003"}, {r["plan_id"] for r in after["history"]})
        self.assertEqual(before["observation"]["identities"]["intent"], after["observation"]["identities"]["intent"])
        self.assertNotIn("RESEARCH-777", json.dumps(self.cli("inspect", "--ready")))
        self.assertNotIn("RESEARCH-777", json.dumps(after["unfinished"]))

    def finish(self, *, script=CLI, brownfield=False, first_taken=False):
        for node in load(PLAN)["nodes"][2:] + list(reversed(load(PLAN)["nodes"][:2])):
            nid = node["id"]
            if node["kind"] not in ("intent", "outcome"):
                if not first_taken or nid != TASK:
                    self.cli("take", "--actor", "worker", "--node", nid, script=script)
                result = {
                    "schema": "agent-result-v1", "task": nid, "outcome": "implemented",
                    "changed_files": [] if brownfield else [f"work/{nid}.txt"],
                    "checks": [dict(command="private-check", result="passed")],
                    "acceptance_evidence": [dict(criterion=item["id"], result="passed",
                                                 reference="private-evidence")
                                            for item in node["acceptance_criteria"]],
                    "discovered_risks": [], "suggested_graph_changes": [],
                }
                if brownfield:
                    result["changed_assets"] = ["ASSET-EXECUTOR"]
                self.cli("update", "--actor", "worker", "--node", nid, "--status", "implemented",
                         "--result", self.write("result.json", result), script=script)
                if brownfield:
                    assurance = load(self.meta / "assurance.json")
                    assurance.update(status="ready", stale_reasons=[])
                    assurance["inspections"][0].update(
                        status="performed", result="pass", sufficiency="sufficient", performed_by="auditor",
                        performed_at=datetime.now(timezone.utc).isoformat())
                    self.cli("impact", "--assurance", self.write("impact.json", assurance),
                             "--actor", "auditor", "--apply")
            audit = {
                "schema": "audit-result-v1", "target": nid, "result": "pass",
                "checks": [dict(id="CHECK-1", result="passed", evidence=["private-proof"])],
                "affected_claims": [nid], "recommended_action": "advance",
            }
            if brownfield:
                audit["assurance"] = dict(impact_ids=["IMPACT-001"], inspection_ids=["INSPECTION-001"],
                                          finding_ids=[], scope_review="complete", limitations=[])
            self.cli("audit", "--actor", "auditor", "--node", nid, "--result", "pass",
                     "--evidence", self.write("audit.json", audit), script=script)
        current = self.cli("lifecycle")
        self.assertTrue(current["closure_ready"])
        self.assertEqual("active", current["lifecycle"]["status"])
        self.cli("close", "--actor", "owner", script=script)

    def test_greenfield_audit_close_and_reopen(self):
        self.create()
        self.finish()
        record = self.assert_matches()
        self.assertEqual([], record["unfinished"])
        self.assert_record_excludes_text(record, "private-")
        self.cli("reopen", "--actor", "owner", "--node", "TASK-201", "--reason", "regression")
        self.assertIn("TASK-201", [r["id"] for r in self.assert_matches()["unfinished"]])

    def test_brownfield_audit_and_close(self):
        self.cli("create", "--actor", "planner", "--mode", "brownfield", "--plan", PLAN,
                 "--baseline", ASSETS / "example-baseline.json", "--assurance", ASSETS / "example-assurance.json")
        self.finish(brownfield=True)
        record = self.assert_matches()
        self.assertEqual("completed", record["observation"]["revision"]["lifecycle"])
        self.assert_record_excludes_text(record, "private-")

    def release_cli(self, tag):
        if not shutil.which("git"):
            self.skipTest("requires local release tags")
        archive = subprocess.run(["git", "-C", PLUGIN.parents[1], "archive", tag, "plugins/pyramid-task"],
                                 capture_output=True, timeout=30)
        if archive.returncode:
            self.skipTest(f"missing {tag} in this checkout")
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(self.box / tag, filter="data")
        return self.box / tag / "plugins/pyramid-task/scripts/pyramid.py"

    def test_v3_created_project_accepts_current_cli(self):
        old = self.release_cli("v3.0.0")
        self.create(script=old)
        self.assertFalse(self.index.exists())
        store.refresh(self.root)
        self.assertIsNone(self.assert_matches()["observation"]["revision"]["ledger"])
        self.take()
        self.assertTrue(self.cli("validate")["valid"])

    def test_v3_reverse_write_invalidates_the_head_and_prevents_publication(self):
        old = self.release_cli("v3.0.0")
        self.create(script=old)
        self.take()
        before = self.record_file().read_bytes()
        self.cli("update", "--actor", "worker", "--node", TASK, "--status", "release", script=old)
        # v3.0.0 predates the context-bound head. Its write after a new CLI
        # commit breaks validation, so it cannot supersede the last good read.
        self.assertFalse(validate_project(self.root)["valid"])
        with self.assertRaises(PyramidError):
            store.refresh(self.root)
        self.assertEqual(before, self.record_file().read_bytes())
        record = load(self.record_file())
        self.assertEqual(("last_known", "reference_only"), (record["freshness"], record["authority"]))
        missing = self.box / "no-index"
        with patch.dict(os.environ, PYRAMID_INVENTORY_DIR=str(missing)):
            with self.assertRaises(PyramidError):
                store.refresh(self.root)
        self.assertFalse(missing.exists())

    def test_compatible_legacy_write_reconciles_from_source(self):
        old = self.release_cli("v5.3.0")
        self.create(script=old)
        self.take()
        before = self.record_file().read_bytes()
        self.cli("update", "--actor", "worker", "--node", TASK, "--status", "release", script=old)
        self.assertEqual(before, self.record_file().read_bytes())
        self.assertEqual("updated", store.refresh(self.root))
        self.assert_matches()
        self.assertEqual(3, self.cli("validate")["project_format_version"])
        self.take()

    def test_missed_close_then_external_removal_is_only_last_known(self):
        old = self.release_cli("v5.3.0")
        self.create()
        self.take()
        self.pause()
        path = self.record_file()
        saved = path.read_bytes()
        self.cli("resume", "--node", TASK, "--actor", "worker", script=old)
        self.finish(script=old, first_taken=True)
        self.assertEqual("completed", self.cli("lifecycle")["lifecycle"]["status"])
        self.cli("resume", "--node", TASK, "--actor", "other", "--takeover", code=2)
        self.assertEqual("completed", self.cli("lifecycle")["lifecycle"]["status"])
        self.assertTrue(self.cli("validate")["valid"])
        shutil.rmtree(self.root)
        with self.assertRaises(OSError):
            store.refresh(self.root)
        self.assertFalse(self.root.exists())
        self.assertEqual(saved, path.read_bytes())
        record = inventory.check(load(path))
        self.assertEqual(("last_known", "reference_only"), (record["freshness"], record["authority"]))
        self.assertEqual("paused", next(t["execution"] for t in record["unfinished"] if t["id"] == TASK))

    def test_missing_corrupt_and_inaccessible_storage(self):
        self.create()
        path = self.record_file()
        self.assertEqual(0o700, stat.S_IMODE(self.index.stat().st_mode))
        self.assertEqual(0o600, stat.S_IMODE(path.stat().st_mode))
        path.write_bytes(b"{")
        self.take(degraded=True)
        self.assert_matches()
        damaged = load(path)
        damaged["unfinished"].clear()
        path.write_text(json.dumps(damaged), encoding="utf-8")
        with self.assertRaises(PyramidError):
            inventory.check(load(path))
        self.pause(degraded=True)
        self.assert_matches()
        saved = path.read_bytes()
        self.index.chmod(0o500)
        try:
            self.cli("resume", "--node", TASK, "--actor", "worker", degraded=True)
            self.assertEqual(saved, path.read_bytes())
            self.assertTrue(self.cli("validate")["valid"])
            self.assertEqual("working", load(self.meta / "state.json")["nodes"][TASK]["execution"])
        finally:
            self.index.chmod(0o700)
        store.refresh(self.root)
        self.assert_matches()
        shutil.rmtree(self.index)
        self.cli("update", "--node", TASK, "--actor", "worker", "--status", "release")
        self.assert_matches()

    def test_unavailable_index_does_not_change_the_command_or_read_other_shards(self):
        blocked = self.box / "unavailable"
        blocked.write_bytes(b"unchanged")
        with patch.dict(os.environ, PYRAMID_INVENTORY_DIR=str(blocked)):
            created = self.create(degraded=True)
            self.assertEqual("created", created["status"])
            values = [created]
            while values:
                value = values.pop()
                if isinstance(value, dict):
                    self.assertNotIn("inventory", value)
                    values.extend(value.values())
                elif isinstance(value, list):
                    values.extend(value)
                elif isinstance(value, str):
                    self.assertNotIn(str(blocked), value)
            self.assertFalse(self.index.exists())
            self.assertEqual(b"unchanged", blocked.read_bytes())
        self.take()
        other = self.box / "other"
        path = self.record_file()
        self.create(root=other)
        other_path, = set(self.index.glob("*.json")) - {path}
        other_bytes = other_path.read_bytes()
        with patch.object(store, "read_local", wraps=store.read_local) as reader:
            store.refresh(self.root)
        reader.assert_called_once_with(path)
        self.assertEqual(other_bytes, other_path.read_bytes())
        self.assertNotIn(str(other), json.dumps(self.cli("inspect", "--continuation", TASK)))

    def test_delayed_older_refresh_and_concurrent_writers(self):
        self.create()
        taken = self.take()
        self.pause()
        path = self.record_file()
        saved = path.read_bytes()
        self.assertEqual("current", store.refresh(self.root, event_id=taken["event"]["id"]))
        self.assertEqual(saved, path.read_bytes())
        self.cli("resume", "--node", TASK, "--actor", "worker")
        commands = [
            [sys.executable, "-B", CLI, "update", "--project", self.root, "--node", TASK, "--actor", "worker",
             "--status", "at-risk", "--reason", reason, "--json"] for reason in ("first", "second")]
        with subprocess.Popen(commands[0], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as a, \
             subprocess.Popen(commands[1], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as b:
            replies = []
            for writer in (a, b):
                stdout, stderr = writer.communicate(timeout=30)
                self.assertEqual(0, writer.returncode, (stdout, stderr))
                replies.append(json.loads(stdout)["event"])
        newest = max(replies, key=lambda row: row["graph_version"])
        self.assertEqual(newest["id"], self.assert_matches()["observation"]["revision"]["event"]["id"])

    def test_interrupted_replace_keeps_last_good_shard(self):
        self.create()
        path = self.record_file()
        previous = path.read_bytes()
        # Stop the subprocess at the real rename boundary, after fsync of the new file.
        code = """
import os, sys
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
import pyramid
replace = os.replace
def interrupt(src, dst):
    if Path(dst).parent == Path(os.environ['PYRAMID_INVENTORY_DIR']):
        os._exit(91)
    replace(src, dst)
os.replace = interrupt
sys.exit(pyramid.main())
"""
        child = subprocess.run([sys.executable, "-B", "-c", code, CLI.parent, "take", "--project", self.root,
                                "--node", TASK, "--actor", "worker"], cwd=self.box, capture_output=True, timeout=30)
        self.assertEqual(91, child.returncode, child.stderr)
        self.assertEqual(previous, path.read_bytes())
        self.assertTrue(self.cli("validate")["valid"])
        self.assertEqual([TASK], self.cli("lifecycle")["active_claims"])
        store.refresh(self.root)
        self.assert_matches()
        self.assertNotEqual(previous, path.read_bytes())

    def test_redirects_public_directories_and_project_destinations_are_refused(self):
        self.create()
        path = self.record_file()
        old = path.read_bytes()
        unsafe = self.box / "public"
        unsafe.mkdir()
        unsafe.chmod(0o755)
        alias = self.box / "alias"
        alias.symlink_to(self.index, target_is_directory=True)
        for folder in (alias, unsafe, self.root / "index", Path("relative")):
            with patch.dict(os.environ, PYRAMID_INVENTORY_DIR=str(folder)):
                with self.assertRaises(PyramidError):
                    store.refresh(self.root)
        self.assertFalse((self.root / "index").exists())
        self.assertEqual([], list(unsafe.iterdir()))
        self.assertEqual(old, path.read_bytes())
        target = self.box / "unrelated"
        path.rename(target)
        path.symlink_to(target)
        self.take(degraded=True)
        self.assertEqual(old, target.read_bytes())

    def test_checkpoint_text_and_control_data_are_not_stored(self):
        self.create()
        self.take()
        path = self.record_file()
        saved = path.read_bytes()
        guard = self.cli("inspect", "--continuation", TASK)["nodes"][0]["guard"]
        delta = self.write("draft.json", {"summary": "private-draft-text",
                                         "recommended_first_action": "private-draft-action"})
        self.cli("checkpoint", "--node", TASK, "--actor", "worker", "--expected-guard", guard, "--delta", delta)
        self.assertEqual(saved, path.read_bytes())
        self.pause()
        record = self.assert_matches()
        self.assert_record_excludes_text(record, "private-draft", "npm test", "operation-plan",
                                         "recommended_first_action", "checks")
        for key in ("instructions", "evidence", "checkpoint", "ready", "command"):
            with self.assertRaises(ValidationError):
                SCHEMA.validate(dict(record, **{key: "private"}))
        self.assertEqual("[redacted]", inventory.label("token=private"))
        self.assertEqual("[redacted]", inventory.label("$(private)"))

    def test_one_publication_per_outer_commit_only(self):
        self.create()
        args = ["--project", str(self.root), "--actor", "owner", "--reason", "next"]
        second = self.write("second.json", dict(load(PLAN), plan_id="PLAN-002"))
        parser = pyramid.build_parser()
        with patch.object(store, "durable", wraps=store.durable) as writes:
            reset, _ = pyramid.run(parser.parse_args(["reset", *args, "--plan", str(second)]))
            self.assertEqual(1, writes.call_count)
            pyramid.run(parser.parse_args(["restore", *args, "--archive", reset["previous_archive"]]))
            self.assertEqual(2, writes.call_count)
            pyramid.run(parser.parse_args(["archive", *args]))
            self.assertEqual(3, writes.call_count)
            pyramid.run(parser.parse_args(["archive", *args]))
            self.assertEqual(3, writes.call_count)
            third = self.write("third.json", dict(load(PLAN), plan_id="PLAN-003"))
            switch = ["new-intent", *args, "--plan", str(third)]
            preview, _ = pyramid.run(parser.parse_args([*switch, "--preview"]))
            self.assertEqual(3, writes.call_count)
            pyramid.run(parser.parse_args([*switch, "--apply", "--approved-by", "owner",
                                           "--approval-reference", "fixture", "--approved-new-intent-sha256",
                                           preview["new_intent_sha256"]]))
            self.assertEqual(4, writes.call_count)
        self.assert_matches()

    @unittest.skipUnless(shutil.which("git"), "requires git worktrees")
    def test_linked_move_keeps_the_shard_reused_path_stays_separate(self):
        def git(*args):
            subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                            "-c", "commit.gpgsign=false", *args], cwd=self.box, check=True,
                           capture_output=True, timeout=30)

        git("init", "-q", "main")
        git("-C", "main", "commit", "-q", "--allow-empty", "-m", "fixture")
        git("-C", "main", "worktree", "add", "-q", "--detach", self.root)
        self.create()
        self.take()
        self.pause()
        path = self.record_file()
        old = self.root
        self.root = self.box / "moved"
        self.meta = self.root / ".pyramid"
        git("-C", "main", "worktree", "move", old, self.root)
        store.refresh(self.root)
        self.assertEqual(path, self.record_file())
        self.assertEqual("linked", self.assert_matches()["observation"]["identities"]["checkout"]["kind"])
        saved = path.read_bytes()
        (self.root / "changed.txt").write_text("drift", encoding="utf-8")
        resume = self.cli("resume", "--node", TASK, "--actor", "other")
        self.assertEqual("stale-handoff", resume["status"])
        self.assertEqual(saved, path.read_bytes())
        self.create(root=old)
        self.assertEqual(2, len(list(self.index.glob("*.json"))))
        self.assertEqual(saved, path.read_bytes())
        self.assertNotIn(str(self.root), json.dumps(self.cli("inspect", "--summary", root=old)))

    def test_copy_does_not_inherit_a_binding_or_publish_uncommitted_changes(self):
        self.create()
        self.take()
        original = self.record_file()
        saved = original.read_bytes()
        copy = self.box / "copy"
        shutil.copytree(self.root, copy)
        self.cli("update", "--actor", "worker", "--node", TASK, "--status", "release", root=copy)
        other, = set(self.index.glob("*.json")) - {original}
        self.assertNotEqual(load(original)["observation"]["identities"]["project"]["id"],
                            load(other)["observation"]["identities"]["project"]["id"])
        self.assertEqual(saved, original.read_bytes())
        with patch.object(store.source, "references", side_effect=AssertionError("unexpected archive scan")):
            store.refresh(self.root)
        saved = original.read_bytes()
        with patch.object(store.source, "stamp", side_effect=[1, 2, 2, 3]):
            with self.assertRaisesRegex(PyramidError, "Source changed"):
                store.refresh(self.root)
        self.assertEqual(saved, original.read_bytes())

    def test_failure_after_commit_does_not_escape_or_replay(self):
        self.create()
        before = self.record_file().read_bytes()
        parsed = pyramid.build_parser().parse_args(
            ["take", "--project", str(self.root), "--actor", "worker", "--node", TASK])
        with patch.object(store, "durable", side_effect=OSError("private storage path")), \
             patch.object(store.sys, "stderr", new_callable=io.StringIO) as diagnostics:
            data, code = pyramid.run(parsed)
        self.assertEqual((0, 2), (code, data["event"]["graph_version"]))
        self.assertEqual(store.WARNING, diagnostics.getvalue().strip())
        self.assertEqual(before, self.record_file().read_bytes())
        self.assertEqual(2, self.cli("validate")["graph_version"])
        store.refresh(self.root)
        self.assert_matches()
