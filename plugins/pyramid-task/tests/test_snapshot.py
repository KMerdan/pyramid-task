"""Exercise the versioned observer through real CLI processes in disposable projects."""
from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import jsonschema
import test_runtime as rt
import test_verification
import pyramid
import pyramid_snapshot as views
import pyramid_snapshot_io as reader
from pyramid_files import project_lock, project_paths
from pyramid_storage import event_chain_validation_errors

PLUGIN = rt.PLUGIN_ROOT
CLI = [sys.executable, "-B", str(PLUGIN / "scripts/pyramid.py")]
NODE = "RESEARCH-101"
MARKER = "private-snapshot-fixture"
SCHEMA = json.loads((PLUGIN / "schemas/snapshot.schema.json").read_text())
VALIDATOR = jsonschema.Draft202012Validator(SCHEMA, format_checker=jsonschema.FormatChecker())



def inventory(root):
    return {str(p.relative_to(root)): (p.stat().st_mtime_ns,
            hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None)
            for p in root.rglob("*")}


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.root = self.home / "project"
        self.env = dict(os.environ, HOME=str(self.home), PYRAMID_USAGE="off",
                        PYTHONDONTWRITEBYTECODE="1", PYRAMID_USAGE_DIR=str(self.home / "usage"),
                        PYRAMID_CHECKPOINT_DIR=str(self.home / "private"))
        isolate = patch.dict(os.environ, self.env)
        isolate.start()
        self.addCleanup(isolate.stop)
        self.plan = json.loads((PLUGIN / "assets/example-plan.json").read_text())
        self.plan["title"] = MARKER

    def write(self, name, data):
        path = self.home / name
        path.write_text(json.dumps(data))
        return path

    def command(self, *args):
        return [*CLI, *map(str, args), "--project", str(self.root), "--json"]

    def cli(self, *args, code=0):
        result = subprocess.run(self.command(*args), env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(code, result.returncode, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def create(self):
        self.cli("create", "--plan", self.write("plan.json", self.plan),
                 "--actor", MARKER, "--mode", "greenfield")

    def checked(self, snap):
        VALIDATOR.validate(snap)
        body = json.dumps(snap, ensure_ascii=False, indent=2)
        self.assertLessEqual(len(body.encode()) + 1, 65536)
        for marker in (MARKER, "GUARD-", str(self.home), "recommended_first_action",
                       "command", "notes", "prompt", "actor", "payload", "owner"):
            self.assertNotIn(marker, body)
        return snap

    def snapshot(self, *args, code=0):
        before = inventory(self.home), inventory(self.root)
        data = self.cli("inspect", "--snapshot", *args, code=code)
        self.assertEqual(before, (inventory(self.home), inventory(self.root)))
        return self.checked(data)

    def compare(self):
        valid = self.cli("validate")
        self.assertTrue(valid["valid"])
        status = self.cli("inspect", "--status", "--full")
        cont = self.cli("inspect", "--continuation")
        frontier = self.cli("inspect", "--parallel-ready")
        snap = self.snapshot()
        self.assertEqual("ok", snap["state"])
        for report in (valid, status, cont, frontier):
            self.assertEqual(report["context"], snap["context"])
        self.assertEqual(snap["status"], {key: status[key] for key in snap["status"]})
        self.assertEqual(status["closure_ready"], snap["readiness"]["closure_ready"])
        self.assertEqual(len(status["closure_blockers"]), snap["readiness"]["closure_blockers"])
        if status["focus"]:
            focus = snap["readiness"]["focus"]
            actual = self.cli("inspect", "--audit-readiness", focus["target"])
            self.assertEqual(actual["context"], snap["context"])
            self.assertEqual(focus["ready"], actual["ready"])
            self.assertEqual(focus["blockers"], len(actual["blockers"]))
        else:
            self.assertIsNone(snap["readiness"]["focus"])
        self.assertEqual(snap["continuation"]["authority"], cont["authority"])
        self.assertEqual(len(snap["continuation"]["nodes"]), len(cont["nodes"]))
        for row, actual in zip(snap["continuation"]["nodes"], cont["nodes"]):
            self.assertEqual(row, {k: actual[k] if k != "has_handoff" else bool(actual["handoff_id"])
                                   for k in row})
        for key in ("max_agents", "candidate_count", "parallel_task_count"):
            self.assertEqual(frontier[key], snap["frontier"][key])
        self.assertEqual(snap["frontier"]["serial"], [row["task"] for row in frontier["serial_tasks"]])
        self.assertEqual(len(frontier["groups"]), len(snap["frontier"]["groups"]))
        for row, actual in zip(snap["frontier"]["groups"], frontier["groups"]):
            self.assertEqual(row, {key: actual[key] for key in row})
        if "line_coverage" in status:
            for key in ("scope", "minimum", "applicability", "current", "historical"):
                self.assertEqual(status["line_coverage"][key], snap["evidence"]["line_coverage"][key])
        return snap

    def take(self):
        self.cli("take", "--actor", MARKER, "--node", NODE)

    def release(self):
        self.cli("update", "--actor", MARKER, "--node", NODE, "--status", "release")

    def test_cli_snapshot(self):
        jsonschema.Draft202012Validator.check_schema(SCHEMA)
        self.assertEqual(set(SCHEMA["$defs"]["event"]["properties"]["type"]["enum"]), views.EVENT_TYPES)
        self.create()
        snap = self.compare()
        self.assertEqual(snap["schema"], "pyramid-snapshot-v1")
        self.assertFalse(snap["capabilities"]["proofs"])
        self.assertFalse(snap["events"] or snap["has_more"])
        self.assertTrue(snap["cursor"])
        if not snap["capabilities"]["activity"]:
            self.assertEqual(snap["activity"]["status"], "unsupported")
            self.assertIsNone(snap["activity"]["attempt_count"])
        self.assertFalse(VALIDATOR.is_valid(dict(snap, schema="unknown")))
        self.assertFalse(VALIDATOR.is_valid(dict(snap, status=dict(snap["status"], note=MARKER))))
        self.assertFalse(VALIDATOR.is_valid(dict(snap, state="stale")))

    def test_parallel_then_paused(self):
        self.plan["edges"] = [e for e in self.plan["edges"]
                              if (e["from"], e["to"]) != ("CONTRACT-102", NODE)]
        self.plan["edges"].append({"from": "GATE-290", "to": NODE, "type": "validation-requires"})
        next(n for n in self.plan["nodes"] if n["id"] == "CONTRACT-102")["wave"] = 0
        self.create()
        self.assertTrue(self.compare()["frontier"]["groups"])
        self.assertFalse(self.snapshot("--max-agents", "1")["frontier"]["groups"])
        self.take()
        draft = json.loads((PLUGIN / "assets/example-handoff-draft.json").read_text())
        draft.update(summary=MARKER, recommended_first_action=MARKER)
        self.cli("pause", "--actor", MARKER, "--node", NODE, "--reason", MARKER,
                 "--handoff", self.write("draft.json", draft))
        self.assertTrue(self.compare()["continuation"]["nodes"][0]["has_handoff"])

    def complete(self):
        case = test_verification.HarnessTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.root = case.root.resolve()
        case.complete()

    def test_closed_and_stale_source(self):
        self.complete()
        first = self.compare()
        self.assertTrue(first["readiness"]["closure_ready"])
        self.cli("close", "--actor", "fixture")
        closed = self.compare()
        self.assertEqual("completed", closed["status"]["lifecycle"])
        path = self.root / "inputs/TASK-201.txt"
        path.write_text("edited after closure")
        changed = self.snapshot("--after", closed["cursor"])
        self.assertEqual(changed["context"], closed["context"])
        self.assertEqual(changed["cursor"], closed["cursor"])
        self.assertNotEqual(changed["revisions"]["evidence"], closed["revisions"]["evidence"])
        self.assertIn(dict(node="GATE-290", verification="passed", freshness="stale"),
                      changed["evidence"]["proofs"])

    def test_gate_no_launch_and_live_policy_floor(self):
        self.plan = json.loads((PLUGIN / "assets/example-harness-plan.json").read_text())
        policy = dict(scope="project", minimum=90, format="lcov", include=["src/**/*.py"],
                      exclude=[], command=[MARKER, "{junit}", "{report}"])
        self.plan.update(schema_version=3, coverage_gate=policy)
        self.create()
        initial = self.compare()
        gate = initial["evidence"]["line_coverage"]
        self.assertEqual("required", gate["applicability"])
        self.assertFalse(initial["readiness"]["focus"]["ready"])
        self.assertIsNone(gate["historical"]["writer"])
        if not initial["capabilities"]["line_coverage"]:
            self.assertIsNone(gate["current"]["valid"])
            self.assertEqual("unsupported", gate["current"]["reason"])
        (self.root / ".pyramid-coverage.json").write_text(json.dumps({"coverage_gate": dict(policy, minimum=95)}))
        raised = self.snapshot("--after", initial["cursor"])
        self.assertTrue(raised["evidence"]["line_coverage"]["repository_blocked"])
        self.assertNotEqual(initial["revisions"]["evidence"], raised["revisions"]["evidence"])
        self.assertEqual(raised["context"], initial["context"])
        with patch.object(subprocess, "Popen", side_effect=AssertionError("spawn")), \
             patch("pyramid_stage_runner.pending_checks", side_effect=AssertionError("worker")), \
             patch("pyramid.UsageRecorder.start", side_effect=AssertionError("usage")), \
             patch.object(sys, "argv", self.command("inspect", "--snapshot")[2:]), \
             redirect_stdout(io.StringIO()) as output:
            self.assertEqual(pyramid.main(), 0)
            self.checked(json.loads(output.getvalue()))

    def test_events_exact_page_and_overflow(self):
        self.create()
        cursor = self.snapshot()["cursor"]
        self.take()
        self.release()
        first = self.snapshot("--after", cursor, "--event-limit", "2")
        self.assertFalse(first["has_more"])
        self.assertEqual([e["type"] for e in first["events"]], ["task.taken", "task.release"])
        self.assertEqual(first["events"][1]["previous_sha256"], first["events"][0]["sha256"])
        self.take()
        more = self.snapshot("--after", cursor, "--event-limit", "2")
        self.assertTrue(more["has_more"])
        self.assertFalse(more["omitted"])
        self.assertEqual(first["cursor"], more["cursor"])
        self.assertEqual(first["events"], more["events"])
        tail = self.snapshot("--after", more["cursor"])
        self.assertFalse(tail["has_more"])
        self.assertEqual(len(tail["events"]), 1)
        self.assertEqual(tail["events"][0]["previous_sha256"], more["events"][-1]["sha256"])
        self.assertEqual(tail["events"][0]["context_id"], tail["context"]["id"])
        self.assertEqual(tail["cursor"], self.snapshot()["cursor"])
        for token in (MARKER, "v1." + "0"*64):
            self.assertEqual("stale", self.snapshot("--after", token, code=2)["state"])
        for args in (("--event-limit", "1"), ("--after", cursor, "--event-limit", "0"),
                     ("--after", cursor, "--event-limit", "51"), ("--max-agents", "0")):
            self.assertEqual("unsupported", self.snapshot(*args, code=2)["state"])
        self.cli("inspect", "--after", cursor, "--continuation", code=2)

    def test_chain_failure_after_page_yields_no_cursor(self):
        self.create()
        cursor = self.snapshot()["cursor"]
        self.take()
        self.release()
        paths = project_paths(self.root)
        self.assertEqual([], event_chain_validation_errors(paths))
        original = rt.load_json

        def fault(path):
            value = original(path)
            if path.parent == paths["events"] and value["graph_version"] == 3:
                value["previous_event_sha256"] = "0"*64
            return value

        with patch("pyramid_storage.load_json", side_effect=fault):
            self.assertTrue(event_chain_validation_errors(paths))
            failed, code = reader.inspect_snapshot(self.root, cursor, 1)
            self.assertEqual(2, code)
            self.assertEqual("retry", self.checked(failed)["state"])
            self.assertFalse({"cursor", "events"}.intersection(failed))

    def test_absent_busy_copy_and_private_storage_failure(self):
        self.assertEqual("retry", self.snapshot(code=2)["state"])
        self.assertFalse(self.root.exists())
        self.create()
        self.take()
        cursor = self.snapshot()["cursor"]
        with project_lock(project_paths(self.root)):
            self.assertEqual("retry", self.snapshot(code=2)["state"])
        self.root = shutil.copytree(self.root, self.home / "copy", ignore=shutil.ignore_patterns("lock"))
        self.assertEqual("stale", self.snapshot("--after", cursor, code=2)["state"])
        self.assertNotEqual(self.snapshot()["cursor"], cursor)
        self.assertFalse((self.root / ".pyramid/lock").exists())
        self.env["PYRAMID_CHECKPOINT_DIR"] = str(self.root / MARKER)
        partial = self.snapshot()
        self.assertEqual("partial", partial["state"])
        self.assertIn("continuation", partial["omitted"])
        self.assertFalse(partial["has_more"])

    def hooked(self, script, *args):
        # Use pipe barriers, not sleeps, to hold an actual CLI process at a read or lock boundary.
        prelude = "import sys\nsys.path.insert(0, sys.argv.pop(1))\nimport pyramid\n"
        cmd = [sys.executable, "-B", "-c", prelude + script + "\nsys.exit(pyramid.main())",
               str(PLUGIN / "scripts"), *self.command(*args)[3:]]
        proc = subprocess.Popen(cmd, env=self.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True)

        def cleanup():
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=10)

        self.addCleanup(cleanup)
        self.assertTrue(select.select([proc.stdout], [], [], 30)[0])
        line = proc.stdout.readline()
        if line != "barrier\n":
            self.fail(line + proc.communicate(timeout=10)[1])
        return proc

    def reading(self):
        return self.hooked("""
import pyramid_snapshot_io as module
sample = module.sample
def barrier(*args):
    result = sample(*args)
    module.sample = sample
    print("barrier", flush=True)
    input()
    return result
module.sample = barrier
""", "inspect", "--snapshot")

    def race(self, *args):
        before = self.snapshot()
        worker = self.reading()
        writer = self.hooked("""
import fcntl
flock = fcntl.flock
def waiting(fd, flags):
    if flags == fcntl.LOCK_EX:
        fcntl.flock = flock
        try:
            flock(fd, flags | fcntl.LOCK_NB)
        except BlockingIOError:
            print("barrier", flush=True)
        else:
            raise AssertionError("concurrent writer entered reader lock")
    return flock(fd, flags)
fcntl.flock = waiting
""", *args)
        read, errors = worker.communicate("\n", timeout=30)
        self.assertEqual(worker.returncode, 0, errors)
        self.assertEqual(dict(self.checked(json.loads(read)), observed_at=before["observed_at"]), before)
        out, errors = writer.communicate(timeout=30)
        self.assertEqual(writer.returncode, 0, errors + out)
        return before, self.snapshot(), json.loads(out)

    def test_replan_reset_restore_race_and_cursor_generation(self):
        self.create()
        self.plan["nodes"][2]["title"] = "Revised task"
        args = ("--reason", MARKER, "--actor", MARKER)
        first, second, _ = self.race("replan", "--plan", self.write("revision.json", self.plan), "--apply", *args)
        self.assertEqual(second["context"]["plan_revision"], 2)
        self.assertEqual("stale", self.snapshot("--after", first["cursor"], code=2)["state"])
        self.plan["plan_id"] = "PLAN-002"
        _, third, reset = self.race("reset", "--plan", self.write("next.json", self.plan), *args)
        self.assertEqual(third["context"]["plan_id"], "PLAN-002")
        self.assertEqual("stale", self.snapshot("--after", second["cursor"], code=2)["state"])
        _, restored, _ = self.race("restore", "--archive", reset["previous_archive"], *args)
        self.assertEqual(restored["context"]["plan_id"], "PLAN-001")
        for old in (second, third):
            self.assertEqual("stale", self.snapshot("--after", old["cursor"], code=2)["state"])
        self.assertTrue(self.cli("validate")["valid"])

    def test_checkpoint_race_and_same_cursor(self):
        self.create()
        self.take()
        guard = self.cli("inspect", "--continuation", NODE)["nodes"][0]["guard"]
        delta = self.write("delta.json", dict(summary=MARKER, recommended_first_action=MARKER))
        before, after, saved = self.race("checkpoint", "--node", NODE, "--actor", MARKER,
                                         "--expected-guard", guard, "--delta", delta)
        self.assertEqual(before["cursor"], after["cursor"])
        self.assertEqual(before["context"], after["context"])
        self.assertEqual(before["revisions"]["evidence"], after["revisions"]["evidence"])
        self.assertNotEqual(before["revisions"]["continuation"], after["revisions"]["continuation"])
        self.assertEqual(saved["checkpoint_id"], after["continuation"]["nodes"][0]["checkpoint_id"])
        self.assertFalse(self.snapshot("--after", before["cursor"])["events"])

    def test_source_edit_between_samples_never_claims_current(self):
        self.complete()
        before = self.snapshot()
        worker = self.reading()
        source = self.root / "inputs/TASK-201.txt"
        source.write_text("concurrent edit")
        output, errors = worker.communicate("\n", timeout=30)
        self.assertEqual(worker.returncode, 2, errors)
        rejected = self.checked(json.loads(output))
        self.assertEqual((rejected["state"], rejected["reason"]), ("retry", "changed"))
        after = self.snapshot("--after", before["cursor"])
        self.assertEqual(before["context"], after["context"])
        self.assertFalse(after["events"] or after["readiness"]["closure_ready"])
        self.assertNotEqual(before["revisions"]["evidence"], after["revisions"]["evidence"])
        self.assertEqual(before["revisions"]["continuation"], after["revisions"]["continuation"])
        self.assertFalse(self.cli("inspect", "--status")["closure_ready"])
        self.assertIn("refresh", [r["action"] for r in self.cli("inspect", "--status", "TASK-201")["evidence"]])

    def test_optional_producer_contracts_reject_unknown_or_unproven_pass(self):
        gate = dict(scope="project", minimum=90)
        current = dict(valid=False, reason="missing", evidence_ref=None, covered=None, total=None)
        historical = dict(writer="pyramid-coverage-v1", verdict="fail", evidence_ref=None)
        coverage = dict(schema="pyramid-coverage-status-v1", applicability="required", **gate,
                        current=current, historical=historical)
        plan, status = dict(coverage_gate=gate), dict(line_coverage=coverage)
        mapped = views.coverage_view(plan, status, False)
        self.assertEqual(historical, mapped["historical"])
        schema = {"$ref": "#/$defs/coverage", "$defs": SCHEMA["$defs"]}
        jsonschema.validate(mapped, schema)
        historical["verdict"] = "pass"
        with self.assertRaises(views.Unsupported):
            views.coverage_view(plan, status, False)
        with self.assertRaises(jsonschema.ValidationError):
            jsonschema.validate(dict(mapped, historical=historical), schema)
        historical["evidence_ref"] = "sha256:" + "a"*64
        current["reason"] = "stale"
        self.assertFalse(views.coverage_view(plan, status, False)["current"]["valid"])
        current["reason"] = MARKER
        with self.assertRaises(views.Unsupported):
            views.coverage_view(plan, status, False)
        activity = dict(schema="pyramid-model-activity-v1", status="unavailable", plan_ref="a"*64,
                        attempt_count=None,
                        result_count=1, unlinked_count=1, truncated=False, results=[MARKER])
        self.assertIsNone(views.activity_view(activity)["attempt_count"])
        self.assertNotIn("results", views.activity_view(activity))
        activity["schema"] = "unknown"
        with self.assertRaises(views.Unsupported):
            views.activity_view(activity)

    def test_coverage_requires_measurement_and_consistent_history(self):
        schema = jsonschema.Draft202012Validator({"$ref": "#/$defs/coverage", "$defs": SCHEMA["$defs"]})
        gate = dict(scope="project", minimum=90)
        ref = "sha256:" + "a" * 64
        passed = dict(valid=True, reason="passed", evidence_ref=ref, covered=90, total=100)
        missing = dict(valid=False, reason="missing", evidence_ref=None, covered=None, total=None)
        unknown = dict(writer=None, verdict=None, evidence_ref=None)
        previous = dict(writer="pyramid-coverage-v1", verdict="pass", evidence_ref=ref)

        def check(ok, current, history=unknown, *, policy=gate, blocked=False):
            record = dict(applicability="required", **policy, current=current, historical=history)
            status = dict(line_coverage=dict(record, schema="pyramid-coverage-status-v1"))
            snapshot = dict(record, repository_blocked=blocked)
            with self.subTest(snapshot=snapshot):
                self.assertEqual(ok, schema.is_valid(snapshot))
            with self.subTest(producer=record, blocked=blocked):
                if ok:
                    self.assertEqual(snapshot, views.coverage_view(dict(coverage_gate=policy), status, blocked))
                else:
                    with self.assertRaises(views.Unsupported):
                        views.coverage_view(dict(coverage_gate=policy), status, blocked)

        check(True, passed)
        check(True, missing, dict(previous, verdict="fail", evidence_ref=None))
        check(True, dict(missing, reason="policy_mismatch"), previous, blocked=True)
        check(True, dict(passed, reason="no_applicable_lines", covered=0, total=0),
              policy=dict(gate, scope="changed"))
        for change in (dict(covered=None, total=None), dict(covered=None), dict(total=None), dict(valid=None),
                       dict(valid=False), dict(covered=True), dict(covered=0, total=0), dict(evidence_ref=None),
                       dict(reason="no_applicable_lines", covered=0, total=0)):
            check(False, dict(passed, **change))
        check(False, dict(passed, reason="no_applicable_lines", covered=50), policy=dict(gate, scope="changed"))
        # Cross-field arithmetic cannot be expressed in a portable JSON Schema.
        for numerator in (89, 101):
            native = dict(schema="pyramid-coverage-status-v1", applicability="required", **gate,
                          current=dict(passed, covered=numerator), historical=unknown)
            with self.subTest(covered=numerator), self.assertRaises(views.Unsupported):
                views.coverage_view(dict(coverage_gate=gate), dict(line_coverage=native), False)
        check(False, dict(missing, valid=None))
        check(False, passed, blocked=True)
        for bad in (dict(unknown, writer=previous["writer"]), dict(unknown, evidence_ref=ref),
                    dict(previous, writer=None), dict(previous, evidence_ref=None)):
            check(False, passed, bad)

    def test_activity_counts_are_nullable_only_when_unavailable_or_unsupported(self):
        schema = jsonschema.Draft202012Validator({"$defs": SCHEMA["$defs"], **SCHEMA["then"]["properties"]["activity"]})
        empty = dict(status="empty", attempt_count=0, result_count=0, unlinked_count=0, truncated=False)
        partial = dict(empty, status="partial", result_count=1, unlinked_count=1)
        unsupported = views.activity_view(None)
        self.assertTrue(schema.is_valid(unsupported))
        self.assertFalse(schema.is_valid(dict(unsupported, result_count=0)))
        for row in (empty, partial, dict(partial, status="unavailable", attempt_count=None),
                    dict(empty, status="available", attempt_count=1)):
            native = dict(row, schema="pyramid-model-activity-v1", plan_ref="b" * 64)
            self.assertEqual(row, views.activity_view(native))
            self.assertTrue(schema.is_valid(row))
            for key in ("result_count", "unlinked_count", "attempt_count"):
                change = {key: 0 if row[key] is None else None}
                with self.subTest(row=row, key=key):
                    self.assertFalse(schema.is_valid(dict(row, **change)))
                with self.subTest(native=native, key=key), self.assertRaises(views.Unsupported):
                    views.activity_view(dict(native, **change))
        for row in (dict(empty, attempt_count=1, result_count=1), dict(empty, status="available"),
                    dict(partial, status="available", attempt_count=1)):
            with self.subTest(inconsistent=row):
                self.assertFalse(schema.is_valid(row))
            with self.subTest(status=row), self.assertRaises(views.Unsupported):
                views.activity_view(dict(row, schema="pyramid-model-activity-v1", plan_ref="b" * 64))
        for change in (dict(plan_ref=None), dict(plan_ref=MARKER), dict(unlinked_count=2)):
            with self.subTest(change=change), self.assertRaises(views.Unsupported):
                views.activity_view(dict(native, **change))

    def test_snapshot_refuses_bad_or_unbound_producers_without_publishing_a_cursor(self):
        self.plan = json.loads((PLUGIN / "assets/example-harness-plan.json").read_text())
        gate = dict(scope="project", minimum=90, format="lcov", include=["src/**/*.py"], exclude=[],
                    command=[MARKER, "{junit}", "{report}"])
        self.plan.update(schema_version=3, coverage_gate=gate)
        self.create()
        clean = self.snapshot()
        for key in ("line_coverage", "activity"):
            capabilities = dict(clean["capabilities"])
            capabilities[key] = not capabilities[key]
            with self.subTest(mismatched=key):
                self.assertFalse(VALIDATOR.is_valid(dict(clean, capabilities=capabilities)))

        native = reader.inspect_project

        def damaged(*args, **kwargs):
            result = native(*args, **kwargs)
            if kwargs.get("status_view"):
                result["line_coverage"] = dict(
                    schema="pyramid-coverage-status-v1", applicability="required", scope="project", minimum=90,
                    current=dict(valid=True, reason="passed", evidence_ref="sha256:" + "a" * 64,
                                 covered=None, total=None),
                    historical=dict(writer=None, verdict=None, evidence_ref=None))
            return result

        empty = dict(schema="pyramid-model-activity-v1", status="empty", attempt_count=0, result_count=0,
                     unlinked_count=0, truncated=False, attempts=[], results=[])
        before = inventory(self.home)
        faults = [patch.object(reader, "inspect_project", damaged)]
        for data in (None, dict(empty, plan_ref=None), dict(empty, plan_ref="0" * 64)):
            faults.append(patch.object(reader.pyramid_activity, "activity_summary", return_value=data, create=True))
        for i, fault in enumerate(faults):
            with self.subTest(fault=i), fault, redirect_stdout(io.StringIO()) as output, \
                 patch.object(sys, "argv", self.command("inspect", "--snapshot")[2:]):
                self.assertEqual(2, pyramid.main())
                rejected = self.checked(json.loads(output.getvalue()))
                self.assertEqual(("unsupported", "contract"), (rejected["state"], rejected["reason"]))
                self.assertFalse({"cursor", "evidence", "activity"}.intersection(rejected))
        self.assertEqual(before, inventory(self.home))

    def test_row_limit_and_exact_utf8_payload_boundary(self):
        self.plan["plan_id"] = "计划-001"
        self.create()
        snap = self.snapshot()
        status = self.cli("inspect", "--status", "--full")
        parallel = self.cli("inspect", "--parallel-ready")
        for length in (16, 17):
            status["ready"] = [f"TASK-{i}" for i in range(length)]
            values = views.project(status, parallel, [], [], snap["evidence"]["line_coverage"],
                                   snap["activity"], snap["revisions"]["evidence"])
            self.assertEqual(len(values["status"]["ready"]), 16)
            self.assertEqual(values["omitted"], {} if length == 16 else {"ready": 1})
        # Synthetic valid shape for serialization boundaries only. Exercise the actual emitter.
        def size():
            with redirect_stdout(io.StringIO()) as out:
                result = pyramid.emit(snap, True)
            self.assertEqual(len(out.getvalue().encode()), result)
            return result

        self.take()
        event = self.snapshot("--after", snap["cursor"])["events"][0]
        snap["events"] = [dict(event, node="N"*128) for _ in range(50)]
        snap["status"]["ready"] = ["N"*128 for _ in range(16)]
        groups = [dict(task_ids=["T"]*16, recommended_subagents=15,
                       isolation="shared-read-only", join_gate=None) for _ in range(16)]
        snap["frontier"]["groups"] = groups
        left = 65536 - size()
        for group in groups:
            for i in range(16):
                added = min(127, left)
                group["task_ids"][i] += "X"*added
                left -= added
        self.assertEqual(size(), 65536)
        self.checked(snap)
        self.assertEqual(reader.bounded(snap)[1], 0)
        snap["context"]["plan_id"] += "A"
        self.assertEqual(size(), 65537)
        failure, code = reader.bounded(snap)
        self.assertEqual(code, 2)
        self.assertEqual("size", self.checked(failure)["reason"])
        self.assertFalse({"events", "cursor"}.intersection(failure))
