"""Exercise the public CLI from outside any project with isolated private state."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator

import test_inventory as fixture

CLI, PLUGIN, TASK = fixture.CLI, fixture.PLUGIN, fixture.TASK


def snapshot(directory):
    return {p.relative_to(directory): p.read_bytes() if p.is_file() else None
            for p in directory.rglob("*") if not p.is_symlink()}


class RecoveryCLI:
    """Shared, isolated CLI helpers."""
    setUp = fixture.InventoryCLI.setUp
    write = fixture.InventoryCLI.write

    def run_cli(self, *args, code=0, human=False):
        out = subprocess.run([sys.executable, "-B", CLI, *args, *([] if human else ["--json"])],
                             cwd=self.home, text=True, capture_output=True, timeout=40)
        self.assertEqual(code, out.returncode, out.stdout + out.stderr)
        if human:
            return out.stdout
        data = json.loads(out.stdout)
        if data.get("schema") == "pyramid-continuation-v1":
            Draft202012Validator(fixture.load(PLUGIN / "schemas/continuation.schema.json"),
                                 format_checker=Draft202012Validator.FORMAT_CHECKER).validate(data)
        return data

    def local(self, *args, root=None, **kwargs):
        return self.run_cli(*args, "--project", root or self.root, **kwargs)

    def create(self, root=None):
        self.local("create", "--plan", fixture.PLAN, "--mode", "greenfield", "--actor", "planner", root=root)

    def paused(self):
        self.create()
        self.local("take", "--node", TASK, "--actor", "worker")
        guard = self.local("inspect", "--continuation", TASK)["nodes"][0]["guard"]
        delta = self.write("delta.json", {"summary": "hidden draft", "recommended_first_action": "private action"})
        self.local("checkpoint", "--node", TASK, "--actor", "worker", "--expected-guard", guard, "--delta", delta)
        self.local("pause", "--node", TASK, "--mode", "handoff", "--actor", "worker",
                   "--handoff", fixture.DRAFT, "--reason", "break")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "-c", "commit.gpgsign=false", *args], check=True, cwd=self.box,
                       capture_output=True, timeout=20)


class Availability(RecoveryCLI, unittest.TestCase):
    def test_reusing_the_path_cannot_attach_the_original_private_draft(self):
        self.paused()
        self.root.rename(self.box / "original")
        shutil.copytree(self.box / "original", self.root)
        continuation = self.local("inspect", "--continuation", TASK, "--full")
        self.assertIsNone(continuation["nodes"][0]["checkpoint_id"])
        self.assertNotIn("hidden draft", json.dumps(continuation))

    def test_handoff_and_checkpoint_survive_move_and_return_independently(self):
        main = self.box / "main"
        self.git("init", "-q", main)
        self.git("-C", main, "commit", "--allow-empty", "-qm", "initial")
        self.git("-C", main, "worktree", "add", "-q", "--detach", self.root)
        self.paused()
        moved = self.box / "moved"
        active = None
        current = self.root
        for location, expected in [(self.root, "available"), (moved, "unavailable"), (self.root, "available")]:
            if current != location:
                self.git("-C", main, "worktree", "move", current, location)
                self.assertFalse(current.exists())
                current = location
            before = snapshot(location)
            self.assertEqual(str(location), self.local("inspect", "--identity", root=location)["path"])
            for query in ([], [TASK]):
                task = self.local("inspect", "--continuation", *query, root=location)["nodes"][0]
                active = active or task["handoff_id"]
                self.assertEqual(active, task["handoff_id"])
                self.assertEqual((None, "worker"), (task["owner"], task["recovery"]["paused_by"]))
                self.assertEqual("verified", task["recovery"]["handoff"]["status"])
                self.assertEqual(expected, task["recovery"]["checkpoint"]["status"])
                self.assertNotIn("hidden draft", json.dumps(task["recovery"]))
            self.assertEqual(before, snapshot(location))

    def test_private_store_failure_does_not_hide_formal_handoff(self):
        self.paused()
        with patch.dict(os.environ, PYRAMID_CHECKPOINT_DIR=str(self.root / "unsafe")):
            result = self.local("inspect", "--continuation", TASK)["nodes"][0]
            self.assertEqual("verified", result["recovery"]["handoff"]["status"])
            self.assertEqual("unverified", result["recovery"]["checkpoint"]["status"])
            self.assertEqual("review-resume-guards", result["recovery"]["next_action"])
            self.assertNotIn("hidden draft", json.dumps(result))
        self.assertFalse((self.root / "unsafe").exists())

    def test_corrupt_private_record_or_head_does_not_hide_a_valid_formal_handoff(self):
        self.paused()
        head, = (self.home / "drafts").glob("*/*/*.head")
        record = head.parent / head.read_text()
        for broken in (record, head):
            with self.subTest(file=broken.suffix):
                broken.write_bytes(b"damaged")
                before = snapshot(self.box)
                for mode in ([], [TASK], [TASK, "--full"]):
                    view = self.local("inspect", "--continuation", *mode)
                    node, = view["nodes"]
                    self.assertEqual("verified", node["recovery"]["handoff"]["status"])
                    self.assertEqual("unverified", node["recovery"]["checkpoint"]["status"])
                    self.assertIsNone(node["checkpoint_id"])
                    self.assertNotIn("saved", node)
                    self.assertNotIn("hidden draft", json.dumps(view))
                self.local("inspect", "--continuation", TASK, "--checkpoint-id", record.name, code=2)
                self.assertEqual(before, snapshot(self.box))

    def test_path_only_draft_is_unverified_even_when_bytes_are_still_available(self):
        import pyramid_checkpoint_io as store
        from pyramid_files import project_paths
        self.paused()
        slot, = (self.home / "drafts").glob("*/*")
        legacy = store.workspace(project_paths(self.root), fixture.load(self.meta / "plan.json"), legacy=True)
        self.assertEqual(legacy, slot.parent)
        for item in slot.iterdir():
            item.rename(legacy / item.name)
        slot.rmdir()
        before = snapshot(self.box)
        for human in (True, False):
            view = self.local("inspect", "--continuation", TASK, "--full", human=human)
            if human:
                view = json.loads(view)
            row, = view["nodes"]
            self.assertIsNone(row["checkpoint_id"])
            self.assertEqual("legacy-path-binding", row["recovery"]["checkpoint"]["reason"])
            self.assertEqual("verified", row["recovery"]["handoff"]["status"])
            self.assertNotIn("hidden draft", json.dumps(view))
        self.assertEqual(before, snapshot(self.box))

    def test_a_damaged_working_head_does_not_abort_the_continuation_list(self):
        self.create()
        self.local("take", "--node", TASK, "--actor", "worker")
        guard = self.local("inspect", "--continuation", TASK)["nodes"][0]["guard"]
        delta = self.write("delta.json", {"summary": "hidden draft", "recommended_first_action": "private action"})
        self.local("checkpoint", "--node", TASK, "--actor", "worker", "--expected-guard", guard, "--delta", delta)
        head, = (self.home / "drafts").glob("*/*/*.head")
        head.write_bytes(b"damaged")
        before = snapshot(self.box)
        row, = self.local("inspect", "--continuation")["nodes"]
        self.assertIsNone(row["checkpoint_id"])
        self.assertEqual("unverified", row["recovery"]["checkpoint"]["status"])
        self.assertEqual("absent", row["recovery"]["handoff"]["status"])
        self.assertEqual(before, snapshot(self.box))
