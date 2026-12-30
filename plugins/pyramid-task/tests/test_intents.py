"""Versioned user-level inventory reads run from outside any project."""
import json
import unittest

from jsonschema import Draft202012Validator

from test_recovery_status import RecoveryCLI, PLUGIN, TASK, fixture, snapshot


class Intents(RecoveryCLI, unittest.TestCase):
    def intents(self, *args, **kwargs):
        data = self.run_cli("intents", *args, **kwargs)
        if isinstance(data, dict) and data.get("schema"):
            Draft202012Validator(fixture.load(PLUGIN / "schemas/intents.schema.json"),
                                 format_checker=Draft202012Validator.FORMAT_CHECKER).validate(data)
        return data

    def test_no_writes_no_missing_root_recreation_and_degraded_empty(self):
        before = snapshot(self.box)
        self.assertFalse(self.intents("discover", "--root", self.root)["coverage"]["complete"])
        self.assertEqual(before, snapshot(self.box))
        self.assertFalse(self.root.exists())
        self.assertFalse(self.index.exists())

    def test_abc_and_verified_discovery_with_explicit_linked_permission(self):
        main = self.box / "main"
        self.git("init", "-q", main)
        self.git("-C", main, "commit", "--allow-empty", "-qm", "initial")
        self.git("-C", main, "worktree", "add", "-q", "--detach", self.root)
        self.paused()
        old = self.root
        moved = self.box / "moved"
        self.git("-C", main, "worktree", "move", old, moved)
        before = snapshot(self.box)
        self.assertEqual(0, self.intents("discover", "--root", main)["total"])
        for opts in [("--root", main, "--linked"), ("--root", self.box), ("--root", moved, "--apply")]:
            seen = self.intents("discover", *opts)
            self.assertTrue(seen["coverage"]["complete"], seen)
            self.assertEqual(0, seen["published"], "discovery cannot implicitly relink")
            row, = seen["rows"]
            self.assertEqual(("moved", str(moved), "review-relink", 1),
                             (row["location"], row["path"], row["next_action"], row["paused_count"]))
            self.assertNotIn("hidden draft", json.dumps(seen))
        self.assertFalse(old.exists())
        self.assertEqual(before, snapshot(self.box))

    def test_copies_examples_archive_reuse_and_scoped_scan(self):
        import shutil
        self.create()
        source = self.box / "live"
        source.mkdir()
        original = source / "original"
        copy = source / "exact"
        fork = source / "fork"
        self.root.rename(original)
        shutil.copytree(original, copy)
        shutil.copytree(original, source / "examples" / "sample")
        shutil.copytree(original, source / "backup")
        (source / "loop").symlink_to(source)
        (source / "alias").symlink_to(self.home)
        before = snapshot(source)
        out = self.intents("discover", "--root", source)
        self.assertEqual({"example", "backup", "copy-candidate", "project"}, {r["role"] for r in out["rows"]})
        self.assertEqual(4, len({r["selector"] for r in out["rows"]}))
        self.assertEqual(1, sum(r["active"] for r in out["rows"]))
        self.assertEqual(2, out["coverage"]["excluded"]["symlink"])
        self.assertEqual(before, snapshot(source))
        shutil.copytree(original, fork)
        self.local("take", "--node", TASK, "--actor", "other", root=fork)
        self.create(root=self.root)
        self.assertEqual(1, self.intents("discover", "--root", self.root)["total"])
        archive = self.local("archive", "--actor", "owner", "--reason", "discontinue", root=self.root)
        self.assertTrue(archive["archive_id"])
        for n in range(2):
            out = self.intents("discover", "--root", self.box)
            self.assertTrue(out["coverage"]["complete"], out)
            self.assertEqual(6, out["total"])
            self.assertEqual(1, sum(r["lifecycle"] == "archived" for r in out["rows"]))
            self.assertTrue(any("divergent-copies" in r["reasons"] for r in out["rows"]))
            keys = [row["selector"] for row in out["rows"]]
            if n:
                self.assertEqual(previous, keys)
            previous = keys
        limited = self.intents("discover", "--root", self.box, "--scan-limit", "2")
        self.assertFalse(limited["coverage"]["complete"])
        self.assertIn("scan-limit", limited["coverage"]["gaps"])

    def test_index_missing_explicit_rebuild_and_metadata_redirect_refusal(self):
        import shutil
        self.create()
        shutil.rmtree(self.index)
        before = snapshot(self.root)
        self.assertEqual(1, self.intents("discover", "--root", self.root)["total"])
        self.assertFalse(self.index.exists())
        self.assertEqual(1, self.intents("discover", "--root", self.root, "--apply")["published"])
        self.assertEqual(before, snapshot(self.root))
        record, = self.index.glob("*.json")
        previous = record.read_bytes()
        untrusted = self.box / "untrusted"
        untrusted.mkdir()
        (untrusted / ".pyramid").symlink_to(self.meta)
        data = self.intents("discover", "--root", untrusted, "--apply")
        self.assertEqual(0, data["total"])
        self.assertFalse(data["coverage"]["complete"])
        self.assertEqual(previous, record.read_bytes())

    def test_diverged_copy_unknown_to_this_inventory_stays_a_candidate(self):
        import os
        import shutil
        from unittest.mock import patch
        self.create()
        copy = shutil.copytree(self.root, self.box / "copy")
        with patch.dict(os.environ, PYRAMID_INVENTORY_DIR=str(self.box / "other-user")):
            self.local("take", "--node", TASK, "--actor", "other", root=copy)
        before = snapshot(self.index)
        scan = self.intents("discover", "--root", copy, "--apply")
        row, = scan["rows"]
        self.assertIn("divergent-copies", row["reasons"])
        self.assertEqual("copy-candidate", row["role"])
        self.assertFalse(row["active"])
        self.assertEqual(0, scan["published"])
        self.assertEqual(before, snapshot(self.index))
