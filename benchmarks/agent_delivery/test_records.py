"""Validate anonymized session evidence without launching Codex."""
import json
from pathlib import Path
import unittest

from run import FILE, NODES, sha
from score import pairs, summarize

DATA = Path(__file__).with_name("results")


class AgentDeliveryTests(unittest.TestCase):
    def test_identity_and_outputs(self):
        for labels in (("A","B"), ("A","B2")):
            self.assertEqual(len(list(pairs(DATA, labels))),6)
        threads = set()
        for path in DATA.glob("*.json"):
            row = json.loads(path.read_text())
            threads.add(row["thread_hash"])
            self.assertEqual(row["approved"], [sha(row["sql"][FILE[n]].encode()) for n in NODES])
            self.assertTrue(all(q[1]==0 for q in row["queries"]))
            for attempt in row["attempts"]:
                if attempt["result"]=="RELEASED":
                    self.assertTrue(all(ok or action=="RUN"
                                        for ok,action in zip(attempt["valid"],attempt["actions"])))
        self.assertEqual(len(threads),18)

    def test_rework_counters_keep_first_probe_free(self):
        row = json.loads((DATA/"0A.json").read_text())
        row["tests"] = [{"mode":"route","digest":d} for d in ("first","first","repaired")]
        row["attempts"].insert(0,dict(row["attempts"][0],result="stale proof: route",redundant=1))
        scores = summarize(row)
        for key in ("dup_test","dup_submit","stale","redundant"):
            self.assertEqual(scores[key],1)
        self.assertEqual(scores["first"],0)
