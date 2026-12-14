"""Build isolated snapshots using the established synthetic lifecycle fixture."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_runtime as rt
import pyramid_core as core


def snapshot(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob('*') if p.is_file()}


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.fx = rt.PyramidRuntimeTests()
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.root = self.fx.root

    def check_read(self, root, phase):
        before = snapshot(root)
        _, _, state = core.load_project(root)
        self.assertEqual(state["lifecycle"]["status"], phase)
        run = subprocess.run([sys.executable, str(rt.PLUGIN_ROOT / "scripts/pyramid.py"),
                              "validate", "--project", str(root), "--json"],
                             capture_output=True, check=True, text=True)
        self.assertTrue(json.loads(run.stdout)["valid"])
        self.assertEqual(snapshot(root), before)

    def test_active_hold_and_corruption(self):
        self.check_read(self.root, "active")
        core.take_task(self.root, "worker", nid="RESEARCH-101")
        core.pause_task(self.root, "RESEARCH-101", "worker", "pause for review",
                        self.fx.handoff_for(), mode="hold", resume_minutes=60)
        self.check_read(self.root, "active")
        plan = self.root / ".pyramid/plan.json"
        plan.write_text(plan.read_text().replace("Example Safe", "Unexpected"))
        before = snapshot(self.root)
        with self.assertRaises(core.PyramidError):
            core.load_project(self.root)
        self.assertEqual(snapshot(self.root), before)

    def test_completed_and_archived(self):
        self.fx.complete_graph()
        core.close_project(self.root, "owner")
        self.check_read(self.root, "completed")
        archive = core.archive_project(self.root, "owner", "frozen example")
        self.check_read(Path(archive["archive"]), "archived")
