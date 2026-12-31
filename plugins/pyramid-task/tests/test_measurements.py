"""Advisory test and line measurements stay outside the canonical graph."""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import jsonschema

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))
import pyramid
from pyramid_core import create_project, load_project, PyramidError, take_task, update_task
from pyramid_coverage_io import coverage_status
from pyramid_coverage_planning import _local_git
from pyramid_measurements import FILE, merge
from pyramid_measurement_reports import reports, safe_relative, vitest_counts


class MeasurementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.parser = pyramid.build_parser()
        schema = json.loads((PLUGIN / "schemas/measurements.schema.json").read_bytes())
        jsonschema.Draft202012Validator.check_schema(schema)
        cls.schema = jsonschema.Draft202012Validator(schema)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "project"
        self.root.mkdir()
        self.git("init", "-q", "--template=")
        (self.root / ".gitignore").write_text("/.pyramid/local-v1/\n")
        source = self.root / "src/a.py"
        source.parent.mkdir()
        source.write_text("same\nbefore\n")
        self.git("add", ".gitignore", "src")
        self.git("commit", "-qm", "base")
        self.commit = self.git("rev-parse", "HEAD")
        self.source = source
        self.file = self.root / FILE
        self.junit = self.root.parent / "test.xml"
        self.junit.write_text('<testsuite tests="3"><testcase name="secret"/>'
                              '<testcase><error/></testcase><testcase><skipped/></testcase></testsuite>')
        self.lcov = self.root.parent / "lines.info"
        self.lcov.write_text("SF:src/a.py\nDA:1,1\nDA:2,0\nend_of_record\n")

    def create(self, **options):
        plan = json.loads((PLUGIN / "assets/example-harness-plan.json").read_bytes())
        candidate = self.root.parent / "plan.json"
        candidate.write_text(json.dumps(dict(plan, **options)))
        create_project(self.root, candidate, "planner", mode="greenfield")
        _, plan, state = load_project(self.root)
        self.identity = dict(plan_id=plan["plan_id"], revision=plan["revision"],
                             graph_version=state["graph_version"], context_id=state["context_id"], commit=self.commit)

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.email=test@example.invalid", "-c", "user.name=Fixture",
             "-c", "core.hooksPath=/dev/null", *args], cwd=self.root, text=True,
            env=dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")).strip()

    def measure(self, *args, run="job.1"):
        options = ["measure", "--project", self.root, "--json", "--run-id", run, *args]
        result, code = pyramid.run(self.parser.parse_args(list(map(str, options))))
        self.assertEqual(code, 0)
        self.schema.validate(result)
        self.assertEqual(result, json.loads(self.file.read_bytes()))
        return result["runs"]

    def snapshot(self):
        return {p: p.read_bytes() for p in (self.root / ".pyramid").rglob("*")
                if p.is_file() and p != self.file}

    def test_import_independently_then_replay_without_publishing_events(self):
        self.create()
        before = self.snapshot()
        task = ("--task", "RESEARCH-101")
        when = "2025-03-02T01:00:00Z"
        first, = self.measure(*task, "--junit", self.junit, "--completed-at", when,
                              "--expected-version", self.identity["graph_version"], "--commit", self.commit)
        self.assertEqual(first["tests"], dict(format="junit", passed=1, failed=1, skipped=1))
        self.assertNotIn("coverage", first)
        with patch("pyramid_coverage_inputs.candidate", side_effect=AssertionError("tree walk")):
            merged, = self.measure(*task, "--lcov", self.lcov)
        self.assertEqual(merged, {**first, "coverage": dict(format="lcov", scope="project", files=1,
                                                           covered=1, total=2, uncovered=["src/a.py:2"])})
        with patch("pyramid_measurements.durable", side_effect=AssertionError("replay")):
            self.assertEqual(self.measure(*task, "--junit", self.junit), [merged])
        self.assertEqual(json.loads(self.file.read_bytes()),
                         dict(self.identity, schema="pyramid-measurements-v1", runs=[merged]))
        self.assertNotIn("secret", self.file.read_text())
        self.assertEqual(before, self.snapshot())

    def test_measurement_cannot_satisfy_an_approved_gate(self):
        self.create(schema_version=3, coverage_gate=dict(scope="project", minimum=50, format="lcov",
                    include=["src/**/*.py"], exclude=[], command=["should-not-run", "{report}", "{junit}"]))
        self.junit.write_text("<testsuite><testcase/></testsuite>")
        row, = self.measure("--junit", self.junit, "--lcov", self.lcov)
        self.assertEqual(row["coverage"]["covered"], 1)
        status = coverage_status(*load_project(self.root))
        self.assertEqual((status["minimum"], status["current"]["reason"]), (50, "missing"))
        self.assertFalse(status["current"]["valid"])

    def test_changed_only_reads_reported_paths_and_includes_untracked(self):
        self.create()
        args = ("--lcov", self.lcov, "--scope", "changed", "--base", self.commit)
        unchanged, = self.measure(*args)
        self.assertNotIn("tests", unchanged)
        self.assertEqual(unchanged["coverage"]["total"], 0)
        self.assertEqual(unchanged["coverage"]["files"], 1)
        self.source.write_text("same\nafter\n")
        (self.source.parent / "new.py").write_text("new\n")
        self.lcov.write_text(self.lcov.read_text() + "SF:src/new.py\nDA:1,1\nend_of_record\n")
        with patch("pyramid_measurement_reports._local_git", wraps=_local_git) as git:
            row, = self.measure(*args, "--attempt", 2)
        self.assertIn(("--", "src/a.py", "src/new.py"), [c.args[-3:] for c in git.call_args_list])
        self.assertEqual(row["coverage"], dict(format="lcov", scope="changed", base=self.commit, files=2,
                                               covered=1, total=2, uncovered=["src/a.py:2"]))

    def test_changed_repeated_lines_use_git_and_only_count_new_ranges(self):
        self.source.write_bytes(b"x\n" * 20000)
        self.git("commit", "-qam", "repeated")
        base = self.git("rev-parse", "HEAD")
        self.create()
        self.source.write_bytes(b"x\n" * 20000 + b"y\nz\n")
        self.lcov.write_text("SF:src/a.py\nDA:1,1\nDA:20000,1\nDA:20001,0\nDA:20002,1\nend_of_record\n")
        with patch("pyramid_coverage_inputs.difflib.SequenceMatcher", side_effect=AssertionError("slow diff")):
            row, = self.measure("--lcov", self.lcov, "--scope", "changed", "--base", base)
        self.assertEqual(row["coverage"], dict(format="lcov", scope="changed", base=base, files=1,
                                               covered=1, total=2, uncovered=["src/a.py:20001"]))

    def test_context_change_during_report_parsing_aborts_import_without_blocking_writers(self):
        self.create()
        self.measure("--junit", self.junit)
        before = self.file.read_bytes()

        def change(args, root):
            take_task(root, "worker", "RESEARCH-101")
            return reports(args, root)

        with patch("pyramid_measurements.reports", change), self.assertRaisesRegex(PyramidError, "Plan changed"):
            self.measure("--lcov", self.lcov)
        self.assertEqual(before, self.file.read_bytes())

    def test_another_context_at_the_same_version_cannot_contribute_old_counts(self):
        self.create()
        self.measure("--junit", self.junit)
        old = json.loads(self.file.read_bytes())
        for key in (None, "CTX-" + "F" * 32):
            with self.subTest(context=key):
                if key is None:
                    old.pop("context_id")
                else:
                    old["context_id"] = key
                self.file.write_text(json.dumps(old))
                run, = self.measure("--lcov", self.lcov, run="new")
                self.assertNotIn("tests", run)
                self.assertEqual(self.identity["context_id"], json.loads(self.file.read_bytes())["context_id"])

    def test_vitest_retry_replaces_entire_attempt_and_checks_assertions(self):
        self.create()
        self.measure("--lcov", self.lcov)
        data = dict(numTotalTests=4, numPassedTests=1, numPendingTests=1, numTodoTests=1, numFailedTests=1,
                    testResults=[dict(assertionResults=[dict(status=s) for s in
                                                        ("passed", "pending", "todo", "failed")])])
        path = self.root.parent / "vitest.json"
        path.write_text(json.dumps(data))
        row, = self.measure("--vitest", path, "--attempt", 2)
        self.assertEqual(row["tests"], dict(format="vitest", passed=1, failed=1, skipped=2))
        self.assertNotIn("coverage", row)
        self.assertEqual(self.measure("--lcov", self.lcov), [row])
        for change in (dict(numTotalTests=5), dict(numFailedTests=True), dict(testResults=[])):
            with self.assertRaises(PyramidError):
                vitest_counts(json.dumps(dict(data, **change)).encode())

    def test_no_partial_publication_on_bad_input_or_conflict(self):
        self.create()
        self.measure("--junit", self.junit)
        before = self.file.read_bytes()
        for extra in (("--completed-at", "3000-01-01T00:00:00Z"), ("--expected-version", 999),
                      ("--commit", "0" * 40), ("--attempt", 0), ("--task", "UNKNOWN"),
                      ("--scope", "changed"), ("--base", self.commit), ("--lcov", self.lcov,
                       "--scope", "changed", "--base", "HEAD")):
            with self.subTest(extra=extra), self.assertRaises(PyramidError):
                self.measure("--junit", self.junit, *extra)
        self.junit.write_text("<testsuite><testcase/></testsuite>")
        with self.assertRaises(PyramidError):
            self.measure("--junit", self.junit)
        self.lcov.write_text("SF:../test.xml\nDA:1,0\nend_of_record\n")
        with self.assertRaises(PyramidError):
            self.measure("--junit", self.junit, "--lcov", self.lcov, run="job.2")
        self.assertEqual(before, self.file.read_bytes())
        for name in ("../src", "/src", "a/./x", "a\\b", "~/.config", "a//b", ".git/config",
                     ".pyramid/plan.json", "a:1", "a\u2063b", "\t"):
            self.assertFalse(safe_relative(name))

    def test_requires_private_destination_and_drops_stale_generations(self):
        self.create()
        ignore = self.root / ".gitignore"
        ignore.unlink()
        with self.assertRaises(PyramidError):
            self.measure("--junit", self.junit)
        ignore.write_text("/.pyramid/local-v1/\n")
        self.measure("--junit", self.junit)
        take_task(self.root, "worker", "RESEARCH-101")
        event = update_task(self.root, "RESEARCH-101", "worker", "release")["event"]
        row, = self.measure("--lcov", self.lcov, "--task", "RESEARCH-101",
                            "--expected-version", event["graph_version"],
                            "--expected-context", event["context_id"], run="second")
        self.assertEqual(row["run_id"], "second")
        self.git("commit", "-qm", "change", "--allow-empty")
        row, = self.measure("--junit", self.junit, run="third")
        self.assertEqual(row["run_id"], "third")

    def test_links_and_corrupt_records_are_rejected_without_repair(self):
        self.create()
        linked = self.root.parent / "linked.xml"
        linked.symlink_to(self.junit)
        with self.assertRaises(PyramidError):
            self.measure("--junit", linked)
        self.source.unlink()
        self.source.symlink_to(self.junit)
        with self.assertRaises(PyramidError):
            self.measure("--lcov", self.lcov)
        self.measure("--junit", self.junit)
        bad = json.loads(self.file.read_bytes())
        bad["runs"][0]["tests"]["passed"] = False
        self.file.write_text(json.dumps(bad))
        with self.assertRaises(PyramidError):
            self.measure("--junit", self.junit, run="next")
        self.assertEqual(bad, json.loads(self.file.read_bytes()))

    def test_report_and_index_limits_do_not_discard_the_newest_run(self):
        self.create()
        with self.junit.open("wb") as stream:
            stream.truncate((8 << 20) + 1)
        with self.assertRaises(PyramidError):
            self.measure("--junit", self.junit)
        self.assertFalse(self.file.exists())
        self.measure("--lcov", self.lcov, run="older")
        with patch("pyramid_measurements.MAX_BYTES", self.file.stat().st_size + 16):
            newest, = self.measure("--lcov", self.lcov, run="newest")
        self.assertEqual(newest["run_id"], "newest")
        for invalid in (0, 2049, True):
            newest["coverage"]["files"] = invalid
            with self.assertRaises(PyramidError):
                merge(dict(runs=[]), newest, set(), datetime.max, True)

    def test_newest_completed_runs_retained_within_bound(self):
        index = dict(runs=[])
        for i in range(35):
            row = dict(run_id=str(i), attempt=1, completed_at=f"2021-01-01T00:00:{i:02d}Z",
                       tests=dict(format="junit", passed=1, skipped=0, failed=0))
            merge(index, row, set(), datetime(2022, 1, 1), True)
        self.assertEqual([x["run_id"] for x in index["runs"]], [str(i) for i in range(34, 2, -1)])
