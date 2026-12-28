"""Test runs must not enroll disposable projects in a caller's inventory."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "tools/run_unit_tests.py"


class InventoryIsolation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.box = Path(tmp.name).resolve()
        self.env = dict(os.environ, HOME=str(self.box), XDG_STATE_HOME=str(self.box / "state"),
                        PYRAMID_USAGE="off", PYTHONDONTWRITEBYTECODE="1",
                        PYRAMID_CHECKPOINT_DIR=str(self.box / "drafts"))
        self.env.pop("PYRAMID_INVENTORY_DIR", None)
        self.default = self.box / "state/pyramid-task/inventory-v1"
        self.configured = self.box / "caller"
        self.configured.mkdir(mode=0o700)
        (self.configured / "sentinel").write_bytes(b"unchanged")

    def check_caller(self):
        self.assertFalse(self.default.exists())
        self.assertEqual([self.configured / "sentinel"], list(self.configured.iterdir()))
        self.assertEqual(b"unchanged", (self.configured / "sentinel").read_bytes())

    def test_standalone_checkpoint_fixture(self):
        self.env["PYRAMID_INVENTORY_DIR"] = str(self.configured)
        subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "plugins/pyramid-task/tests",
                        "-p", "test_checkpoint.py", "-k", "test_old_lease_cannot_merge"],
                       cwd=ROOT, env=self.env, timeout=60, check=True, capture_output=True)
        self.check_caller()

    def test_usage_retry_does_not_depend_on_the_callers_inventory(self):
        # A warning from a shared, unavailable inventory would precede the SQLite barrier.
        self.env["PYRAMID_INVENTORY_DIR"] = str(self.configured / "sentinel")
        result = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", "plugins/pyramid-task/tests",
             "-p", "test_usage.py", "-k", "test_completion_retry_never_reexecutes"],
            cwd=ROOT, env=self.env, timeout=60, capture_output=True, text=True,
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("Ran 1 test ", result.stderr)
        self.check_caller()

    def test_runner_cleans_up_and_propagates_the_test_outcome(self):
        (self.box / "test_probe.py").write_text("""
import os
from pathlib import Path
import unittest

class Probe(unittest.TestCase):
    def test_probe(self):
        target = Path(os.environ["PYRAMID_INVENTORY_DIR"])
        Path("seen").write_text(str(target))
        (target / "fixture.json").write_text("{}")
        self.assertNotIn("FAIL_PROBE", os.environ)
""", encoding="utf-8")
        for fail in (False, True):
            if fail:
                self.env.update(PYRAMID_INVENTORY_DIR=str(self.configured), FAIL_PROBE="yes")
            result = subprocess.run([sys.executable, RUNNER, "discover", "-s", ".", "-p", "test_probe.py"],
                                    cwd=self.box, env=self.env, timeout=30, capture_output=True)
            self.assertEqual(int(fail), result.returncode, result.stderr)
            self.assertIn(b"Ran 1 test", result.stderr)
            self.assertFalse(Path((self.box / "seen").read_text()).exists())
            self.check_caller()
