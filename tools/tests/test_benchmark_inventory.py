"""A small real-process sample checks inventory scaling instrumentation and isolation."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class InventoryBenchmark(unittest.TestCase):
    def test_small_fixture_matches_cli_counts_without_touching_caller_inventory(self):
        script = Path(__file__).resolve().parents[1] / "benchmark_inventory.py"
        with tempfile.TemporaryDirectory() as tmp:
            box = Path(tmp).resolve()
            index = box / "caller"
            proc = subprocess.run([sys.executable, "-B", script, "--samples", "1", "--sizes", "3",
                                   "--skip-baseline"], cwd=box, capture_output=True, text=True,
                                  env=dict(os.environ, PYRAMID_INVENTORY_DIR=str(index)), timeout=90)
            self.assertEqual(0, proc.returncode, proc.stderr)
            self.assertNotIn(str(box), proc.stdout)
            self.assertFalse(index.exists())
            report = json.loads(proc.stdout)
            self.assertIsNone(report["baseline"])
            run, = report["runs"]
            self.assertEqual(3, run["intents"])
            samples = {}
            for label, metrics in run["operations"].items():
                sample, = metrics["samples"]
                self.assertEqual(1, metrics["n"])
                self.assertEqual(metrics["median_ms"], metrics["p95_ms"])
                self.assertGreater(sample["paths_read"], 0)
                self.assertGreater(sample["stdout_bytes"], 0)
                self.assertEqual(0, sample["model_dispatches"])
                samples[label] = sample
            for label in ("attention", "discover"):
                self.assertEqual(3, samples[label]["indexed"])
                self.assertEqual(3, samples[label]["total"])
                self.assertEqual(3, samples[label]["shard_reads"])
                self.assertEqual(0, samples[label]["unchecked_sources"])
            self.assertEqual(0, samples["candidate_update"]["enumerated_inventory"])
            self.assertEqual(1, samples["candidate_update"]["shard_reads"])

    def test_published_samples_have_complete_redacted_counts(self):
        from statistics import median

        folder = Path(__file__).resolve().parents[2] / "benchmarks/inventory"
        scale, restart = [json.loads((folder / f"{name}.json").read_bytes()) for name in ("scale", "restarts")]
        self.assertEqual(scale["candidate"], restart["candidate"])
        self.assertEqual(scale["baseline"], restart["baseline"])
        self.assertEqual([100, 1000, 10000], [run["intents"] for run in scale["runs"]])
        for record in (scale, restart):
            self.assertNotIn("/", json.dumps(record))
            self.assertNotIn("\\", json.dumps(record))
        self.assertEqual(12, len(restart["operations"]))
        for label, summary in restart["operations"].items():
            for sample in summary["samples"]:
                self.assertEqual(0, sample["enumerated_inventory"])
                self.assertEqual(int(label.endswith(".candidate")), sample["warnings"])
                self.assertEqual(sample["warnings"], sample["shard_reads"])
        groups = [run["operations"] for run in scale["runs"]] + [restart["operations"]]
        self.assertEqual(24, sum(map(len, groups)))
        for group in groups:
            for summary in group.values():
                self.assertEqual(3, summary["n"])
                times = [s["elapsed_ms"] for s in summary["samples"]]
                self.assertEqual(3, len(times))
                self.assertEqual(median(times), summary["median_ms"])
                self.assertEqual(max(times), summary["p95_ms"])
                for sample in summary["samples"]:
                    self.assertEqual(0, sample["model_dispatches"])
                    self.assertEqual(0, sample["other_processes"])
                    self.assertEqual(0, sample["socket_connections"])
