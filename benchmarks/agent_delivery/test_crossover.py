"""Local-only checks of the crossover artifacts and conservative scoring."""
from pathlib import Path
import json
import unittest

from cross_score import get_pairs, metrics
from replay import replay

FOLDER = Path(__file__).with_name("crossover")/"results"


class CrossoverTests(unittest.TestCase):
    def test_pairs_and_scope(self):
        self.assertEqual(len(list(get_pairs(FOLDER))), 6)
        for file in sorted(FOLDER.glob("*/*.json")):
            row = json.loads(file.read_text())
            self.assertTrue(row["skill_observed"], file)
            self.assertTrue(row["both_inspected"], file)
            outside = set(row["changed"]) - {"route.sql","receipt.sql"}
            self.assertEqual(row["error"], "scope" if outside else None, file)
            if outside:
                self.assertFalse(metrics(row)["success"])
                self.assertFalse(replay(file))
            self.assertTrue(replay(file, sql_only=True),file)

    def test_necessary_repeat_is_not_waste(self):
        row = json.loads((FOLDER/"0/0A.json").read_text())
        self.assertEqual(metrics(row)["excess"], 0)
        row["attempts"].insert(0,dict(row["attempts"][0],result="stale proof: route"))
        stats = metrics(row)
        self.assertEqual(stats["excess"],1)
        self.assertEqual(stats["dup_submit"],1)
        self.assertEqual(stats["stale"],1)
        self.assertEqual(stats["clean"],0)
