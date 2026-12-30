"""C05 boundaries: a link needs the same checkout, the same receipt and a private store."""
from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import test_model_activity as fixture
import pyramid_model_activity as activity
from pyramid_files import load_json, write_json
from pyramid_storage import load_project

# The fixture class has tests of its own. Reuse only its helpers.
Helpers = type("Helpers", (), {name: value for name, value in vars(fixture.ModelActivityTests).items()
                               if not name.startswith(("test_", "__"))})


class ModelActivityBoundaryTests(Helpers, unittest.TestCase):
    def setUp(self):
        fixture.ModelActivityTests.setUp(self)
        self.dispatch("plan", [self.plan])
        self.create("plan")
        self.store = self.usage / "model-activity.sqlite3"
        self.accepted = self.report()
        self.assertEqual((1, 1, 0), self.counts(self.accepted, "available"))

    def counts(self, report, status):
        self.assertEqual(status, report["status"])
        return report["attempt_count"], report["result_count"], report["unlinked_count"]

    def test_a_copy_in_place_of_the_original_inherits_no_attempt(self):
        original = self.files / "PRIVATE-ORIGINAL"
        self.project.rename(original)
        shutil.copytree(original, self.project)
        self.assertEqual((0, 1, 1), self.counts(self.report(), "partial"))
        shutil.rmtree(self.project)
        original.rename(self.project)
        self.assertEqual(self.accepted, self.report())

    def test_a_row_that_differs_from_the_accepted_receipt_is_not_linked(self):
        saved = self.store.read_bytes()
        for column, value in dict(result_ref="0" * 64, receipt_ref="0" * 64, operation="work", role="execute").items():
            with self.subTest(column=column):
                with closing(sqlite3.connect(self.store)) as conn, conn:
                    conn.execute(f"UPDATE attempts SET {column}=?", (value,))
                self.assertEqual((1, 1, 1), self.counts(self.report(), "partial"))
                self.store.write_bytes(saved)

    def test_a_linked_store_is_neither_read_nor_written(self):
        target = self.files / "elsewhere.sqlite3"
        for link in (os.symlink, os.link):
            with self.subTest(link=link.__name__):
                self.store.rename(target)
                link(target, self.store)
                before = target.read_bytes()
                self.dispatch(link.__name__, [self.plan])
                self.assertEqual((None, 1, 1), self.counts(self.report(), "unavailable"))
                self.assertEqual(before, target.read_bytes())
                self.store.unlink()
                target.rename(self.store)

    def test_conflicting_or_misplaced_receipts_are_never_linked(self):
        paths, plan, state = load_project(self.project)
        event = load_json(next(paths["events"].glob("*.json")))
        receipt = {key: value for key, value in event["payload"]["model_run"].items() if key != "attempt"}
        legacy = dict(event, payload={"model_run": receipt})

        def summary(*events):
            folder = Path(tempfile.mkdtemp(dir=self.files))
            for index, value in enumerate(events):
                write_json(folder / f"{index}.json", value)
            with patch.dict(os.environ, self.env):
                return activity.activity_summary(dict(paths, events=folder), plan, state)

        self.assertEqual((1, 1, 0), self.counts(summary(event), "available"))
        for events in ((event, legacy), (legacy, event)):
            self.assertEqual((1, 1, 1), self.counts(summary(*events), "partial"))
        self.assertEqual((1, 0, 0), self.counts(summary(dict(event, type="task.implemented")), "partial"))
