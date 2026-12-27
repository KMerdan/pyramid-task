"""Run a synthetic 5.3 lifecycle with only the installed Python plugin on disk."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.request import ProxyHandler, build_opener

PLUGIN = Path(__file__).resolve().parents[2] / "plugins" / "pyramid-task"
RESEARCH = "RESEARCH-101"
WORK = (RESEARCH, "CONTRACT-102", "TASK-201", "GATE-290")


def load(path):
    return json.loads(path.read_bytes())


class Standalone(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.box = Path(temp.name).resolve()
        self.root = self.box / "project"
        self.root.mkdir()
        self.meta = self.root / ".pyramid"
        self.plugin = self.box / "plugin"
        for folder in ("scripts", "assets", "schemas", "references", "skills", ".codex-plugin"):
            shutil.copytree(PLUGIN / folder, self.plugin / folder,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self.assets = self.plugin / "assets"
        self.python = [sys.executable, "-E", "-s", "-S", "-B"]
        self.command = [*self.python, self.plugin / "scripts/pyramid.py"]
        # No inherited package paths, login configuration, service endpoints or host binaries.
        self.env = {
            "HOME": str(self.box), "PATH": str(self.box / "empty-bin"),
            "PYRAMID_CHECKPOINT_DIR": str(self.box / "checkpoints"),
            "PYRAMID_USAGE_DIR": str(self.box / "usage"), "PYRAMID_USAGE": "off",
        }

    def cli(self, *args, exit_code=0):
        project = [] if "--usage" in args else ["--project", self.root]
        formatting = ["--json"] if args[0] == "models" else ["--json", "--full"]
        result = subprocess.run([*self.command, *args, *project, *formatting],
                                env=self.env, cwd=self.root, capture_output=True, timeout=20)
        self.assertEqual(exit_code, result.returncode, (args, result.stderr, result.stdout[:800]))
        return json.loads(result.stdout)

    def create(self):
        self.cli("create", "--mode", "greenfield", "--actor", "planner",
                 "--plan", self.assets / "example-plan.json")

    def evidence(self, name, **payload):
        path = self.box / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def submit(self, task):
        plan = load(self.assets / "example-plan.json")
        node = next(n for n in plan["nodes"] if n["id"] == task)
        result = self.evidence(
            task + ".json", schema="agent-result-v1", task=task, outcome="implemented",
            changed_files=[], checks=[], discovered_risks=[], suggested_graph_changes=[],
            acceptance_evidence=[
                dict(criterion=c["id"], result="passed", reference="synthetic-check.txt")
                for c in node["acceptance_criteria"]
            ],
        )
        self.cli("update", "--node", task, "--actor", "worker",
                 "--status", "implemented", "--result", result)

    def audit(self, task, outcome="pass"):
        passed = outcome == "pass"
        evidence = self.evidence(
            task + "-" + outcome + ".json", schema="audit-result-v1", target=task,
            result=outcome, affected_claims=[task], recommended_action="advance" if passed else "repair",
            checks=[dict(id="fixture", result="passed" if passed else "failed",
                         evidence=["synthetic-check.txt"])],
        )
        self.cli("audit", "--node", task, "--actor", "reviewer",
                 "--result", outcome, "--evidence", evidence)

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
        self.create()
        self.checkpoint(1, "active", [RESEARCH])
        self.assertTrue((self.root / "docs/tasks/INTENT.md").stat().st_size)
        self.cli("inspect", "--parallel-ready", "--max-agents", "3")
        args = ["--node", RESEARCH, "--actor", "worker"]
        self.cli("take", *args)
        self.cli("pause", *args, "--reason", "Synthetic interruption",
                 "--handoff", self.assets / "example-handoff-draft.json")
        self.checkpoint(3, "active", [])
        self.assertEqual([RESEARCH], [n["id"] for n in self.cli("inspect", "--paused")["nodes"]])
        self.cli("resume", *args)
        self.submit(RESEARCH)
        self.audit(RESEARCH, "fail")
        self.checkpoint(6, "active", [RESEARCH])
        failed = load(self.meta / "state.json")["nodes"][RESEARCH]
        self.assertEqual(("needs-rework", "failed"), (failed["execution"], failed["verification"]))
        self.cli("close", "--actor", "owner", exit_code=2)
        for task in WORK:
            self.cli("take", "--node", task, "--actor", "worker")
            self.submit(task)
            self.audit(task)
        self.audit("OUTCOME-010")
        self.audit("INTENT-001")
        closed = self.cli("close", "--actor", "owner")
        self.assertEqual(6, self.checkpoint(21, "completed", [])["progress"]["verified"])
        self.assert_chain()
        self.assertTrue(self.cli("validate")["valid"])
        report = load(Path(closed["report"]))
        self.assertEqual(("pyramid-final-report-v1", "PLAN-001", 21),
                         (report["schema"], report["plan_id"], report["graph_version"]))
        self.assertIn(report["title"], Path(closed["report_markdown"]).read_text(encoding="utf-8"))
        self.assertEqual("valid", self.cli("history", "--doctor")["status"])
        self.assertEqual(["completed"], [c["outcome"] for c in self.cli("history")["chronicles"]])
        html = self.cli("visualize")
        self.assertIn("history", html["views"])
        self.assertIn(report["title"], Path(html["output"]).read_text(encoding="utf-8"))

    def test_lifecycle_usage_disabled(self):
        self.lifecycle()
        self.assertFalse((self.box / "usage").exists())

    def test_lifecycle_usage_local_only(self):
        self.env["PYRAMID_USAGE"] = "on"
        self.lifecycle()
        self.assertGreater(self.cli("inspect", "--usage")["totals"]["invocations"], 0)

    def test_routed_activity_without_a_model_host(self):
        # Exercise the real models CLI, receipt publication and status query.
        # Only replace the external provider call. No network or hook is needed.
        self.command = [*self.python, Path(__file__).resolve(), "--mock-host", self.plugin / "scripts"]
        policy = self.evidence("policy.json", host="codex",
                               roles={r: "mock-" + r for r in ("plan", "execute", "check", "advise")})
        plan = self.evidence("plan.json", **load(self.assets / "example-plan.json"))
        self.evidence("advise.json", draft="Review the validation boundary")
        output = self.box / "candidate.json"
        run = ["models", "run", "--host", "codex", "--input", plan, "--operation"]
        self.cli(*run, "plan", "--policy", policy, "--output", output)
        self.cli("create", "--plan", output, "--actor", "planner", "--mode", "greenfield")
        self.cli("take", "--node", RESEARCH, "--actor", "worker")
        result = self.cli(*run, "work", "--node", RESEARCH, "--output", self.box / "work.json")
        self.assertEqual("advise", result["model_run"]["binding"]["role"])
        self.assertEqual(1, self.cli("inspect", "--status", RESEARCH)["model_activity"]["work"])

    def test_native_live_view_follows_publication(self):
        self.create()
        # Use the CLI's ephemeral port, with a bounded wait for the startup document.
        log = self.box / "live.json"
        with log.open("wb") as output, subprocess.Popen(
            [*self.command, "visualize", "--live", "--project", self.root, "--json"],
            stdout=output, cwd=self.root, env=self.env,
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
                self.cli("take", "--node", RESEARCH, "--actor", "worker")
                target = load(self.meta / "head.json")["context"]
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    with client.open(url + "api/graph", timeout=3) as response:
                        if json.load(response)["context"] == target:
                            break
                    time.sleep(.05)
                else:
                    self.fail("Native live view missed the commit")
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
