"""Read-only reports around a real model change, with a scripted provider."""
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

import test_reselection_workflows as flows
from pyramid_errors import PyramidError
from pyramid_files import load_json

SCRIPTS = flows.routing.PLUGIN / "scripts"


class ActivityReselection(flows.WorkflowCase):
    def setUp(self):
        usage = tempfile.TemporaryDirectory()
        self.addCleanup(usage.cleanup)
        env = patch.dict(os.environ, PYRAMID_USAGE="on", PYRAMID_USAGE_DIR=usage.name)
        env.start()
        self.addCleanup(env.stop)
        super().setUp()

    def read(self, *args, code=0):
        result = subprocess.run([sys.executable, "-B", SCRIPTS / "pyramid.py", *args,
                                 "--project", self.t.root, "--json"],
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(code, result.returncode, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def snapshot(self):
        return {p.relative_to(self.t.root): p.read_bytes() for p in self.t.root.rglob("*") if p.is_file()}

    def interrupted(self, boundary):
        args = self.args(preview=self.cli(*self.args()))
        child = subprocess.run([sys.executable, "-B", "-c", flows.CRASH, SCRIPTS, boundary,
                                *args, "--project", self.t.root], capture_output=True, text=True, timeout=15)
        self.assertEqual(73, child.returncode, child.stderr)
        self.assertTrue(self.paths["reselection"].is_file())
        before = self.snapshot()
        for command in (("models", "activity", "--unbound"), ("models", "activity"), ("coverage",)):
            with self.subTest(command=command):
                if "--unbound" in command:
                    data = self.read(*command)
                    self.assertIsNone(data["plan_ref"])
                    self.assertEqual((0, 0), (data["attempt_count"], data["result_count"]))
                else:
                    self.assertIn("validate", self.read(*command, code=2)["error"])
                self.assertEqual(before, self.snapshot())
        self.assertTrue(self.read("validate")["valid"])
        self.assertFalse(self.paths["reselection"].exists())
        selected = load_json(self.paths["plan"])["model_policy"]["roles"]["plan"]
        self.assertEqual("e" if boundary == "head" else "a", selected)
        self.assertEqual("available", self.read("models", "activity")["status"])
        self.assertEqual("unspecified", self.read("coverage")["applicability"])

    def test_queries_leave_an_uncommitted_switch_for_explicit_recovery(self):
        self.interrupted("state")

    def test_queries_leave_a_committed_switch_for_explicit_recovery(self):
        self.interrupted("head")

    def test_identical_work_after_round_trip_links_only_the_accepted_attempt(self):
        old = self.work()
        self.move()
        self.change("abcd")
        with patch.object(flows.routing.runner, "run_worker", side_effect=flows.answer) as provider:
            with self.assertRaisesRegex(PyramidError, "Missing verified"):
                self.submit(old)
            fresh, receipt = self.t.worker(load_json(old), "work", flows.NODE)
            self.assertEqual(old.read_bytes(), fresh.read_bytes())
            self.submit(fresh)
            self.pending()
            provider.assert_called_once()
        before = self.snapshot()
        report = self.read("models", "activity")
        self.assertEqual(before, self.snapshot())
        self.assertEqual((4, 2, 0), (report["attempt_count"], report["result_count"], report["unlinked_count"]))
        work = [r for r in report["attempts"] if r["operation"] == "work"]
        self.assertEqual(2, len({r["result_ref"] for r in work}))
        accepted, = [r for r in report["results"] if r["operation"] == "work"]
        self.assertEqual(receipt["attempt"]["attempt_id"], accepted["attempt_id"])
