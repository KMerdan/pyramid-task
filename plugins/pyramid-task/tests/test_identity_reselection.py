"""Identity queries beside an unfinished model change: report it, never repair or wait for it."""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_identity as identity
import test_reselection_workflows as flows
import pyramid_identity_io as identity_io
import pyramid_storage as storage
from pyramid_errors import PyramidError
from pyramid_files import project_lock, project_paths

SCRIPTS = identity.PLUGIN / "scripts"
# The same real change, slowed down so that concurrent reads meet every intermediate state.
SLOW = flows.CRASH.replace("    replace(src, dst)\n", "    __import__('time').sleep(0.05)\n    replace(src, dst)\n")


def content(root):
    metadata = root / ".pyramid"
    return {path.relative_to(metadata): path.read_bytes() for path in metadata.rglob("*") if path.is_file()}


class UnfinishedModelChange(unittest.TestCase):
    def setUp(self):
        self.query = identity.IdentityCLI()
        self.query.setUp()
        self.addCleanup(self.query.doCleanups)
        flow = flows.WorkflowCase()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        self.args = flow.args(preview=flow.cli(*flow.args()))
        self.source = flow.t.root

    def project(self, name):
        """A routed project inside the box that every read-only query compares byte for byte."""
        root = Path(shutil.copytree(self.source, self.query.box / name))
        return root, self.query.save(root, name + ".json")

    def change(self, root, boundary="never", script=flows.CRASH):
        writer = subprocess.Popen([sys.executable, "-B", "-c", script, SCRIPTS, boundary, *self.args,
                                   "--project", root],
                                  cwd=self.query.box, env=self.query.env, stdout=subprocess.DEVNULL)
        self.addCleanup(writer.wait)
        return writer

    def interrupted(self, boundary):
        root, prior = self.project(boundary)
        before = content(root)
        self.assertEqual(73, self.change(root, boundary).wait(timeout=30))
        marker = project_paths(root)["reselection"]
        self.assertTrue(marker.is_file())
        return root, prior, before, marker

    def unverified(self, seen, reason="project-invalid"):
        """The first reason explains the status. Git notes may follow it."""
        self.assertEqual(("unverified", [reason], None, None),
                         (seen["status"], seen["reasons"][:1], seen["revision"], seen["guard"]))

    def rolled_back(self, root, prior, before):
        """An ordinary command still recovers, and the saved guard is valid again."""
        self.assertTrue(self.query.cli(root, "validate")["valid"])
        self.assertEqual(before, content(root))
        self.query.read_only(root, "--identity", "--expected-identity", identity.load(prior)["guard"])

    def test_every_route_leaves_recovery_to_an_ordinary_command(self):
        other, others_prior = self.project("other")
        for boundary in ("before-head", "head"):
            with self.subTest(boundary=boundary):
                root, prior, before, marker = self.interrupted(boundary)
                self.unverified(self.query.observe(root))
                self.query.read_only(root, "--identity", "--expected-identity",
                                     identity.load(prior)["guard"], exit_code=2)
                target = self.query.compare(prior, root)
                self.assertEqual(("uncertain", ["all"], None),
                                 tuple(target[key] for key in ("relation", "invalidated", "successor")))
                self.assertIn("project-invalid", target["reasons"])
                candidate = self.query.compare(others_prior, other, root)
                self.assertEqual(("continuous", str(other)), (candidate["relation"], candidate["successor"]))
                self.assertIn("project-invalid", candidate["candidates"][0]["reasons"])
                recorded = self.query.compare(prior, other)
                self.assertEqual(("uncertain", None), (recorded["last_known"]["status"], recorded["successor"]))
                self.assertIn(str(root), recorded["review"])
                if boundary != "head":
                    self.rolled_back(root, prior, before)
                else:
                    self.assertTrue(self.query.cli(root, "validate")["valid"])
                    self.assertEqual("plan.models-reselected", self.query.observe(root)["revision"]["event"]["type"])
                self.assertFalse(marker.exists())

    def test_damaged_marker_is_reported_and_kept(self):
        # Only the marker tells: no canonical file has changed yet.
        root, prior, before, marker = self.interrupted("before-plan")
        saved = marker.read_bytes()
        for damage, text in (("truncated", b"{"), ("edited", saved.replace(b"EVENT-", b"EVENT-9", 1)),
                             ("dangling link", None)):
            with self.subTest(damage=damage):
                marker.unlink()
                if text is None:
                    marker.symlink_to("missing")
                else:
                    marker.write_bytes(text)
                    self.query.cli(root, "validate", exit_code=2)
                self.unverified(self.query.observe(root))
        marker.unlink()
        marker.write_bytes(saved)
        self.rolled_back(root, prior, before)

    def test_query_answers_while_a_writer_holds_the_lock(self):
        root, prior, before, marker = self.interrupted("before-state")
        saved = marker.read_bytes()
        marker.unlink()
        with project_lock(project_paths(root)):
            for text in (b"{", saved):
                with self.subTest(damaged=text != saved):
                    marker.write_bytes(text)
                    self.unverified(self.query.observe(root))
        self.rolled_back(root, prior, before)

    def test_change_that_starts_during_the_read_is_not_recovered(self):
        root, prior, before, marker = self.interrupted("before-plan")
        saved = marker.read_bytes()
        for module, name in ((identity_io, "verified"), (storage, "validate_plan")):
            for attempts, reason in ((identity_io.ATTEMPTS, "project-invalid"), (1, "changed-while-reading")):
                with self.subTest(starts_before=name, attempts=attempts):
                    marker.unlink()
                    read = getattr(module, name)

                    def starts(*args, **kwargs):
                        if not marker.exists():
                            marker.write_bytes(saved)
                        return read(*args, **kwargs)

                    with (patch.object(module, name, side_effect=starts),
                          patch.object(identity_io, "ATTEMPTS", attempts),
                          patch("pyramid_files.project_lock", side_effect=AssertionError("took the project lock"))):
                        self.unverified(identity_io.observe(root)[0], reason)
                    self.assertEqual(saved, marker.read_bytes())
        self.rolled_back(root, prior, before)

    def test_reads_beside_a_running_change_see_one_committed_version(self):
        self.assertNotEqual(flows.CRASH, SLOW)
        root, prior = self.project("running")
        writer, seen = self.change(root, script=SLOW), []
        while writer.poll() is None:
            seen.append(identity_io.observe(root)[0])
        self.assertEqual(0, writer.returncode)
        self.assertTrue(seen)
        current = self.query.observe(root)
        self.assertEqual("plan.models-reselected", current["revision"]["event"]["type"])
        committed = {identity.load(prior)["guard"], current["guard"]}
        for value in seen:
            self.assertIn(value["guard"], committed if value["status"] == "verified" else (None,))

    def test_loader_without_recovery_refuses_an_unfinished_change(self):
        root, _, before, marker = self.interrupted("plan")
        unfinished = identity.snapshot(root)
        with self.assertRaisesRegex(PyramidError, "Run validate"):
            storage.load_project(root, recover=False)
        self.assertEqual(unfinished, identity.snapshot(root))
        storage.load_project(root)
        self.assertEqual(before, content(root))
        storage.load_project(root, recover=False)

    @unittest.skipIf(not hasattr(os, "geteuid") or os.geteuid() == 0, "requires a user subject to POSIX file permissions")
    def test_unreadable_marker_folder_is_not_a_finished_change(self):
        root, _, _, marker = self.interrupted("before-plan")
        marker.parent.chmod(0)
        try:
            seen = self.query.observe(root)
        finally:
            marker.parent.chmod(0o700)
        self.assertEqual(("unreachable", ["unreadable"], None), (seen["status"], seen["reasons"][:1], seen["guard"]))


if __name__ == "__main__":
    unittest.main()
