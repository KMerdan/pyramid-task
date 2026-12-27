"""Run a synthetic 5.3 lifecycle with only the installed Python plugin on disk."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.request import ProxyHandler, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from standalone_fixture import RESEARCH, WORK, StandaloneProject, build_fixture, load


def read_event(stream):
    """Read a single bounded SSE frame from the loopback server."""
    fields = {}
    for _ in range(12):
        line = stream.readline(65536)
        if not line:
            raise AssertionError("Event stream closed")
        if line in (b"\n", b"\r\n"):
            return fields["event"], json.loads(fields["data"])
        key, _, value = line.decode("utf-8").partition(":")
        fields[key] = value.strip()
    raise AssertionError("Unterminated event")


class Standalone(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.box = Path(temp.name).resolve()
        self.project = StandaloneProject(self.box)
        self.root = self.project.root
        self.meta = self.project.meta
        self.cli = self.project.cli

    def checkpoint(self, version, lifecycle, ready):
        status = self.cli("inspect", "--status")
        context = status["context"]
        self.assertEqual(context, load(self.meta / "head.json")["context"])
        self.assertEqual(context, load(self.meta / "graph.json")["context"])
        self.assertEqual((context["plan_id"], context["plan_revision"], context["graph_version"]),
                         ("PLAN-001", 1, version))
        self.assertRegex(context["id"], r"^CTX-[A-F0-9]{32}$")
        self.assertEqual((status["lifecycle"], status["ready"]), (lifecycle, ready))
        return status

    def assert_chain(self):
        expected = ["plan.created", "task.taken", "task.paused", "task.resumed",
                    "task.implemented", "audit.fail"]
        expected += ["task.taken", "task.implemented", "audit.pass"] * len(WORK)
        expected += ["audit.pass", "audit.pass", "plan.completed"]
        records = sorted(((load(f), f) for f in (self.meta / "events").glob("*.json")),
                         key=lambda row: row[0]["graph_version"])
        self.assertEqual([e["type"] for e, _ in records], expected)
        prior = digest = None
        for version, (e, path) in enumerate(records, 1):
            with self.subTest(event=version):
                self.assertEqual((e["graph_version"], e["plan_id"], e["plan_revision"]),
                                 (version, "PLAN-001", 1))
                self.assertEqual((e["previous_event_id"], e["previous_event_sha256"]), (prior, digest))
                prior, digest = e["id"], hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(records[-1][0]["context_id"], load(self.meta / "head.json")["context"]["id"])

    def lifecycle(self):
        stages = self.project.checkpoints()
        self.assertEqual("active", next(stages)[0])
        self.checkpoint(1, "active", [RESEARCH])
        plan = load(self.project.assets / "example-plan.json")
        docs = self.root / "docs/tasks"
        self.assertIn(plan["intent"]["statement"], (docs / "INTENT.md").read_text(encoding="utf-8"))
        node = next(n for n in plan["nodes"] if n["id"] == RESEARCH)
        task_path, = docs.glob(f"*/{RESEARCH}-*.md")
        task_markdown = task_path.read_text(encoding="utf-8")
        for text in (RESEARCH, node["title"], node["acceptance_criteria"][0]["description"]):
            self.assertIn(text, task_markdown)

        name, paused = next(stages)
        self.assertEqual("paused", name)
        self.checkpoint(3, "active", [])
        self.assertEqual([RESEARCH], [n["id"] for n in self.cli("inspect", "--paused")["nodes"]])
        draft = load(self.project.assets / "example-handoff-draft.json")
        handoff = Path(paused["handoff"]["markdown"]).read_text(encoding="utf-8")
        for text in (RESEARCH, "Synthetic interruption", draft["summary"], draft["next_steps"][0]):
            self.assertIn(text, handoff)

        self.assertEqual("failed", next(stages)[0])
        self.checkpoint(6, "active", [RESEARCH])
        failed = load(self.meta / "state.json")["nodes"][RESEARCH]
        self.assertEqual(("needs-rework", "failed"), (failed["execution"], failed["verification"]))

        name, closed = next(stages)
        self.assertEqual("closed", name)
        self.assertEqual(6, self.checkpoint(21, "completed", [])["progress"]["verified"])
        self.assert_chain()
        self.assertTrue(self.cli("validate")["valid"])
        report = load(Path(closed["report"]))
        self.assertEqual(("pyramid-final-report-v1", "PLAN-001", 21),
                         (report["schema"], report["plan_id"], report["graph_version"]))
        markdown = Path(closed["report_markdown"]).read_text(encoding="utf-8")
        for text in (report["title"], plan["intent"]["statement"],
                     plan["intent"]["success_evidence"][0]["description"], *WORK):
            self.assertIn(text, markdown)
        self.assertEqual("valid", self.cli("history", "--doctor")["status"])
        self.assertEqual(["completed"], [c["outcome"] for c in self.cli("history")["chronicles"]])
        html = self.cli("visualize")
        self.assertIn("history", html["views"])
        self.assertIn(report["title"], Path(html["output"]).read_text(encoding="utf-8"))

    def test_retained_checkpoints(self):
        for name, version in (("active", 1), ("paused", 3), ("failed", 6), ("closed", 21)):
            with self.subTest(checkpoint=name):
                directory = self.box / name
                project = build_fixture(directory, name)
                self.assertEqual(directory / "project", project.root)
                self.assertEqual(version, project.cli("inspect", "--status")["context"]["graph_version"])
                with self.assertRaises(ValueError):
                    build_fixture(directory, "active")

    def test_lifecycle_usage_disabled(self):
        self.lifecycle()
        self.assertFalse((self.box / "usage").exists())

    def test_lifecycle_usage_local_only(self):
        self.project.env["PYRAMID_USAGE"] = "on"
        self.lifecycle()
        self.assertGreater(self.cli("inspect", "--usage")["totals"]["invocations"], 0)

    def test_routed_activity_without_a_model_host(self):
        # Exercise the real models CLI, receipt publication and status query.
        # Only replace the external provider call. No network or hook is needed.
        self.project.command = [
            *self.project.python, Path(__file__).resolve(), "--mock-host", self.project.plugin / "scripts",
        ]
        policy = self.project.evidence(
            "policy.json", host="codex",
            roles={r: "mock-" + r for r in ("plan", "execute", "check", "advise")},
        )
        plan = self.project.evidence("plan.json", **load(self.project.assets / "example-plan.json"))
        self.project.evidence("advise.json", draft="Review the validation boundary")
        output = self.box / "candidate.json"
        run = ["models", "run", "--host", "codex", "--input", plan, "--operation"]
        self.cli(*run, "plan", "--policy", policy, "--output", output)
        self.cli("create", "--plan", output, "--actor", "planner", "--mode", "greenfield")
        self.cli("take", "--node", RESEARCH, "--actor", "worker")
        result = self.cli(*run, "work", "--node", RESEARCH, "--output", self.box / "work.json")
        self.assertEqual("advise", result["model_run"]["binding"]["role"])
        self.assertEqual(1, self.cli("inspect", "--status", RESEARCH)["model_activity"]["work"])

    def test_native_live_view_follows_publication(self):
        self.project.create()
        # Use the CLI's ephemeral port, with a bounded wait for the startup document.
        log = self.box / "live.json"
        with log.open("wb") as output, subprocess.Popen(
            [*self.project.command, "visualize", "--live", "--project", self.root, "--json"],
            stdout=output, cwd=self.root, env=self.project.env,
        ) as server:
            try:
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline and server.poll() is None:
                    try:
                        url = load(log)["url"]
                        break
                    except json.JSONDecodeError:
                        time.sleep(.05)
                else:
                    self.fail("Native visualization did not start")
                self.assertRegex(url, r"^http://127\.0\.0\.1:\d+/$")
                client = build_opener(ProxyHandler({}))
                with client.open(url, timeout=3) as page:
                    self.assertEqual("text/html", page.headers.get_content_type())
                with client.open(url + "events", timeout=8) as stream:
                    self.assertEqual("text/event-stream", stream.headers.get_content_type())
                    kind, initial = read_event(stream)
                    self.assertEqual(("ready", 1), (kind, initial["graph_version"]))
                    self.cli("take", "--node", RESEARCH, "--actor", "worker")
                    target = load(self.meta / "head.json")["context"]
                    kind, update = read_event(stream)
                    self.assertEqual("graph", kind)
                    self.assertGreater(update["sequence"], initial["sequence"])
                    self.assertEqual((target["id"], target["graph_version"]),
                                     (update["context_id"], update["graph_version"]))
                with client.open(url + "api/graph", timeout=3) as response:
                    self.assertEqual(target, json.load(response)["context"])
            finally:
                server.terminate()
                try:
                    server.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    server.kill()


def synthetic_host():
    """Run in an isolated interpreter. Leave the parent test runner's imports untouched."""
    from unittest.mock import patch

    sys.path.insert(0, sys.argv.pop(1))
    import pyramid

    def respond(selected, prompt, cwd):
        role = selected["role"]
        model = selected["model"]
        if model != "mock-" + role:
            raise ValueError("Unexpected role mapping")
        answer = (Path(cwd).parent / (role + ".json")).read_text(encoding="utf-8")
        return answer, dict(session="synthetic", turn=role, requested=model, effective=model)

    with patch("pyramid_cli_models.run_worker", respond):
        return pyramid.main()


if __name__ == "__main__":
    if sys.argv[1:2] == ["--mock-host"]:
        del sys.argv[1]
        raise SystemExit(synthetic_host())
    unittest.main()
