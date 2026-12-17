from contextlib import redirect_stderr
from io import StringIO
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_runtime as rt
from pyramid_submission_scope import inventory


class ScopeTests(unittest.TestCase):
    def setUp(self):
        fixture = rt.PyramidRuntimeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.addCleanup(fixture.tearDown)
        self.root = fixture.root
        self.result = fixture.result_for("RESEARCH-101", ["AC-101-01"])
        self.file = "docs/tasks/evidence/note.txt"
        self.payload = json.loads(self.result.read_text())
        self.payload["changed_files"] = [self.file]
        self.result.write_text(json.dumps(self.payload))
        self.submit = ["update", "--status", "implemented", "--result", self.result]

    def cli(self, *args, error=None):
        r = subprocess.run([sys.executable, "-B", rt.PLUGIN_ROOT/"scripts/pyramid.py", *args,
                            "--actor", "worker", "--project", self.root, "--node", "RESEARCH-101"],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode == 0, error is None, r.stderr + r.stdout[:200])
        if error:
            self.assertIn(error, r.stderr + r.stdout)

    def test_retry(self):
        note = self.root/"user.txt"
        note.write_text("existing")
        self.cli("take", "--scope-check")
        record = next((self.root/".pyramid/local-v1").glob("scope-*.json"))
        rt.jsonschema.validate(json.loads(record.read_text()), json.loads(
            (rt.PLUGIN_ROOT/"schemas/scope-baseline.schema.json").read_text()))
        state = rt.load_project(self.root)[2]
        extra = self.root/"route.sql-e"
        extra.write_text("backup")
        target = self.root/self.file
        target.parent.mkdir(exist_ok=True)
        target.write_text("proof")
        self.cli(*self.submit, error="route.sql-e")
        self.assertEqual(state, rt.load_project(self.root)[2])
        extra.unlink()
        self.result.write_text(json.dumps(dict(self.payload, changed_files=["docs/tasks/evidence/other"])))
        self.cli(*self.submit, "--scope-check", error="not in changed_files")
        self.result.write_text(json.dumps(self.payload))
        self.cli(*self.submit, "--scope-check")
        self.assertFalse(record.exists())
        self.assertEqual(note.read_text(), "existing")

    def test_release_and_missing(self):
        self.cli("take", "--scope-check")
        self.cli("update", "--status", "release")
        self.cli("take")
        self.cli(*self.submit, "--scope-check", error="Missing or unsupported")

    def test_index_and_deleted(self):
        def git(*args):
            subprocess.run(["git", *args], cwd=self.root, check=True)
        git("init", "-q")
        f = self.root/"file"
        f.write_text("1")
        git("add", "file")
        before = inventory(self.root)
        f.write_text("2")
        git("add", "file")
        f.write_text("1")
        self.assertNotEqual(before, inventory(self.root))
        f.unlink()
        self.assertNotEqual(before, inventory(self.root))

    def test_dirty_ignored_and_link(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        (self.root/".gitignore").write_text("/.pyramid/local-v1/\n*.bak\n")
        note = self.root/"user.txt"
        note.write_text("pre-existing")
        self.cli("take", "--scope-check")
        note.write_text("accidental")
        self.cli(*self.submit, error="user.txt")
        self.assertEqual(note.read_text(), "accidental")
        note.write_text("pre-existing")
        backup = self.root/"temp.bak"
        backup.write_text("scratch")
        self.cli(*self.submit, error="temp.bak")
        backup.unlink()
        (self.root/"link").symlink_to(self.result)
        self.cli(*self.submit, error="outside scope")
        self.assertTrue((self.root/"link").is_symlink())
        self.cli("update", "--status", "release")
        self.assertTrue((self.root/"link").is_symlink())

    def test_cleanup_failure_preserves_committed_release(self):
        self.cli("take", "--scope-check")
        record = next((self.root/".pyramid/local-v1").glob("scope-*.json"))
        before = rt.load_project(self.root)[2]["graph_version"]
        unlink = rt.Path.unlink

        def deny_baseline(path, *args, **kwargs):
            if path == record.resolve():
                raise PermissionError
            return unlink(path, *args, **kwargs)

        warning = StringIO()
        with patch.object(rt.Path, "unlink", deny_baseline), redirect_stderr(warning):
            output = rt.update_task(self.root, "RESEARCH-101", "worker", "release")
        self.assertEqual(output["status"], "release")
        self.assertEqual(rt.load_project(self.root)[2]["graph_version"], before + 1)
        self.assertTrue(record.exists())
        self.assertIn("Do not repeat", warning.getvalue())

    def test_replaced_record_is_preserved(self):
        from pyramid_submission_scope import review, retire
        self.cli("take", "--scope-check")
        paths, plan, _ = rt.load_project(self.root)
        record = review(paths, plan, {"id": "RESEARCH-101"}, None, True)
        path, _ = record
        path.write_text("new file")
        with redirect_stderr(StringIO()) as warning:
            retire(record)
        self.assertEqual(path.read_text(), "new file")
        self.assertIn("before reuse", warning.getvalue())
