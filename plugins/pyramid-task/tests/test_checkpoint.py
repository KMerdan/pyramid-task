"""Check the real CLI with local example projects and mocked routing only."""
import json
import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

import test_disclosure as disclosure
import pyramid_checkpoint_io as store
from pyramid_errors import PyramidError
from pyramid_files import load_json, write_json
from pyramid_state import canonical_sha256
from pyramid_stage_context import budget_report, encode_context, pack_context


class CheckpointTests(unittest.TestCase):
    fixture = disclosure.DisclosureTests
    cli = fixture.cli
    worker = fixture.worker
    create = fixture.create
    context = fixture.context
    preflight = fixture.preflight
    decision = fixture.decision
    validate = fixture.validate
    stage = fixture.stage

    def setUp(self):
        self.fixture.setUp(self)
        self.private = self.files / "local"
        env = patch.dict(os.environ, PYRAMID_CHECKPOINT_DIR=str(self.private))
        env.start()
        self.addCleanup(env.stop)
        self.guard = self.view()["guard"]
        self.change = self.files / "draft.json"
        self.patch = {"summary": "WIP", "recommended_first_action": "check the fixture"}
        write_json(self.change, self.patch)
        self.file = self.files / "candidate"
        self.file.write_bytes(b"example binary\0")
        self.args = ["checkpoint", "--node", self.node, "--actor", "worker", "--expected-guard", self.guard]

    def view(self, *extra):
        response = self.cli("inspect", "--continuation", self.node, *extra)
        self.validate(response, "continuation")
        return response["nodes"][0]

    def save(self, *extra):
        result = self.cli(*self.args, "--delta", self.change, *extra)
        self.validate(result, "checkpoint-saved")
        return result["checkpoint_id"]

    def test_first_save_late_notes_and_draft_isolation(self):
        self.assertFalse(self.private.exists())
        self.worker({"continuation_notes": ["pending"]}, "review", self.node)
        old = self.context("work", self.node)
        state = self.paths["state"].read_bytes()
        head = self.paths["head"].read_bytes()
        before = self.cli("inspect", "--continuation")
        self.assertIsNone(before["nodes"][0]["checkpoint_id"])
        digest = self.save("--keep", self.file)
        folder, = self.private.glob("*/*")
        manifest = load_json(folder / digest)
        self.validate(manifest, "checkpoint")
        self.assertEqual(old, self.context("work", self.node))
        self.assertEqual(state, self.paths["state"].read_bytes())
        self.assertEqual(head, self.paths["head"].read_bytes())
        self.assertNotIn("draft", self.view()["saved"])
        self.worker({"continuation_notes": ["new objection"]}, "review", self.node)
        self.file.unlink()
        view = self.view("--full")
        self.assertEqual(self.guard, view["guard"])
        self.assertEqual("working", view["execution"])
        self.assertTrue(view["saved"]["notes_changed"])
        self.assertEqual(["pending"], view["saved"]["historical_notes"][0]["notes"])
        self.assertEqual(["new objection"], view["memory"]["worker_notes"][0]["notes"])
        self.assertEqual(b"example binary\0", Path(view["saved"]["files"][0]["copy"]).read_bytes())
        self.assertFalse(self.file.exists())
        self.validate(view["saved"]["draft"], "handoff-draft")

    def test_new_slot_is_observable_but_never_publishes_a_path_only_head(self):
        plan = load_json(self.paths["plan"])
        prefix = self.private / canonical_sha256(
            [str(self.root), plan["plan_id"], load_json(self.paths["project"])["created_at"]])
        original = self.save()
        first, = prefix.iterdir()
        self.assertEqual(first.name, load_json(first / original)["workspace"])
        self.assertFalse(store.head_path(prefix, self.node).exists())
        self.assertEqual(original, store.latest(first, self.node))
        self.root.rename(self.files / "original")
        shutil.copytree(self.files / "original", self.root)
        self.assertIsNone(self.view()["checkpoint_id"])
        with self.assertRaises(PyramidError):
            self.view("--checkpoint-id", original)
        second = self.save("--expected-guard", self.view()["guard"])
        current, = set(prefix.iterdir()) - {first}
        self.assertEqual(original, store.latest(first, self.node))
        self.assertEqual(second, store.latest(current, self.node))
        self.assertNotEqual(original, second)
        self.assertFalse(store.head_path(prefix, self.node).exists())

    def test_keep_existing_flat_native_slot_and_refuse_ambiguous_lineages(self):
        first = self.save()
        nested, = self.private.glob("*/*")
        direct = nested.rename(self.private / nested.name)
        nested.parent.rmdir()
        self.assertEqual(first, self.view()["checkpoint_id"])
        write_json(self.change, {"summary": "second"})
        second = self.save("--previous", first)
        self.assertEqual(second, store.latest(direct, self.node))
        self.assertEqual(first, load_json(direct / second)["previous"])
        self.assertFalse(nested.parent.exists())
        nested.parent.mkdir(mode=0o700)
        shutil.copytree(direct, nested)
        with self.assertRaisesRegex(PyramidError, "two checkpoint directories"):
            self.save("--previous", second)

    def test_private_parent_cannot_be_redirected_or_retained_across_slots(self):
        prefix = store.workspace(self.paths, load_json(self.paths["plan"]), legacy=True)
        self.private.mkdir(mode=0o700)
        outside = self.files / "outside"
        outside.mkdir(mode=0o700)
        prefix.symlink_to(outside)
        with self.assertRaises(PyramidError):
            self.save()
        self.assertEqual([], list(outside.iterdir()))
        prefix.unlink()
        other = self.private / "other"
        other.mkdir(mode=0o700)
        (other / "private").write_bytes(b"other workspace")
        with self.assertRaisesRegex(PyramidError, "recursively retain"):
            self.save("--keep", other / "private")
        if os.name == "posix":
            prefix.chmod(0o755)
            with self.assertRaisesRegex(PyramidError, "private to its owner"):
                self.save()

    def test_save_does_not_invalidate_inflight_review(self):
        _, receipt = self.worker({"continuation_notes": ["inspect this"]}, "review", self.node, changed=self.save)
        view = self.view("--full")
        self.assertEqual(receipt["output_sha256"], view["memory"]["worker_notes"][0]["output_sha256"])
        self.assertEqual([], view["saved"]["drift"])

    def test_source_drift_without_git_and_identical_saves(self):
        file = self.root / "new.py"
        file.write_text("before")
        digest = self.save("--keep", file)
        self.assertEqual(digest, self.save("--previous", digest))
        file.write_text("after")
        saved = self.view("--full")["saved"]
        self.assertTrue(saved["drift"])
        self.assertEqual("changed", saved["files"][0]["source_status"])
        self.assertEqual("before", Path(saved["files"][0]["copy"]).read_text())
        self.assertEqual("after", file.read_text())
        self.assertNotEqual(digest, self.save("--previous", digest, "--keep", file))
        self.assertEqual([], self.view()["saved"]["drift"])

    def test_equal_background_reuses_bytes_without_losing_origin_or_budget(self):
        value = [{"summary": "evidence " * 90}]
        sources = [("first", value), ("next", value), ("late", ["a", "x" * 8000])]
        result = pack_context({}, sources, 2400)
        first, second, late = result["background"]
        self.assertEqual(0, second["value_from"])
        self.assertEqual(first["sha256"], second["sha256"])
        self.assertEqual("next", second["source"])
        self.assertNotIn("value", second)
        self.assertEqual(value, first["value"])
        self.assertEqual(result, pack_context({}, sources, len(encode_context(result).encode())))
        minimum = budget_report(result, 2400)["minimum"]
        with self.assertRaisesRegex(PyramidError, "requires at least"):
            pack_context({}, sources, minimum - 1)
        for budget in range(minimum, minimum + 930, 3):
            packet = pack_context({}, sources, budget)
            self.assertLessEqual(len(encode_context(packet).encode()), budget)
            for i, entry in enumerate(packet["background"]):
                if "value_from" in entry:
                    self.assertLess(entry["value_from"], i)
                    self.assertIn("value", packet["background"][entry["value_from"]])
        request = {"source": "next", "sha256": second["sha256"], "status": "needs_context", "index": 0}
        with self.assertRaisesRegex(PyramidError, "already present"):
            pack_context({}, sources, 2400, request)
        refreshed = pack_context({}, sources, 2400, dict(request, source="late", sha256=late["sha256"]))
        self.assertEqual("a", refreshed["resolved_context"]["value"])
        self.assertEqual(0, refreshed["background"][1]["value_from"])

    def test_freed_bytes_do_not_evict_later_evidence(self):
        same = {"notes": "a" * 250}
        entries = [("one", same), ("two", same), ("long", ["b" * 370]),
                   ("case", ["c" * 75]), ("control", ["d" * 75])]
        required = {"field": "historical"}
        minimum = budget_report(pack_context(required, entries, 9000), 9000)["minimum"]
        for room in range(0, 1190, 7):
            old = room
            expected = set()
            for source, value in entries:
                size = len(encode_context(value).encode()) + len(',"value":')
                if size <= old:
                    expected.add(source)
                    old -= size
            cap = minimum + room + 70
            actual = pack_context(required, entries, cap, reclaimed=70)
            kept = {e["source"] for e in actual["background"] if "value" in e or "value_from" in e}
            self.assertTrue(expected <= kept)
            self.assertLessEqual(len(encode_context(actual).encode()), cap)

    def test_interrupt_before_head_keeps_complete_old_generation_and_deduplicates(self):
        first = self.save("--keep", self.file)
        folder, = self.private.glob("*/*")
        write_json(self.change, {"summary": "second"})
        with patch.object(store, "publish", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.save("--previous", first)
        self.assertEqual("WIP", self.view()["saved"]["summary"])
        second = self.save("--previous", first, "--keep", self.file)
        a, b = (load_json(folder / ref) for ref in (first, second))
        self.assertEqual(a["files"], b["files"])
        self.assertEqual({"summary"}, {k for k in a["draft"] if a["draft"][k] != b["draft"][k]})
        self.assertEqual(first, b["previous"])
        historical = self.view("--checkpoint-id", first, "--full")["saved"]
        self.assertIn("historical checkpoint", historical["drift"])
        self.assertEqual("second", self.view()["saved"]["summary"])
        with self.assertRaisesRegex(PyramidError, "previous"):
            self.save("--previous", first)

    def test_reject_race_wrong_owner_wrong_guard_and_invalid_draft(self):
        with self.assertRaisesRegex(PyramidError, "owned lease"):
            self.save("--actor", "different")
        with self.assertRaisesRegex(PyramidError, "Stale task"):
            self.save("--expected-guard", "old")
        write_json(self.change, {**self.patch, "checks": [True]})
        with self.assertRaises(PyramidError):
            self.save()
        write_json(self.change, self.patch)
        real = store.retain
        def interleave(folder, path):
            self.save()
            return real(folder, path)
        with patch.object(store, "retain", side_effect=interleave), self.assertRaisesRegex(PyramidError, "race"):
            self.save("--keep", self.file)
        self.assertEqual(0, self.view()["saved"]["retained"])

    def test_old_lease_cannot_merge_and_copies_do_not_share_a_workspace(self):
        first = self.save()
        self.cli("update", "--node", self.node, "--actor", "worker", "--status", "release")
        self.cli("take", "--node", self.node, "--actor", "another")
        after = self.view()
        self.assertIn("task guard changed", after["saved"]["drift"])
        with self.assertRaisesRegex(PyramidError, "Scope changed"):
            self.save("--expected-guard", after["guard"], "--actor", "another", "--previous", first)
        self.root = shutil.copytree(self.root, self.files / "copy")
        self.assertIsNone(self.view()["checkpoint_id"])
        with self.assertRaises(PyramidError):
            self.view("--checkpoint-id", first)

    def test_symlinks_corruption_and_reference_only_failures(self):
        with patch.dict(os.environ, PYRAMID_CHECKPOINT_DIR=str(self.root / "saved")), self.assertRaises(PyramidError):
            self.save()
        alias = self.files / "alias"
        alias.symlink_to(self.file)
        with self.assertRaises(PyramidError):
            self.save("--keep", alias)
        ref = self.save("--keep", self.file)
        view = self.view("--full")["saved"]
        blob = Path(view["files"][0]["copy"])
        blob.write_bytes(b"different")
        damaged = self.view("--full")["saved"]
        self.assertEqual([], damaged["files"])
        self.assertEqual([blob.name], damaged["unavailable"])
        self.assertTrue(damaged["drift"])
        with self.assertRaisesRegex(PyramidError, "Damaged"):
            self.save("--previous", ref)
        with self.assertRaises(PyramidError):
            self.view("--checkpoint-id", "../../other")
        (blob.parent / ref).write_text("{}")
        with self.assertRaisesRegex(PyramidError, "Damaged"):
            self.view()

    def test_formal_handoff_keeps_every_field_and_only_routes_required_locators(self):
        draft = load_json(disclosure.routing.PLUGIN / "assets/example-handoff-draft.json")
        draft.update(assumptions=["assume X"], changed_assets=["ASSET-1"], external_session_refs=["private-session"],
                     context_references=["src/a", "/Users/private/e", "C:\\temp\\sample", "file:///tmp/f"])
        write_json(self.change, draft)
        self.cli(*self.args, "--handoff", self.change)
        self.cli("pause", "--node", self.node, "--actor", "worker", "--reason", "test", "--handoff", self.change)
        paused = self.view("--full")
        formal = paused["formal"]["record"]
        self.assertEqual(paused["handoff_id"], formal["id"])
        self.assertEqual(draft, paused["saved"]["draft"])
        self.assertIn("original lease unavailable", paused["saved"]["drift"])
        self.assertFalse(paused["lease_active"])
        with self.assertRaises(PyramidError):
            self.save()
        resumed = self.cli("resume", "--node", self.node, "--actor", "worker")["packet"]["handoff"]
        for k in draft.keys() - {"schema"}:
            self.assertEqual(draft[k], resumed[k])
        memory = self.context("work", self.node)["last_handoff"]
        self.assertEqual(canonical_sha256(formal), memory["local_only"]["handoff_sha256"])
        self.assertEqual(["src/a"], memory["context_references"])
        self.assertNotIn("private-session", json.dumps(memory))
        for k in ("blockers", "checks", "assumptions", "changed_assets", "risks", "changed_files"):
            self.assertEqual(draft[k], memory[k])

    def test_restart_never_replays_consent_or_accepts_changed_scope(self):
        preflight = self.preflight(*self.draft)
        self.decision(preflight, "allow-scope")
        with self.assertRaisesRegex(PyramidError, "decision reference"):
            self.save("--keep", self.consent)
        self.save(*self.use)
        locator, = self.view("--full")["saved"]["decision_refs"]
        self.assertEqual(str(self.consent), locator)
        self.assertFalse(any(b"allow-scope" in p.read_bytes() for p in self.private.rglob("*") if p.is_file()))
        with patch.object(disclosure.models, "run_worker") as host:
            self.assertEqual("scope-match", self.preflight(*self.draft, *self.use)["disclosure"]["consent"])
            for value in ("revoked", "denied"):
                self.decision(preflight, value)
                with self.assertRaisesRegex(PyramidError, value):
                    self.stage(*self.draft, *self.use)
            self.consent.unlink()
            self.assertEqual("missing", self.preflight(*self.draft, *self.use)["disclosure"]["consent"])
            host.assert_not_called()
