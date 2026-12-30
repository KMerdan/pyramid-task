"""Real CLI processes, synthetic provider, private disposable collection directory."""
import concurrent.futures
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import jsonschema

PLUGIN = Path(__file__).resolve().parents[1]
CLI = PLUGIN / "scripts/pyramid.py"
sys.path.insert(0, str(CLI.parent))
from pyramid_files import load_json, write_json


# Launch the normal CLI with a deterministic transport. Neither explicit nor
# automatic dispatch can contact a host. Lean verification is simulated too.
PROVIDER = """
import json, os, sys
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv.pop(1)).parent))
import pyramid, pyramid_cli_models, pyramid_stage_runner, pyramid_lean
from pyramid_errors import PyramidError
replies = json.loads(Path(os.environ['REPLIES']).read_text())
def worker(selection, prompt, project):
    reply = replies.pop(0)
    if reply == 'offline':
        raise PyramidError('PRIVATE-HOST offline')
    model = selection['model']
    return json.dumps(reply), dict(requested=model, effective=model,
                                   session='PRIVATE-SESSION-' + str(len(replies)), turn='PRIVATE-TURN')
pyramid_cli_models.run_worker = pyramid_stage_runner.run_worker = worker
pyramid_cli_models.available_models = lambda *_: [dict(label='fixture', value='PRIVATE-MODEL')]
pyramid_lean.executable = lambda: None
pyramid_lean.run_lean = lambda *args: None
sys.exit(pyramid.main())
"""


class ModelActivityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.files = Path(tmp.name).resolve()
        self.project = self.files / "PRIVATE-PROJECT"
        self.project.mkdir()
        self.usage = self.files / "PRIVATE-USAGE"
        self.replies = self.files / "replies"
        self.env = dict(os.environ, HOME=str(self.files), PYRAMID_USAGE="on",
                        PYRAMID_USAGE_DIR=str(self.usage), PYRAMID_TEXT_ESTIMATES="on",
                        REPLIES=str(self.replies), PYTHONDONTWRITEBYTECODE="1")
        self.policy = self.files / "policy"
        write_json(self.policy, {"host": "codex", "roles": dict.fromkeys(
            ("plan", "execute", "check", "advise"), "PRIVATE-MODEL")})
        self.plan = load_json(PLUGIN / "assets/example-plan.json")
        self.plan["plan_id"] = "PRIVATE-PLAN"
        self.instructions = self.files / "input"
        self.instructions.write_text("PRIVATE-PROMPT")
        self.node = "RESEARCH-101"

    def cli(self, *args, replies=None, code=0):
        command = [sys.executable, "-B"]
        if replies is not None:
            self.replies.write_text(json.dumps(replies))
            command += ["-c", PROVIDER]
        result = subprocess.run([*command, str(CLI), *map(str, args), "--project", str(self.project), "--json"],
                                env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(code, result.returncode, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def dispatch(self, name, replies, operation="plan", *args, code=0):
        extra = ["--policy", self.policy] if operation == "plan" else ["--node", self.node]
        return self.cli("models", "run", "--host", "codex", "--input", self.instructions,
                        "--operation", operation, "--output", self.files / name, *extra, *args,
                        replies=replies, code=code)

    def create(self, name):
        return self.cli("create", "--plan", self.files / name, "--actor", "PRIVATE-ACTOR",
                        "--mode", "greenfield")

    def report(self):
        report = self.cli("models", "activity")
        self.assertNotIn("PRIVATE-", json.dumps(report))
        jsonschema.validate(report, load_json(PLUGIN / "schemas/model-activity.schema.json"))
        return report

    def test_equal_publications_one_acceptance_and_receipt_replay(self):
        first = self.dispatch("first", [self.plan])["model_run"]
        second = self.dispatch("second", [self.plan])["model_run"]
        self.assertEqual(first["output_sha256"], second["output_sha256"])
        self.create("second")
        self.assertNotEqual(first.get("attempt"), second.get("attempt"))
        schema = load_json(PLUGIN / "schemas/model-run.schema.json")
        jsonschema.validate(first, schema)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(dict(first, attempt=dict(first["attempt"], schema="future-version")), schema)
        report = self.report()
        self.assertEqual(2, report["attempt_count"])
        self.assertEqual(1, report["result_count"])
        self.assertEqual(0, report["unlinked_count"])
        self.assertEqual({"published"}, {a["status"] for a in report["attempts"]})
        self.assertEqual(1, len({a["result_ref"] for a in report["attempts"]}))
        self.assertEqual(second["attempt"]["attempt_id"], report["results"][0]["attempt_id"])
        self.assertEqual("linked", report["results"][0]["provenance"])
        self.assertEqual(report, self.report())
        # Republish after acceptance. Reading the mutable receipt path would now misattribute it.
        self.dispatch("third", [self.plan])
        updated = self.report()
        self.assertEqual(3, updated["attempt_count"])
        self.assertEqual(report["results"], updated["results"])

    def test_missing_collection_never_backfills_legacy_receipt(self):
        self.env["PYRAMID_USAGE"] = "off"
        legacy = self.dispatch("plan", [self.plan])["model_run"]
        self.assertNotIn("attempt", legacy)
        jsonschema.validate(legacy, load_json(PLUGIN / "schemas/model-run.schema.json"))
        self.create("plan")
        self.env["PYRAMID_USAGE"] = "on"
        report = self.report()
        self.assertEqual((0, 1, 1), (report["attempt_count"], report["result_count"], report["unlinked_count"]))
        self.assertEqual("unlinked", report["results"][0]["provenance"])
        self.assertIsNone(report["results"][0]["attempt_id"])
        self.assertFalse(self.usage.exists())
        self.dispatch("same", [self.plan])
        self.assertEqual(report["results"], self.report()["results"])

    def test_unbound_failure_stays_unbound_and_other_project_stays_isolated(self):
        self.dispatch("failure", ["offline"], code=2)
        before = self.cli("models", "activity", "--unbound")
        self.assertIsNone(before["plan_ref"])
        self.assertEqual("failed", before["attempts"][0]["status"])
        self.assertIsNone(before["attempts"][0]["text_estimate"]["output"])
        self.dispatch("ok", [self.plan])
        self.create("ok")
        report = self.report()
        self.assertEqual(1, report["attempt_count"])
        self.assertEqual(before, self.cli("models", "activity", "--unbound"))
        self.project = self.files / "other"
        self.project.mkdir()
        self.dispatch("other-plan", [self.plan])
        self.create("other-plan")
        other = self.report()
        self.assertNotEqual(report["plan_ref"], other["plan_ref"])
        self.assertNotEqual(report["attempts"][0]["attempt_id"], other["attempts"][0]["attempt_id"])
        self.assertEqual(1, other["attempt_count"])
        self.assertEqual([], self.cli("models", "activity", "--unbound")["attempts"])

    def test_lean_repair_is_a_separate_attempt_and_retries_share_no_cost(self):
        from pyramid_lean import contract_text
        write_json(self.policy, dict(load_json(self.policy), lean=True))
        formulas = {key.split("/")[-1]: "!access auth" for group in contract_text(self.plan).values()
                    for key in group}
        key = next(iter(contract_text(self.plan)["outcomes"])).split("/")[-1]
        value = formulas.pop(key)
        self.dispatch("repair", [{"candidate": self.plan, "formulas": formulas}, {key: value}])
        self.create("repair")
        report = self.report()
        self.assertEqual((2, 1), (report["attempt_count"], report["result_count"]))
        fix, original = report["attempts"]
        self.assertEqual(("request", "returned", None),
                         (original["kind"], original["status"], original["parent_attempt_id"]))
        self.assertEqual(("repair", "published", original["attempt_id"]),
                         (fix["kind"], fix["status"], fix["parent_attempt_id"]))
        self.assertEqual(fix["attempt_id"], report["results"][0]["attempt_id"])
        self.assertEqual((len(json.dumps({key: value}).encode()) + 3) // 4, fix["text_estimate"]["output"])
        self.assertGreater(original["text_estimate"]["input"], fix["text_estimate"]["input"])

    def start_work(self):
        self.dispatch("candidate-" + self.project.name, [self.plan])
        self.create("candidate-" + self.project.name)
        return self.cli("take", "--node", self.node, "--actor", "worker", "--full")["packet"]

    def test_failed_work_context_retry_same_output_and_cached_check(self):
        packet = self.start_work()
        handoff = self.files / "handoff"
        draft = load_json(PLUGIN / "assets/example-handoff-draft.json")
        draft["progress"] = ["PRIVATE-NOTE " + "近" * 100 for _ in range(88)]
        write_json(handoff, draft)
        self.cli("pause", "--node", self.node, "--actor", "worker", "--reason", "pause", "--handoff", handoff)
        self.cli("resume", "--node", self.node, "--actor", "worker")
        budget = ("--context-bytes", 16000)
        context = self.cli("models", "context", "--host", "codex", "--operation", "work", "--node",
                           self.node, *budget)
        entry = next(e for e in context["background"] if e["source"].endswith("#/progress"))
        self.assertNotIn("value", entry)
        request = {"status": "needs_context", **entry, "index": 61}
        result = {"schema": "agent-result-v1", "task": self.node, "outcome": "implemented",
                  "changed_files": [], "checks": [], "discovered_risks": [], "suggested_graph_changes": [],
                  "acceptance_evidence": [{"criterion": c["id"], "result": "passed", "reference": "PRIVATE-ANSWER"}
                                          for c in packet["acceptance_criteria"]]}
        self.dispatch("bad", ["offline"], "work", *budget, code=2)
        self.dispatch("first", [result], "work", *budget)
        receipt = self.dispatch("retry", [request, result], "work", *budget)["model_run"]
        before = self.report()
        self.assertEqual((5, 1), (before["attempt_count"], before["result_count"]))
        retry, parent, first, failed, _ = before["attempts"]
        self.assertEqual(("work", "advise", "failed"), (failed["operation"], failed["role"], failed["status"]))
        self.assertIsNone(failed["text_estimate"]["output"])
        self.assertEqual(("context_retry", parent["attempt_id"]), (retry["kind"], retry["parent_attempt_id"]))
        self.assertNotEqual(first["attempt_id"], retry["attempt_id"])
        self.assertEqual(first["result_ref"], retry["result_ref"])
        self.assertEqual(retry["attempt_id"], receipt["attempt"]["attempt_id"])
        self.assertEqual("returned", parent["status"])
        self.assertEqual(2, self.cli("inspect", "--status", self.node)["model_activity"]["work"])
        evidence = {"schema": "audit-result-v1", "target": self.node, "result": "pass",
                    "checks": [{"id": "check", "result": "passed", "evidence": ["fixture"]}],
                    "affected_claims": [self.node], "recommended_action": "advance"}
        update = self.cli("update", "--node", self.node, "--actor", "worker", "--status", "implemented",
                          "--result", self.files / "retry", "--full", replies=[evidence])
        self.assertEqual(receipt, update["event"]["payload"]["model_run"])
        self.assertEqual("ready", update["stage_checks"][0]["status"])
        accepted = self.report()
        self.assertEqual((6, 2), (accepted["attempt_count"], accepted["result_count"]))
        self.assertIn(retry["attempt_id"], {r["attempt_id"] for r in accepted["results"]})
        # A saved Check receipt is replayed on a real CLI path without another request.
        again = self.cli("models", "pending-checks", "--host", "codex", replies=[])
        self.assertEqual(update["stage_checks"], again["stage_checks"])
        self.assertEqual(accepted, self.report())
        for path in self.usage.glob("*"):
            self.assertNotIn(b"PRIVATE-", path.read_bytes())

    def test_on_off_and_unavailable_keep_native_state_and_errors(self):
        comparisons = []
        for mode in ("on", "off", "unavailable"):
            self.project = self.files / mode
            self.project.mkdir()
            store = self.files / ("usage-" + mode)
            if mode == "unavailable":
                store.write_text("blocked")
            self.env.update(PYRAMID_USAGE="off" if mode == "off" else "on", PYRAMID_USAGE_DIR=str(store),
                            PYRAMID_TEXT_ESTIMATES="off")
            packet = self.start_work()
            failed = self.dispatch("failed-" + mode, ["offline"], "work", code=2)
            receipt = self.dispatch("ok-" + mode, [{"draft": "PRIVATE-ANSWER"}], "work")["model_run"]
            view = self.cli("inspect", "--status", self.node)
            comparisons.append((packet["model_route"], failed, receipt["observation"], view["model_activity"],
                                view["execution"], view["verification"], view["context"]["graph_version"]))
            report = self.report()
            if mode == "off":
                self.assertEqual(0, report["attempt_count"])
                self.assertFalse(store.exists())
            elif mode == "on":
                self.assertEqual(3, report["attempt_count"])
                self.assertTrue(all(row["text_estimate"] is None for row in report["attempts"]))
                native = subprocess.run([sys.executable, "-B", str(CLI), "inspect", "--usage", "--json"],
                                        env=self.env, text=True, capture_output=True, check=True)
                counts = json.loads(native.stdout)["totals"]
                self.assertEqual((6, 1), (counts["invocations"], counts["failed"]))
            else:
                self.assertEqual("unavailable", report["status"])
                self.assertIsNone(report["attempt_count"])
                self.assertEqual("blocked", store.read_text())
            if mode != "on":
                self.assertEqual(1, report["unlinked_count"])
                self.assertNotIn("attempt", receipt)
        self.assertEqual(comparisons, [comparisons[0]] * 3)

    def test_assessment_is_unbound_and_preflight_makes_no_request(self):
        self.cli("models", "preflight", "--host", "codex", "--operation", "plan",
                 "--policy", self.policy, "--input", self.instructions, replies=[])
        self.assertFalse((self.usage / "model-activity.sqlite3").exists())
        advice = {"areas": [{"id": "REQ-001", "scope": "example", "mode": "off", "reason": "manual",
                             "alternative": "review"}], "pros": ["private"], "cons": ["limited"]}
        flags = [flag for role in ("plan", "execute", "check", "advise") for flag in ("--" + role, "PRIVATE-MODEL")]
        select = ["models", "select", "--host", "codex", *flags, "--input", self.instructions]
        empty = self.files / "empty"
        empty.write_text(" ")
        self.cli(*select[:-1], empty, "--output", self.files / "bad-brief", replies=[], code=2)
        self.cli(*select, "--lean", "off", "--output", self.files / "bypass", replies=[])
        self.assertFalse((self.usage / "model-activity.sqlite3").exists())
        comparisons = []
        for mode in ("on", "off", "unavailable"):
            store = self.files / ("usage-" + mode)
            if mode == "unavailable":
                store.write_text("blocked")
            self.env.update(PYRAMID_USAGE="off" if mode == "off" else "on", PYRAMID_USAGE_DIR=str(store))
            assessed = self.files / ("assessment-" + mode)
            selected = self.cli(*select, "--output", assessed, replies=[advice])
            failure = self.cli(*select, "--output", self.files / "offline", replies=["offline"], code=2)
            confirmed = self.cli("models", "confirm", "--host", "codex", "--input", self.instructions,
                                 "--assessment", assessed, "--choice", "off", "--output", self.files / ("policy-" + mode),
                                 replies=[])
            comparisons.append((selected, failure, confirmed))
            if mode == "off":
                self.assertFalse(store.exists())
            if mode != "on":
                continue
            report = self.cli("models", "activity", "--unbound")
            schema = load_json(PLUGIN / "schemas/model-activity.schema.json")
            jsonschema.validate(report, schema)
            self.assertEqual((2, 0), (report["attempt_count"], report["result_count"]))
            self.assertEqual(["failed", "returned"], [r["status"] for r in report["attempts"]])
            for row in report["attempts"]:
                self.assertEqual(("assess", "plan", None), (row["operation"], row["role"], row["result_ref"]))
            with self.assertRaises(jsonschema.ValidationError):
                jsonschema.validate(dict(report, plan_ref="0" * 64), schema)
            self.start_work()
            self.assertEqual(report, self.cli("models", "activity", "--unbound"))
            self.assertEqual(1, self.report()["attempt_count"])
        self.assertEqual(comparisons, [comparisons[0]] * 3)

    def test_parallel_equal_requests_and_truncation_do_not_collapse_attempts(self):
        self.start_work()
        # Use a separate transport file per process. Selection and output are identical.
        def dispatch(i):
            env = dict(self.env, REPLIES=str(self.files / f"reply-{i}"))
            Path(env["REPLIES"]).write_text('[{"draft":"same"}]')
            submitted = subprocess.run([sys.executable, "-B", "-c", PROVIDER, str(CLI), "models", "run",
                                         "--project", str(self.project), "--host", "codex", "--input",
                                         str(self.instructions), "--output", str(self.files / f"parallel-{i}"),
                                         "--node", self.node, "--operation", "work", "--json"],
                                        env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(0, submitted.returncode, submitted.stderr + submitted.stdout)
            return json.loads(submitted.stdout)["model_run"]["attempt"]["attempt_id"]

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as executor:
            self.assertEqual(4, len(set(executor.map(dispatch, range(4)))))
        # Exercise the same recorder 46 more times without paying for 46 CLI startups.
        from pyramid_model_activity import Attempts
        with patch.dict(os.environ, self.env):
            for _ in range(46):
                with Attempts(lambda *_: ("text", {}), "work") as worker:
                    worker({"role": "advise", "plan_id": self.plan["plan_id"]}, "input", self.project)
        report = self.report()
        self.assertEqual((51, 50, True), (report["attempt_count"], len(report["attempts"]), report["truncated"]))
        self.assertEqual(50, len({row["attempt_id"] for row in report["attempts"]}))
        self.assertEqual(1, report["result_count"])
        self.assertEqual(0, report["unlinked_count"])

    def test_unknown_version_corrupt_rows_read_only_and_collection_recovery(self):
        self.start_work()
        db = self.usage / "model-activity.sqlite3"
        self.assertEqual(0o600, db.stat().st_mode & 0o777)
        with sqlite3.connect(db) as conn:
            conn.execute("PRAGMA user_version=2")
        before = db.read_bytes()
        self.dispatch("while-unavailable", [{"draft": "yes"}], "work")
        self.assertEqual("unavailable", self.report()["status"])
        self.assertEqual(before, db.read_bytes())
        with sqlite3.connect(db) as conn:
            conn.execute("PRAGMA user_version=1")
        self.dispatch("after-recovery", [{"draft": "yes"}], "work")
        self.env["PYRAMID_USAGE"] = "off"
        self.assertEqual(2, self.report()["attempt_count"])
        with sqlite3.connect(db) as conn:
            conn.execute("UPDATE attempts SET role='PRIVATE-SECRET' WHERE operation='work'")
            conn.execute("UPDATE attempts SET receipt_ref=? WHERE operation='plan'", ("0" * 64,))
        def inventory():
            return {p: (p.stat().st_mtime_ns, p.read_bytes()) for root in (self.usage, self.project)
                    for p in root.rglob("*") if p.is_file()}
        before = inventory()
        report = self.report()
        self.assertEqual(before, inventory())
        self.assertEqual("partial", report["status"])
        self.assertEqual((1, 1), (report["attempt_count"], report["unlinked_count"]))
        self.assertIsNone(report["results"][0]["attempt_id"])
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(dict(report, prompt="PRIVATE-SECRET"), load_json(
                PLUGIN / "schemas/model-activity.schema.json"))

    def test_ambiguous_store_failure_does_not_retry_worker_or_publish_wrong_parent(self):
        import pyramid_model_activity as activity
        calls = []
        def worker(*_):
            calls.append(True)
            return "text", {}
        store = activity._store
        def uncertain(row):
            store(row)
            raise OSError("after commit")
        selection = {"role": "plan"}
        with patch.dict(os.environ, self.env), patch.object(activity, "_store", side_effect=uncertain):
            with activity.Attempts(worker, "plan") as send:
                send(selection, "request", self.project)
                self.assertIsNone(send.reference())
                with patch.object(activity.secrets, "token_hex", side_effect=OSError("no identity")):
                    send(selection, "repair", self.project, kind="repair")
                self.assertIsNone(send.reference())
        self.assertEqual(2, len(calls))
        result = self.cli("models", "activity", "--unbound")
        self.assertEqual(1, result["attempt_count"])
        self.assertEqual("returned", result["attempts"][0]["status"])

    def test_external_wal_or_redirect_does_not_create_sqlite_sidecars(self):
        self.start_work()
        db = self.usage / "model-activity.sqlite3"
        conn = sqlite3.connect(db)
        try:
            self.assertEqual(("wal",), conn.execute("PRAGMA journal_mode=WAL").fetchone())
        finally:
            conn.close()
        names = set(self.usage.iterdir())
        report = self.report()
        self.assertEqual(names, set(self.usage.iterdir()))
        self.assertEqual("unavailable", report["status"])
        moved = self.files / "other.db"
        db.rename(moved)
        db.symlink_to(moved)
        before = moved.read_bytes()
        self.assertEqual("unavailable", self.report()["status"])
        self.dispatch("redirected", [{"draft": "private"}], "work")
        self.assertEqual(before, moved.read_bytes())

    def test_invalid_output_is_failed_without_publication_and_recovery_can_succeed(self):
        self.start_work()
        self.dispatch("rejected", [["PRIVATE-ANSWER"]], "work", code=2)
        self.assertFalse((self.files / "rejected").exists())
        failed = self.report()["attempts"][0]
        self.assertEqual(("failed", None), (failed["status"], failed["result_ref"]))
        self.assertGreater(failed["text_estimate"]["output"], 0)
        self.dispatch("recovered", [{"draft": "PRIVATE-ANSWER"}], "work")
        report = self.report()
        self.assertEqual((3, 1), (report["attempt_count"], report["result_count"]))
        self.assertEqual("published", report["attempts"][0]["status"])
        self.assertEqual(failed, report["attempts"][1])

    def test_unresolvable_usage_path_does_not_hide_worker_errors(self):
        import argparse
        import contextlib
        import io
        import pyramid_model_activity as activity
        import pyramid_usage
        from pyramid_errors import PyramidError
        def worker(*_):
            raise PyramidError("original")
        args = argparse.Namespace(command="models", action="run")
        with patch.dict(os.environ, self.env), contextlib.redirect_stderr(io.StringIO()), \
                patch.object(pyramid_usage, "usage_path", side_effect=RuntimeError("unavailable")), \
                patch.object(activity, "usage_path", side_effect=RuntimeError("unavailable")):
            self.assertIsNone(pyramid_usage.UsageRecorder.start(args, "test"))
            self.assertEqual("unavailable", pyramid_usage.usage_report([])["status"])
            with self.assertRaisesRegex(PyramidError, "original"):
                with activity.Attempts(worker, "plan") as send:
                    send({"role": "plan"}, "input", self.project)
            self.assertFalse(self.usage.exists())
