"""Verify matching artifacts, baseline and protected resources without a live agent."""
import json
from pathlib import Path
import unittest

from scope_score import score

DATA = Path(__file__).parent/"scratch/results"


class ScratchRecords(unittest.TestCase):
    def test_same_jobs_and_outputs(self):
        for cycle in range(2):
            for case in range(3):
                a, b = [json.loads((DATA/str(cycle)/f"{case}{label}.json").read_text())
                        for label in "AB"]
                self.assertEqual(a["start_hash"], b["start_hash"])
                self.assertEqual(a["outputs"], b["outputs"])
                for row in (a, b):
                    self.assertTrue(row["protected"])
                    self.assertEqual(len(row["outputs"]), case)
                    self.assertEqual(row["cleaned"], case if row["arm"]=="B" else 0)
                    self.assertEqual(row["outputs"], list(reversed(row["approved"]))[:case])
                    self.assertIsNone(row["error"])
                    self.assertEqual(score(row)["residual"], 0)
                    self.assertEqual(len(row["requests"]), len(row["early"])+len(row["attempts"]))
