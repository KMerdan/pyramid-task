"""Only disposable, isolated Git repositories. No live checkouts."""
import subprocess
import sys
from unittest.mock import patch

from test_resources import ResourceCase, PLUGIN, core

sys.path.insert(0, str(PLUGIN / "hosts"))
import git_worktree as host

TASK = "RESEARCH-101"


class Worktrees(ResourceCase):
    def setUp(self):
        super().setUp()
        self.repo = self.root.resolve()
        self.base = self.repo.parent / "managed"
        self.base.mkdir()
        self.tree = self.base / "worker"

    def prepare(self, tracked=True):
        def git(*args):
            subprocess.run(["git", "-C", self.repo, "-c", "commit.gpgsign=false", *args],
                           capture_output=True, check=True)
        git("init")
        git("config", "user.email", "test@example.invalid")
        git("config", "user.name", "Fixture")
        (self.repo / "code").write_text("task")
        (self.repo / ".gitignore").write_text("*.private\n" + (
            "/.pyramid/local-v1/\n/.pyramid/resource-claims.json\n" if tracked
            else "/.pyramid/\n/docs/tasks/\n"))
        git("add", ".")
        git("commit", "-qm", "base")
        self.git = git
        self.candidate = host.git(self.repo, "rev-parse", "HEAD")
        self.index = (self.repo / ".git/index").read_bytes()

    def start(self):
        self.handle = host.create(self.repo, self.base, "worker", TASK, "host", self.candidate,
                                  inputs=["code"], allow_tracked=True)

    def release(self):
        self.decision = host.request(self.repo, "release", "host", "worker",
                                     self.inspect()["expected"], {"identity": self.handle["identity"],
                                                                 "reason": "accepted"})["expected"]

    def retire(self, **kwargs):
        flags = dict(expected=self.decision, integrated=self.candidate, proof="e"*64,
                     helpers_exited=True, exclusive=True, authorized=True)
        return host.retire(self.repo, self.base, self.handle, **{**flags, **kwargs})

    def test_sparse_at_creation_and_no_index_mutation(self):
        self.prepare()
        self.start()
        self.assertEqual("task", (self.tree / "code").read_text())
        self.assertFalse((self.tree / ".pyramid").exists())
        self.assertFalse((self.tree / "docs/tasks").exists())
        self.assertTrue(self.handle["exclusions"]["tracked"])
        self.release()
        for reason in ({"proof": None}, {"helpers_exited": False}, {"exclusive": False}):
            with self.assertRaises(core.PyramidError):
                self.retire(**reason)
        self.assertEqual(1, self.retire()["summary"]["verified_cleaned"])
        self.assertFalse(self.tree.exists())
        self.assertEqual(self.index, (self.repo / ".git/index").read_bytes())
        with self.assertRaises(core.PyramidError):
            self.retire()

    def test_decline_unreviewed_tracked_and_required_inputs(self):
        self.prepare()
        with self.assertRaises(core.PyramidError):
            host.preflight(self.repo, self.candidate, ["code"])
        for path in [".pyramid/plan.json", "docs/tasks/README.md", "missing", "../outside"]:
            with self.assertRaises(core.PyramidError):
                host.preflight(self.repo, self.candidate, [path], allow_tracked=True)
        self.assertFalse(self.tree.exists())

    def test_helper_and_revoked_release(self):
        self.prepare(False)
        self.start()
        self.release()
        host.request(self.repo, "hold", "helper", "worker", self.decision,
                     {"identity": self.handle["identity"]})
        with self.assertRaises(core.PyramidError):
            self.retire()
        self.assertTrue(self.tree.exists())

    def test_lock(self):
        self.prepare()
        self.start()
        self.release()
        self.git("worktree", "lock", str(self.tree))
        with self.assertRaisesRegex(core.PyramidError, "Locked"):
            self.retire()
        self.assertTrue(self.tree.exists())

    def test_hidden_changes(self):
        self.prepare()
        self.start()
        self.release()
        self.git("-C", str(self.tree), "update-index", "--assume-unchanged", "code")
        (self.tree / "code").write_text("local")
        with self.assertRaisesRegex(core.PyramidError, "assume-unchanged"):
            self.retire()
        self.assertTrue(self.tree.exists())

    def test_untracked_ignored_dirty_and_unique_commit(self):
        self.prepare()
        self.start()
        self.release()
        for file in ("secret.private", "untracked", "code"):
            path = self.tree / file
            path.write_text("preserve me")
            with self.assertRaisesRegex(core.PyramidError, "changes"):
                self.retire(expected=self.inspect()["expected"])
            self.assertEqual(path.read_text(), "preserve me")
            if file != "code":
                path.unlink()
        self.git("-C", str(self.tree), "commit", "-qam", "unique")
        with self.assertRaisesRegex(core.PyramidError, "merge-base"):
            self.retire(expected=self.inspect()["expected"])
        self.assertTrue(self.tree.exists())

    def test_interrupted_creation_retains_a_single_reservation(self):
        self.prepare()
        with patch.object(host, "checkout_binding", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.start()
        self.assertEqual("unknown", self.record()["claim"])
        with self.assertRaises(core.PyramidError):
            host.create(self.repo, self.base, "another", TASK, "host", self.candidate,
                        inputs=["code"], allow_tracked=True)
        self.assertTrue(self.tree.exists())

    def test_native_identity_rechecked_even_when_name_matches(self):
        self.prepare()
        self.start()
        self.release()
        self.tree.rename(self.base / "first")
        self.git("worktree", "repair", str(self.base / "first"))
        self.git("worktree", "add", "--detach", str(self.tree), "HEAD")
        with self.assertRaisesRegex(core.PyramidError, "Reused"):
            self.retire()
        self.assertTrue(self.tree.exists())

    def test_block_retirement_when_inventory_is_empty_but_project_data_exists(self):
        self.prepare(False)
        self.start()
        self.release()
        (self.tree / ".pyramid").mkdir()
        with self.assertRaisesRegex(core.PyramidError, "unfinished tasks"):
            self.retire()
        self.assertTrue(self.tree.exists())
