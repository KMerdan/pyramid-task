"""Test the candidate against the pinned 5.3.0 CLI on disposable V3 projects."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/pyramid-task"
RELEASE = "db2844c0a7e81641e82f0efbdf3fabf11af52ac6"


def inventory(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


def exercise(tmp, old):
    project = tmp / "project"
    project.mkdir()
    cli = PLUGIN / "scripts/pyramid.py"
    legacy = old / "scripts/pyramid.py"
    actor = ["--actor", "planner"]
    cause = [*actor, "--reason", "check writer compatibility"]
    env = dict(os.environ, HOME=str(tmp), PYRAMID_USAGE="off", GIT_CONFIG_NOSYSTEM="1",
               PYRAMID_CHECKPOINT_DIR=str(tmp / "checkpoints"))

    def run(script, *args, reject=False):
        before = inventory(project)
        command = [sys.executable, "-B", script, *args, "--project", project, "--json"]
        p = subprocess.run(command, env=env, capture_output=True, text=True, timeout=30)
        if p.returncode != (2 if reject else 0):
            raise AssertionError((args, p.returncode, p.stderr, p.stdout[:1024]))
        data = json.loads(p.stdout)
        if reject:
            if "plan.schema_version" not in data.get("error", ""):
                raise AssertionError((args, data))
            if inventory(project) != before:
                raise AssertionError(f"Rejected {args} mutated the worktree")
        print("5.3.0" if script == legacy else "candidate", args[0], p.returncode,
              "unchanged" if reject else "accepted")
        return data

    def put(name, data):
        f = tmp / name
        f.write_text(json.dumps(data), encoding="utf-8")
        return f

    plan = json.loads((PLUGIN / "assets/example-harness-plan.json").read_text(encoding="utf-8"))
    policy = dict(scope="project", minimum=90, include=["src/**/*.py"], exclude=[],
                  format="lcov", command=["never-executed", "{report}", "{junit}"])
    gated = put("gated.json", dict(plan, schema_version=3, coverage_gate=policy))
    disabled = put("off.json", dict(plan, plan_id="PLAN-OTHER", coverage_gate="off"))
    audit = put("audit.json", dict(schema="audit-result-v1", target="GATE-290", result="pass",
                                  checks=[dict(id="check", result="passed", evidence=["test"])],
                                  affected_claims=["GATE-290"], recommended_action="advance"))
    initial = ["create", *actor, "--plan", gated, "--mode", "greenfield"]
    run(legacy, *initial, reject=True)
    run(cli, *initial)
    run(legacy, "take", *actor, "--node", "RESEARCH-101", reject=True)
    run(legacy, "audit", *actor, "--node", "GATE-290", "--result", "pass", "--evidence", audit,
        reject=True)
    run(legacy, "close", *actor, reject=True)
    run(legacy, "replan", *cause, "--plan", gated, "--apply", reject=True)
    run(legacy, "reset", *cause, "--plan", disabled, reject=True)
    run(cli, "replan", *cause, "--plan", gated, "--apply")
    archived = run(cli, "reset", *cause, "--plan", disabled)["previous_archive"]
    run(legacy, "validate")
    run(legacy, "replan", *cause, "--plan", disabled, "--apply")
    run(cli, "validate")
    run(legacy, "restore", *cause, "--archive", archived, reject=True)
    run(cli, "restore", *cause, "--archive", archived)
    run(legacy, "archive", *cause, reject=True)
    run(cli, "validate")
    if json.loads((project / ".pyramid/plan.json").read_text())["coverage_gate"] != policy:
        raise AssertionError("Restore lost the coverage binding")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as dirname:
        release = subprocess.check_output(["git", "archive", RELEASE, "plugins/pyramid-task"], cwd=ROOT)
        subprocess.run(["tar", "-xf", "-", "-C", dirname], input=release, check=True)
        root = Path(dirname).resolve()
        exercise(root, root / "plugins/pyramid-task")
