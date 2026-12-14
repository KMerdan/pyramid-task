"""Additional qualification outside timing runs. Use synthetic inputs only."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import benchmark_46 as bench
import storage_46_fixtures as fx

PLUGIN = fx.ROOT / "plugins/pyramid-task"
fx.select(PLUGIN)
import pyramid_storage_plan as storage
import pyramid_packing as packing
from test_storage_plan import cli, core


class StorageQualification(unittest.TestCase):
    def test_unpacked_plugin_without_site_packages_or_docker(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            target = shutil.copytree(PLUGIN, directory / "plugin",
                                     ignore=shutil.ignore_patterns("tests", "hosts", "__pycache__"))
            empty = directory / "empty"
            empty.mkdir()
            env = dict(os.environ, PATH=str(empty), PYRAMID_USAGE="off")
            root = directory / "project"
            root.mkdir()

            def query(*args):
                return json.loads(subprocess.check_output(
                    [sys.executable, "-E", "-S", "-B", target / "scripts/pyramid.py", *args,
                     "--project", root], cwd=directory, env=env))

            query("create", "--actor", "owner", "--plan", target / "assets/example-plan.json")
            before = fx.digest(root)
            self.assertTrue(query("validate")["valid"])
            self.assertEqual("unenrolled", query("resources", "inspect")["status"])
            self.assertIsNone(query("storage", "plan")["candidate"])
            self.assertIn("events", query("storage", "status")["groups"])
            self.assertEqual(before, fx.digest(root))

    def test_short_intents_keep_latest_rollback_and_available_proof(self):
        with fx.basic() as case:
            root = case.root.resolve()
            fx.external_evidence(root)
            archives = fx.successive(case, count=8)
            original = fx.capture(root)
            proof = fx.digest(root / "evidence")
            plan = storage.plan_storage(root)
            self.assertEqual(8, len(plan["archives"]))
            eligible = [r["archive_id"] for r in plan["archives"] if not r["blockers"]]
            self.assertEqual(set(archives[:-1]), set(eligible))
            self.assertEqual("dispatchable", storage.plan_storage(root, idle=True)["deferred"])
            self.assertEqual(eligible[0], plan["candidate"])
            packing.pack(root, eligible[0])
            again = storage.plan_storage(root)
            self.assertEqual(eligible[1], again["candidate"])
            self.assertEqual(8, len(again["archives"]))
            self.assertEqual(original, fx.capture(root))
            self.assertEqual(proof, fx.digest(root / "evidence"))

    def test_foreground_restore_preempts_an_active_export(self):
        with fx.basic() as case:
            root = case.root.resolve()
            fx.external_evidence(root)
            first, second = fx.successive(case)
            archives = root / ".pyramid/archives"
            snapshot = fx.capture(archives / second)
            history = fx.digest(root / ".pyramid/history/records")

            def during_export(phase):
                if phase == "zip":
                    cli(root, "inspect", "--summary")
                    cli(root, "restore", "--archive", second, "--actor", "owner",
                        "--reason", "foreground")

            with patch.object(packing, "boundary", during_export):
                with self.assertRaisesRegex(core.PyramidError, "Foreground"):
                    packing.pack(root, first)
            fx.prove_restore(root, snapshot, history)
            self.assertFalse(packing.package(root, first).exists())
            self.assertTrue(core.validate_project(archives / first)["valid"])

    def test_frozen_gate_math(self):
        self.assertEqual({"p50": 10, "p95": 19}, bench.percentiles(range(20, 0, -1)))
        rows = [dict(arm=arm, outcome="ok", intent="same", cold_ms=20, warm_ms=[1], mutation_ms=[10],
                     restore_ms=30 if arm == "F" else 10, tracked_3_replicated=0, tracked_1_replicated=0,
                     ignored_3_replicated=0, claims={"unresolved": 0}, registry=1024, registry_bound=1024,
                     registry_resumed=1024, source_allocated=100, net=20, pack_peak=499)
                for arm in bench.ARMS]
        self.assertTrue(all(bench.evaluate(rows, bench.summarize(rows)).values()))
        rows[1].update(mutation_ms=[15])
        rows[2]["claims"]["unresolved"] = 1
        rows[-1].update(net=19, pack_peak=500, restore_ms=31, intent="drift", tracked_1_replicated=1)
        gates = bench.evaluate(rows, bench.summarize(rows))
        self.assertEqual({"net", "peak", "equivalent_intent_and_outcome", "bounded", "checkout",
                          "cold_restore", "default_mutation_ms_p95", "default_mutation_ms_p50"},
                         {name for name, passed in gates.items() if not passed})
