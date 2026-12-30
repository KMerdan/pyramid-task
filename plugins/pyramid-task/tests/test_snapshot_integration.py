"""Observer compatibility with project identity, private recovery and V3 writers."""
from __future__ import annotations

import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

import test_inventory_reselection as models
import test_rule_exceptions as rules
import test_snapshot as fixture
from test_snapshot_boundaries import Helpers
from pyramid_files import load_json, project_paths
from pyramid_state import canonical_sha256
from pyramid_storage import load_project


class SnapshotIntegration(Helpers, unittest.TestCase):
    def test_pending_publication_neither_upgrades_nor_creates_a_lock(self):
        self.create()
        paths = project_paths(self.root)
        for marker in (paths["meta"] / "rule-publication.pending.json", paths["reselection"]):
            marker.parent.mkdir(exist_ok=True)
            marker.write_text("{}")
            for locked in (True, False):
                with self.subTest(marker=marker.name, existing_lock=locked):
                    if not locked:
                        paths["lock"].unlink()
                    before = fixture.inventory(self.home)
                    try:
                        run = subprocess.run(self.command("inspect", "--snapshot"), env=self.env,
                                             capture_output=True, text=True, timeout=4)
                    except subprocess.TimeoutExpired:
                        self.fail("snapshot blocked while a publication was pending")
                    self.assertEqual(before, fixture.inventory(self.home))
                    self.assertEqual(2, run.returncode, run.stderr)
                    self.assertEqual("retry", self.checked(json.loads(run.stdout))["state"])
            marker.unlink()
            paths["lock"].touch(exist_ok=True)

    def test_a_marker_appearing_before_the_second_sample_cannot_trigger_recovery(self):
        self.create()
        worker = self.reading()
        marker = self.root / ".pyramid/rule-publication.pending.json"
        marker.write_text("{}")
        before = fixture.inventory(self.home)
        try:
            output, errors = worker.communicate("\n", timeout=4)
        except subprocess.TimeoutExpired:
            self.fail("second sample tried to recover a pending publication")
        self.assertEqual(before, fixture.inventory(self.home))
        self.assertEqual(2, worker.returncode, errors)
        self.assertEqual("retry", self.checked(json.loads(output))["state"])

    def test_a_legacy_cursor_cannot_select_an_unidentified_copy(self):
        self.create()
        paths, plan, state = load_project(self.root)
        binding = [str(self.root), load_json(paths["project"])["created_at"], plan["plan_id"],
                   plan["revision"], state["lifecycle"].get("restored_from")]
        digest = load_json(paths["head"])["event"]["sha256"]
        legacy = "v1." + canonical_sha256([binding, digest])
        self.take()
        self.assertEqual("stale", self.snapshot("--after", legacy, code=2)["state"])

    def test_reusing_the_same_location_does_not_transfer_a_cursor(self):
        self.create()
        for name in ("meta", "root", "lock"):
            with self.subTest(replaced=name):
                cursor = self.snapshot()["cursor"]
                path = project_paths(self.root)[name]
                saved = path.rename(self.home / ("old-" + name))
                (shutil.copytree if saved.is_dir() else shutil.copy2)(saved, path)
                self.take()
                self.release()
                result = self.snapshot("--after", cursor, code=2)
                self.assertEqual(("stale", "cursor"), (result["state"], result["reason"]))
                self.assertNotIn("events", result)
                self.assertNotEqual(cursor, self.snapshot()["cursor"])

    def test_redirected_canonical_sources_are_refused_before_loading(self):
        self.create()
        paths = project_paths(self.root)
        for path in (paths["events"], next(paths["events"].glob("*.json")),
                     paths["meta"] / "model-runs"):
            with self.subTest(path=path.name):
                if not path.exists():
                    path.mkdir()
                saved = path.rename(self.home / path.name)
                path.symlink_to(saved)
                try:
                    result = self.snapshot(code=2)
                    self.assertEqual(("unsupported", "contract"), (result["state"], result["reason"]))
                    self.assertNotIn("context", result)
                    with patch.object(fixture.reader, "load_project") as loader:
                        self.assertEqual(2, fixture.reader.inspect_snapshot(self.root)[1])
                        loader.assert_not_called()
                finally:
                    path.unlink()
                    saved.rename(path)

    def test_damaged_private_heads_and_objects_leave_formal_handoffs_visible(self):
        self.create()
        self.take()
        guard = self.cli("inspect", "--continuation", fixture.NODE)["nodes"][0]["guard"]
        delta = self.write("delta.json", dict(summary=fixture.MARKER, recommended_first_action=fixture.MARKER))
        saved = self.cli("checkpoint", "--node", fixture.NODE, "--actor", fixture.MARKER,
                         "--expected-guard", guard, "--delta", delta)["checkpoint_id"]
        self.cli("pause", "--actor", fixture.MARKER, "--node", fixture.NODE, "--reason", fixture.MARKER,
                 "--handoff", fixture.PLUGIN / "assets/example-handoff-draft.json")
        original = self.snapshot()
        self.assertEqual(saved, original["continuation"]["nodes"][0]["checkpoint_id"])
        record, = (self.home / "private").glob("*/*/" + saved)
        head, = record.parent.glob("*.head")
        for path in (record, record.parent / load_json(record)["notes"], head):
            with self.subTest(part=path == head, record=path == record):
                data = path.read_bytes()
                try:
                    if path == head:
                        path.write_text("broken")
                    else:
                        path.unlink()
                    actual = self.cli("inspect", "--continuation", fixture.NODE)["nodes"][0]
                    self.assertIsNone(actual["checkpoint_id"])
                    snap = self.snapshot("--after", original["cursor"])
                    row, = snap["continuation"]["nodes"]
                    self.assertTrue(row["has_handoff"])
                    self.assertIsNone(row["checkpoint_id"])
                    self.assertEqual("partial", snap["state"])
                    self.assertIsNone(snap["omitted"]["continuation"])
                    self.assertEqual(original["cursor"], snap["cursor"])
                    self.assertNotEqual(original["revisions"]["continuation"], snap["revisions"]["continuation"])
                finally:
                    path.write_bytes(data)
        self.env["PYRAMID_CHECKPOINT_DIR"] = str(self.root / fixture.MARKER)
        partial = self.snapshot()
        self.assertEqual("partial", partial["state"])
        row, = partial["continuation"]["nodes"]
        self.assertTrue(row["has_handoff"])
        self.assertIsNone(row["checkpoint_id"])

    def test_only_visible_continuations_open_private_slots(self):
        self.create()
        self.take()
        paths, plan, state = load_project(self.root)
        working = state["nodes"][fixture.NODE]
        state["nodes"] = {f"WORK-{n}": working for n in range(120, 99, -1)}
        store = fixture.reader.store
        with patch.object(store, "latest", return_value=None) as heads, \
                patch.object(store, "availability", return_value=("absent", "no-local-head")) as checks:
            rows, unknown = fixture.reader.checkpoints(paths, plan, state)
        expected = sorted(state["nodes"])[:fixture.views.ROW_LIMIT]
        self.assertEqual((21, []), (len(rows), unknown))
        for reader in (heads, checks):
            self.assertEqual(expected, [call.args[-1] for call in reader.call_args_list])

    def test_rule_decisions_page_without_disclosing_approvals(self):
        case = rules.RuleExceptions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.home, self.root, self.env = case.box, case.project, case.env
        cursor = self.snapshot()["cursor"]
        grant = case.decision(preview=case.decision()["preview_sha256"])["event"]["after"]["id"]
        case.decision(revoke=grant, preview=case.decision(revoke=grant)["preview_sha256"])
        for kind, more in (("granted", True), ("revoked", False)):
            page = self.snapshot("--after", cursor, "--event-limit", 1)
            event, = page["events"]
            self.assertEqual(("rule.exception-" + kind, rules.NODE, more),
                             (event["type"], event["node"], page["has_more"]))
            for secret in (grant, rules.OWNER, rules.RULE, "owner-review-14", "One isolated rehearsal"):
                self.assertNotIn(secret, json.dumps(page))
            cursor = page["cursor"]

    def test_a_model_change_is_an_event_without_the_model_policy(self):
        case = models.InventoryReselection()
        self.addCleanup(case.doCleanups)
        case.setUp()
        cursor = case.process("inspect", "--snapshot")["cursor"]
        preview = case.process(*case.args(reason=fixture.MARKER))
        case.process(*case.args(reason=fixture.MARKER, preview=preview))
        page = self.checked(case.process("inspect", "--snapshot", "--after", cursor))
        event, = page["events"]
        self.assertEqual("plan.models-reselected", event["type"])
        self.assertNotIn("model_policy", json.dumps(page))
