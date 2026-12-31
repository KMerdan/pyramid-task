"""Simulate only the single-turn app-server stream. No live model or session input."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

import jsonschema

import test_model_activity as fixture
import pyramid_model_activity as activity
from pyramid_errors import PyramidError
from pyramid_model_hosts import _codex_turn
from pyramid_snapshot import Unsupported, activity_view

THREAD, TURN = "PRIVATE-THREAD", "PRIVATE-TURN"
COUNTS = dict(inputTokens=120, cachedInputTokens=11, outputTokens=34, reasoningOutputTokens=7, totalTokens=154)
EXPECTED = dict(source="codex_app_server", turns=1, input_tokens=120, cached_input_tokens=11,
                output_tokens=34, reasoning_output_tokens=7, total_tokens=154)


def update(total=COUNTS, thread=THREAD, turn=TURN):
    usage = dict(total=total, last=dict(COUNTS, inputTokens=1, totalTokens=35), extra="PRIVATE-METADATA")
    return dict(method="thread/tokenUsage/updated", params=dict(threadId=thread, turnId=turn, tokenUsage=usage))


def worker(*events, early=(), status="completed", **metadata):
    def rpc(method, params, observe=None):
        if method == "config/read":
            return {"config": {}}
        if method == "thread/start":
            assert params["ephemeral"] is True
            return {"thread": dict(id=THREAD, **metadata), "model": "PRIVATE-MODEL"}
        assert method == "turn/start"
        for event in early:
            observe(event)
        return {"turn": {"id": TURN}}

    def execute(selection, prompt, project):
        item = dict(type="agentMessage", text="PRIVATE-ANSWER")
        reply = dict(method="item/completed", params=dict(threadId=THREAD, turnId=TURN, item=item))
        end = dict(method="turn/completed", params=dict(threadId=THREAD, turn=dict(id=TURN, status=status)))
        stream = Mock(rpc=rpc)
        stream.receive.side_effect = [*events, reply, end]
        return _codex_turn(stream, selection["model"], prompt, project)

    return execute


class WorkerUsageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Path(tmp.name).resolve()
        self.store = self.project / "usage" / "model-activity.sqlite3"
        env = patch.dict(os.environ, PYRAMID_USAGE_DIR=str(self.store.parent), PYRAMID_USAGE="on",
                         PYRAMID_TEXT_ESTIMATES="off")
        env.start()
        self.addCleanup(env.stop)
        self.paths = {"root": self.project, "events": self.project / "empty"}
        self.plan = {"plan_id": "PRIVATE-PLAN"}
        self.selection = dict(self.plan, role="execute", host="codex", model="PRIVATE-MODEL")

    def report(self):
        return activity.activity_summary(self.paths, self.plan, {})

    def run_turn(self, *events, **options):
        with activity.Attempts(worker(*events, **options), "work") as dispatch:
            answer, observed = dispatch(self.selection, "PRIVATE-PROMPT", self.project)
            self.assertEqual("PRIVATE-ANSWER", answer)
            self.assertEqual(dict(session=THREAD, turn=TURN, requested="PRIVATE-MODEL", effective="PRIVATE-MODEL"),
                             observed)
            return dispatch

    def test_latest_matching_total_replaces_updates_and_publication_is_idempotent(self):
        dispatch = self.run_turn(update(), update(), update(None, turn="other"), update(None, thread="other"),
                                 early=[update(dict(COUNTS, outputTokens=20, totalTokens=140))])
        receipt = dict(binding=self.selection, output_sha256="a" * 64)
        dispatch.published(receipt)
        dispatch.published(receipt)
        report = self.report()
        self.assertEqual(EXPECTED, report["worker_usage"])
        self.assertEqual(EXPECTED, activity_view(report)["worker_usage"])
        self.assertEqual("published", report["attempts"][0]["status"])
        self.assertIsNone(report["attempts"][0]["text_estimate"])
        self.assertNotIn("PRIVATE-", json.dumps(report))
        self.assertNotIn(b"PRIVATE-", self.store.read_bytes())
        other = activity.activity_summary(self.paths, {"plan_id": "another"}, {})
        self.assertNotIn("worker_usage", other)
        self.assertNotIn("worker_usage", activity.activity_summary(self.paths, None, None))

    def test_absent_invalid_unrelated_or_failed_updates_never_estimate_a_total(self):
        self.run_turn()
        self.run_turn(update(turn="other"), update(thread="other"))
        self.run_turn(update(), ephemeral=False)
        self.run_turn(update(), turns=[{"id": "previous"}])
        self.run_turn(dict(method="thread/tokenUsage/updated", params=None))
        for bad in (None, {}, [], dict(COUNTS, totalTokens=155), dict(COUNTS, cachedInputTokens=121),
                    dict(COUNTS, reasoningOutputTokens=35), dict(COUNTS, reasoningOutputTokens=-1),
                    dict(COUNTS, reasoningOutputTokens=True), dict(COUNTS, reasoningOutputTokens=1.0),
                    dict(COUNTS, inputTokens=2**63, totalTokens=2**63 + 34)):
            self.run_turn(update(), update(bad))
        with self.assertRaises(PyramidError):
            self.run_turn(update(), status="failed")
        self.assertNotIn("worker_usage", self.report())
        self.run_turn(early=[update()])
        self.assertEqual(EXPECTED, self.report()["worker_usage"])

    def test_retry_and_rejected_output_keep_only_completed_measured_turns(self):
        with self.assertRaisesRegex(PyramidError, "rejected"):
            with activity.Attempts(worker(update()), "work") as dispatch:
                dispatch(self.selection, "one", self.project)
                dispatch.worker = worker()
                dispatch(self.selection, "two", self.project, kind="context_retry")
                dispatch.worker = worker(update())
                dispatch(self.selection, "three", self.project, kind="repair")
                raise PyramidError("output rejected")
        report = self.report()
        self.assertEqual(3, report["attempt_count"])
        self.assertEqual("failed", report["attempts"][0]["status"])
        self.assertEqual(2, report["worker_usage"]["turns"])
        self.assertEqual(308, report["worker_usage"]["total_tokens"])

    def test_explicit_zero_is_distinct_from_unknown_and_collection_failures_leave_no_measurement(self):
        with patch.object(activity, "_store", side_effect=sqlite3.OperationalError):
            self.run_turn(update())
        self.assertFalse(self.store.exists())
        self.run_turn(update(dict.fromkeys(COUNTS, 0)))
        measurement = self.report()["worker_usage"]
        self.assertEqual(1, measurement["turns"])
        self.assertEqual(0, measurement["total_tokens"])

    def test_disabled_collection_legacy_database_and_estimates(self):
        with patch.dict(os.environ, PYRAMID_USAGE="off"):
            self.run_turn(update())
        self.assertFalse(self.store.exists())
        with patch.dict(os.environ, PYRAMID_TEXT_ESTIMATES="on"):
            self.run_turn()
        legacy = self.store.read_bytes()
        report = self.report()
        self.assertNotIn("worker_usage", report)
        self.assertIsNotNone(report["attempts"][0]["text_estimate"])
        self.assertEqual(legacy, self.store.read_bytes())
        self.run_turn(update())
        with patch.dict(os.environ, PYRAMID_USAGE="0"):
            self.run_turn(update())
            self.assertEqual(2, self.report()["attempt_count"])
            self.assertEqual(EXPECTED, self.report()["worker_usage"])

    def test_summary_uses_the_scan_limit_and_rejects_corrupt_counters(self):
        for _ in range(3):
            self.run_turn(update())
        with patch.object(activity, "LIMIT", 1):
            report = self.report()
            self.assertEqual(1, len(report["attempts"]))
            self.assertEqual(3, report["worker_usage"]["turns"])
            self.assertTrue(report["truncated"])
        with patch.object(activity, "SCAN_LIMIT", 2):
            report = self.report()
            self.assertEqual("partial", report["status"])
            self.assertTrue(report["truncated"])
            self.assertEqual(2, report["worker_usage"]["turns"])
            self.assertEqual(308, report["worker_usage"]["total_tokens"])
        with closing(sqlite3.connect(self.store)) as db, db:
            db.execute("UPDATE codex_usage SET cached_input_tokens=999")
        report = self.report()
        self.assertEqual("partial", report["status"])
        self.assertEqual(3, report["attempt_count"])
        self.assertNotIn("worker_usage", report)

    def test_snapshot_accepts_only_consistent_bounded_counters_and_no_metadata(self):
        self.run_turn(update())
        report = self.report()
        for change in (dict(turns=2), dict(turns=0), dict(turns=True), dict(source="estimate"),
                       dict(total_tokens=153), dict(cached_input_tokens=121), dict(reasoning_output_tokens=35),
                       dict(input_tokens=2**53, total_tokens=2**53 + 34)):
            with self.subTest(change=change), self.assertRaises(Unsupported):
                activity_view(dict(report, worker_usage=dict(EXPECTED, **change)))
        view = activity_view(dict(report, worker_usage=dict(EXPECTED, metadata="PRIVATE-METADATA")))
        self.assertEqual(EXPECTED, view["worker_usage"])


class WorkerSnapshotTests(unittest.TestCase):
    def test_existing_accepted_receipt_and_measured_worker_share_read_only_cli_snapshot(self):
        case = fixture.ModelActivityTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.dispatch("plan", [case.plan])
        case.create("plan")
        self.assertNotIn("worker_usage", case.report())
        previous = case.cli("inspect", "--snapshot")
        with patch.dict(os.environ, case.env), activity.Attempts(worker(update()), "work") as dispatch:
            selection = dict(plan_id=case.plan["plan_id"], role="execute", host="codex", model="PRIVATE-MODEL")
            dispatch(selection, "PRIVATE-PROMPT", case.project)
        store = case.usage / "model-activity.sqlite3"
        before = store.read_bytes()
        report = case.report()
        snap = case.cli("inspect", "--snapshot")
        self.assertEqual(before, store.read_bytes())
        self.assertEqual((2, 1, 0), (report["attempt_count"], report["result_count"], report["unlinked_count"]))
        self.assertEqual(EXPECTED, report["worker_usage"])
        self.assertEqual(EXPECTED, snap["activity"]["worker_usage"])
        self.assertNotEqual(previous["revisions"]["activity"], snap["revisions"]["activity"])
        self.assertEqual(previous["cursor"], snap["cursor"])
        jsonschema.validate(snap, fixture.load_json(fixture.PLUGIN / "schemas/snapshot.schema.json"))
