"""Baseline contracts shared by the 4.6 qualification arms."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import storage_46_fixtures as fx

PLUGIN = fx.ROOT / "plugins/pyramid-task"
fx.select(PLUGIN)
import pyramid_core as core


class StorageWorkloads(unittest.TestCase):
    def test_inventory_and_cli(self):
        self.assertTrue(fx.inventory())
        with fx.basic() as case:
            def cli(*args, code=0):
                result = subprocess.run([sys.executable, "-B", PLUGIN / "scripts/pyramid.py",
                                         *args, "--project", case.root], capture_output=True)
                self.assertEqual(result.returncode, code, result.stdout)
                return json.loads(result.stdout)
            before = fx.digest(case.root)
            cli("validate")
            self.assertIn("execution probes", cli("close-verify", code=2)["error"])
            plan = {**core.load_json(case.example), "plan_id": "PLAN-002"}
            cli("new-intent", "--plan", case.write_json("next.json", plan), "--actor", "test",
                "--reason", "dry", "--preview")
            cli("take", "--node", "ABSENT", "--actor", "worker", code=2)
            self.assertEqual(before, fx.digest(case.root))
            with (case.root / ".pyramid/state.json").open("a") as stream:
                stream.write(" ")
            self.assertFalse(cli("validate", code=1)["valid"])

    def test_rotation_and_history(self):
        with fx.basic() as case:
            root = case.root
            fx.external_evidence(root)
            paused = fx.single_intent(case, 2)
            self.assertTrue(paused["hashes"]["handoffs"])
            a, b = fx.successive(case)
            directory = root / ".pyramid/archives"
            snapshot = fx.capture(directory / a)
            history = fx.digest(root / ".pyramid/history/records")
            evidence = fx.digest(root / "evidence")
            core.restore_project(root, a, "owner", "rollback")
            fx.prove_restore(root, snapshot, history)
            self.assertEqual(evidence, fx.digest(root / "evidence"))
            self.assertTrue((directory / b / "manifest.json").is_file())

    def test_incomplete_and_partially_copied(self):
        with fx.basic() as case:
            base = case.root / ".pyramid/archives"
            a, = fx.successive(case, count=1, completed=False)
            self.assertEqual("active", core.load_json(base / a / "manifest.json")["previous_status"])
            (base / "interrupted/.pyramid").mkdir(parents=True)
            self.assertEqual(1, len(core.inspect_lifecycle(case.root)["archives"]))

    def test_tracked_vs_untracked(self):
        for tracked in (True, False):
            with fx.basic() as case:
                fx.git_fixture(case.root, tracked)
                workers = fx.checkout_fanout(case.root, 2)
                self.assertTrue(all((w / "src/main.py").exists() for w in workers))
                for w in workers:
                    self.assertEqual(tracked, (w / ".pyramid/events").exists())
                    fx.git(case.root, "worktree", "remove", str(w))

    def test_independent_check_and_binding(self):
        import test_model_routing
        import test_runtime
        for cls, name in (
            (test_model_routing.RoutingTests, "test_committed_work_starts_check_and_audit_unblocks_waiting_check"),
            (test_runtime.PyramidRuntimeTests, "test_clean_git_binding_upgrades_effective_replay_fidelity"),
        ):
            result = cls(name).run()
            self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
            self.assertFalse(result.skipped)
