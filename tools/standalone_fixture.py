"""Build synthetic standalone projects in caller-owned directories via the installed CLI."""
from __future__ import annotations

import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "pyramid-task"
CHECKPOINTS = ("active", "paused", "failed", "closed")
RESEARCH = "RESEARCH-101"
WORK = (RESEARCH, "CONTRACT-102", "TASK-201", "GATE-290")


def load(path):
    return json.loads(path.read_bytes())


class StandaloneProject:
    def __init__(self, directory: Path, *, usage: bool = False, runtime: Path | None = None):
        self.box = Path(directory).resolve()
        self.box.mkdir(parents=True, exist_ok=True)
        if any(self.box.iterdir()):
            raise ValueError("Fixture directory must be empty")
        self.root = self.box / "project"
        self.root.mkdir()
        self.meta = self.root / ".pyramid"
        self.python = [sys.executable, "-E", "-s", "-S", "-B"]
        if runtime is None:
            runtime = self.box / "plugin"
            parts = runpy.run_path(str(PLUGIN / "scripts/pyramid_runtime_pin.py"))["PARTS"]
            for folder in parts:
                shutil.copytree(PLUGIN / folder, runtime / folder,
                                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self.use_runtime(runtime)
        # No inherited package paths, login configuration, service endpoints or host binaries.
        self.env = {
            "HOME": str(self.box), "PATH": str(self.box / "empty-bin"),
            "PYRAMID_CHECKPOINT_DIR": str(self.box / "checkpoints"),
            "PYRAMID_USAGE_DIR": str(self.box / "usage"), "PYRAMID_USAGE": "on" if usage else "off",
        }

    def use_runtime(self, runtime: Path):
        self.plugin = runtime
        self.assets = runtime / "assets"
        self.command = [*self.python, runtime / "scripts/pyramid.py"]

    def cli(self, *args, exit_code=0):
        project = [] if "--usage" in args else ["--project", self.root]
        formatting = ["--json"] if args[0] == "models" else ["--json", "--full"]
        result = subprocess.run([*self.command, *args, *project, *formatting],
                                env=self.env, cwd=self.root, capture_output=True, timeout=20)
        if result.returncode != exit_code:
            raise AssertionError((args, result.returncode, result.stderr, result.stdout[:800]))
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

    def checkpoints(self):
        """Yield the four published states in order. Stop iteration to retain a state."""
        self.create()
        yield "active", None
        self.cli("inspect", "--parallel-ready", "--max-agents", "3")
        args = ["--node", RESEARCH, "--actor", "worker"]
        self.cli("take", *args)
        paused = self.cli("pause", *args, "--reason", "Synthetic interruption",
                          "--handoff", self.assets / "example-handoff-draft.json")
        yield "paused", paused
        self.cli("resume", *args)
        self.submit(RESEARCH)
        self.audit(RESEARCH, "fail")
        self.cli("close", "--actor", "owner", exit_code=2)
        yield "failed", None
        for task in WORK:
            self.cli("take", "--node", task, "--actor", "worker")
            self.submit(task)
            self.audit(task)
        self.audit("OUTCOME-010")
        self.audit("INTENT-001")
        yield "closed", self.cli("close", "--actor", "owner")


def build_fixture(directory: Path, checkpoint: str, *, usage: bool = False) -> StandaloneProject:
    """Leave a project at a named checkpoint. The caller owns directory and cleanup."""
    if checkpoint not in CHECKPOINTS:
        raise ValueError(f"Expected one of {CHECKPOINTS}")
    project = StandaloneProject(directory, usage=usage)
    for name, _ in project.checkpoints():
        if name == checkpoint:
            return project
    raise AssertionError(f"Missing checkpoint {checkpoint}")
